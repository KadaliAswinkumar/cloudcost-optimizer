"""
Free savings scan: public lead capture, shareable savings reports, and lead admin.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
from datetime import datetime, timedelta
from typing import Any, Dict, Optional

import httpx
from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, HTTPException, Query, Request, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.api.deps import get_current_user, require_admin, require_org_by_slug
from src.core.config import settings
from src.core.database import get_db
from src.core.validators import normalize_email
from src.models.auth import User
from src.models.savings import SavingsLead, SavingsReport
from src.services.billing.parser import BillingFormatError, parse_file
from src.services.savings.analyzer import analyze
from src.services.savings.reports import (
    analyze_upload,
    latest_scan_findings,
    org_billing_rows,
    report_out,
    store_report,
)

logger = logging.getLogger(__name__)

router = APIRouter(tags=["Savings scan"])

MAX_LEAD_UPLOAD_BYTES = 50 * 1024 * 1024
LEADS_PER_IP_PER_HOUR = 5
SPEND_BANDS = ("under_5l", "5l_25l", "25l_1cr", "1cr_5cr", "over_5cr")
CLOUDS = ("aws", "azure", "gcp", "other")
LEAD_STATUSES = ("new", "report_ready", "contacted", "qualified", "won", "lost")


def _ip_hash(request: Request) -> str:
    ip = request.client.host if request.client else ""
    return hashlib.sha256(f"{settings.secret_key}:{ip}".encode()).hexdigest()


def _clean(value: Optional[str], limit: int) -> str:
    return " ".join((value or "").split())[:limit]


def _lead_out(lead: SavingsLead, report: Optional[SavingsReport] = None) -> Dict[str, Any]:
    return {
        "id": lead.id,
        "name": lead.name,
        "email": lead.email,
        "company": lead.company,
        "phone": lead.phone,
        "monthly_spend_band": lead.monthly_spend_band,
        "clouds": [c for c in lead.clouds.split(",") if c],
        "message": lead.message,
        "status": lead.status,
        "notes": lead.notes,
        "report": report_out(report) if report else None,
        "created_at": lead.created_at.isoformat() + "Z" if lead.created_at else None,
    }


async def _notify_new_lead(lead: Dict[str, Any], monthly_savings: Optional[float]) -> None:
    if not settings.lead_webhook_url:
        return
    savings = f" | report: ₹{monthly_savings:,.0f}/month savings" if monthly_savings else ""
    text = (
        f"New savings scan lead: {lead['name']} <{lead['email']}> at {lead['company']} "
        f"({lead['monthly_spend_band']}, {', '.join(lead['clouds']) or 'cloud not given'}){savings}"
    )
    try:
        async with httpx.AsyncClient(timeout=5) as client:
            await client.post(settings.lead_webhook_url, json={"text": text})
    except httpx.HTTPError as exc:
        logger.warning("Lead webhook failed: %s", exc)


def _file_size(file: UploadFile) -> int:
    file.file.seek(0, 2)
    size = file.file.tell()
    file.file.seek(0)
    return size


@router.post("/savings-scan/requests", status_code=201)
async def request_savings_scan(
    request: Request,
    background: BackgroundTasks,
    name: str = Form(...),
    email: str = Form(...),
    company: str = Form(...),
    monthly_spend_band: str = Form(...),
    clouds: str = Form(""),
    phone: Optional[str] = Form(None),
    message: Optional[str] = Form(None),
    website: Optional[str] = Form(None),
    file: Optional[UploadFile] = File(None),
    db: AsyncSession = Depends(get_db),
) -> Dict[str, Any]:
    """Public: capture a lead and, if a billing export is attached, return an instant report."""
    # Bots fill the hidden "website" field; accept silently so they do not retry.
    if website:
        return {"ok": True, "report": None, "message": "Thanks. We will be in touch within 24 hours."}

    try:
        email = normalize_email(email)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    name, company = _clean(name, 120), _clean(company, 200)
    if len(name) < 2 or len(company) < 2:
        raise HTTPException(status_code=422, detail="Enter your name and company.")
    if monthly_spend_band not in SPEND_BANDS:
        raise HTTPException(status_code=422, detail="Choose your monthly cloud spend.")
    cloud_list = sorted({c.strip().lower() for c in clouds.split(",") if c.strip().lower() in CLOUDS})

    ip_hash = _ip_hash(request)
    recent = (
        await db.execute(
            select(func.count()).select_from(SavingsLead).where(
                SavingsLead.ip_hash == ip_hash, SavingsLead.created_at >= datetime.utcnow() - timedelta(hours=1)
            )
        )
    ).scalar_one()
    if recent >= LEADS_PER_IP_PER_HOUR:
        raise HTTPException(status_code=429, detail="Too many requests. Try again in an hour or email us.")

    lead = SavingsLead(
        name=name,
        email=email,
        company=company,
        phone=_clean(phone, 32) or None,
        monthly_spend_band=monthly_spend_band,
        clouds=",".join(cloud_list),
        message=(message or "").strip()[:2000] or None,
        ip_hash=ip_hash,
    )
    db.add(lead)
    await db.flush()

    report: Optional[SavingsReport] = None
    file_error: Optional[str] = None
    if file is not None and file.filename:
        size = _file_size(file)
        if size > MAX_LEAD_UPLOAD_BYTES:
            file_error = "The file is larger than 50 MB, so we did not analyse it. Reply to our email with a compressed (.csv.gz) export."
        elif size == 0:
            file_error = "The file was empty."
        else:
            try:
                result = await asyncio.to_thread(parse_file, file.filename[:255], file.file)
                if not result.rollup:
                    raise BillingFormatError("No billable rows found in the file.")
                payload = analyze_upload(result, company)
                report = await store_report(db, payload, source="lead_upload", company=company, lead_id=lead.id)
                lead.report_id = report.id
                lead.status = "report_ready"
            except BillingFormatError as exc:
                file_error = str(exc)
            except (OSError, EOFError, UnicodeError) as exc:
                file_error = f"Could not read the file: {exc}"

    background.add_task(
        _notify_new_lead, _lead_out(lead), float(report.monthly_savings) if report else None
    )
    if report:
        msg = "Your savings report is ready. We will also email you within 24 hours to walk through it."
    elif file_error:
        msg = f"We saved your request but could not analyse the file: {file_error} We will follow up within 24 hours."
    else:
        msg = "Thanks. We will email you within 24 hours with how to share a billing export (read-only)."
    return {"ok": True, "lead_id": lead.id, "report": report_out(report) if report else None, "file_error": file_error, "message": msg}


@router.get("/savings-scan/reports/{token}")
async def get_savings_report(token: str, db: AsyncSession = Depends(get_db)) -> Dict[str, Any]:
    """Public: anyone with the share link can read the report."""
    if len(token) > 64:
        raise HTTPException(status_code=404, detail="report not found")
    report = (await db.execute(select(SavingsReport).where(SavingsReport.token == token))).scalar_one_or_none()
    if report is None:
        raise HTTPException(status_code=404, detail="report not found")
    return {**report_out(report), "report": report.payload_json}


@router.post("/finops/savings-report", status_code=201)
async def create_org_savings_report(
    organization_slug: str = Query(...),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    """Build a shareable savings report from the organization's imported billing and latest scan."""
    org = await require_org_by_slug(db, user, organization_slug)
    rows, currency = await org_billing_rows(db, organization_slug)
    if not rows:
        raise HTTPException(status_code=400, detail="Import billing data first; the report is built from your bill.")
    payload = analyze(
        rows,
        source_currency=currency,
        usd_inr_rate=settings.usd_inr_rate,
        company=org.name,
        scan_findings=await latest_scan_findings(db, org),
    )
    report = await store_report(
        db, payload, source="org_billing", company=org.name, organization_slug=organization_slug, created_by=user.id
    )
    return report_out(report)


class LeadUpdate(BaseModel):
    status: Optional[str] = Field(None, max_length=16)
    notes: Optional[str] = Field(None, max_length=5000)


@router.get("/admin/leads")
async def list_leads(
    status: Optional[str] = Query(None),
    db: AsyncSession = Depends(get_db),
    _admin: User = Depends(require_admin),
) -> Dict[str, Any]:
    q = select(SavingsLead).order_by(SavingsLead.created_at.desc()).limit(500)
    if status:
        q = q.where(SavingsLead.status == status)
    leads = (await db.execute(q)).scalars().all()
    report_ids = [lead.report_id for lead in leads if lead.report_id]
    reports = {}
    if report_ids:
        reports = {
            r.id: r for r in (await db.execute(select(SavingsReport).where(SavingsReport.id.in_(report_ids)))).scalars()
        }
    return {"leads": [_lead_out(lead, reports.get(lead.report_id)) for lead in leads], "statuses": list(LEAD_STATUSES)}


async def _get_lead(db: AsyncSession, lead_id: str) -> SavingsLead:
    lead = (await db.execute(select(SavingsLead).where(SavingsLead.id == lead_id))).scalar_one_or_none()
    if lead is None:
        raise HTTPException(status_code=404, detail="lead not found")
    return lead


@router.patch("/admin/leads/{lead_id}")
async def update_lead(
    lead_id: str,
    body: LeadUpdate,
    db: AsyncSession = Depends(get_db),
    _admin: User = Depends(require_admin),
) -> Dict[str, Any]:
    lead = await _get_lead(db, lead_id)
    if body.status is not None:
        if body.status not in LEAD_STATUSES:
            raise HTTPException(status_code=422, detail=f"status must be one of {', '.join(LEAD_STATUSES)}")
        lead.status = body.status
    if body.notes is not None:
        lead.notes = body.notes.strip() or None
    lead.updated_at = datetime.utcnow()
    await db.flush()
    return _lead_out(lead)


@router.post("/admin/leads/{lead_id}/report", status_code=201)
async def attach_lead_report(
    lead_id: str,
    file: UploadFile = File(...),
    db: AsyncSession = Depends(get_db),
    admin: User = Depends(require_admin),
) -> Dict[str, Any]:
    """Generate a report from a billing export the lead sent after the form (the 24-hour path)."""
    lead = await _get_lead(db, lead_id)
    if _file_size(file) == 0:
        raise HTTPException(status_code=400, detail="The uploaded file is empty.")
    try:
        result = await asyncio.to_thread(parse_file, (file.filename or "upload.csv")[:255], file.file)
    except BillingFormatError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    except (OSError, EOFError, UnicodeError) as exc:
        raise HTTPException(status_code=400, detail=f"Could not read the file: {exc}") from None
    if not result.rollup:
        raise HTTPException(status_code=400, detail="No billable rows found in the file.")
    report = await store_report(
        db, analyze_upload(result, lead.company), source="admin_upload", company=lead.company,
        lead_id=lead.id, created_by=admin.id,
    )
    lead.report_id = report.id
    if lead.status == "new":
        lead.status = "report_ready"
    lead.updated_at = datetime.utcnow()
    await db.flush()
    return _lead_out(lead, report)
