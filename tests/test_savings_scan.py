"""Savings scan: analyzer, public lead capture, shareable reports and lead admin."""

import io
from pathlib import Path

import pytest
from httpx import AsyncClient

from src.core.config import settings
from src.services.billing.parser import parse_file
from src.services.savings.analyzer import analyze, rows_from_rollup
from tests.conftest import signup

SAMPLE = Path(__file__).resolve().parents[1] / "frontend" / "public" / "samples" / "focus-sample.csv"
LEAD = {
    "name": "Priya Sharma",
    "email": "Priya@Acme.example",
    "company": "Acme Retail",
    "monthly_spend_band": "25l_1cr",
    "clouds": "aws,gcp,bogus",
}


def _sample_report(**kw) -> dict:
    with SAMPLE.open("rb") as fh:
        result = parse_file(SAMPLE.name, fh)
    return analyze(rows_from_rollup(result.rollup), source_currency=result.currency, usd_inr_rate=86.0, **kw)


def test_analyzer_on_sample_bill() -> None:
    rep = _sample_report(company="Acme")
    assert rep["currency"] == "INR" and rep["fx_rate"] == 1.0
    ids = {f["id"] for f in rep["findings"]}
    assert {"compute-commitments", "database-reservations", "nonprod-schedules"} <= ids
    sched = next(f for f in rep["findings"] if f["id"] == "nonprod-schedules")
    assert sched["safe_fix"] and "staging-hyderabad" in " ".join(sched["evidence"])

    s = rep["savings"]
    assert s["monthly_low"] <= s["monthly"] <= s["monthly_high"]
    assert s["monthly"] == pytest.approx(sum(f["monthly_savings"] for f in rep["findings"]), abs=1)
    assert 5 <= s["pct_of_spend"] <= 25

    spike = rep["one_time"]["spikes"][0]
    assert spike["service"] == "Amazon SageMaker" and spike["start"] == "2026-10-14"
    assert {i["id"] for i in rep["insights"]} >= {"gst-input-credit", "untagged-spend"}
    assert rep["spend"]["by_provider"][0]["name"] == "Amazon Web Services"


def test_analyzer_converts_usd_and_adds_scan_findings() -> None:
    from src.services.savings.analyzer import DailyCost, ScanFinding
    from datetime import date, timedelta

    start = date(2026, 11, 1)
    rows = [
        DailyCost(start + timedelta(days=i), "aws", "prod", "Amazon EC2", "Compute", "ap-south-1", "Usage", "web", 1000.0, 1000.0)
        for i in range(30)
    ]
    finding = ScanFinding("ebs-unattached", "Unattached EBS volume", "medium", "vol-1", 200.0)
    rep = analyze(rows, source_currency="USD", usd_inr_rate=80.0, scan_findings=[finding])
    assert rep["currency"] == "INR" and rep["source_currency"] == "USD"
    assert rep["spend"]["monthly_run_rate"] == pytest.approx(30 * 1000 * 80, rel=0.01)
    scan = next(f for f in rep["findings"] if f["category"] == "resources")
    assert scan["monthly_savings_high"] == pytest.approx(200 * 80)


@pytest.mark.asyncio
async def test_lead_with_file_returns_public_report(client: AsyncClient) -> None:
    files = {"file": (SAMPLE.name, SAMPLE.read_bytes(), "text/csv")}
    r = await client.post("/api/v1/savings-scan/requests", data=LEAD, files=files)
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["report"]["monthly_savings"] > 0 and body["file_error"] is None
    token = body["report"]["token"]

    public = await client.get(f"/api/v1/savings-scan/reports/{token}")
    assert public.status_code == 200
    assert public.json()["report"]["company"] == "Acme Retail"
    assert (await client.get("/api/v1/savings-scan/reports/not-a-token")).status_code == 404


@pytest.mark.asyncio
async def test_lead_without_file_and_bad_file(client: AsyncClient) -> None:
    r = await client.post("/api/v1/savings-scan/requests", data=LEAD)
    assert r.status_code == 201 and r.json()["report"] is None

    bad = {"file": ("notes.csv", b"date,amount\n2026-01-01,5\n", "text/csv")}
    r = await client.post("/api/v1/savings-scan/requests", data=LEAD, files=bad)
    assert r.status_code == 201
    assert r.json()["report"] is None and r.json()["file_error"]


@pytest.mark.asyncio
async def test_lead_validation_honeypot_and_rate_limit(client: AsyncClient) -> None:
    assert (await client.post("/api/v1/savings-scan/requests", data={**LEAD, "email": "nope"})).status_code == 422
    assert (await client.post("/api/v1/savings-scan/requests", data={**LEAD, "monthly_spend_band": "x"})).status_code == 422

    bot = await client.post("/api/v1/savings-scan/requests", data={**LEAD, "website": "http://spam"})
    assert bot.status_code == 201 and "lead_id" not in bot.json()

    for _ in range(5):
        assert (await client.post("/api/v1/savings-scan/requests", data=LEAD)).status_code == 201
    assert (await client.post("/api/v1/savings-scan/requests", data=LEAD)).status_code == 429


@pytest.mark.asyncio
async def test_org_savings_report_needs_billing_and_membership(auth_client: AsyncClient) -> None:
    url = "/api/v1/finops/savings-report?organization_slug=pytest-org"
    assert (await auth_client.post(url)).status_code == 400

    files = {"file": (SAMPLE.name, SAMPLE.read_bytes(), "text/csv")}
    up = await auth_client.post("/api/v1/finops/billing/upload?organization_slug=pytest-org", files=files)
    assert up.status_code == 201, up.text
    r = await auth_client.post(url)
    assert r.status_code == 201, r.text
    assert r.json()["company"] == "Pytest Org" and r.json()["monthly_savings"] > 0

    other = await signup(auth_client, "other@pytest.example", "Other Co")
    auth_client.headers["Authorization"] = f"Bearer {other['access_token']}"
    assert (await auth_client.post(url)).status_code == 404


@pytest.mark.asyncio
async def test_admin_leads(client: AsyncClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "admin_emails", "boss@cloudcost.example")
    await client.post("/api/v1/savings-scan/requests", data=LEAD)

    user = await signup(client, "user@pytest.example", "User Co")
    assert user["user"]["is_admin"] is False
    client.headers["Authorization"] = f"Bearer {user['access_token']}"
    assert (await client.get("/api/v1/admin/leads")).status_code == 403

    admin = await signup(client, "Boss@cloudcost.example", "CloudCost")
    assert admin["user"]["is_admin"] is True
    client.headers["Authorization"] = f"Bearer {admin['access_token']}"
    leads = (await client.get("/api/v1/admin/leads")).json()["leads"]
    assert len(leads) == 1
    lead = leads[0]
    assert lead["email"] == "priya@acme.example" and lead["clouds"] == ["aws", "gcp"] and lead["status"] == "new"

    r = await client.patch(f"/api/v1/admin/leads/{lead['id']}", json={"status": "contacted", "notes": "Call Friday"})
    assert r.status_code == 200 and r.json()["status"] == "contacted"
    assert (await client.patch(f"/api/v1/admin/leads/{lead['id']}", json={"status": "bogus"})).status_code == 422

    files = {"file": (SAMPLE.name, io.BytesIO(SAMPLE.read_bytes()), "text/csv")}
    r = await client.post(f"/api/v1/admin/leads/{lead['id']}/report", files=files)
    assert r.status_code == 201, r.text
    assert r.json()["report"]["monthly_savings"] > 0 and r.json()["status"] == "contacted"
