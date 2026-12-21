"""
Customer billing data import: FOCUS / CUR file upload and AWS CUR from S3.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.api.deps import authorize_org_slug, get_current_user, require_org_by_slug
from src.core.database import get_db
from src.core.field_encryption import decrypt_string
from src.models.auth import User
from src.models.billing import BillingCostDaily, BillingImport
from src.models.infra_intelligence import CloudConnector
from src.services.billing.parser import BillingFormatError, ParseResult, parse_file
from src.services.billing.s3_source import BillingSourceError, import_cur_from_s3
from src.services.billing.store import delete_import, record_failed_import, store_import

router = APIRouter(prefix="/finops/billing", tags=["Billing import"], dependencies=[Depends(authorize_org_slug)])

MAX_UPLOAD_BYTES = 200 * 1024 * 1024


class S3ImportRequest(BaseModel):
    connector_id: str = Field(..., min_length=1, max_length=36)
    bucket: str = Field(..., pattern=r"^[a-z0-9][a-z0-9.\-]{1,61}[a-z0-9]$")
    prefix: str = Field("", max_length=1024)
    billing_period: Optional[str] = Field(None, pattern=r"^\d{4}-(0[1-9]|1[0-2])$")


def _import_out(imp: BillingImport) -> Dict[str, Any]:
    return {
        "id": imp.id,
        "source_type": imp.source_type,
        "detected_format": imp.detected_format,
        "source_name": imp.source_name,
        "status": imp.status,
        "rows_read": imp.rows_read,
        "rows_skipped": imp.rows_skipped,
        "period_start": imp.period_start.isoformat() if imp.period_start else None,
        "period_end": imp.period_end.isoformat() if imp.period_end else None,
        "currency": imp.currency,
        "total_billed_cost": float(imp.total_billed_cost or 0),
        "total_effective_cost": float(imp.total_effective_cost or 0),
        "details": imp.details_json or {},
        "error_message": imp.error_message,
        "created_at": imp.created_at.isoformat() + "Z" if imp.created_at else None,
    }


async def _fail(db: AsyncSession, status: int, message: str, **record: Any) -> HTTPException:
    await record_failed_import(db, error=message, **record)
    # Keep the failed import in history even though the request errors.
    await db.commit()
    return HTTPException(status_code=status, detail=message)


async def _save(
    db: AsyncSession, result: ParseResult, *, org_slug: str, source_type: str, source_name: str,
    user: User, details: Dict[str, Any],
) -> Dict[str, Any]:
    if not result.rollup:
        raise await _fail(
            db, 400,
            f"No billable rows found ({result.rows_skipped} of {result.rows_read} rows had no usable date or cost).",
            org_slug=org_slug, source_type=source_type, source_name=source_name, user_id=user.id, details=details,
        )
    imp = await store_import(
        db, org_slug=org_slug, source_type=source_type, source_name=source_name,
        result=result, user_id=user.id, details=details,
    )
    return _import_out(imp)


@router.get("/imports")
async def list_imports(
    organization_slug: str = Query(...),
    db: AsyncSession = Depends(get_db),
) -> Dict[str, Any]:
    imports = (
        await db.execute(
            select(BillingImport)
            .where(BillingImport.organization_slug == organization_slug)
            .order_by(BillingImport.created_at.desc())
            .limit(50)
        )
    ).scalars().all()
    bounds = (
        await db.execute(
            select(func.min(BillingCostDaily.charge_date), func.max(BillingCostDaily.charge_date)).where(
                BillingCostDaily.organization_slug == organization_slug
            )
        )
    ).first()
    return {
        "organization_slug": organization_slug,
        "has_data": bool(bounds and bounds[1]),
        "data_start": bounds[0].isoformat() if bounds and bounds[0] else None,
        "data_end": bounds[1].isoformat() if bounds and bounds[1] else None,
        "imports": [_import_out(i) for i in imports],
    }


@router.post("/upload", status_code=201)
async def upload_billing_file(
    organization_slug: str = Query(...),
    file: UploadFile = File(...),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    filename = (file.filename or "upload.csv")[:255]
    record = {"org_slug": organization_slug, "source_type": "csv_focus", "source_name": filename, "user_id": user.id}

    file.file.seek(0, 2)
    size = file.file.tell()
    file.file.seek(0)
    if size > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="File is larger than 200 MB. Compress it (.csv.gz) or split it by month.")
    if size == 0:
        raise HTTPException(status_code=400, detail="The uploaded file is empty.")

    try:
        result = await asyncio.to_thread(parse_file, filename, file.file)
    except BillingFormatError as exc:
        raise await _fail(db, 400, str(exc), **record) from None
    except (OSError, EOFError, UnicodeError) as exc:
        raise await _fail(db, 400, f"Could not read the file: {exc}", **record) from None

    return await _save(
        db, result, org_slug=organization_slug, source_type="csv_focus", source_name=filename,
        user=user, details={"size_bytes": size},
    )


@router.post("/s3-import", status_code=201)
async def import_from_s3(
    body: S3ImportRequest,
    organization_slug: str = Query(...),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    org = await require_org_by_slug(db, user, organization_slug)
    connector = (
        await db.execute(
            select(CloudConnector).where(CloudConnector.id == body.connector_id, CloudConnector.organization_id == org.id)
        )
    ).scalar_one_or_none()
    if connector is None:
        raise HTTPException(status_code=404, detail="connector not found")
    if connector.provider != "aws":
        raise HTTPException(status_code=400, detail="S3 CUR import needs an AWS connector.")
    try:
        credentials = json.loads(decrypt_string(connector.credentials_ciphertext))
    except (ValueError, json.JSONDecodeError):
        raise HTTPException(status_code=400, detail="Connector credentials could not be read. Re-create the connector.") from None

    location = f"s3://{body.bucket}/{body.prefix.lstrip('/')}"
    details: Dict[str, Any] = {
        "connector_id": connector.id,
        "bucket": body.bucket,
        "prefix": body.prefix,
        "billing_period": body.billing_period,
    }
    record = {"org_slug": organization_slug, "source_type": "aws_cur", "source_name": location, "user_id": user.id, "details": details}
    try:
        result, plan = await asyncio.to_thread(
            import_cur_from_s3, credentials, body.bucket, body.prefix, body.billing_period
        )
    except (BillingSourceError, BillingFormatError) as exc:
        raise await _fail(db, 400, str(exc), **record) from None

    details.update({"periods": plan.periods, "files": len(plan.keys), "bytes": plan.total_bytes})
    return await _save(
        db, result, org_slug=organization_slug, source_type="aws_cur", source_name=location,
        user=user, details=details,
    )


@router.delete("/imports/{import_id}")
async def remove_import(
    import_id: str,
    organization_slug: str = Query(...),
    db: AsyncSession = Depends(get_db),
) -> Dict[str, Any]:
    if not await delete_import(db, organization_slug, import_id):
        raise HTTPException(status_code=404, detail="import not found")
    return {"ok": True, "import_id": import_id}
