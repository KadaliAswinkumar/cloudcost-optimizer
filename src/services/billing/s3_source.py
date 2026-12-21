"""
Read AWS Cost and Usage Reports (legacy CUR and CUR 2.0 / Data Exports, CSV) from S3.

Layouts handled:
  legacy:  <prefix>/<report>/<YYYYMMDD-YYYYMMDD>/<report>-Manifest.json   (lists the current files)
           <prefix>/<report>/<YYYYMMDD-YYYYMMDD>/<assembly-id>/<report>-1.csv.gz
  2.0:     <prefix>/<export>/data/BILLING_PERIOD=YYYY-MM/<file>.csv.gz
"""

from __future__ import annotations

import json
import re
import tempfile
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from src.services.billing.parser import ParseResult, parse_file
from src.services.infra_intelligence.collector import _resolve_aws_client_credentials

MAX_IMPORT_BYTES = 1024 * 1024 * 1024
DEFAULT_PERIODS = 6
_DATA_SUFFIXES = (".csv", ".csv.gz", ".zip")
_PERIOD_V2 = re.compile(r"BILLING_PERIOD=(\d{4})-(\d{2})")
_PERIOD_LEGACY = re.compile(r"/((\d{4})(\d{2})01-\d{8})/")


class BillingSourceError(ValueError):
    """S3 could not be read (permissions, missing bucket, nothing to import)."""


@dataclass
class S3ImportPlan:
    keys: List[str] = field(default_factory=list)
    periods: List[str] = field(default_factory=list)
    total_bytes: int = 0


def _period_of(key: str) -> Optional[str]:
    m = _PERIOD_V2.search(key)
    if m:
        return f"{m.group(1)}-{m.group(2)}"
    m = _PERIOD_LEGACY.search("/" + key)
    if m:
        return f"{m.group(2)}-{m.group(3)}"
    return None


def plan_import(
    objects: List[Tuple[str, int]],
    read_json,
    billing_period: Optional[str] = None,
) -> S3ImportPlan:
    """Choose which objects to read. `read_json(key)` fetches a manifest."""
    by_period: Dict[str, List[Tuple[str, int]]] = {}
    manifests: Dict[str, str] = {}
    sizes = dict(objects)
    for key, size in objects:
        period = _period_of(key)
        if period is None:
            continue
        if key.endswith("Manifest.json"):
            legacy = _PERIOD_LEGACY.search("/" + key)
            # Only the manifest directly inside the period folder points at the current assembly.
            if legacy and key.rsplit("/", 2)[-2] == legacy.group(1):
                manifests[period] = key
            continue
        if "/metadata/" in key or not key.lower().endswith(_DATA_SUFFIXES):
            continue
        by_period.setdefault(period, []).append((key, size))

    periods = sorted(by_period)
    if billing_period:
        periods = [p for p in periods if p == billing_period]
    else:
        periods = periods[-DEFAULT_PERIODS:]
    if not periods:
        raise BillingSourceError(
            "No CUR CSV files found under that bucket/prefix"
            + (f" for billing period {billing_period}." if billing_period else ".")
        )

    plan = S3ImportPlan(periods=periods)
    for period in periods:
        files = by_period[period]
        if period in manifests:
            report_keys = read_json(manifests[period]).get("reportKeys") or []
            current = [k for k in report_keys if k in sizes]
            if current:
                files = [(k, sizes[k]) for k in current]
        for key, size in files:
            plan.keys.append(key)
            plan.total_bytes += size
    if plan.total_bytes > MAX_IMPORT_BYTES:
        raise BillingSourceError(
            f"Selected CUR files total {plan.total_bytes / 1e9:.1f} GB, above the 1 GB per-import limit. "
            "Import one billing period at a time."
        )
    return plan


def _s3_client(credentials: Dict[str, Any], bucket: str):
    import boto3
    from botocore.exceptions import BotoCoreError, ClientError

    creds = _resolve_aws_client_credentials(credentials)
    kwargs = {
        "aws_access_key_id": creds["aws_access_key_id"],
        "aws_secret_access_key": creds["aws_secret_access_key"],
        "aws_session_token": creds["aws_session_token"],
    }
    client = boto3.client("s3", region_name=creds["region"], **kwargs)
    try:
        location = client.get_bucket_location(Bucket=bucket).get("LocationConstraint") or "us-east-1"
    except (ClientError, BotoCoreError):
        return client
    if location != creds["region"]:
        client = boto3.client("s3", region_name=location, **kwargs)
    return client


def import_cur_from_s3(
    credentials: Dict[str, Any],
    bucket: str,
    prefix: str,
    billing_period: Optional[str] = None,
) -> Tuple[ParseResult, S3ImportPlan]:
    """Blocking; run in a worker thread."""
    from botocore.exceptions import BotoCoreError, ClientError

    if not credentials.get("access_key_id") and not credentials.get("delegate_access_key_id"):
        raise BillingSourceError("This connector has no AWS keys. Add keys or a role to the connector first.")
    try:
        s3 = _s3_client(credentials, bucket)
        objects: List[Tuple[str, int]] = []
        for page in s3.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix=prefix.lstrip("/")):
            objects.extend((o["Key"], int(o.get("Size") or 0)) for o in page.get("Contents", []))

        def read_json(key: str) -> Dict[str, Any]:
            body = s3.get_object(Bucket=bucket, Key=key)["Body"].read()
            data = json.loads(body)
            return data if isinstance(data, dict) else {}

        plan = plan_import(objects, read_json, billing_period)
        result: Optional[ParseResult] = None
        for key in plan.keys:
            with tempfile.TemporaryFile() as tmp:
                s3.download_fileobj(bucket, key, tmp)
                tmp.seek(0)
                result = parse_file(key, tmp, result)
    except ClientError as exc:
        err = exc.response.get("Error", {})
        raise BillingSourceError(f"S3 error {err.get('Code', '')}: {err.get('Message', str(exc))}") from None
    except BotoCoreError as exc:
        raise BillingSourceError(f"Could not reach S3: {exc}") from None
    if result is None:
        raise BillingSourceError("No CUR rows were read.")
    return result, plan
