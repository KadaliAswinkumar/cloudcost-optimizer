"""
Build the FinOps dashboard payload from imported billing rollups.

Produces the same shape as the demo payload in finops_dashboard._demo_dashboard so the UI
renders either. Amounts are in the billing currency reported in meta.currency; the
"*_usd" key names are kept for compatibility with the demo payload.
"""

from __future__ import annotations

import calendar
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from typing import Any, Dict, Iterable, List, Optional, Tuple

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.models.billing import BillingCostDaily, BillingImport

PROVIDER_NAMES = {
    "aws": "Amazon Web Services",
    "azure": "Microsoft Azure",
    "gcp": "Google Cloud",
    "oci": "Oracle Cloud",
}

REGION_NAMES = {
    "ap-south-1": "Asia Pacific (Mumbai)",
    "ap-south-2": "Asia Pacific (Hyderabad)",
    "ap-southeast-1": "Asia Pacific (Singapore)",
    "ap-southeast-2": "Asia Pacific (Sydney)",
    "ap-northeast-1": "Asia Pacific (Tokyo)",
    "ap-east-1": "Asia Pacific (Hong Kong)",
    "me-central-1": "Middle East (UAE)",
    "us-east-1": "US East (N. Virginia)",
    "us-east-2": "US East (Ohio)",
    "us-west-2": "US West (Oregon)",
    "eu-west-1": "EU (Ireland)",
    "eu-west-2": "EU (London)",
    "eu-central-1": "EU (Frankfurt)",
    "centralindia": "Azure Central India (Pune)",
    "southindia": "Azure South India (Chennai)",
    "westindia": "Azure West India (Mumbai)",
    "asia-south1": "GCP Mumbai",
    "asia-south2": "GCP Delhi",
}

TOP_SERVICES = 6
TOP_CATEGORIES = 7
TOP_SUB_ACCOUNTS = 8
TOP_REGIONS = 8


def _provider_name(code: str) -> str:
    return PROVIDER_NAMES.get(code, code.upper() if len(code) <= 4 else code.title())


def _region_name(code: str) -> str:
    if not code:
        return "Global"
    return REGION_NAMES.get(code.lower(), code)


def _month_label(month: str) -> str:
    y, m = month.split("-")
    return date(int(y), int(m), 1).strftime("%b %Y")


def _top(totals: Dict[str, float], n: int) -> List[str]:
    return [k for k, _ in sorted(totals.items(), key=lambda kv: -kv[1])[:n]]


def _slug(name: str) -> str:
    return "".join(c if c.isalnum() else "_" for c in name.lower()).strip("_") or "other"


def _share_rows(totals: Dict[str, float], n: int, other: str = "Other") -> List[Tuple[str, float]]:
    top = _top(totals, n)
    rows = [(k, totals[k]) for k in top]
    rest = sum(v for k, v in totals.items() if k not in top)
    if rest:
        rows.append((other, rest))
    return rows


async def billing_teams(db: AsyncSession, org_slug: str) -> List[str]:
    res = await db.execute(
        select(BillingCostDaily.team).where(BillingCostDaily.organization_slug == org_slug).distinct()
    )
    teams = sorted({t or "" for (t,) in res.all()})
    out = ["All"] + [t for t in teams if t]
    if "" in teams:
        out.append("Unallocated")
    return out


async def build_live_dashboard(
    db: AsyncSession,
    *,
    org_slug: str,
    team: str,
    provider_filter: Optional[str],
    cost_type: str,
) -> Optional[Dict[str, Any]]:
    D = BillingCostDaily
    filters = [D.organization_slug == org_slug]
    if team and team not in ("All", "all"):
        filters.append(D.team == ("" if team == "Unallocated" else team))
    if provider_filter:
        filters.append(D.provider == provider_filter.lower())

    bounds = (
        await db.execute(
            select(func.min(D.charge_date), func.max(D.charge_date)).where(D.organization_slug == org_slug)
        )
    ).first()
    if not bounds or bounds[1] is None:
        return None
    data_start, data_end = bounds

    cost_col = D.billed_cost if cost_type == "cash" else D.effective_cost
    grouped = (
        await db.execute(
            select(
                D.billing_month,
                D.provider,
                D.service_name,
                D.service_category,
                D.region,
                D.sub_account_id,
                D.sub_account_name,
                D.team,
                D.currency,
                func.sum(cost_col),
                func.sum(D.billed_cost),
                func.sum(D.effective_cost),
            )
            .where(*filters)
            .group_by(
                D.billing_month, D.provider, D.service_name, D.service_category, D.region,
                D.sub_account_id, D.sub_account_name, D.team, D.currency,
            )
        )
    ).all()

    months: List[str] = sorted({r[0] for r in grouped})[-12:]
    month_set = set(months)
    by_month: Dict[str, float] = defaultdict(float)
    by_month_provider: Dict[str, Dict[str, float]] = defaultdict(lambda: defaultdict(float))
    by_month_service: Dict[str, Dict[str, float]] = defaultdict(lambda: defaultdict(float))
    service_tot: Dict[str, float] = defaultdict(float)
    provider_tot: Dict[str, float] = defaultdict(float)
    region_tot: Dict[str, float] = defaultdict(float)
    category_tot: Dict[str, float] = defaultdict(float)
    provider_category: Dict[Tuple[str, str], float] = defaultdict(float)
    sub_tot: Dict[str, float] = defaultdict(float)
    sub_category: Dict[str, Dict[str, float]] = defaultdict(lambda: defaultdict(float))
    team_tot: Dict[str, float] = defaultdict(float)
    chargeback: Dict[Tuple[str, str, str], float] = defaultdict(float)
    currency_weight: Counter = Counter()
    accounts, services = set(), set()
    ytd_year = str(data_end.year)
    ytd_amortized = ytd_cash = 0.0

    for (month, provider, service, category, region, sub_id, sub_name, team_name, currency,
         cost, billed, effective) in grouped:
        cost, billed, effective = float(cost or 0), float(billed or 0), float(effective or 0)
        currency_weight[currency] += abs(billed)
        if month.startswith(ytd_year):
            ytd_amortized += effective
            ytd_cash += billed
        if month not in month_set:
            continue
        sub_label = sub_name or sub_id or "(no account)"
        by_month[month] += cost
        by_month_provider[month][provider] += cost
        by_month_service[month][service] += cost
        service_tot[service] += cost
        provider_tot[provider] += cost
        region_tot[region] += cost
        category_tot[category] += cost
        provider_category[(provider, category)] += cost
        sub_tot[sub_label] += cost
        sub_category[sub_label][category] += cost
        team_tot[team_name or "Unallocated"] += cost
        chargeback[(team_name, sub_label, service)] += cost
        if sub_id or sub_name:
            accounts.add(sub_id or sub_name)
        services.add(service)

    currency = currency_weight.most_common(1)[0][0] if currency_weight else "USD"

    top_services = _top(service_tot, TOP_SERVICES)
    service_keys = top_services + (["Other"] if len(service_tot) > len(top_services) else [])
    cost_by_service_monthly = []
    for m in months:
        row: Dict[str, Any] = {"month": m, "month_label": _month_label(m)}
        for s in top_services:
            row[s] = round(by_month_service[m].get(s, 0.0), 2)
        if "Other" in service_keys:
            row["Other"] = round(sum(v for k, v in by_month_service[m].items() if k not in top_services), 2)
        cost_by_service_monthly.append(row)

    providers_present = _top(provider_tot, len(provider_tot))
    cost_by_provider_monthly = [
        {
            "month": m,
            "month_label": _month_label(m),
            **{_provider_name(p): round(by_month_provider[m].get(p, 0.0), 2) for p in providers_present},
        }
        for m in months
    ]

    region_total = sum(region_tot.values()) or 1.0
    region_cloud = [
        {"name": _region_name(r), "weight": round(region_tot[r] / region_total, 4), "cost_usd": round(region_tot[r], 2)}
        for r in _top(region_tot, TOP_REGIONS)
        if region_tot[r] > 0
    ]

    categories = [c for c in _top(category_tot, len(category_tot)) if category_tot[c] > 0]
    nodes = [{"name": _provider_name(p)} for p in providers_present] + [{"name": c} for c in categories]
    links = [
        {"source": providers_present.index(p), "target": len(providers_present) + categories.index(c), "value": round(v, 2)}
        for (p, c), v in provider_category.items()
        if v > 0 and c in categories
    ]

    bar_categories = _top(category_tot, TOP_CATEGORIES)
    bar_keys = [_slug(c) for c in bar_categories]
    sub_account_bars = []
    for name in _top(sub_tot, TOP_SUB_ACCOUNTS):
        row = {"name": name}
        for c, key in zip(bar_categories, bar_keys):
            row[key] = round(sub_category[name].get(c, 0.0), 2)
        row["total_usd"] = round(sub_tot[name], 2)
        sub_account_bars.append(row)

    current_month = data_end.strftime("%Y-%m")
    prev_month = (data_end.replace(day=1) - timedelta(days=1)).strftime("%Y-%m")
    days_in_month = calendar.monthrange(data_end.year, data_end.month)[1]
    mtd = by_month.get(current_month, 0.0)
    projected = mtd / data_end.day * days_in_month if data_end.day else mtd

    total_cost = sum(provider_tot.values()) or 1.0
    vendor_pie = [
        {"name": _provider_name(p), "percent": round(provider_tot[p] / total_cost * 100, 1), "amount_usd": round(provider_tot[p], 2)}
        for p in providers_present
    ]
    team_total = sum(team_tot.values()) or 1.0
    cost_center_pie = [
        {"name": name, "percent": round(v / team_total * 100, 1)} for name, v in _share_rows(team_tot, 6)
    ]
    chargeback_table = [
        {
            "cost_center": team_name or "unallocated",
            "business_unit": sub_label,
            "application": service,
            "allocation_driver": "team tag" if team_name else "untagged (no team tag)",
            "cost_amortized_usd": round(v, 2),
        }
        for (team_name, sub_label, service), v in sorted(chargeback.items(), key=lambda kv: -kv[1])[:10]
    ]

    daily = await _daily_by_category(db, filters, cost_col, data_end)

    mom_series = []
    for m in months:
        mp = by_month_provider[m]
        mom_series.append(
            {
                "month": m,
                "label": _month_label(m),
                "total_usd": round(by_month[m], 2),
                "aws_usd": round(mp.get("aws", 0.0), 2),
                "azure_usd": round(mp.get("azure", 0.0), 2),
                "gcp_usd": round(mp.get("gcp", 0.0), 2),
            }
        )

    last_import = (
        await db.execute(
            select(func.max(BillingImport.created_at)).where(
                BillingImport.organization_slug == org_slug, BillingImport.status == "completed"
            )
        )
    ).scalar()
    teams = await billing_teams(db, org_slug)

    return {
        "meta": {
            "data_mode": "live",
            "focus_aligned": True,
            "currency": currency,
            "cost_type_requested": cost_type,
            "team_filter": team or "All",
            "updated_at": datetime.utcnow().isoformat() + "Z",
            "data_start": data_start.isoformat(),
            "data_end": data_end.isoformat(),
            "last_import_at": last_import.isoformat() + "Z" if last_import else None,
            "notes": (
                f"Imported billing data, {data_start.isoformat()} to {data_end.isoformat()}. "
                "Cash = billed cost; effective/amortized = cost after commitment discounts."
            ),
        },
        "filters": {
            "providers": [""] + providers_present,
            "teams": teams,
            "cost_types": ["effective", "amortized", "cash"],
            "charge_categories": ["Usage", "Purchase", "Tax", "Credit"],
        },
        "focus": {
            "kpis": {
                "effective_cost_by_month": [
                    {"month": m, "label": _month_label(m), "amount_usd": round(by_month[m], 2)} for m in months
                ],
                "total_accounts": len(accounts),
                "total_services": len(services),
                "total_providers": len(providers_present),
            },
            "region_word_cloud": region_cloud,
            "cost_by_service_monthly": cost_by_service_monthly,
            "service_keys": service_keys,
            "cost_by_provider_monthly": cost_by_provider_monthly,
            "group_by_options": ["billing_account", "charge_category", "provider", "service_category", "sub_account"],
            "sankey": {"nodes": nodes, "links": links},
            "sub_account_bars": sub_account_bars,
            "sub_account_category_keys": bar_keys,
        },
        "executive": {
            "teams": teams,
            "spend_ytd_amortized_usd": round(ytd_amortized, 2),
            "spend_ytd_cash_usd": round(ytd_cash, 2),
            "monthly_estimated": {
                "current_amortized_usd": round(projected, 2),
                "previous_amortized_usd": round(by_month.get(prev_month, 0.0), 2),
            },
            "vendor_pie": vendor_pie,
            "cost_center_pie": cost_center_pie,
            "daily_by_usage_family": daily,
            "chargeback_table": chargeback_table,
        },
        "mom_trends": {"series": mom_series},
    }


async def _daily_by_category(db: AsyncSession, filters: Iterable, cost_col, data_end: date) -> List[Dict[str, Any]]:
    D = BillingCostDaily
    start = data_end - timedelta(days=29)
    rows = (
        await db.execute(
            select(D.charge_date, D.service_category, func.sum(cost_col))
            .where(*filters, D.charge_date >= start)
            .group_by(D.charge_date, D.service_category)
        )
    ).all()
    per_day: Dict[date, Dict[str, float]] = defaultdict(lambda: defaultdict(float))
    cat_tot: Dict[str, float] = defaultdict(float)
    for day, cat, cost in rows:
        per_day[day][cat] += float(cost or 0)
        cat_tot[cat] += float(cost or 0)
    top = _top(cat_tot, TOP_CATEGORIES)
    keys = top + (["Other"] if len(cat_tot) > len(top) else [])
    out = []
    for i in range(30):
        day = start + timedelta(days=i)
        values = per_day.get(day, {})
        row: Dict[str, Any] = {"day": day.isoformat(), "label": day.strftime("%b %d").replace(" 0", " ")}
        for c in top:
            row[c] = round(values.get(c, 0.0), 2)
        if "Other" in keys:
            row["Other"] = round(sum(v for k, v in values.items() if k not in top), 2)
        out.append(row)
    return out
