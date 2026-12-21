"""Generate the sample FOCUS 1.1 billing export served at /samples/focus-sample.csv.

An Indian SaaS startup on AWS India (billed in INR by AISPL, 18% GST), Sep-Nov 2026.

Usage:
    venv/bin/python scripts/generate_focus_sample.py [output.csv]
"""

import csv
import json
import random
import sys
from datetime import date, timedelta
from pathlib import Path

DEFAULT_OUT = Path(__file__).resolve().parents[1] / "frontend" / "public" / "samples" / "focus-sample.csv"

START, END = date(2026, 9, 1), date(2026, 11, 30)
BILLING_ACCOUNT = ("111122223333", "Acme Payments Pvt Ltd")
REGIONS = {
    "ap-south-1": "Asia Pacific (Mumbai)",
    "ap-south-2": "Asia Pacific (Hyderabad)",
    "ap-southeast-1": "Asia Pacific (Singapore)",
}

# (sub account id, name, region, service, category, team, daily INR, commitment discount, monthly growth)
LINES = [
    ("444455556666", "prod-mumbai", "ap-south-1", "Amazon Elastic Compute Cloud", "Compute", "payments-core", 21000, 0.18, 0.04),
    ("444455556666", "prod-mumbai", "ap-south-1", "Amazon Elastic Kubernetes Service", "Compute", "platform", 6500, 0.0, 0.06),
    ("444455556666", "prod-mumbai", "ap-south-1", "Amazon Relational Database Service", "Databases", "payments-core", 12500, 0.12, 0.02),
    ("444455556666", "prod-mumbai", "ap-south-1", "Amazon ElastiCache", "Databases", "payments-core", 2800, 0.0, 0.02),
    ("444455556666", "prod-mumbai", "ap-south-1", "Amazon Simple Storage Service", "Storage", "platform", 3100, 0.0, 0.08),
    ("444455556666", "prod-mumbai", "ap-south-1", "Amazon CloudFront", "Networking", "web", 2400, 0.0, 0.05),
    ("444455556666", "prod-mumbai", "ap-south-1", "AWS Data Transfer", "Networking", "", 3300, 0.0, 0.07),
    ("777788889999", "data-platform", "ap-south-1", "Amazon Redshift", "Databases", "data", 7800, 0.0, 0.03),
    ("777788889999", "data-platform", "ap-south-1", "Amazon Athena", "Analytics", "data", 1400, 0.0, 0.10),
    ("777788889999", "data-platform", "ap-south-1", "Amazon SageMaker", "AI and Machine Learning", "risk-ml", 5200, 0.0, 0.22),
    ("777788889999", "data-platform", "ap-south-1", "Amazon Bedrock", "AI and Machine Learning", "risk-ml", 1800, 0.0, 0.45),
    ("121212121212", "staging-hyderabad", "ap-south-2", "Amazon Elastic Compute Cloud", "Compute", "", 5400, 0.0, 0.01),
    ("121212121212", "staging-hyderabad", "ap-south-2", "Amazon Relational Database Service", "Databases", "", 2100, 0.0, 0.0),
    ("343434343434", "dr-singapore", "ap-southeast-1", "Amazon Simple Storage Service", "Storage", "platform", 1300, 0.0, 0.03),
    ("343434343434", "dr-singapore", "ap-southeast-1", "Amazon GuardDuty", "Security", "security", 900, 0.0, 0.0),
    ("444455556666", "prod-mumbai", "ap-south-1", "Amazon CloudWatch", "Management and Governance", "platform", 1600, 0.0, 0.03),
]

HEADERS = [
    "BillingAccountId", "BillingAccountName", "BillingCurrency", "BillingPeriodStart", "BillingPeriodEnd",
    "ChargeCategory", "ChargeDescription", "ChargePeriodStart", "ChargePeriodEnd",
    "BilledCost", "EffectiveCost", "ListCost", "ProviderName", "PublisherName", "InvoiceIssuerName",
    "RegionId", "RegionName", "ServiceCategory", "ServiceName", "SubAccountId", "SubAccountName",
    "ResourceId", "Tags",
]


def month_bounds(d: date):
    start = d.replace(day=1)
    nxt = (start + timedelta(days=32)).replace(day=1)
    return start, nxt


def main(out: Path) -> None:
    rng = random.Random(42)
    out.parent.mkdir(parents=True, exist_ok=True)
    monthly_usage: dict = {}
    with out.open("w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(HEADERS)
        day = START
        while day <= END:
            months_in = (day.year - START.year) * 12 + day.month - START.month + (day.day - 1) / 30
            weekend = day.weekday() >= 5
            p_start, p_end = month_bounds(day)
            for sub_id, sub_name, region, service, category, team, daily, discount, growth in LINES:
                noise = rng.uniform(0.92, 1.08) * (0.86 if weekend and sub_name == "staging-hyderabad" else 1.0)
                # Mid-October SageMaker notebook left running: a real anomaly to find.
                spike = 2.6 if service == "Amazon SageMaker" and date(2026, 10, 14) <= day <= date(2026, 10, 19) else 1.0
                billed = round(daily * (1 + growth) ** months_in * noise * spike, 2)
                effective = round(billed * (1 - discount), 2)
                listed = round(billed * 1.04, 2) if discount == 0 else round(billed, 2)
                monthly_usage[p_start] = monthly_usage.get(p_start, 0.0) + billed
                w.writerow([
                    *BILLING_ACCOUNT, "INR", p_start.isoformat() + "T00:00:00Z", p_end.isoformat() + "T00:00:00Z",
                    "Usage", f"{service} usage", day.isoformat() + "T00:00:00Z",
                    (day + timedelta(days=1)).isoformat() + "T00:00:00Z",
                    f"{billed:.2f}", f"{effective:.2f}", f"{listed:.2f}",
                    "AWS", "AWS", "Amazon Web Services India Private Limited",
                    region, REGIONS[region], category, service, sub_id, sub_name,
                    f"arn:aws:{service.split()[-1].lower()}:{region}:{sub_id}:{sub_name}",
                    json.dumps({"team": team, "env": "staging" if "staging" in sub_name else "prod"} if team else {}),
                ])
            day += timedelta(days=1)

        for p_start, usage in sorted(monthly_usage.items()):
            _, p_end = month_bounds(p_start)
            last_day = p_end - timedelta(days=1)
            gst = round(usage * 0.18, 2)
            w.writerow([
                *BILLING_ACCOUNT, "INR", p_start.isoformat() + "T00:00:00Z", p_end.isoformat() + "T00:00:00Z",
                "Tax", "GST 18% (IGST)", last_day.isoformat() + "T00:00:00Z", p_end.isoformat() + "T00:00:00Z",
                f"{gst:.2f}", f"{gst:.2f}", f"{gst:.2f}",
                "AWS", "AWS", "Amazon Web Services India Private Limited",
                "", "", "Other", "Tax", "", "", "", "{}",
            ])
    print(f"wrote {out}")


if __name__ == "__main__":
    main(Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_OUT)
