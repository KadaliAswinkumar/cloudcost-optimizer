"""Persist parsed billing data and keep the onboarding source status in step."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any, Dict, Optional

from sqlalchemy import and_, delete, func, insert, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.models.billing import BillingCostDaily, BillingImport
from src.models.finops_traction import FinOpsIngestionSource
from src.services.billing.parser import ParseResult

_INSERT_CHUNK = 1000
_CONFIDENCE_BY_FRESHNESS = {"fresh": 0.95, "lagging": 0.8, "stale": 0.6, "unknown": 0.5}


def _freshness(latest: Optional[date]) -> str:
    if latest is None:
        return "unknown"
    lag = (date.today() - latest).days
    if lag <= 3:
        return "fresh"
    if lag <= 10:
        return "lagging"
    return "stale"


async def _sync_ingestion_source(
    db: AsyncSession, org_slug: str, source_type: str, imp: BillingImport
) -> None:
    sources = (
        await db.execute(select(FinOpsIngestionSource).where(FinOpsIngestionSource.organization_slug == org_slug))
    ).scalars().all()
    # Seeded placeholder sources would misreport onboarding health once real data exists.
    for s in sources:
        if (s.details_json or {}).get("demo_seeded"):
            await db.delete(s)
    await db.flush()

    rows_total = (
        await db.execute(
            select(func.coalesce(func.sum(BillingImport.rows_read), 0)).where(
                BillingImport.organization_slug == org_slug,
                BillingImport.source_type == source_type,
                BillingImport.status == "completed",
            )
        )
    ).scalar() or 0

    source = next((s for s in sources if s.source_type == source_type and not (s.details_json or {}).get("demo_seeded")), None)
    if source is None:
        source = FinOpsIngestionSource(organization_slug=org_slug, source_type=source_type)
        db.add(source)
    source.status = "connected" if imp.status == "completed" else "error"
    source.freshness_status = _freshness(imp.period_end)
    source.records_ingested = int(rows_total)
    source.confidence_score = _CONFIDENCE_BY_FRESHNESS[source.freshness_status] if imp.status == "completed" else 0.3
    source.details_json = {
        "last_import_id": imp.id,
        "source_name": imp.source_name,
        "period_start": imp.period_start.isoformat() if imp.period_start else None,
        "period_end": imp.period_end.isoformat() if imp.period_end else None,
    }
    source.error_message = imp.error_message
    source.last_synced_at = datetime.utcnow()
    await db.flush()


async def store_import(
    db: AsyncSession,
    *,
    org_slug: str,
    source_type: str,
    source_name: str,
    result: ParseResult,
    user_id: Optional[str],
    details: Optional[Dict[str, Any]] = None,
) -> BillingImport:
    start, end = result.period
    billed, effective = result.totals()
    imp = BillingImport(
        organization_slug=org_slug,
        source_type=source_type,
        detected_format=result.detected_format,
        source_name=source_name[:500],
        status="completed",
        rows_read=result.rows_read,
        rows_skipped=result.rows_skipped,
        period_start=start,
        period_end=end,
        currency=result.currency,
        total_billed_cost=billed,
        total_effective_cost=effective,
        details_json={**(details or {}), "providers": result.providers, "rollup_rows": len(result.rollup)},
        created_by=user_id,
    )
    db.add(imp)
    await db.flush()

    if start is not None:
        # Re-importing a period for the same provider replaces it instead of double counting.
        await db.execute(
            delete(BillingCostDaily).where(
                and_(
                    BillingCostDaily.organization_slug == org_slug,
                    BillingCostDaily.charge_date >= start,
                    BillingCostDaily.charge_date <= end,
                    BillingCostDaily.provider.in_(result.providers),
                    BillingCostDaily.import_id != imp.id,
                )
            )
        )

    batch = []
    for key, (b, e, lst, n) in result.rollup.items():
        day, provider, bill_acct, sub_id, sub_name, service, category, region, charge_cat, team, currency = key
        batch.append(
            {
                "import_id": imp.id,
                "organization_slug": org_slug,
                "charge_date": day,
                "billing_month": day.strftime("%Y-%m"),
                "provider": provider,
                "billing_account_id": bill_acct,
                "sub_account_id": sub_id,
                "sub_account_name": sub_name,
                "service_name": service,
                "service_category": category,
                "region": region,
                "charge_category": charge_cat,
                "team": team,
                "currency": currency,
                "billed_cost": round(b, 4),
                "effective_cost": round(e, 4),
                "list_cost": round(lst, 4),
                "row_count": n,
            }
        )
        if len(batch) >= _INSERT_CHUNK:
            await db.execute(insert(BillingCostDaily), batch)
            batch = []
    if batch:
        await db.execute(insert(BillingCostDaily), batch)

    await _mark_replaced_imports(db, org_slug)
    await _sync_ingestion_source(db, org_slug, source_type, imp)
    return imp


async def record_failed_import(
    db: AsyncSession,
    *,
    org_slug: str,
    source_type: str,
    source_name: str,
    error: str,
    user_id: Optional[str],
    details: Optional[Dict[str, Any]] = None,
) -> BillingImport:
    imp = BillingImport(
        organization_slug=org_slug,
        source_type=source_type,
        source_name=source_name[:500],
        status="failed",
        error_message=error[:4000],
        details_json=details or {},
        created_by=user_id,
    )
    db.add(imp)
    await db.flush()
    return imp


async def _mark_replaced_imports(db: AsyncSession, org_slug: str) -> None:
    live_ids = select(BillingCostDaily.import_id).where(BillingCostDaily.organization_slug == org_slug).distinct()
    stale = (
        await db.execute(
            select(BillingImport).where(
                BillingImport.organization_slug == org_slug,
                BillingImport.status == "completed",
                BillingImport.id.not_in(live_ids),
            )
        )
    ).scalars().all()
    for imp in stale:
        imp.status = "replaced"
    await db.flush()


async def delete_import(db: AsyncSession, org_slug: str, import_id: str) -> bool:
    imp = (
        await db.execute(
            select(BillingImport).where(BillingImport.id == import_id, BillingImport.organization_slug == org_slug)
        )
    ).scalar_one_or_none()
    if imp is None:
        return False
    await db.execute(delete(BillingCostDaily).where(BillingCostDaily.import_id == import_id))
    await db.delete(imp)
    await db.flush()
    return True


async def has_billing_data(db: AsyncSession, org_slug: str) -> bool:
    row = (
        await db.execute(select(BillingCostDaily.id).where(BillingCostDaily.organization_slug == org_slug).limit(1))
    ).first()
    return row is not None
