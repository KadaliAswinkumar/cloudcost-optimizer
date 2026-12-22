"""Safe fixes: safety checks, plans, AWS backend (stubbed) and the approve/apply/rollback API."""

import uuid

import boto3
import pytest
from botocore.stub import Stubber
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from src.models.auth import OrganizationMember
from src.services.infra_intelligence.rule_engine import evaluate_graph
from src.services.remediation.backends import AwsBackend
from src.services.remediation.plans import (
    GP2_TO_GP3,
    SNAPSHOT_AND_DELETE,
    STOP_INSTANCE,
    ActionBlocked,
    ActionError,
    assert_safe,
    build_plan,
    safety_checks,
)
from src.services.remediation.pricing import ec2_monthly_usd, gp2_to_gp3_monthly_savings, gp3_target
from tests.conftest import signup

RUNNING = {"state": "running", "instance_type": "m5.xlarge", "root_device_type": "ebs", "instance_lifecycle": "on-demand", "tags": {}}


def test_pricing_and_gp3_sizing() -> None:
    assert ec2_monthly_usd("m5.large") == pytest.approx(0.096 * 730, abs=0.01)
    assert ec2_monthly_usd("m5.4xlarge") == pytest.approx(0.096 * 8 * 730, abs=0.01)
    assert gp3_target(100) == (3000, 125)
    assert gp3_target(1000) == (3000, 250)
    assert gp3_target(6000) == (16000, 250)
    assert gp2_to_gp3_monthly_savings(1000) == pytest.approx(15.0)
    assert gp2_to_gp3_monthly_savings(6000) > 0


def test_safety_checks_block_risky_instances() -> None:
    assert all(c["passed"] for c in assert_safe(STOP_INSTANCE, RUNNING))
    for bad in (
        {"tags": {"aws:autoscaling:groupName": "web"}},
        {"tags": {"cloudcost:protect": "true"}},
        {"root_device_type": "instance-store"},
        {"instance_lifecycle": "spot"},
        {"state": "stopped"},
        {"disable_api_stop": True},
    ):
        with pytest.raises(ActionBlocked):
            assert_safe(STOP_INSTANCE, {**RUNNING, **bad})
    attached = {"state": "in-use", "attachment_count": 1, "tags": {}}
    assert not all(c["passed"] for c in safety_checks(SNAPSHOT_AND_DELETE, attached))
    assert not all(c["passed"] for c in safety_checks(GP2_TO_GP3, {"state": "in-use", "volume_type": "gp3", "tags": {}}))


def test_plan_mentions_public_ip_and_rules_tag_fixes() -> None:
    plan = build_plan(STOP_INSTANCE, "i-1", "ap-south-1", {**RUNNING, "public_ip": "3.3.3.3", "has_elastic_ip": False})
    assert any("3.3.3.3" in line for line in plan["impact"])
    assert plan["estimated_monthly_savings_usd"] == ec2_monthly_usd("m5.xlarge")

    graph = {
        "provider": "aws",
        "resources": [
            {"id": "ec2:i-idle", "type": "ec2_instance", "region": "ap-south-1",
             "attributes": {"state": "running", "instance_type": "t3.large", "cpu_avg_14d_pct": 1.0, "cpu_max_14d_pct": 4.0}},
            {"id": "vol:vol-gp2", "type": "ebs_volume", "region": "ap-south-1",
             "attributes": {"state": "in-use", "attachment_count": 1, "size_gb": 400, "volume_type": "gp2"}},
        ],
    }
    by_rule = {f["rule_id"]: f for f in evaluate_graph(graph, "c1")}
    assert by_rule["cost.ec2.idle_instance"]["remediation_json"]["automated_fix"] == STOP_INSTANCE
    assert "cost.ec2.low_cpu_utilization_rightsize" not in by_rule
    assert by_rule["cost.ebs.gp2_to_gp3"]["remediation_json"]["automated_fix"] == GP2_TO_GP3


def _stubbed_backend(monkeypatch: pytest.MonkeyPatch):
    client = boto3.client("ec2", region_name="ap-south-1", aws_access_key_id="x", aws_secret_access_key="y")
    stub = Stubber(client)
    backend = AwsBackend({"access_key_id": "x", "secret_access_key": "y"})
    monkeypatch.setattr(backend, "_ec2", lambda region: client)
    return backend, stub


def test_aws_dry_run_maps_permission_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    backend, stub = _stubbed_backend(monkeypatch)
    plan = build_plan(STOP_INSTANCE, "i-1", "ap-south-1", RUNNING)
    stub.add_client_error("stop_instances", service_error_code="DryRunOperation", expected_params={"InstanceIds": ["i-1"], "DryRun": True})
    stub.add_client_error("stop_instances", service_error_code="UnauthorizedOperation", service_message="not allowed")
    with stub:
        assert backend.dry_run(STOP_INSTANCE, "i-1", "ap-south-1", plan)["passed"] is True
        with pytest.raises(ActionError, match="safe-fix policy"):
            backend.dry_run(STOP_INSTANCE, "i-1", "ap-south-1", plan)


def test_aws_snapshot_then_delete_and_restore(monkeypatch: pytest.MonkeyPatch) -> None:
    backend, stub = _stubbed_backend(monkeypatch)
    facts = {"state": "available", "attachment_count": 0, "size_gb": 50, "volume_type": "gp2",
             "availability_zone": "ap-south-1a", "tags": {"Name": "old", "aws:cloudformation:x": "y"}}
    plan = build_plan(SNAPSHOT_AND_DELETE, "vol-1", "ap-south-1", facts)
    stub.add_response("create_snapshot", {"SnapshotId": "snap-1", "State": "pending"})
    stub.add_response("describe_snapshots", {"Snapshots": [{"SnapshotId": "snap-1", "State": "completed"}]})
    stub.add_response("delete_volume", {}, {"VolumeId": "vol-1"})
    stub.add_response(
        "create_volume",
        {"VolumeId": "vol-2"},
        {
            "SnapshotId": "snap-1", "AvailabilityZone": "ap-south-1a", "VolumeType": "gp2",
            "TagSpecifications": [{"ResourceType": "volume", "Tags": [
                {"Key": "Name", "Value": "old"}, {"Key": "cloudcost:restored-from", "Value": "snap-1"}]}],
        },
    )
    with stub:
        result = backend.execute(SNAPSHOT_AND_DELETE, "vol-1", "ap-south-1", plan)
        assert result == {"snapshot_id": "snap-1", "deleted_volume_id": "vol-1"}
        assert backend.rollback(SNAPSHOT_AND_DELETE, "vol-1", "ap-south-1", plan, result) == {"restored_volume_id": "vol-2"}
    stub.assert_no_pending_responses()


async def _scan(client: AsyncClient) -> tuple:
    me = (await client.get("/api/v1/auth/me")).json()
    org_id = me["organizations"][0]["id"]
    base = f"/api/v1/intelligence/organizations/{org_id}"
    conn = await client.post(f"{base}/connectors", json={"provider": "aws", "display_name": "Demo", "credentials": {}})
    assert conn.status_code == 200, conn.text
    scan = await client.post(f"{base}/connectors/{conn.json()['id']}/scans", json={"trigger": "manual"})
    assert scan.json()["status"] == "completed", scan.text
    findings = (await client.get(f"{base}/findings")).json()
    return base, {f["rule_id"]: f for f in findings}, org_id


@pytest.mark.asyncio
async def test_fix_lifecycle_simulated(auth_client: AsyncClient) -> None:
    base, findings, _ = await _scan(auth_client)
    idle = findings["cost.ec2.idle_instance"]

    r = await auth_client.post(f"{base}/actions", json={"finding_id": idle["id"]})
    assert r.status_code == 201, r.text
    action = r.json()
    assert action["mode"] == "simulated" and action["status"] == "ready"
    assert action["resource_id"] == "i-demo-idle" and action["estimated_monthly_savings_inr"] > 0
    assert all(c["passed"] for c in action["dry_run"]["checks"])

    dup = await auth_client.post(f"{base}/actions", json={"finding_id": idle["id"]})
    assert dup.status_code == 409
    assert (await auth_client.post(f"{base}/actions/{action['id']}/execute")).status_code == 409

    approved = await auth_client.post(f"{base}/actions/{action['id']}/approve", json={"note": "owner ok"})
    assert approved.status_code == 200 and approved.json()["status"] == "approved"
    done = await auth_client.post(f"{base}/actions/{action['id']}/execute")
    assert done.status_code == 200 and done.json()["status"] == "succeeded", done.text
    assert done.json()["result"]["previous_state"] == "running"

    finding = next(f for f in (await auth_client.get(f"{base}/findings")).json() if f["id"] == idle["id"])
    assert finding["status"] == "remediated"
    listing = (await auth_client.get(f"{base}/actions")).json()
    assert listing["summary"]["applied_count"] == 1 and listing["can_approve"] is True

    rb = await auth_client.post(f"{base}/actions/{action['id']}/rollback")
    assert rb.status_code == 200 and rb.json()["status"] == "rolled_back"
    events = [e["event"] for e in rb.json()["events"]]
    assert events == ["requested", "dry_run_passed", "approved", "executing", "succeeded", "rolling_back", "rolled_back"]
    assert rb.json()["events"][2]["actor_name"].startswith("Test User")
    finding = next(f for f in (await auth_client.get(f"{base}/findings")).json() if f["id"] == idle["id"])
    assert finding["status"] == "open"


@pytest.mark.asyncio
async def test_fix_rejects_unfixable_and_cancels(auth_client: AsyncClient) -> None:
    base, findings, _ = await _scan(auth_client)
    ssh = findings["security.sg.ssh_open_to_world"]
    assert (await auth_client.post(f"{base}/actions", json={"finding_id": ssh["id"]})).status_code == 400

    gp3 = await auth_client.post(f"{base}/actions", json={"finding_id": findings["cost.ebs.gp2_to_gp3"]["id"]})
    assert gp3.status_code == 201 and gp3.json()["plan"]["target"] == {"volume_type": "gp3", "iops": 3000, "throughput": 250}
    cancelled = await auth_client.post(f"{base}/actions/{gp3.json()['id']}/cancel")
    assert cancelled.json()["status"] == "cancelled"
    assert (await auth_client.post(f"{base}/actions/{gp3.json()['id']}/approve")).status_code == 409
    again = await auth_client.post(f"{base}/actions", json={"finding_id": findings["cost.ebs.gp2_to_gp3"]["id"]})
    assert again.status_code == 201


@pytest.mark.asyncio
async def test_fix_permissions(auth_client: AsyncClient, test_db: AsyncSession) -> None:
    base, findings, org_id = await _scan(auth_client)
    vol = findings["cost.unattached_ebs_volume"]
    action = (await auth_client.post(f"{base}/actions", json={"finding_id": vol["id"]})).json()
    assert action["plan"]["changes"][0].startswith("Create a snapshot")

    member = await signup(auth_client, f"member-{uuid.uuid4().hex[:6]}@pytest.example", "Member Co")
    test_db.add(OrganizationMember(organization_id=org_id, user_id=member["user"]["id"], role="member"))
    await test_db.flush()
    auth_client.headers["Authorization"] = f"Bearer {member['access_token']}"
    assert (await auth_client.get(f"{base}/actions")).json()["can_approve"] is False
    assert (await auth_client.post(f"{base}/actions/{action['id']}/approve")).status_code == 403

    outsider = await signup(auth_client, f"out-{uuid.uuid4().hex[:6]}@pytest.example", "Outside Co")
    auth_client.headers["Authorization"] = f"Bearer {outsider['access_token']}"
    assert (await auth_client.get(f"{base}/actions/{action['id']}")).status_code == 404
    assert (await auth_client.post(f"{base}/actions/{action['id']}/approve")).status_code == 404
