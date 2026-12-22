"""
Cloud backends for safe fixes. Methods are blocking; call them through asyncio.to_thread.

AwsBackend talks to EC2 with the connector's credentials and uses the API's own DryRun flag.
SimulatedBackend serves demo connectors (no keys): same flow, no cloud calls.
"""

from __future__ import annotations

import hashlib
from typing import Any, Dict, Optional

from src.services.remediation.plans import (
    GP2_TO_GP3,
    SNAPSHOT_AND_DELETE,
    STOP_INSTANCE,
    ActionError,
)

SNAPSHOT_WAIT_SECONDS = 30 * 60


class SimulatedBackend:
    mode = "simulated"

    def __init__(self, resource: Dict[str, Any]):
        self.resource = resource or {}

    def describe(self, action_type: str, resource_id: str, region: str) -> Dict[str, Any]:
        attrs = dict(self.resource.get("attributes") or {})
        facts: Dict[str, Any] = {
            "name": self.resource.get("name") or resource_id,
            "tags": dict(self.resource.get("tags") or {}),
            **attrs,
        }
        if action_type == STOP_INSTANCE:
            facts.setdefault("root_device_type", "ebs")
            facts.setdefault("instance_lifecycle", "on-demand")
            facts.setdefault("disable_api_stop", False)
        return facts

    def dry_run(self, action_type: str, resource_id: str, region: str, plan: Dict[str, Any]) -> Dict[str, Any]:
        return {"passed": True, "calls": _calls(action_type, plan), "message": "Simulated: no AWS calls made."}

    def execute(self, action_type: str, resource_id: str, region: str, plan: Dict[str, Any]) -> Dict[str, Any]:
        facts = plan["resource"]["facts"]
        if action_type == STOP_INSTANCE:
            return {"previous_state": facts.get("state"), "new_state": "stopped"}
        if action_type == SNAPSHOT_AND_DELETE:
            return {"snapshot_id": _fake_id("snap", resource_id), "deleted_volume_id": resource_id}
        t = plan["target"]
        return {"previous_type": "gp2", "new_type": "gp3", "iops": t["iops"], "throughput_mbps": t["throughput"], "modification_state": "modifying"}

    def rollback(self, action_type: str, resource_id: str, region: str, plan: Dict[str, Any], result: Dict[str, Any]) -> Dict[str, Any]:
        if action_type == STOP_INSTANCE:
            return {"new_state": "pending"}
        if action_type == SNAPSHOT_AND_DELETE:
            return {"restored_volume_id": _fake_id("vol", result.get("snapshot_id", resource_id))}
        return {"volume_type": "gp2", "modification_state": "modifying"}


def _fake_id(prefix: str, seed: str) -> str:
    return f"{prefix}-sim{hashlib.sha1(seed.encode()).hexdigest()[:12]}"


def _calls(action_type: str, plan: Dict[str, Any]) -> list:
    rid = plan["resource"]["id"]
    if action_type == STOP_INSTANCE:
        return [f"ec2:StopInstances {rid}"]
    if action_type == SNAPSHOT_AND_DELETE:
        return [f"ec2:CreateSnapshot {rid}", f"ec2:DeleteVolume {rid}"]
    t = plan["target"]
    return [f"ec2:ModifyVolume {rid} VolumeType=gp3 Iops={t.get('iops')} Throughput={t.get('throughput')}"]


class AwsBackend:
    mode = "aws"

    def __init__(self, credentials: Dict[str, Any]):
        self.credentials = credentials

    def _ec2(self, region: str):
        import boto3

        from src.services.infra_intelligence.collector import _resolve_aws_client_credentials

        creds = _resolve_aws_client_credentials({**self.credentials, "region": region})
        return boto3.client(
            "ec2",
            region_name=region,
            aws_access_key_id=creds["aws_access_key_id"],
            aws_secret_access_key=creds["aws_secret_access_key"],
            aws_session_token=creds.get("aws_session_token"),
        )

    @staticmethod
    def _error(exc: Exception) -> ActionError:
        from botocore.exceptions import ClientError

        if isinstance(exc, ClientError):
            err = exc.response.get("Error", {})
            code, msg = err.get("Code", ""), err.get("Message", "")
            if code in ("UnauthorizedOperation", "AccessDenied", "AccessDeniedException"):
                return ActionError(
                    "The connector's IAM role is not allowed to make this change. "
                    f"Attach the CloudCost safe-fix policy and retry. AWS said: {msg[:300]}"
                )
            return ActionError(f"AWS {code}: {msg[:400]}")
        return ActionError(f"AWS call failed: {str(exc)[:400]}")

    def describe(self, action_type: str, resource_id: str, region: str) -> Dict[str, Any]:
        from botocore.exceptions import BotoCoreError, ClientError

        ec2 = self._ec2(region)
        try:
            if action_type == STOP_INSTANCE:
                res = ec2.describe_instances(InstanceIds=[resource_id])
                inst = res["Reservations"][0]["Instances"][0]
                tags = {t["Key"]: t.get("Value", "") for t in inst.get("Tags") or []}
                stop_attr = ec2.describe_instance_attribute(InstanceId=resource_id, Attribute="disableApiStop")
                public_ip = inst.get("PublicIpAddress")
                has_eip = any(
                    (ni.get("Association") or {}).get("IpOwnerId") not in (None, "amazon")
                    for ni in inst.get("NetworkInterfaces") or []
                )
                return {
                    "name": tags.get("Name") or resource_id,
                    "tags": tags,
                    "state": (inst.get("State") or {}).get("Name"),
                    "instance_type": inst.get("InstanceType"),
                    "root_device_type": inst.get("RootDeviceType"),
                    "instance_lifecycle": inst.get("InstanceLifecycle") or "on-demand",
                    "disable_api_stop": bool((stop_attr.get("DisableApiStop") or {}).get("Value")),
                    "public_ip": public_ip,
                    "has_elastic_ip": has_eip,
                    "availability_zone": (inst.get("Placement") or {}).get("AvailabilityZone"),
                }

            vol = ec2.describe_volumes(VolumeIds=[resource_id])["Volumes"][0]
            tags = {t["Key"]: t.get("Value", "") for t in vol.get("Tags") or []}
            facts = {
                "name": tags.get("Name") or resource_id,
                "tags": tags,
                "state": vol.get("State"),
                "size_gb": vol.get("Size"),
                "volume_type": vol.get("VolumeType"),
                "iops": vol.get("Iops"),
                "throughput": vol.get("Throughput"),
                "availability_zone": vol.get("AvailabilityZone"),
                "encrypted": vol.get("Encrypted"),
                "kms_key_id": vol.get("KmsKeyId"),
                "attachment_count": len(vol.get("Attachments") or []),
            }
            if action_type == GP2_TO_GP3:
                mods = ec2.describe_volumes_modifications(VolumeIds=[resource_id]).get("VolumesModifications") or []
                facts["modification_in_progress"] = any(
                    m.get("ModificationState") in ("modifying", "optimizing") for m in mods
                )
            return facts
        except (ClientError, BotoCoreError, IndexError, KeyError) as exc:
            if isinstance(exc, (IndexError, KeyError)):
                raise ActionError(f"{resource_id} was not found in {region}.") from None
            raise self._error(exc) from None

    def dry_run(self, action_type: str, resource_id: str, region: str, plan: Dict[str, Any]) -> Dict[str, Any]:
        from botocore.exceptions import BotoCoreError, ClientError

        ec2 = self._ec2(region)
        calls = {
            STOP_INSTANCE: [lambda: ec2.stop_instances(InstanceIds=[resource_id], DryRun=True)],
            SNAPSHOT_AND_DELETE: [
                lambda: ec2.create_snapshot(VolumeId=resource_id, DryRun=True),
                lambda: ec2.delete_volume(VolumeId=resource_id, DryRun=True),
            ],
            GP2_TO_GP3: [
                lambda: ec2.modify_volume(
                    VolumeId=resource_id, VolumeType="gp3", Iops=plan["target"]["iops"],
                    Throughput=plan["target"]["throughput"], DryRun=True,
                )
            ],
        }[action_type]
        for call in calls:
            try:
                call()
            except ClientError as exc:
                if exc.response.get("Error", {}).get("Code") == "DryRunOperation":
                    continue
                raise self._error(exc) from None
            except BotoCoreError as exc:
                raise self._error(exc) from None
        return {"passed": True, "calls": _calls(action_type, plan), "message": "AWS confirmed the change is allowed (DryRun)."}

    def execute(self, action_type: str, resource_id: str, region: str, plan: Dict[str, Any]) -> Dict[str, Any]:
        from botocore.exceptions import BotoCoreError, ClientError, WaiterError

        ec2 = self._ec2(region)
        facts = plan["resource"]["facts"]
        try:
            if action_type == STOP_INSTANCE:
                res = ec2.stop_instances(InstanceIds=[resource_id])
                change = res["StoppingInstances"][0]
                return {"previous_state": change["PreviousState"]["Name"], "new_state": change["CurrentState"]["Name"]}

            if action_type == SNAPSHOT_AND_DELETE:
                tags = [{"Key": k, "Value": v} for k, v in (facts.get("tags") or {}).items() if not k.startswith("aws:")]
                tags += [{"Key": "cloudcost:source-volume", "Value": resource_id}]
                snap = ec2.create_snapshot(
                    VolumeId=resource_id,
                    Description=f"CloudCost safe fix: backup of {resource_id} before deletion",
                    TagSpecifications=[{"ResourceType": "snapshot", "Tags": tags}],
                )
                snapshot_id = snap["SnapshotId"]
                try:
                    ec2.get_waiter("snapshot_completed").wait(
                        SnapshotIds=[snapshot_id], WaiterConfig={"Delay": 15, "MaxAttempts": SNAPSHOT_WAIT_SECONDS // 15}
                    )
                except WaiterError:
                    raise ActionError(
                        f"Snapshot {snapshot_id} did not complete in time; the volume was NOT deleted."
                    ) from None
                ec2.delete_volume(VolumeId=resource_id)
                return {"snapshot_id": snapshot_id, "deleted_volume_id": resource_id}

            target = plan["target"]
            res = ec2.modify_volume(
                VolumeId=resource_id, VolumeType="gp3", Iops=target["iops"], Throughput=target["throughput"]
            )
            mod = res.get("VolumeModification") or {}
            return {
                "previous_type": "gp2", "new_type": "gp3", "iops": target["iops"],
                "throughput_mbps": target["throughput"], "modification_state": mod.get("ModificationState"),
            }
        except (ClientError, BotoCoreError) as exc:
            raise self._error(exc) from None

    def rollback(self, action_type: str, resource_id: str, region: str, plan: Dict[str, Any], result: Dict[str, Any]) -> Dict[str, Any]:
        from botocore.exceptions import BotoCoreError, ClientError

        ec2 = self._ec2(region)
        facts = plan["resource"]["facts"]
        try:
            if action_type == STOP_INSTANCE:
                res = ec2.start_instances(InstanceIds=[resource_id])
                return {"new_state": res["StartingInstances"][0]["CurrentState"]["Name"]}

            if action_type == SNAPSHOT_AND_DELETE:
                snapshot_id: Optional[str] = result.get("snapshot_id")
                if not snapshot_id:
                    raise ActionError("No snapshot recorded for this fix; nothing to restore from.")
                kwargs: Dict[str, Any] = {
                    "SnapshotId": snapshot_id,
                    "AvailabilityZone": facts["availability_zone"],
                    "VolumeType": facts.get("volume_type") or "gp2",
                }
                if facts.get("volume_type") in ("io1", "io2", "gp3") and facts.get("iops"):
                    kwargs["Iops"] = facts["iops"]
                if facts.get("volume_type") == "gp3" and facts.get("throughput"):
                    kwargs["Throughput"] = facts["throughput"]
                tags = [{"Key": k, "Value": v} for k, v in (facts.get("tags") or {}).items() if not k.startswith("aws:")]
                tags += [{"Key": "cloudcost:restored-from", "Value": snapshot_id}]
                kwargs["TagSpecifications"] = [{"ResourceType": "volume", "Tags": tags}]
                vol = ec2.create_volume(**kwargs)
                return {"restored_volume_id": vol["VolumeId"]}

            ec2.modify_volume(VolumeId=resource_id, VolumeType="gp2")
            return {"volume_type": "gp2", "modification_state": "modifying"}
        except (ClientError, BotoCoreError) as exc:
            raise self._error(exc) from None


def backend_for(provider: str, credentials: Dict[str, Any], resource: Dict[str, Any]):
    from src.services.infra_intelligence.collector import _aws_credentials_configured

    if provider == "aws" and _aws_credentials_configured(credentials):
        return AwsBackend(credentials)
    return SimulatedBackend(resource)
