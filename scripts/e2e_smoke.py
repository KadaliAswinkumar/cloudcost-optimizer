"""End-to-end API smoke test against a running backend.

Usage:
    venv/bin/python scripts/e2e_smoke.py [--base http://127.0.0.1:8801]

Exits non-zero if any call returns a 5xx or an unexpected status.
"""

import argparse
import sys
import time
import uuid
from pathlib import Path

import httpx

SAMPLE_FOCUS = Path(__file__).resolve().parents[1] / "frontend" / "public" / "samples" / "focus-sample.csv"
RESULTS: list[tuple[str, str, int, bool, str]] = []


def call(client: httpx.Client, method: str, path: str, ok=(200,), **kwargs):
    try:
        r = client.request(method, path, **kwargs)
    except httpx.HTTPError as exc:
        RESULTS.append((method, path, 0, False, str(exc)[:160]))
        return None
    passed = r.status_code in ok
    detail = "" if passed else r.text[:160].replace("\n", " ")
    RESULTS.append((method, path, r.status_code, passed, detail))
    return r


def smoke_catalog(c: httpx.Client) -> None:
    for path in ("/", "/health", "/health/live", "/health/ready"):
        call(c, "GET", path)

    v = "/api/v1"
    # 404 is acceptable where the local DB has no seeded pricing rows for that instance.
    data_ok = (200, 404)
    call(c, "GET", f"{v}/instances", params={"limit": 5})
    call(c, "GET", f"{v}/instances/families")
    call(c, "GET", f"{v}/instances/m5.large", ok=data_ok)
    call(c, "GET", f"{v}/instances/m5.large/compare", ok=data_ok, params={"compare_with": "m5.xlarge"})

    call(c, "GET", f"{v}/pricing/on-demand/m5.large", ok=data_ok)
    call(c, "GET", f"{v}/pricing/spot/m5.large", ok=data_ok)
    call(c, "GET", f"{v}/pricing/spot/m5.large/history", ok=data_ok, params={"availability_zone": "us-east-1a"})
    call(c, "GET", f"{v}/pricing/spot/m5.large/risk", ok=data_ok, params={"availability_zone": "us-east-1a"})
    call(c, "GET", f"{v}/pricing/compare/m5.large", ok=data_ok)
    call(c, "GET", f"{v}/pricing/regions", ok=data_ok, params={"instance_type": "m5.large"})
    call(c, "POST", f"{v}/pricing/calculate", ok=data_ok, params={"instance_type": "m5.large"})

    # Legacy AWS-only engine reads ec2_instances/on_demand_pricing, which the demo seed does not fill.
    call(c, "POST", f"{v}/recommendations", ok=data_ok, json={"min_vcpus": 2, "min_memory_gb": 4})
    call(c, "POST", f"{v}/recommendations/quick", ok=data_ok, json={"vcpus": 2, "memory_gb": 4})
    call(c, "GET", f"{v}/recommendations/workload-types")
    call(c, "GET", f"{v}/recommendations/interruption-tolerance")
    call(c, "GET", f"{v}/recommendations/right-size/m5.xlarge", ok=data_ok)

    call(c, "GET", f"{v}/multicloud/providers")
    call(c, "GET", f"{v}/multicloud/categories")
    call(c, "GET", f"{v}/multicloud/stats")
    call(c, "GET", f"{v}/multicloud/instances", params={"limit": 5})
    call(c, "GET", f"{v}/multicloud/instances/aws/m5.large", ok=data_ok)
    call(c, "GET", f"{v}/multicloud/compare/m5.large", ok=data_ok, params={"provider": "aws"})
    call(c, "GET", f"{v}/multicloud/pricing/compare", params={"vcpus": 2, "memory_gb": 4})
    call(c, "POST", f"{v}/multicloud/recommendations", json={"min_vcpus": 2, "min_memory_gb": 4})

    call(c, "POST", f"{v}/spot-intelligence/analyze", ok=data_ok,
         json={"provider": "aws", "instance_type": "m5.large"})
    call(c, "POST", f"{v}/spot-intelligence/compare", json={"vcpus": 2, "memory_gb": 4})
    call(c, "GET", f"{v}/spot-intelligence/history", ok=(200, 404),
         params={"provider": "aws", "instance_type": "m5.large", "region": "us-east-1"})
    call(c, "GET", f"{v}/debug/database-status")
    call(c, "GET", f"{v}/spot-intelligence/quick-check", ok=(200, 404),
         params={"provider": "aws", "instance_type": "m5.large"})

    call(c, "GET", f"{v}/ai/workload-types")
    call(c, "GET", f"{v}/ai/suggestions")
    call(c, "POST", f"{v}/multicloud/recommendations", json={"min_vcpus": 4, "min_memory_gb": 16})
    call(c, "POST", f"{v}/ai/recommend", json={"min_vcpus": 2, "min_memory_gb": 4})
    call(c, "POST", f"{v}/ai/chat", json={"message": "Cheapest 4 vCPU 16GB option for a web app?"})


def _items(body, *keys):
    if isinstance(body, list):
        return body
    for k in keys:
        if isinstance(body.get(k), list):
            return body[k]
    return []


def smoke_auth(c: httpx.Client) -> str:
    """Sign up a throwaway account, check tenant isolation, and return its org slug."""
    v = "/api/v1/auth"
    password = uuid.uuid4().hex
    tag = uuid.uuid4().hex[:8]

    other = call(c, "POST", f"{v}/signup", ok=(201,), json={
        "name": "Smoke Other", "email": f"smoke-other-{tag}@example.com",
        "password": password, "company": f"Smoke Other {tag}",
    })
    r = call(c, "POST", f"{v}/signup", ok=(201,), json={
        "name": "Smoke User", "email": f"smoke-{tag}@example.com",
        "password": password, "company": f"Smoke {tag}",
    })
    call(c, "POST", f"{v}/login", json={"email": f"smoke-{tag}@example.com", "password": password})
    call(c, "POST", f"{v}/login", ok=(401,), json={"email": f"smoke-{tag}@example.com", "password": "wrong-pass"})
    call(c, "GET", f"{v}/me", ok=(401,))
    call(c, "GET", "/api/v1/finops/dashboard", ok=(401,), params={"organization_slug": "x"})

    c.headers["Authorization"] = f"Bearer {r.json()['access_token']}"
    call(c, "GET", f"{v}/me")
    other_org = other.json()["organizations"][0]
    call(c, "GET", "/api/v1/finops/dashboard", ok=(404,), params={"organization_slug": other_org["slug"]})
    call(c, "GET", f"/api/v1/intelligence/organizations/{other_org['id']}", ok=(404,))
    return r.json()["organizations"][0]["slug"]


def smoke_billing(c: httpx.Client, slug: str) -> None:
    v = "/api/v1/finops/billing"
    q = {"organization_slug": slug}
    sample = SAMPLE_FOCUS.read_bytes()

    call(c, "POST", f"{v}/upload", ok=(400,), params=q, files={"file": ("bad.csv", b"a,b\n1,2\n", "text/csv")})
    r = call(c, "POST", f"{v}/upload", ok=(201,), params=q, files={"file": ("focus-sample.csv", sample, "text/csv")})
    dash = call(c, "GET", "/api/v1/finops/dashboard", params=q)
    if dash is not None and dash.json().get("meta", {}).get("data_mode") != "live":
        RESULTS.append(("CHECK", "dashboard data_mode == live", dash.status_code, False, "still demo after upload"))
    call(c, "GET", "/api/v1/finops/dashboard", params={**q, "team": "payments-core", "cost_type": "cash"})
    call(c, "GET", f"{v}/imports", params=q)
    if r is not None and r.status_code == 201:
        call(c, "DELETE", f"{v}/imports/{r.json()['id']}", params=q)
        call(c, "POST", f"{v}/upload", ok=(201,), params=q, files={"file": ("focus-sample.csv", sample, "text/csv")})


def smoke_savings(c: httpx.Client, slug: str) -> None:
    """Public lead + instant report, org report from imported billing, admin gate."""
    v = "/api/v1"
    lead = {
        "name": "Smoke Lead", "email": f"lead-{uuid.uuid4().hex[:8]}@example.com",
        "company": "Smoke Lead Co", "monthly_spend_band": "25l_1cr", "clouds": "aws",
    }
    public = httpx.Client(base_url=str(c.base_url), timeout=60)
    call(public, "POST", f"{v}/savings-scan/requests", ok=(422,), data={**lead, "email": "bad"})
    r = call(public, "POST", f"{v}/savings-scan/requests", ok=(201,), data=lead,
             files={"file": ("focus-sample.csv", SAMPLE_FOCUS.read_bytes(), "text/csv")})
    if r is not None and r.status_code == 201:
        report = r.json().get("report")
        if not report:
            RESULTS.append(("CHECK", "lead upload returns report", 201, False, str(r.json())[:160]))
        else:
            call(public, "GET", f"{v}/savings-scan/reports/{report['token']}")
    call(public, "GET", f"{v}/savings-scan/reports/no-such-token", ok=(404,))
    call(public, "GET", f"{v}/admin/leads", ok=(401,))
    public.close()

    org = call(c, "POST", f"{v}/finops/savings-report", ok=(201,), params={"organization_slug": slug})
    if org is not None and org.status_code == 201:
        call(c, "GET", f"{v}/savings-scan/reports/{org.json()['token']}")
    call(c, "GET", f"{v}/admin/leads", ok=(403,))


def smoke_finops(c: httpx.Client, slug: str) -> None:
    v = "/api/v1/finops"
    q = {"organization_slug": slug}

    call(c, "GET", f"{v}/dashboard", params=q)
    call(c, "GET", f"{v}/onboarding/health", params=q)
    call(c, "POST", f"{v}/onboarding/sources", ok=(200, 201),
         json={**q, "source_type": "csv_focus", "status": "connected", "freshness_status": "fresh",
               "records_ingested": 1200})
    call(c, "GET", f"{v}/onboarding/sources", params=q)

    r = call(c, "GET", f"{v}/recommendations", params=q)
    recs = _items(r.json(), "top_actions", "items", "recommendations") if r is not None and r.status_code == 200 else []
    rec_ids = [x.get("recommendation_id") or x.get("id") for x in recs]

    if len(rec_ids) >= 4:
        rid = rec_ids[0]
        for step, extra in (
            ("accept", {}),
            ("in-progress", {}),
            ("implemented", {"realized_monthly_savings_usd": 1200}),
            ("verify", {"realized_monthly_savings_usd": 1100, "verification_notes": "smoke verify"}),
            ("rollback", {"rollback_reason": "smoke rollback"}),
        ):
            call(c, "POST", f"{v}/recommendations/{rid}/{step}", json={**q, **extra})
        call(c, "POST", f"{v}/recommendations/{rec_ids[1]}/dismiss", json=q)
    else:
        RESULTS.append(("GET", f"{v}/recommendations", 0, False, f"only {len(rec_ids)} recommendations seeded"))

    r = call(c, "GET", f"{v}/anomalies", params=q)
    anomalies = _items(r.json(), "items", "anomalies") if r is not None and r.status_code == 200 else []
    if anomalies:
        aid = anomalies[0].get("anomaly_id") or anomalies[0].get("id")
        call(c, "POST", f"{v}/anomalies/{aid}/acknowledge", json=q)

    call(c, "GET", f"{v}/growth/weekly-digest", params=q)
    call(c, "GET", f"{v}/growth/leaderboard")
    if rec_ids:
        call(c, "POST", f"{v}/growth/what-if", json={**q, "recommendation_ids": rec_ids[2:4]})
    call(c, "GET", f"{v}/investor/kpis", params=q)
    call(c, "GET", f"{v}/investor/report", params=q)
    call(c, "GET", f"{v}/investor/report/export", params=q)

    if len(rec_ids) >= 4:
        targets = rec_ids[2:4]
        call(c, "POST", f"{v}/copilot/plan", json={**q, "recommendation_ids": targets})
        r = c.post(f"{v}/copilot/execute", json={**q, "recommendation_ids": targets, "approved": False})
        refused = r.status_code == 200 and r.json().get("ok") is False
        RESULTS.append(("POST", f"{v}/copilot/execute (unapproved)", r.status_code, refused,
                        "" if refused else r.text[:160]))
        call(c, "POST", f"{v}/copilot/execute", json={**q, "recommendation_ids": targets, "approved": True})
    call(c, "GET", f"{v}/forecast", params={**q, "months": 6})
    call(c, "GET", f"{v}/commitment/optimizer", params=q)
    call(c, "POST", f"{v}/unit-economics",
         json={**q, "monthly_revenue_usd": 400000, "monthly_active_customers": 2000,
               "monthly_transactions": 150000, "cloud_cost_monthly_usd": 50000})
    call(c, "POST", f"{v}/policies/validate", json={**q, "policy_name": "Smoke guardrail"})
    call(c, "GET", f"{v}/executive/narrative", params=q)


def smoke_infra(c: httpx.Client) -> None:
    v = "/api/v1/intelligence/organizations"
    call(c, "GET", v)
    r = call(c, "POST", v, json={"name": "Smoke Org", "slug": f"smoke-{uuid.uuid4().hex[:8]}"})
    if r is None or r.status_code != 200:
        return
    org = r.json()["id"]
    call(c, "GET", f"{v}/{org}")
    r = call(c, "POST", f"{v}/{org}/connectors",
             json={"provider": "aws", "display_name": "Primary", "credentials": {}})
    call(c, "GET", f"{v}/{org}/connectors")
    call(c, "GET", f"{v}/{org}/alert-rules")
    if r is None or r.status_code != 200:
        return
    conn = r.json()["id"]
    r = call(c, "POST", f"{v}/{org}/connectors/{conn}/scans", ok=(202,), json={"trigger": "manual"})
    if r is None or r.status_code != 202:
        return
    scan = r.json()["id"]
    status = r.json()["status"]
    for _ in range(60):
        if status in ("completed", "failed"):
            break
        time.sleep(0.25)
        status = c.get(f"{v}/{org}/scans/{scan}").json()["status"]
    RESULTS.append(("SCAN", f"{v}/{org}/scans/{scan}", 0, status == "completed", f"status={status}"))
    call(c, "GET", f"{v}/{org}/scans")
    call(c, "GET", f"{v}/{org}/findings", params={"scan_id": scan})
    call(c, "GET", f"{v}/{org}/scans/{scan}/optimization-brief")
    call(c, "GET", f"{v}/{org}/scans/{scan}/cost-summary", ok=(200, 404))
    r = call(c, "POST", f"{v}/{org}/reports", ok=(200, 201), json={"title": "Smoke report", "scan_job_ids": [scan]})
    if r is not None and r.status_code in (200, 201):
        rep = r.json()["id"]
        call(c, "GET", f"{v}/{org}/reports/{rep}")
        call(c, "GET", f"{v}/{org}/reports/{rep}/export")
    smoke_fixes(c, org)


def _wait_status(c: httpx.Client, url: str, pending: tuple) -> str:
    status = pending[0]
    for _ in range(40):
        status = c.get(url).json()["status"]
        if status not in pending:
            break
        time.sleep(0.25)
    return status


def smoke_fixes(c: httpx.Client, org: str) -> None:
    """Safe fix lifecycle on the demo connector: dry run, approve, apply (background), roll back."""
    v = f"/api/v1/intelligence/organizations/{org}"
    call(c, "GET", "/api/v1/intelligence/remediation/catalog")
    findings = c.get(f"{v}/findings").json()
    fixable = [f for f in findings if (f.get("remediation_json") or {}).get("automated_fix")]
    if len(fixable) < 3:
        RESULTS.append(("CHECK", "3 fixable demo findings", 0, False, f"found {len(fixable)}"))
        return
    idle = next(f for f in fixable if f["rule_id"] == "cost.ec2.idle_instance")
    r = call(c, "POST", f"{v}/actions", ok=(201,), json={"finding_id": idle["id"]})
    if r is None or r.status_code != 201:
        return
    action = r.json()["id"]
    url = f"{v}/actions/{action}"
    call(c, "POST", f"{v}/actions", ok=(409,), json={"finding_id": idle["id"]})
    call(c, "POST", f"{url}/execute", ok=(409,))
    call(c, "POST", f"{url}/approve", json={"note": "smoke"})
    call(c, "POST", f"{url}/execute")
    status = _wait_status(c, url, ("executing",))
    RESULTS.append(("FIX", f"{url} applied", 0, status == "succeeded", f"status={status}"))
    call(c, "POST", f"{url}/rollback", json={})
    status = _wait_status(c, url, ("rolling_back",))
    RESULTS.append(("FIX", f"{url} rolled back", 0, status == "rolled_back", f"status={status}"))
    call(c, "GET", f"{v}/actions")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:8801")
    args = ap.parse_args()

    with httpx.Client(base_url=args.base, timeout=60) as c:
        slug = smoke_auth(c)
        smoke_catalog(c)
        smoke_finops(c, slug)
        smoke_billing(c, slug)
        smoke_savings(c, slug)
        smoke_infra(c)

    failures = [r for r in RESULTS if not r[3]]
    for method, path, status, passed, detail in RESULTS:
        mark = "PASS" if passed else "FAIL"
        print(f"{mark} {status:>3} {method:<5} {path} {detail}")
    print(f"\n{len(RESULTS) - len(failures)}/{len(RESULTS)} passed")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
