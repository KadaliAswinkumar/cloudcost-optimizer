"""
Fix catalogue, safety checks and change plans.

Backends describe the live resource as a plain "facts" dict; everything here is pure so the
same safety rules apply to real AWS and to simulated (demo) connectors.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from src.services.remediation.pricing import ec2_monthly_usd, gp2_to_gp3_monthly_savings, gp3_target

STOP_INSTANCE = "ec2.stop_instance"
SNAPSHOT_AND_DELETE = "ebs.snapshot_and_delete"
GP2_TO_GP3 = "ebs.modify_gp2_to_gp3"

RULE_TO_ACTION = {
    "cost.ec2.idle_instance": STOP_INSTANCE,
    "cost.unattached_ebs_volume": SNAPSHOT_AND_DELETE,
    "cost.ebs.gp2_to_gp3": GP2_TO_GP3,
}

CATALOG: Dict[str, Dict[str, Any]] = {
    STOP_INSTANCE: {
        "title": "Stop idle EC2 instance",
        "resource_type": "ec2_instance",
        "rollback": "Start the instance again. Volumes, instance ID and private IP are kept.",
        "permissions": ["ec2:DescribeInstances", "ec2:DescribeInstanceAttribute", "ec2:StopInstances", "ec2:StartInstances"],
    },
    SNAPSHOT_AND_DELETE: {
        "title": "Snapshot and delete unattached EBS volume",
        "resource_type": "ebs_volume",
        "rollback": "Recreate the volume from the snapshot in the same availability zone with the same type and tags.",
        "permissions": ["ec2:DescribeVolumes", "ec2:CreateSnapshot", "ec2:DescribeSnapshots", "ec2:CreateTags",
                        "ec2:DeleteVolume", "ec2:CreateVolume"],
    },
    GP2_TO_GP3: {
        "title": "Change EBS volume from gp2 to gp3",
        "resource_type": "ebs_volume",
        "rollback": "Change the volume back to gp2. AWS allows one change per volume every 6 hours.",
        "permissions": ["ec2:DescribeVolumes", "ec2:DescribeVolumesModifications", "ec2:ModifyVolume"],
    },
}

# Tag that customers can put on any resource to keep it out of automated fixes.
PROTECT_TAG = "cloudcost:protect"
_MANAGED_TAGS = (
    "aws:autoscaling:groupName",
    "eks:nodegroup-name",
    "eks:cluster-name",
    "karpenter.sh/nodepool",
    "karpenter.sh/provisioner-name",
    "aws:elasticmapreduce:job-flow-id",
    "aws:cloudformation:stack-name",
)
_EBS_PER_GB = {"gp2": 0.10, "gp3": 0.08, "io1": 0.125, "io2": 0.125, "st1": 0.045, "sc1": 0.015, "standard": 0.05}
# Snapshots bill only for used blocks; assume half the volume is written.
_SNAPSHOT_PER_GB_EFFECTIVE = 0.025


class ActionBlocked(Exception):
    """A safety check failed; the fix must not run."""

    def __init__(self, message: str, checks: Optional[List[Dict[str, Any]]] = None):
        super().__init__(message)
        self.checks = checks or []


class ActionError(Exception):
    """The cloud API refused or failed the change."""


def action_for_rule(rule_id: str) -> Optional[str]:
    return RULE_TO_ACTION.get(rule_id)


def resource_ref(resource_key_id: str) -> str:
    """'ec2:i-123' -> 'i-123'."""
    return resource_key_id.split(":", 1)[1] if ":" in resource_key_id else resource_key_id


def _check(name: str, passed: bool, detail: str) -> Dict[str, Any]:
    return {"name": name, "passed": bool(passed), "detail": detail}


def _protected(tags: Dict[str, str]) -> bool:
    return str(tags.get(PROTECT_TAG, "")).strip().lower() in ("1", "true", "yes")


def safety_checks(action_type: str, facts: Dict[str, Any]) -> List[Dict[str, Any]]:
    tags = facts.get("tags") or {}
    checks = [_check("Not protected", not _protected(tags), f"No {PROTECT_TAG}=true tag on the resource.")]

    if action_type == STOP_INSTANCE:
        managed = [t for t in _MANAGED_TAGS if t in tags]
        checks += [
            _check("Instance is running", facts.get("state") == "running", f"Current state: {facts.get('state')}."),
            _check(
                "Not managed by Auto Scaling, EKS, Karpenter, EMR or CloudFormation",
                not managed,
                f"Managed by {', '.join(managed)}; it would be replaced or drift." if managed else "No managing service tags.",
            ),
            _check("EBS-backed root volume", facts.get("root_device_type") == "ebs",
                   "Instance-store data is lost on stop." if facts.get("root_device_type") != "ebs" else "Root volume is EBS; data is kept."),
            _check(
                "Not a Spot instance",
                facts.get("instance_lifecycle") != "spot",
                f"Lifecycle: {facts.get('instance_lifecycle') or 'on-demand'}."
                + (" Spot instances cannot be stopped and restarted safely." if facts.get("instance_lifecycle") == "spot" else ""),
            ),
            _check(
                "Stop protection is off",
                not facts.get("disable_api_stop"),
                "The instance has stop protection enabled." if facts.get("disable_api_stop") else "AWS stop protection (DisableApiStop) is not set.",
            ),
        ]
    elif action_type == SNAPSHOT_AND_DELETE:
        checks += [
            _check("Volume is unattached", facts.get("state") == "available" and not facts.get("attachment_count"),
                   f"State {facts.get('state')}, {facts.get('attachment_count') or 0} attachments."),
        ]
    elif action_type == GP2_TO_GP3:
        checks += [
            _check("Volume is gp2", facts.get("volume_type") == "gp2", f"Current type: {facts.get('volume_type')}."),
            _check("No modification in progress", not facts.get("modification_in_progress"),
                   "Another change is still optimizing." if facts.get("modification_in_progress") else "No pending modification."),
            _check("Volume is healthy", facts.get("state") in ("in-use", "available"), f"State: {facts.get('state')}."),
        ]
    return checks


def assert_safe(action_type: str, facts: Dict[str, Any]) -> List[Dict[str, Any]]:
    checks = safety_checks(action_type, facts)
    failed = [c for c in checks if not c["passed"]]
    if failed:
        raise ActionBlocked("Safety check failed: " + "; ".join(f"{c['name']} ({c['detail']})" for c in failed), checks)
    return checks


def monthly_savings_usd(action_type: str, facts: Dict[str, Any]) -> float:
    size = int(facts.get("size_gb") or 0)
    if action_type == STOP_INSTANCE:
        return ec2_monthly_usd(str(facts.get("instance_type") or ""))
    if action_type == SNAPSHOT_AND_DELETE:
        per_gb = _EBS_PER_GB.get(str(facts.get("volume_type") or "gp2"), 0.10)
        return round(max(0.0, size * (per_gb - _SNAPSHOT_PER_GB_EFFECTIVE)), 2)
    if action_type == GP2_TO_GP3:
        return gp2_to_gp3_monthly_savings(size)
    return 0.0


def build_plan(action_type: str, resource_id: str, region: str, facts: Dict[str, Any]) -> Dict[str, Any]:
    meta = CATALOG[action_type]
    name = facts.get("name") or resource_id
    size = int(facts.get("size_gb") or 0)
    changes: List[str]
    impact: List[str]
    target: Dict[str, Any] = {}

    if action_type == STOP_INSTANCE:
        changes = [f"Stop instance {resource_id} ({facts.get('instance_type')}) in {region}."]
        impact = ["Anything running on the instance stops until it is started again."]
        if facts.get("public_ip") and not facts.get("has_elastic_ip"):
            impact.append(f"The public IP {facts['public_ip']} is released; it gets a new one when started.")
        impact.append("EBS storage charges continue while stopped.")
    elif action_type == SNAPSHOT_AND_DELETE:
        changes = [
            f"Create a snapshot of {resource_id} ({size} GiB {facts.get('volume_type')}) and wait until it completes.",
            f"Delete volume {resource_id} only after the snapshot succeeds.",
        ]
        impact = [
            "No running workload is affected; the volume is not attached.",
            "The snapshot is kept and billed at snapshot rates until you delete it.",
        ]
    else:
        iops, throughput = gp3_target(size)
        target = {"volume_type": "gp3", "iops": iops, "throughput": throughput}
        changes = [f"Change {resource_id} ({size} GiB) from gp2 to gp3 with {iops} IOPS and {throughput} MB/s."]
        impact = [
            "Online change: the volume stays attached and in use.",
            "Performance stays the same or improves during and after the change.",
        ]

    return {
        "action_type": action_type,
        "title": meta["title"],
        "resource": {"id": resource_id, "name": name, "region": region, "facts": facts},
        "changes": changes,
        "impact": impact,
        "rollback": meta["rollback"],
        "target": target,
        "permissions": meta["permissions"],
        "estimated_monthly_savings_usd": monthly_savings_usd(action_type, facts),
    }


def iam_policy() -> Dict[str, Any]:
    actions = sorted({p for meta in CATALOG.values() for p in meta["permissions"]})
    return {
        "Version": "2012-10-17",
        "Statement": [
            {"Sid": "CloudCostSafeFixes", "Effect": "Allow", "Action": actions, "Resource": "*"},
            {
                "Sid": "DenyProtectedResources",
                "Effect": "Deny",
                "Action": ["ec2:StopInstances", "ec2:DeleteVolume", "ec2:ModifyVolume"],
                "Resource": "*",
                "Condition": {"StringEquals": {f"aws:ResourceTag/{PROTECT_TAG}": "true"}},
            },
        ],
    }
