"""Build and store savings reports from organization data or an uploaded billing file."""

from __future__ import annotations

import secrets
from collections import Counter
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.config import settings
from src.models.billing import BillingCostDaily
from src.models.infra_intelligence import InfraFinding, Organization, ScanJob
from src.models.savings import SavingsReport
from src.services.billing.parser import ParseResult
from src.services.savings.analyzer import DailyCost, ScanFinding, analyze, rows_from_rollup


async def org_billing_rows(db: AsyncSession, org_slug: str) -> Tuple[List[DailyCost], str]:
    D = BillingCostDaily
    res = await db.execute(
        select(
            D.charge_date, D.provider, D.sub_account_name, D.sub_account_id, D.service_name, D.service_category,
            D.region, D.charge_category, D.team, D.currency, D.billed_cost, D.effective_cost,
        ).where(D.organization_slug == org_slug)
    )
    rows: List[DailyCost] = []
    currencies: Counter = Counter()
    for day, provider, sub_name, sub_id, service, category, region, charge_cat, team, currency, billed, effective in res.all():
        billed, effective = float(billed or 0), float(effective or 0)
        currencies[currency] += abs(billed)
        rows.append(DailyCost(day, provider, sub_name or sub_id, service, category, region, charge_cat, team, billed, effective))
    return rows, (currencies.most_common(1)[0][0] if currencies else "USD")


async def latest_scan_findings(db: AsyncSession, org: Organization) -> List[ScanFinding]:
    scan = (
        await db.execute(
            select(ScanJob.id)
            .where(ScanJob.organization_id == org.id, ScanJob.status == "completed")
            .order_by(ScanJob.created_at.desc())
            .limit(1)
        )
    ).scalar()
    if scan is None:
        return []
    findings = (
        await db.execute(
            select(InfraFinding).where(
                InfraFinding.scan_job_id == scan,
                InfraFinding.status == "open",
                InfraFinding.estimated_monthly_savings > 0,
            )
        )
    ).scalars().all()
    return [
        ScanFinding(
            rule_id=f.rule_id,
            title=f.title,
            severity=f.severity,
            resource_key=f.resource_key or "",
            estimated_monthly_savings_usd=float(f.estimated_monthly_savings or 0),
        )
        for f in findings
    ]


def analyze_upload(result: ParseResult, company: Optional[str]) -> Dict[str, Any]:
    return analyze(
        rows_from_rollup(result.rollup),
        source_currency=result.currency,
        usd_inr_rate=settings.usd_inr_rate,
        company=company,
    )


async def store_report(
    db: AsyncSession,
    payload: Dict[str, Any],
    *,
    source: str,
    company: Optional[str],
    organization_slug: Optional[str] = None,
    lead_id: Optional[str] = None,
    created_by: Optional[str] = None,
) -> SavingsReport:
    report = SavingsReport(
        token=secrets.token_urlsafe(24),
        source=source,
        organization_slug=organization_slug,
        lead_id=lead_id,
        company=company,
        currency=payload["currency"],
        monthly_spend=payload["spend"]["monthly_run_rate"],
        monthly_savings=payload["savings"]["monthly"],
        payload_json=payload,
        created_by=created_by,
    )
    db.add(report)
    await db.flush()
    return report


def report_out(report: SavingsReport) -> Dict[str, Any]:
    return {
        "id": report.id,
        "token": report.token,
        "source": report.source,
        "company": report.company,
        "currency": report.currency,
        "monthly_spend": float(report.monthly_spend or 0),
        "monthly_savings": float(report.monthly_savings or 0),
        "created_at": report.created_at.isoformat() + "Z" if report.created_at else None,
    }
