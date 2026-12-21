"""
Parse FOCUS 1.x CSV and AWS CUR (legacy and 2.0, CSV) exports into daily cost rollups.

Files are streamed row by row; only the aggregated rollup is held in memory, so the cost
of an import grows with the number of distinct (day, account, service, region, team)
combinations rather than the number of line items.
"""

from __future__ import annotations

import csv
import gzip
import io
import json
import re
import zipfile
from dataclasses import dataclass, field
from datetime import date
from typing import IO, Dict, Iterable, Iterator, List, Optional, Tuple

csv.field_size_limit(16 * 1024 * 1024)


class BillingFormatError(ValueError):
    """The file is not a billing export we understand."""


RollupKey = Tuple[date, str, str, str, str, str, str, str, str, str, str]
# (charge_date, provider, billing_account_id, sub_account_id, sub_account_name,
#  service_name, service_category, region, charge_category, team, currency)


@dataclass
class ParseResult:
    detected_format: str
    rows_read: int = 0
    rows_skipped: int = 0
    rollup: Dict[RollupKey, List[float]] = field(default_factory=dict)  # [billed, effective, list, rows]

    @property
    def period(self) -> Tuple[Optional[date], Optional[date]]:
        if not self.rollup:
            return None, None
        days = [k[0] for k in self.rollup]
        return min(days), max(days)

    @property
    def currency(self) -> str:
        totals: Dict[str, float] = {}
        for k, v in self.rollup.items():
            totals[k[10]] = totals.get(k[10], 0.0) + abs(v[0])
        return max(totals, key=totals.get) if totals else "USD"

    @property
    def providers(self) -> List[str]:
        return sorted({k[1] for k in self.rollup})

    def totals(self) -> Tuple[float, float]:
        billed = sum(v[0] for v in self.rollup.values())
        effective = sum(v[1] for v in self.rollup.values())
        return round(billed, 4), round(effective, 4)


def _norm(header: str) -> str:
    return re.sub(r"[^a-z0-9]", "", header.lower())


FOCUS_REQUIRED = {"chargeperiodstart", "billedcost"}
CUR_REQUIRED = {"lineitemusagestartdate", "lineitemunblendedcost"}

_PROVIDER_ALIASES = {
    "aws": "aws",
    "amazonwebservices": "aws",
    "amazon": "aws",
    "microsoft": "azure",
    "azure": "azure",
    "microsoftazure": "azure",
    "google": "gcp",
    "googlecloud": "gcp",
    "gcp": "gcp",
    "oracle": "oci",
    "oci": "oci",
    "oraclecloudinfrastructure": "oci",
}

_CATEGORY_KEYWORDS: List[Tuple[str, Tuple[str, ...]]] = [
    ("AI and Machine Learning", ("sagemaker", "bedrock", "openai", "vertex", "machine learning", "cognitive", "rekognition", "comprehend")),
    ("Databases", ("rds", "database", "dynamodb", "elasticache", "redshift", "aurora", "sql", "cosmos", "bigtable", "spanner", "documentdb", "neptune", "memorydb")),
    ("Storage", ("s3", "simple storage", "storage", "glacier", "efs", "elastic file", "backup", "fsx")),
    ("Networking", ("cloudfront", "vpc", "route 53", "route53", "load balanc", "elb", "data transfer", "datatransfer", "networking", "cdn", "nat gateway", "direct connect", "bandwidth", "virtual network", "api gateway")),
    ("Security", ("guardduty", "waf", "kms", "key management", "secrets manager", "shield", "security", "inspector", "macie", "defender", "firewall")),
    ("Analytics", ("athena", "glue", "emr", "kinesis", "opensearch", "elasticsearch", "quicksight", "bigquery", "dataflow", "synapse", "databricks", "msk", "kafka")),
    ("Management and Governance", ("cloudwatch", "cloudtrail", "config", "systems manager", "monitor", "log analytics", "support", "cost explorer")),
    ("Compute", ("ec2", "elastic compute", "compute", "lambda", "fargate", "ecs", "eks", "kubernetes", "container", "virtual machine", "app service", "functions", "lightsail", "batch")),
]

_CUR_CHARGE_CATEGORY = {
    "usage": "Usage",
    "discountedusage": "Usage",
    "savingsplancoveredusage": "Usage",
    "tax": "Tax",
    "credit": "Credit",
    "refund": "Credit",
    "bundleddiscount": "Credit",
    "edpdiscount": "Credit",
    "privaterateddiscount": "Credit",
    "privateratediscount": "Credit",
    "distributordiscount": "Credit",
    "savingsplannegation": "Credit",
    "fee": "Purchase",
    "rifee": "Purchase",
    "savingsplanupfrontfee": "Purchase",
    "savingsplanrecurringfee": "Purchase",
}

_TEAM_TAG_KEYS = ("team", "userteam", "costcenter", "usercostcenter", "project", "userproject")


def normalize_provider(raw: str) -> str:
    key = _norm(raw)
    if not key:
        return "other"
    if key in _PROVIDER_ALIASES:
        return _PROVIDER_ALIASES[key]
    for alias, code in _PROVIDER_ALIASES.items():
        if key.startswith(alias):
            return code
    return key[:16]


def categorize_service(*names: str) -> str:
    text = " ".join(n.lower() for n in names if n)
    for category, words in _CATEGORY_KEYWORDS:
        if any(w in text for w in words):
            return category
    return "Other"


def _parse_day(value: str) -> Optional[date]:
    value = (value or "").strip()
    if len(value) < 10:
        return None
    try:
        return date.fromisoformat(value[:10])
    except ValueError:
        return None


def _num(value: Optional[str]) -> Optional[float]:
    if value is None:
        return None
    value = value.strip()
    if not value:
        return None
    try:
        return float(value)
    except ValueError:
        return None


def _team_from_tags(raw: str) -> str:
    raw = (raw or "").strip()
    if not raw or raw[0] != "{":
        return ""
    try:
        tags = json.loads(raw)
    except ValueError:
        return ""
    if not isinstance(tags, dict):
        return ""
    by_norm = {_norm(str(k)): v for k, v in tags.items()}
    for key in _TEAM_TAG_KEYS:
        if by_norm.get(key):
            return str(by_norm[key])
    return ""


def _clip(value: str, n: int) -> str:
    return (value or "").strip()[:n]


_Fields = Tuple[date, str, str, str, str, str, str, str, str, str, str, float, float, float]
# RollupKey fields followed by (billed, effective, list) cost


class _Row:
    """Case/format-insensitive access to a CSV row by normalized column name."""

    def __init__(self, index: Dict[str, int], values: List[str]):
        self._index = index
        self._values = values

    def get(self, *names: str) -> str:
        for name in names:
            i = self._index.get(name)
            if i is not None and i < len(self._values):
                v = self._values[i]
                if v != "":
                    return v
        return ""


def _focus_fields(row: _Row) -> Optional[_Fields]:
    day = _parse_day(row.get("chargeperiodstart"))
    billed = _num(row.get("billedcost"))
    if day is None or billed is None:
        return None
    effective = _num(row.get("effectivecost"))
    list_cost = _num(row.get("listcost"))
    service = row.get("servicename")
    category = row.get("servicecategory") or categorize_service(service)
    return (
        day,
        normalize_provider(row.get("providername", "provider", "publishername")),
        row.get("billingaccountid"),
        row.get("subaccountid"),
        row.get("subaccountname"),
        service,
        category,
        row.get("regionid", "regionname"),
        row.get("chargecategory") or "Usage",
        row.get("xteam", "team") or _team_from_tags(row.get("tags")),
        row.get("billingcurrency") or "USD",
        billed,
        billed if effective is None else effective,
        billed if list_cost is None else list_cost,
    )


def _cur_fields(row: _Row, team_columns: List[str]) -> Optional[_Fields]:
    day = _parse_day(row.get("lineitemusagestartdate"))
    billed = _num(row.get("lineitemunblendedcost"))
    if day is None or billed is None:
        return None
    item_type = _norm(row.get("lineitemlineitemtype"))
    if item_type == "savingsplancoveredusage":
        effective = _num(row.get("savingsplansavingsplaneffectivecost"))
    elif item_type == "discountedusage":
        effective = _num(row.get("reservationeffectivecost"))
    elif item_type == "savingsplannegation":
        effective = 0.0
    else:
        effective = None
    list_cost = _num(row.get("pricingpublicondemandcost"))

    code = row.get("lineitemproductcode", "productservicecode")
    name = row.get("productproductname", "productservicename") or code
    region = row.get("productregioncode", "productregion")
    if not region:
        az = row.get("lineitemavailabilityzone")
        region = az[:-1] if az and az[-1].isalpha() else az

    team = ""
    for col in team_columns:
        team = row.get(col)
        if team:
            break
    if not team:
        team = _team_from_tags(row.get("resourcetags"))

    return (
        day,
        "aws",
        row.get("billpayeraccountid"),
        row.get("lineitemusageaccountid"),
        row.get("lineitemusageaccountname"),
        name,
        categorize_service(code, name),
        region,
        _CUR_CHARGE_CATEGORY.get(item_type, "Usage" if not item_type else "Purchase"),
        team,
        row.get("lineitemcurrencycode", "billcurrencycode") or "USD",
        billed,
        billed if effective is None else effective,
        billed if list_cost is None else list_cost,
    )


def detect_format(headers: Iterable[str]) -> str:
    normalized = {_norm(h) for h in headers}
    if FOCUS_REQUIRED <= normalized:
        return "focus"
    if CUR_REQUIRED <= normalized:
        return "aws_cur"
    raise BillingFormatError(
        "Unrecognised billing file. Expected a FOCUS export (ChargePeriodStart, BilledCost, ...) "
        "or an AWS Cost and Usage Report (lineItem/UsageStartDate, lineItem/UnblendedCost, ...)."
    )


def parse_csv_stream(text_stream: IO[str], result: Optional[ParseResult] = None) -> ParseResult:
    """Aggregate one CSV text stream; pass `result` to accumulate several files (multi-part CUR)."""
    reader = csv.reader(text_stream)
    try:
        headers = next(reader)
    except StopIteration:
        raise BillingFormatError("The file is empty.") from None
    if headers and headers[0].startswith("\ufeff"):
        headers[0] = headers[0][1:]
    fmt = detect_format(headers)
    if result is None:
        result = ParseResult(detected_format=fmt)
    elif result.detected_format != fmt:
        raise BillingFormatError("All files in one import must use the same format.")

    index: Dict[str, int] = {}
    for i, h in enumerate(headers):
        index.setdefault(_norm(h), i)
    team_columns = [n for n in index if n.startswith("resourcetags") and n[len("resourcetags"):] in _TEAM_TAG_KEYS]

    rollup = result.rollup
    for values in reader:
        if not values:
            continue
        result.rows_read += 1
        row = _Row(index, values)
        fields = _focus_fields(row) if fmt == "focus" else _cur_fields(row, team_columns)
        if fields is None:
            result.rows_skipped += 1
            continue
        (day, provider, billing_acct, sub_id, sub_name, service, category, region,
         charge_cat, team, currency, billed, effective, list_cost) = fields
        key: RollupKey = (
            day,
            provider,
            _clip(billing_acct, 64),
            _clip(sub_id, 64),
            _clip(sub_name, 200),
            _clip(service, 200) or "Unknown service",
            _clip(category, 64) or "Other",
            _clip(region, 64),
            _clip(charge_cat, 24),
            _clip(team, 120),
            _clip(currency, 8).upper() or "USD",
        )
        agg = rollup.get(key)
        if agg is None:
            rollup[key] = [billed, effective, list_cost, 1]
        else:
            agg[0] += billed
            agg[1] += effective
            agg[2] += list_cost
            agg[3] += 1
    return result


def iter_text_streams(filename: str, raw: IO[bytes]) -> Iterator[IO[str]]:
    """Yield CSV text streams from a .csv, .csv.gz or .zip upload."""
    lower = filename.lower()
    if lower.endswith(".zip"):
        with zipfile.ZipFile(raw) as zf:
            members = [m for m in zf.namelist() if m.lower().endswith((".csv", ".csv.gz")) and not m.startswith("__MACOSX")]
            if not members:
                raise BillingFormatError("The zip file has no .csv files in it.")
            for member in members:
                with zf.open(member) as fh:
                    yield from iter_text_streams(member, fh)
        return
    if lower.endswith(".parquet"):
        raise BillingFormatError("Parquet exports are not supported yet. Export as CSV (gzip) instead.")
    stream: IO[bytes] = gzip.GzipFile(fileobj=raw) if lower.endswith(".gz") else raw
    yield io.TextIOWrapper(stream, encoding="utf-8-sig", errors="replace", newline="")


def parse_file(filename: str, raw: IO[bytes], result: Optional[ParseResult] = None) -> ParseResult:
    for text_stream in iter_text_streams(filename, raw):
        result = parse_csv_stream(text_stream, result)
    if result is None:
        raise BillingFormatError("No billing rows found.")
    return result
