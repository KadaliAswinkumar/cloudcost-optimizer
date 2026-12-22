"""
Savings scan: estimate monthly savings from daily billing rollups (+ optional scan findings).

Estimates are ranges built from conservative public discount levels (1-year, no-upfront
commitments; office-hours schedules); every finding carries the evidence it was derived
from so it can be checked. Amounts are reported in INR when the bill is in USD or INR.
"""

from __future__ import annotations

import re
import statistics
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from src.services.billing.live_dashboard import PROVIDER_NAMES

NONPROD_RE = re.compile(r"(^|[^a-z])(dev|develop|staging|stage|stg|test|testing|qa|uat|sandbox|sbx|nonprod|non-prod|preprod)([^a-z]|$)", re.I)
DB_SERVICE_RE = re.compile(r"rds|relational database|elasticache|redshift|opensearch|elasticsearch|memorydb|documentdb|sql database|cloud sql|cosmos", re.I)
STORAGE_SERVICE_RE = re.compile(r"simple storage|\bs3\b|blob storage|cloud storage|storage account", re.I)
TRANSFER_SERVICE_RE = re.compile(r"data transfer|datatransfer|nat gateway|bandwidth|inter-region|egress", re.I)

# Minimum monthly opportunity (INR) for a finding to be reported.
MIN_FINDING_INR = 5_000


@dataclass(frozen=True)
class DailyCost:
    day: date
    provider: str
    sub_account: str
    service: str
    category: str
    region: str
    charge_category: str
    team: str
    billed: float
    effective: float


@dataclass(frozen=True)
class ScanFinding:
    rule_id: str
    title: str
    severity: str
    resource_key: str
    estimated_monthly_savings_usd: float


def _is_nonprod(row: DailyCost) -> bool:
    return bool(NONPROD_RE.search(row.sub_account) or NONPROD_RE.search(row.team))


def _floor(values: Sequence[float]) -> float:
    """10th-percentile day: the spend that runs every day, safe to commit to."""
    if not values:
        return 0.0
    ordered = sorted(values)
    return ordered[max(0, int(len(ordered) * 0.1) - 1)] if len(ordered) >= 10 else ordered[0]


class _Report:
    def __init__(self, fx: float, currency: str, usd_inr_rate: float):
        self.fx = fx
        self.currency = currency
        self.usd_inr_rate = usd_inr_rate
        self.findings: List[Dict[str, Any]] = []
        self.insights: List[Dict[str, Any]] = []

    def money(self, source_amount: float) -> float:
        return round(source_amount * self.fx, 2)

    def threshold(self, inr: float) -> float:
        """An INR threshold expressed in the report currency."""
        return inr if self.currency == "INR" else inr / self.usd_inr_rate

    def add(
        self, *, id: str, title: str, category: str, low: float, high: float, confidence: str,
        effort: str, evidence: List[str], how_to: List[str], safe_fix: bool = False,
    ) -> None:
        low_r, high_r = self.money(low), self.money(high)
        if high_r < self.threshold(MIN_FINDING_INR):
            return
        self.findings.append(
            {
                "id": id,
                "title": title,
                "category": category,
                "monthly_savings_low": low_r,
                "monthly_savings_high": high_r,
                "monthly_savings": round((low_r + high_r) / 2, 2),
                "confidence": confidence,
                "effort": effort,
                "evidence": evidence,
                "how_to": how_to,
                "safe_fix": safe_fix,
            }
        )


def _fmt(amount: float, currency: str) -> str:
    if currency == "INR":
        if abs(amount) >= 1e7:
            return f"₹{amount / 1e7:.2f} Cr"
        if abs(amount) >= 1e5:
            return f"₹{amount / 1e5:.2f} L"
        return f"₹{amount:,.0f}"
    return f"{currency} {amount:,.0f}"


def analyze(
    rows: Iterable[DailyCost],
    *,
    source_currency: str,
    usd_inr_rate: float,
    company: Optional[str] = None,
    scan_findings: Sequence[ScanFinding] = (),
) -> Dict[str, Any]:
    rows = [r for r in rows]
    if not rows:
        raise ValueError("No billing rows to analyse.")
    source_currency = (source_currency or "USD").upper()
    if source_currency == "USD":
        currency, fx = "INR", usd_inr_rate
    elif source_currency == "INR":
        currency, fx = "INR", 1.0
    else:
        currency, fx = source_currency, 1.0
    rep = _Report(fx, currency, usd_inr_rate)
    fmt = lambda source_amount: _fmt(rep.money(source_amount), currency)  # noqa: E731

    end = max(r.day for r in rows)
    start_all = min(r.day for r in rows)
    window_days = min(30, (end - start_all).days + 1)
    win_start = end - timedelta(days=window_days - 1)
    scale = 30.0 / window_days
    window = [r for r in rows if r.day >= win_start]
    usage = [r for r in window if r.charge_category == "Usage"]

    monthly_spend = sum(r.effective for r in window if r.charge_category != "Tax") * scale
    by_category: Dict[str, float] = defaultdict(float)
    by_provider: Dict[str, float] = defaultdict(float)
    by_account: Dict[str, float] = defaultdict(float)
    for r in window:
        if r.charge_category == "Tax":
            continue
        by_category[r.category] += r.effective * scale
        by_provider[PROVIDER_NAMES.get(r.provider, r.provider)] += r.effective * scale
        by_account[r.sub_account or "(no account)"] += r.effective * scale

    days = [win_start + timedelta(days=i) for i in range(window_days)]
    confidence_floor = "high" if window_days >= 21 else "medium"

    def daily_series(selected: Iterable[DailyCost], field: str = "billed") -> List[float]:
        per_day: Dict[date, float] = defaultdict(float)
        for r in selected:
            per_day[r.day] += getattr(r, field)
        return [per_day.get(d, 0.0) for d in days]

    # 1. Compute commitments (Savings Plans / CUDs / reservations) on steady production compute.
    compute = [r for r in usage if r.category == "Compute" and not _is_nonprod(r)]
    compute_billed = sum(r.billed for r in compute)
    covered = sum(r.billed for r in compute if r.effective < r.billed * 0.99)
    uncovered_rows = [r for r in compute if r.effective >= r.billed * 0.99]
    floor = _floor(daily_series(uncovered_rows)) * 30
    if floor > 0:
        coverage = covered / compute_billed * 100 if compute_billed else 0.0
        rep.add(
            id="compute-commitments",
            title="Cover steady compute with a 1-year Savings Plan",
            category="commitments",
            low=floor * 0.18, high=floor * 0.28,
            confidence=confidence_floor, effort="low",
            evidence=[
                f"Commitment coverage on production compute is {coverage:.0f}%.",
                f"{fmt(sum(r.billed for r in uncovered_rows) * scale)}/month of compute ran at on-demand rates.",
                f"The lowest-spend days still used {fmt(floor)}/month, so that much is safe to commit to.",
            ],
            how_to=[
                "In AWS Cost Explorer, open Savings Plans → Recommendations (1-year, no upfront, Compute SP).",
                f"Commit to at most the steady floor ({fmt(floor / 30 / 24)}/hour), not the peak.",
                "Re-check coverage monthly; add commitments in small steps.",
            ],
        )

    # 2. Database reservations.
    dbs = [r for r in usage if r.category == "Databases" and DB_SERVICE_RE.search(r.service) and not _is_nonprod(r)]
    db_uncovered = [r for r in dbs if r.effective >= r.billed * 0.99]
    db_floor = _floor(daily_series(db_uncovered)) * 30
    if db_floor > 0:
        services = sorted({r.service for r in db_uncovered})
        rep.add(
            id="database-reservations",
            title="Reserve always-on databases (1-year reserved instances)",
            category="commitments",
            low=db_floor * 0.22, high=db_floor * 0.33,
            confidence="medium", effort="low",
            evidence=[
                f"{fmt(sum(r.billed for r in db_uncovered) * scale)}/month of production database spend has no reservation.",
                f"Services: {', '.join(services[:5])}.",
                f"Steady floor: {fmt(db_floor)}/month.",
            ],
            how_to=[
                "List instances that ran every day last month (RDS, ElastiCache, Redshift, OpenSearch).",
                "Buy 1-year no-upfront reservations for those instance families only.",
                "Move to Graviton (r7g/m7g) instance classes before reserving where the engine supports it.",
            ],
        )

    # 3. Non-production schedules.
    nonprod = [r for r in usage if r.category in ("Compute", "Databases") and _is_nonprod(r)]
    nonprod_monthly = sum(r.effective for r in nonprod) * scale
    if nonprod_monthly > 0:
        envs = sorted({r.sub_account or r.team for r in nonprod})
        rep.add(
            id="nonprod-schedules",
            title="Switch off non-production environments outside office hours",
            category="scheduling",
            low=nonprod_monthly * 0.35, high=nonprod_monthly * 0.60,
            confidence="medium", effort="low",
            evidence=[
                f"{fmt(nonprod_monthly)}/month of compute and databases in non-production: {', '.join(envs[:4])}.",
                "Running 12 hours on weekdays is 36% of the hours in a week.",
            ],
            how_to=[
                "Tag non-production resources with a schedule (for example office-hours IST).",
                "Stop instances, scale node groups and stop databases at 9 PM, start at 8 AM, weekdays only.",
                "Keep shared CI or data-load windows on an exception list.",
            ],
            safe_fix=True,
        )

    # 4. Storage tiering.
    storage = [r for r in usage if STORAGE_SERVICE_RE.search(r.service)]
    storage_monthly = sum(r.effective for r in storage) * scale
    if storage_monthly > 0:
        evidence = [f"Object storage costs {fmt(storage_monthly)}/month."]
        if (end - start_all).days >= 59:
            prev = [r for r in rows if win_start - timedelta(days=30) <= r.day < win_start and STORAGE_SERVICE_RE.search(r.service) and r.charge_category == "Usage"]
            prev_monthly = sum(r.effective for r in prev)
            if prev_monthly > 0:
                evidence.append(f"It grew {((storage_monthly / prev_monthly) - 1) * 100:.0f}% over the previous 30 days.")
        rep.add(
            id="storage-tiering",
            title="Tier and expire object storage",
            category="storage",
            low=storage_monthly * 0.10, high=storage_monthly * 0.25,
            confidence="low", effort="medium",
            evidence=evidence,
            how_to=[
                "Turn on S3 Intelligent-Tiering for buckets with unknown access patterns.",
                "Add lifecycle rules: logs and backups to Glacier after 30–90 days, expire after retention.",
                "Delete incomplete multipart uploads and old object versions.",
            ],
        )

    # 5. Data transfer.
    transfer = [r for r in usage if TRANSFER_SERVICE_RE.search(r.service)]
    transfer_monthly = sum(r.effective for r in transfer) * scale
    if monthly_spend and transfer_monthly / monthly_spend >= 0.05:
        rep.add(
            id="data-transfer",
            title="Reduce data transfer and NAT charges",
            category="network",
            low=transfer_monthly * 0.10, high=transfer_monthly * 0.25,
            confidence="low", effort="medium",
            evidence=[
                f"Data transfer is {fmt(transfer_monthly)}/month, {transfer_monthly / monthly_spend * 100:.1f}% of spend.",
            ],
            how_to=[
                "Add VPC gateway endpoints for S3 and DynamoDB so that traffic skips the NAT gateway.",
                "Keep chatty services in the same availability zone.",
                "Serve public assets and API responses through CloudFront.",
            ],
        )

    # 6. AI/ML growth.
    ai_now = sum(r.effective for r in usage if r.category == "AI and Machine Learning") * scale
    ai_prev = sum(
        r.effective for r in rows
        if r.category == "AI and Machine Learning" and r.charge_category == "Usage"
        and win_start - timedelta(days=30) <= r.day < win_start
    )
    if ai_now > 0 and ai_prev > 0 and ai_now / ai_prev >= 1.25:
        rep.add(
            id="ai-spend-growth",
            title="Put guardrails on fast-growing AI/ML spend",
            category="ai",
            low=ai_now * 0.10, high=ai_now * 0.30,
            confidence="low", effort="medium",
            evidence=[f"AI/ML spend grew {(ai_now / ai_prev - 1) * 100:.0f}% month over month to {fmt(ai_now)}/month."],
            how_to=[
                "Auto-stop idle SageMaker notebooks and delete unused endpoints.",
                "Use batch or provisioned throughput for steady Bedrock workloads; cache repeated prompts.",
                "Set a monthly budget alert for the AI/ML accounts.",
            ],
        )

    # 7. Spend spikes (one-off waste), per service, against the trailing 14-day median.
    one_time_total = 0.0
    spikes: List[Dict[str, Any]] = []
    per_service: Dict[str, Dict[date, float]] = defaultdict(lambda: defaultdict(float))
    for r in rows:
        if r.charge_category == "Usage":
            per_service[r.service][r.day] += r.effective
    all_days = [start_all + timedelta(days=i) for i in range((end - start_all).days + 1)]
    for service, series in per_service.items():
        current: Optional[Dict[str, Any]] = None
        for i, d in enumerate(all_days):
            if i < 7:
                continue
            history = [series.get(x, 0.0) for x in all_days[max(0, i - 14):i]]
            baseline = statistics.median(history)
            value = series.get(d, 0.0)
            excess = value - baseline
            if baseline > 0 and value > baseline * 1.8 and rep.money(excess) >= rep.threshold(1_000):
                if current and (d - current["end"]).days == 1:
                    current["end"] = d
                    current["excess"] += excess
                else:
                    current = {"service": service, "start": d, "end": d, "excess": excess, "baseline": baseline}
                    spikes.append(current)
            else:
                current = None
    spikes.sort(key=lambda s: -s["excess"])
    spike_out = []
    for s in spikes[:5]:
        one_time_total += s["excess"]
        spike_out.append(
            {
                "service": s["service"],
                "start": s["start"].isoformat(),
                "end": s["end"].isoformat(),
                "days": (s["end"] - s["start"]).days + 1,
                "avoidable_spend": rep.money(s["excess"]),
                "normal_daily_spend": rep.money(s["baseline"]),
            }
        )

    # 8. Scan findings (resource level, estimated in USD by the rule engine).
    usd_fx = usd_inr_rate if currency == "INR" else 1.0
    for f in scan_findings:
        amount = f.estimated_monthly_savings_usd * usd_fx
        if amount <= 0:
            continue
        rep.findings.append(
            {
                "id": f"scan:{f.rule_id}:{f.resource_key}",
                "title": f.title,
                "category": "resources",
                "monthly_savings_low": round(amount * 0.8, 2),
                "monthly_savings_high": round(amount, 2),
                "monthly_savings": round(amount * 0.9, 2),
                "confidence": "high",
                "effort": "low",
                "evidence": [f"Found by infrastructure scan on {f.resource_key} (severity {f.severity})."],
                "how_to": ["Review the finding on the Infrastructure Intelligence page and apply the fix."],
                "safe_fix": True,
            }
        )

    # Insights that are not savings but matter.
    non_tax = [r for r in window if r.charge_category != "Tax"]
    untagged = sum(r.effective for r in non_tax if not r.team) * scale
    if monthly_spend and untagged / monthly_spend >= 0.05:
        rep.insights.append(
            {
                "id": "untagged-spend",
                "title": f"{untagged / monthly_spend * 100:.0f}% of spend has no team or cost-center tag",
                "detail": f"{fmt(untagged)}/month cannot be charged back. Tag resources with a team key and enforce it with an SCP or tag policy.",
            }
        )
    tax_monthly = sum(r.billed for r in window if r.charge_category == "Tax") * scale
    if source_currency == "INR" and tax_monthly > 0:
        rep.insights.append(
            {
                "id": "gst-input-credit",
                "title": f"Check that you claim GST input tax credit ({fmt(tax_monthly)}/month)",
                "detail": "Your AWS India invoices include GST. Make sure your GSTIN is set in the AWS account's tax settings so the credit appears on your invoices and in GSTR-2B.",
            }
        )

    rep.findings.sort(key=lambda f: -f["monthly_savings"])
    low = sum(f["monthly_savings_low"] for f in rep.findings)
    high = sum(f["monthly_savings_high"] for f in rep.findings)
    mid = sum(f["monthly_savings"] for f in rep.findings)
    spend_r = rep.money(monthly_spend)

    def top(d: Dict[str, float], n: int) -> List[Dict[str, Any]]:
        return [{"name": k, "monthly": rep.money(v)} for k, v in sorted(d.items(), key=lambda kv: -kv[1])[:n]]

    notes = [
        f"Run-rate from the last {window_days} days of billing data ({win_start.isoformat()} to {end.isoformat()}).",
        "Savings are ranges based on 1-year no-upfront commitment discounts and office-hours schedules; exact numbers need resource-level checks.",
    ]
    if source_currency == "USD":
        notes.append(f"Converted from USD at ₹{usd_inr_rate:.2f} per dollar.")
    if window_days < 21:
        notes.append("Less than three weeks of data: commitment estimates are less certain.")

    return {
        "version": 1,
        "generated_at": datetime.utcnow().isoformat() + "Z",
        "company": company,
        "currency": currency,
        "source_currency": source_currency,
        "fx_rate": fx,
        "period": {"start": start_all.isoformat(), "end": end.isoformat(), "window_days": window_days},
        "spend": {
            "monthly_run_rate": spend_r,
            "annual_run_rate": round(spend_r * 12, 2),
            "by_category": top(by_category, 8),
            "by_provider": top(by_provider, 5),
            "by_account": top(by_account, 6),
        },
        "savings": {
            "monthly_low": round(low, 2),
            "monthly_high": round(high, 2),
            "monthly": round(mid, 2),
            "annual": round(mid * 12, 2),
            "pct_of_spend": round(mid / spend_r * 100, 1) if spend_r else 0.0,
        },
        "one_time": {"avoidable_spend": rep.money(one_time_total), "spikes": spike_out},
        "findings": rep.findings,
        "insights": rep.insights,
        "data_notes": notes,
    }


def rows_from_rollup(rollup: Dict[Tuple, List[float]]) -> List[DailyCost]:
    out = []
    for key, (billed, effective, _lst, _n) in rollup.items():
        day, provider, _bill_acct, sub_id, sub_name, service, category, region, charge_cat, team, _cur = key
        out.append(DailyCost(day, provider, sub_name or sub_id, service, category, region, charge_cat, team, billed, effective))
    return out
