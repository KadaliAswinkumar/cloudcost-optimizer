"""Billing import: parsers, S3 file selection, API and live dashboard."""

import gzip
import io
import zipfile
from pathlib import Path

import pytest
from httpx import AsyncClient

from src.services.billing.parser import BillingFormatError, parse_file
from src.services.billing.parser import ParseResult
from src.services.billing.s3_source import BillingSourceError, S3ImportPlan, plan_import
from tests.conftest import signup

SAMPLE = Path(__file__).resolve().parents[1] / "frontend" / "public" / "samples" / "focus-sample.csv"
ORG = {"organization_slug": "pytest-org"}

CUR_LEGACY = (
    "identity/LineItemId,bill/PayerAccountId,lineItem/UsageAccountId,lineItem/LineItemType,"
    "lineItem/UsageStartDate,lineItem/ProductCode,product/ProductName,product/region,"
    "lineItem/UnblendedCost,savingsPlan/SavingsPlanEffectiveCost,pricing/publicOnDemandCost,"
    "lineItem/CurrencyCode,resourceTags/user:team\n"
    "1,999,111,SavingsPlanCoveredUsage,2026-11-01T00:00:00Z,AmazonEC2,Amazon Elastic Compute Cloud,ap-south-1,10.0,7.0,10.0,USD,checkout\n"
    "2,999,111,SavingsPlanNegation,2026-11-01T00:00:00Z,AmazonEC2,Amazon Elastic Compute Cloud,ap-south-1,-10.0,,,USD,checkout\n"
    "3,999,111,Usage,2026-11-01T05:00:00Z,AmazonS3,Amazon Simple Storage Service,ap-south-1,2.5,,2.5,USD,\n"
    "4,999,111,Tax,2026-11-01T00:00:00Z,AmazonS3,Amazon Simple Storage Service,,0.45,,,USD,\n"
    "5,999,111,Usage,not-a-date,AmazonS3,Amazon Simple Storage Service,ap-south-1,1.0,,1.0,USD,\n"
)

CUR_V2 = (
    "bill_payer_account_id,line_item_usage_account_id,line_item_usage_account_name,line_item_line_item_type,"
    "line_item_usage_start_date,line_item_product_code,product_region_code,line_item_unblended_cost,"
    "line_item_currency_code,resource_tags\n"
    '999,222,analytics,Usage,2026-10-03 00:00:00,AmazonRedshift,ap-south-2,40.0,USD,"{""user_team"": ""data""}"\n'
)


def _parse(text: str, name: str = "f.csv") -> ParseResult:
    return parse_file(name, io.BytesIO(text.encode()))


def test_parse_legacy_cur() -> None:
    r = _parse(CUR_LEGACY)
    assert r.detected_format == "aws_cur"
    assert (r.rows_read, r.rows_skipped) == (5, 1)
    by_cat = {}
    for key, (billed, effective, _lst, _n) in r.rollup.items():
        by_cat.setdefault((key[6], key[8], key[9]), [0.0, 0.0])
        by_cat[(key[6], key[8], key[9])][0] += billed
        by_cat[(key[6], key[8], key[9])][1] += effective
    # Covered usage is billed at 10 but effectively costs the 7 of commitment; the negation offsets billed.
    assert by_cat[("Compute", "Usage", "checkout")] == [10.0, 7.0]
    assert by_cat[("Compute", "Credit", "checkout")] == [-10.0, 0.0]
    assert by_cat[("Storage", "Tax", "")] == [0.45, 0.45]
    assert r.providers == ["aws"]


def test_parse_cur_v2_with_tag_map() -> None:
    r = _parse(CUR_V2)
    (key, values), = r.rollup.items()
    assert key[2:4] == ("999", "222") and key[4] == "analytics"
    assert key[6] == "Databases" and key[7] == "ap-south-2" and key[9] == "data"
    assert values[0] == 40.0


def test_parse_gzip_and_zip_and_reject_unknown() -> None:
    gz = parse_file("cur.csv.gz", io.BytesIO(gzip.compress(CUR_V2.encode())))
    assert gz.rows_read == 1
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("part-1.csv", CUR_V2)
        zf.writestr("part-2.csv.gz", gzip.compress(CUR_V2.encode()))
    buf.seek(0)
    assert parse_file("export.zip", buf).rows_read == 2
    with pytest.raises(BillingFormatError):
        _parse("date,amount\n2026-01-01,5\n")
    with pytest.raises(BillingFormatError):
        parse_file("x.parquet", io.BytesIO(b"PAR1"))


def test_plan_import_uses_legacy_manifest_and_limits_periods() -> None:
    base = "cur/report"
    objects = [
        (f"{base}/20261101-20261201/report-Manifest.json", 100),
        (f"{base}/20261101-20261201/old-assembly/report-1.csv.gz", 500),
        (f"{base}/20261101-20261201/new-assembly/report-1.csv.gz", 600),
        (f"{base}/20261101-20261201/new-assembly/report-Manifest.json", 100),
        (f"{base}/20261001-20261101/a/report-1.csv.gz", 400),
    ]
    manifest = {"reportKeys": [f"{base}/20261101-20261201/new-assembly/report-1.csv.gz"]}
    plan = plan_import(objects, lambda key: manifest)
    assert plan.periods == ["2026-10", "2026-11"]
    assert f"{base}/20261101-20261201/old-assembly/report-1.csv.gz" not in plan.keys
    assert plan.total_bytes == 1000

    v2 = [(f"exp/data/BILLING_PERIOD=2026-{m:02d}/part-0.csv.gz", 10) for m in range(1, 12)]
    v2.append(("exp/metadata/BILLING_PERIOD=2026-11/exp-Manifest.json", 1))
    assert plan_import(v2, lambda k: {}).periods == [f"2026-{m:02d}" for m in range(6, 12)]
    assert plan_import(v2, lambda k: {}, "2026-03").keys == ["exp/data/BILLING_PERIOD=2026-03/part-0.csv.gz"]
    with pytest.raises(BillingSourceError):
        plan_import(v2, lambda k: {}, "2025-01")


async def _upload(client: AsyncClient, content: bytes, name: str = "focus.csv", params=None):
    return await client.post(
        "/api/v1/finops/billing/upload",
        params=params or ORG,
        files={"file": (name, content, "text/csv")},
    )


@pytest.mark.asyncio
async def test_upload_switches_dashboard_to_live(auth_client: AsyncClient) -> None:
    before = await auth_client.get("/api/v1/finops/dashboard", params=ORG)
    assert before.json()["meta"]["data_mode"] == "demo"

    r = await _upload(auth_client, SAMPLE.read_bytes())
    assert r.status_code == 201, r.text
    imp = r.json()
    assert imp["detected_format"] == "focus" and imp["currency"] == "INR"
    assert (imp["period_start"], imp["period_end"]) == ("2026-09-01", "2026-11-30")

    dash = (await auth_client.get("/api/v1/finops/dashboard", params={**ORG, "cost_type": "cash"})).json()
    assert dash["meta"]["data_mode"] == "live" and dash["meta"]["currency"] == "INR"
    months = dash["focus"]["kpis"]["effective_cost_by_month"]
    assert [m["month"] for m in months] == ["2026-09", "2026-10", "2026-11"]
    assert sum(m["amount_usd"] for m in months) == pytest.approx(imp["total_billed_cost"], rel=1e-6)
    assert dash["focus"]["kpis"]["total_accounts"] == 4
    assert dash["focus"]["region_word_cloud"][0]["name"] == "Asia Pacific (Mumbai)"
    assert "Unallocated" in dash["filters"]["teams"] and "payments-core" in dash["filters"]["teams"]
    assert len(dash["executive"]["daily_by_usage_family"]) == 30
    assert dash["top_actions"]  # traction metrics still attached

    team = (await auth_client.get("/api/v1/finops/dashboard", params={**ORG, "team": "risk-ml", "cost_type": "cash"})).json()
    team_total = sum(m["amount_usd"] for m in team["focus"]["kpis"]["effective_cost_by_month"])
    assert 0 < team_total < imp["total_billed_cost"]

    sources = (await auth_client.get("/api/v1/finops/onboarding/sources", params=ORG)).json()["sources"]
    assert [s["source_type"] for s in sources] == ["csv_focus"]
    assert sources[0]["status"] == "connected" and sources[0]["records_ingested"] == imp["rows_read"]


@pytest.mark.asyncio
async def test_reimport_replaces_and_delete_reverts(auth_client: AsyncClient) -> None:
    first = (await _upload(auth_client, SAMPLE.read_bytes())).json()
    second = (await _upload(auth_client, SAMPLE.read_bytes())).json()

    listing = (await auth_client.get("/api/v1/finops/billing/imports", params=ORG)).json()
    statuses = {i["id"]: i["status"] for i in listing["imports"]}
    assert statuses == {first["id"]: "replaced", second["id"]: "completed"}

    dash = (await auth_client.get("/api/v1/finops/dashboard", params={**ORG, "cost_type": "cash"})).json()
    total = sum(m["amount_usd"] for m in dash["focus"]["kpis"]["effective_cost_by_month"])
    assert total == pytest.approx(second["total_billed_cost"], rel=1e-6)

    r = await auth_client.delete(f"/api/v1/finops/billing/imports/{second['id']}", params=ORG)
    assert r.status_code == 200
    dash = (await auth_client.get("/api/v1/finops/dashboard", params=ORG)).json()
    assert dash["meta"]["data_mode"] == "demo"


@pytest.mark.asyncio
async def test_bad_file_is_rejected_and_recorded(auth_client: AsyncClient) -> None:
    r = await _upload(auth_client, b"date,amount\n2026-01-01,5\n", "bank.csv")
    assert r.status_code == 400 and "Unrecognised billing file" in r.json()["detail"]
    r = await _upload(auth_client, b"ChargePeriodStart,BilledCost\nnope,abc\n", "empty.csv")
    assert r.status_code == 400 and "No billable rows" in r.json()["detail"]
    listing = (await auth_client.get("/api/v1/finops/billing/imports", params=ORG)).json()
    assert [i["status"] for i in listing["imports"]] == ["failed", "failed"]
    assert listing["has_data"] is False


@pytest.mark.asyncio
async def test_billing_is_isolated_per_organization(auth_client: AsyncClient) -> None:
    uploaded = (await _upload(auth_client, SAMPLE.read_bytes())).json()
    other = await signup(auth_client, "rival@example.com", "Rival Co")
    rival = {"Authorization": f"Bearer {other['access_token']}"}

    r = await auth_client.get("/api/v1/finops/billing/imports", params=ORG, headers=rival)
    assert r.status_code == 404
    r = await auth_client.post(
        "/api/v1/finops/billing/upload", params=ORG, headers=rival,
        files={"file": ("x.csv", SAMPLE.read_bytes(), "text/csv")},
    )
    assert r.status_code == 404
    r = await auth_client.delete(f"/api/v1/finops/billing/imports/{uploaded['id']}", params=ORG, headers=rival)
    assert r.status_code == 404
    r = await auth_client.delete(
        f"/api/v1/finops/billing/imports/{uploaded['id']}", params={"organization_slug": "rival-co"}, headers=rival
    )
    assert r.status_code == 404
    own = (await auth_client.get("/api/v1/finops/dashboard", params={"organization_slug": "rival-co"}, headers=rival)).json()
    assert own["meta"]["data_mode"] == "demo"


@pytest.mark.asyncio
async def test_s3_import_uses_org_connector(auth_client: AsyncClient, monkeypatch) -> None:
    orgs = (await auth_client.get("/api/v1/auth/me")).json()["organizations"]
    org_id = orgs[0]["id"]
    conn = await auth_client.post(
        f"/api/v1/intelligence/organizations/{org_id}/connectors",
        json={"provider": "aws", "display_name": "CUR", "credentials": {"access_key_id": "AKIA", "secret_access_key": "s"}},
    )
    assert conn.status_code == 200, conn.text
    seen = {}

    def fake_import(credentials, bucket, prefix, billing_period):
        seen.update(credentials=credentials, bucket=bucket, prefix=prefix, period=billing_period)
        return _parse(CUR_LEGACY), S3ImportPlan(keys=["k1"], periods=["2026-11"], total_bytes=123)

    monkeypatch.setattr("src.api.routes.billing.import_cur_from_s3", fake_import)
    body = {"connector_id": conn.json()["id"], "bucket": "acme-cur", "prefix": "cur/report"}
    r = await auth_client.post("/api/v1/finops/billing/s3-import", params=ORG, json=body)
    assert r.status_code == 201, r.text
    assert r.json()["source_name"] == "s3://acme-cur/cur/report"
    assert r.json()["details"]["periods"] == ["2026-11"]
    assert seen["credentials"]["access_key_id"] == "AKIA" and seen["bucket"] == "acme-cur"

    r = await auth_client.post("/api/v1/finops/billing/s3-import", params=ORG, json={**body, "connector_id": "nope"})
    assert r.status_code == 404

    def failing(*_args):
        raise BillingSourceError("S3 error AccessDenied: Access Denied")

    monkeypatch.setattr("src.api.routes.billing.import_cur_from_s3", failing)
    r = await auth_client.post("/api/v1/finops/billing/s3-import", params=ORG, json=body)
    assert r.status_code == 400 and "AccessDenied" in r.json()["detail"]
