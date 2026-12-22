"""Safe-fix lifecycle: create (plan + checks + dry run), approve, execute, roll back."""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime
from decimal import Decimal
from typing import Any, Dict, Iterable, Optional

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.database import async_session_factory
from src.models.infra_intelligence import CloudConnector, InfraFinding
from src.models.remediation import RemediationAction
from src.services.infra_intelligence.scan_service import _load_connector_credentials
from src.services.remediation.backends import backend_for
from src.services.remediation.plans import (
    CATALOG,
    ActionBlocked,
    ActionError,
    assert_safe,
    build_plan,
    resource_ref,
)

logger = logging.getLogger(__name__)


def add_event(action: RemediationAction, event: str, actor: Optional[str], detail: Any = None) -> None:
    entry: Dict[str, Any] = {"at": datetime.utcnow().isoformat() + "Z", "event": event, "actor": actor}
    if detail is not None:
        entry["detail"] = detail
    action.events_json = [*(action.events_json or []), entry]


async def transition(db: AsyncSession, action: RemediationAction, allowed: Iterable[str], new_status: str) -> bool:
    """Compare-and-set the status so two clicks cannot both apply a fix."""
    res = await db.execute(
        update(RemediationAction)
        .where(RemediationAction.id == action.id, RemediationAction.status.in_(list(allowed)))
        .values(status=new_status, updated_at=datetime.utcnow())
        .execution_options(synchronize_session=False)
    )
    if res.rowcount != 1:
        return False
    await db.refresh(action)
    return True


async def _connector(db: AsyncSession, connector_id: str) -> CloudConnector:
    connector = (await db.execute(select(CloudConnector).where(CloudConnector.id == connector_id))).scalar_one()
    return connector


def _backend(connector: CloudConnector, resource: Dict[str, Any]):
    return backend_for(connector.provider, _load_connector_credentials(connector.credentials_ciphertext), resource)


async def _plan_and_dry_run(action: RemediationAction, backend, resource_id: str) -> None:
    """Describe the live resource, re-check safety, rebuild the plan and dry-run it."""
    try:
        facts = await asyncio.to_thread(backend.describe, action.action_type, resource_id, action.region)
        checks = assert_safe(action.action_type, facts)
        plan = build_plan(action.action_type, resource_id, action.region, facts)
        dry = await asyncio.to_thread(backend.dry_run, action.action_type, resource_id, action.region, plan)
    except ActionBlocked as exc:
        action.dry_run_json = {"passed": False, "checks": exc.checks, "message": str(exc)}
        action.status = "dry_run_failed"
        action.error_message = str(exc)
        add_event(action, "dry_run_failed", None, str(exc))
        return
    except ActionError as exc:
        action.dry_run_json = {"passed": False, "checks": action.dry_run_json.get("checks", []) if action.dry_run_json else [], "message": str(exc)}
        action.status = "dry_run_failed"
        action.error_message = str(exc)
        add_event(action, "dry_run_failed", None, str(exc))
        return

    action.plan_json = plan
    action.resource_name = str(plan["resource"]["name"])[:256]
    action.estimated_monthly_savings = Decimal(str(plan["estimated_monthly_savings_usd"]))
    action.dry_run_json = {**dry, "checks": checks, "at": datetime.utcnow().isoformat() + "Z"}
    action.status = "ready"
    action.error_message = None
    add_event(action, "dry_run_passed", None, dry.get("message"))


async def create_action(
    db: AsyncSession, finding: InfraFinding, action_type: str, user_id: str
) -> RemediationAction:
    resource = (finding.evidence_json or {}).get("resource") or {}
    resource_id = resource_ref(str(resource.get("id") or ""))
    connector = await _connector(db, finding.cloud_connector_id)
    backend = _backend(connector, resource)
    action = RemediationAction(
        organization_id=finding.organization_id,
        connector_id=connector.id,
        finding_id=finding.id,
        action_type=action_type,
        resource_id=resource_id,
        resource_name=str(resource.get("name") or resource_id)[:256],
        region=str(resource.get("region") or "us-east-1"),
        title=CATALOG[action_type]["title"],
        mode=backend.mode,
        status="dry_run_failed",
        estimated_monthly_savings=finding.estimated_monthly_savings or 0,
        plan_json={"action_type": action_type, "resource": {"id": resource_id}},
        events_json=[],
        requested_by=user_id,
    )
    add_event(action, "requested", user_id, {"finding_id": finding.id, "mode": backend.mode})
    await _plan_and_dry_run(action, backend, resource_id)
    db.add(action)
    await db.flush()
    return action


async def rerun_dry_run(db: AsyncSession, action: RemediationAction, user_id: str) -> RemediationAction:
    connector = await _connector(db, action.connector_id)
    resource = await _finding_resource(db, action)
    add_event(action, "dry_run_requested", user_id)
    await _plan_and_dry_run(action, _backend(connector, resource), action.resource_id)
    await db.flush()
    return action


async def _finding_resource(db: AsyncSession, action: RemediationAction) -> Dict[str, Any]:
    if not action.finding_id:
        return {}
    finding = (await db.execute(select(InfraFinding).where(InfraFinding.id == action.finding_id))).scalar_one_or_none()
    return ((finding.evidence_json or {}).get("resource") or {}) if finding else {}


async def _set_finding_status(db: AsyncSession, action: RemediationAction, status: str) -> None:
    if action.finding_id:
        await db.execute(
            update(InfraFinding).where(InfraFinding.id == action.finding_id).values(status=status)
            .execution_options(synchronize_session=False)
        )


async def run_execute(db: AsyncSession, action_id: str) -> RemediationAction:
    """Apply an action already moved to 'executing'. Re-checks safety against the live resource first."""
    action = (await db.execute(select(RemediationAction).where(RemediationAction.id == action_id))).scalar_one()
    connector = await _connector(db, action.connector_id)
    backend = _backend(connector, await _finding_resource(db, action))
    try:
        facts = await asyncio.to_thread(backend.describe, action.action_type, action.resource_id, action.region)
        assert_safe(action.action_type, facts)
        result = await asyncio.to_thread(
            backend.execute, action.action_type, action.resource_id, action.region, action.plan_json
        )
    except (ActionBlocked, ActionError) as exc:
        action.status = "failed"
        action.error_message = str(exc)
        add_event(action, "failed", action.executed_by, str(exc))
        await db.flush()
        return action
    action.status = "succeeded"
    action.result_json = result
    action.error_message = None
    add_event(action, "succeeded", action.executed_by, result)
    await _set_finding_status(db, action, "remediated")
    await db.flush()
    return action


async def run_rollback(db: AsyncSession, action_id: str) -> RemediationAction:
    action = (await db.execute(select(RemediationAction).where(RemediationAction.id == action_id))).scalar_one()
    connector = await _connector(db, action.connector_id)
    backend = _backend(connector, await _finding_resource(db, action))
    try:
        rb = await asyncio.to_thread(
            backend.rollback, action.action_type, action.resource_id, action.region, action.plan_json, action.result_json or {}
        )
    except ActionError as exc:
        action.status = "rollback_failed"
        action.error_message = str(exc)
        add_event(action, "rollback_failed", action.rolled_back_by, str(exc))
        await db.flush()
        return action
    action.status = "rolled_back"
    action.rollback_json = rb
    action.rolled_back_at = datetime.utcnow()
    action.error_message = None
    add_event(action, "rolled_back", action.rolled_back_by, rb)
    await _set_finding_status(db, action, "open")
    await db.flush()
    return action


def schedule(op: str, action_id: str) -> None:
    asyncio.get_running_loop().create_task(_run_background(op, action_id))


async def _run_background(op: str, action_id: str) -> None:
    runner = run_execute if op == "execute" else run_rollback
    async with async_session_factory() as session:
        try:
            await runner(session, action_id)
            await session.commit()
        except Exception:
            await session.rollback()
            logger.exception("safe fix %s crashed", op, extra={"action_id": action_id})
            async with async_session_factory() as s2:
                action = (await s2.execute(select(RemediationAction).where(RemediationAction.id == action_id))).scalar_one_or_none()
                if action and action.status in ("executing", "rolling_back"):
                    action.status = "failed" if op == "execute" else "rollback_failed"
                    action.error_message = "Internal error while applying the change. Check the resource in the AWS console."
                    add_event(action, action.status, None, action.error_message)
                    await s2.commit()
