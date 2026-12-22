"""
Safe fixes API: propose a fix for a finding, dry-run it, approve, apply and roll back.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.api.deps import get_current_user, require_org_by_id
from src.core.config import settings
from src.core.database import get_db
from src.models.auth import OrganizationMember, User
from src.models.infra_intelligence import InfraFinding
from src.models.remediation import ACTIVE_STATUSES, RemediationAction
from src.services.remediation import service
from src.services.remediation.plans import CATALOG, PROTECT_TAG, action_for_rule, iam_policy, resource_ref

router = APIRouter(prefix="/intelligence", tags=["Safe fixes"])

APPROVER_ROLES = ("owner", "admin")


class ActionCreate(BaseModel):
    finding_id: str = Field(..., min_length=1, max_length=36)


class ActionNote(BaseModel):
    note: Optional[str] = Field(None, max_length=1000)


def _iso(dt: Optional[datetime]) -> Optional[str]:
    return dt.isoformat() + "Z" if dt else None


def _action_out(a: RemediationAction, users: Dict[str, str]) -> Dict[str, Any]:
    usd = float(a.estimated_monthly_savings or 0)
    return {
        "id": a.id,
        "finding_id": a.finding_id,
        "connector_id": a.connector_id,
        "action_type": a.action_type,
        "title": a.title,
        "resource_id": a.resource_id,
        "resource_name": a.resource_name,
        "region": a.region,
        "mode": a.mode,
        "status": a.status,
        "estimated_monthly_savings_usd": usd,
        "estimated_monthly_savings_inr": round(usd * settings.usd_inr_rate, 2),
        "plan": a.plan_json,
        "dry_run": a.dry_run_json,
        "result": a.result_json,
        "rollback_result": a.rollback_json,
        "error_message": a.error_message,
        "events": [{**e, "actor_name": users.get(e.get("actor") or "", None)} for e in (a.events_json or [])],
        "requested_by": users.get(a.requested_by, a.requested_by),
        "approved_by": users.get(a.approved_by or "", a.approved_by),
        "approved_at": _iso(a.approved_at),
        "executed_at": _iso(a.executed_at),
        "rolled_back_at": _iso(a.rolled_back_at),
        "created_at": _iso(a.created_at),
        "updated_at": _iso(a.updated_at),
    }


async def _user_names(db: AsyncSession, actions: List[RemediationAction]) -> Dict[str, str]:
    ids = set()
    for a in actions:
        ids.update(filter(None, [a.requested_by, a.approved_by, a.executed_by, a.rolled_back_by]))
        ids.update(e.get("actor") for e in a.events_json or [] if e.get("actor"))
    if not ids:
        return {}
    rows = (await db.execute(select(User.id, User.name, User.email).where(User.id.in_(ids)))).all()
    return {uid: f"{name} ({email})" for uid, name, email in rows}


async def _out(db: AsyncSession, a: RemediationAction) -> Dict[str, Any]:
    return _action_out(a, await _user_names(db, [a]))


async def _role(db: AsyncSession, org_id: str, user: User) -> str:
    role = (
        await db.execute(
            select(OrganizationMember.role).where(
                OrganizationMember.organization_id == org_id, OrganizationMember.user_id == user.id
            )
        )
    ).scalar_one_or_none()
    return role or ""


async def _require_approver(db: AsyncSession, org_id: str, user: User) -> None:
    if await _role(db, org_id, user) not in APPROVER_ROLES:
        raise HTTPException(status_code=403, detail="Only organization owners and admins can approve or apply fixes.")


async def _load(db: AsyncSession, org_id: str, action_id: str) -> RemediationAction:
    a = (
        await db.execute(
            select(RemediationAction).where(
                RemediationAction.id == action_id, RemediationAction.organization_id == org_id
            )
        )
    ).scalar_one_or_none()
    if a is None:
        raise HTTPException(status_code=404, detail="fix not found")
    return a


def _conflict(a: RemediationAction, verb: str) -> HTTPException:
    return HTTPException(status_code=409, detail=f"Cannot {verb} a fix that is {a.status.replace('_', ' ')}.")


@router.get("/remediation/catalog")
async def remediation_catalog(_user: User = Depends(get_current_user)) -> Dict[str, Any]:
    return {
        "actions": [{"action_type": k, **v} for k, v in CATALOG.items()],
        "protect_tag": PROTECT_TAG,
        "iam_policy": iam_policy(),
    }


@router.get("/organizations/{org_id}/actions")
async def list_actions(
    org_id: str,
    status: Optional[str] = Query(None),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    await require_org_by_id(db, user, org_id)
    q = select(RemediationAction).where(RemediationAction.organization_id == org_id)
    if status:
        q = q.where(RemediationAction.status == status)
    actions = list((await db.execute(q.order_by(RemediationAction.created_at.desc()).limit(200))).scalars())
    users = await _user_names(db, actions)
    applied = [a for a in actions if a.status == "succeeded"]
    applied_usd = sum(float(a.estimated_monthly_savings or 0) for a in applied)
    return {
        "actions": [_action_out(a, users) for a in actions],
        "summary": {
            "applied_count": len(applied),
            "applied_monthly_savings_usd": round(applied_usd, 2),
            "applied_monthly_savings_inr": round(applied_usd * settings.usd_inr_rate, 2),
            "awaiting_approval": sum(1 for a in actions if a.status == "ready"),
        },
        "can_approve": await _role(db, org_id, user) in APPROVER_ROLES,
    }


@router.post("/organizations/{org_id}/actions", status_code=201)
async def create_action(
    org_id: str,
    body: ActionCreate,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    await require_org_by_id(db, user, org_id)
    finding = (
        await db.execute(
            select(InfraFinding).where(InfraFinding.id == body.finding_id, InfraFinding.organization_id == org_id)
        )
    ).scalar_one_or_none()
    if finding is None:
        raise HTTPException(status_code=404, detail="finding not found")
    action_type = action_for_rule(finding.rule_id)
    if not action_type:
        raise HTTPException(status_code=400, detail="This finding has no automated fix. Follow the remediation steps instead.")

    resource_id = resource_ref(str(((finding.evidence_json or {}).get("resource") or {}).get("id") or ""))
    existing = (
        await db.execute(
            select(RemediationAction).where(
                RemediationAction.organization_id == org_id,
                RemediationAction.resource_id == resource_id,
                RemediationAction.action_type == action_type,
                RemediationAction.status.in_(ACTIVE_STATUSES),
            )
        )
    ).scalars().first()
    if existing is not None:
        raise HTTPException(
            status_code=409,
            detail={"message": "A fix for this resource is already in progress.", "action_id": existing.id},
        )

    action = await service.create_action(db, finding, action_type, user.id)
    return await _out(db, action)


@router.get("/organizations/{org_id}/actions/{action_id}")
async def get_action(
    org_id: str, action_id: str, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)
) -> Dict[str, Any]:
    await require_org_by_id(db, user, org_id)
    return await _out(db, await _load(db, org_id, action_id))


@router.post("/organizations/{org_id}/actions/{action_id}/dry-run")
async def dry_run_action(
    org_id: str, action_id: str, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)
) -> Dict[str, Any]:
    await require_org_by_id(db, user, org_id)
    action = await _load(db, org_id, action_id)
    if action.status not in ("ready", "dry_run_failed", "approved"):
        raise _conflict(action, "re-run the dry run for")
    if action.status == "approved":
        # A new dry run invalidates the earlier approval.
        action.approved_by, action.approved_at = None, None
    await service.rerun_dry_run(db, action, user.id)
    return await _out(db, action)


@router.post("/organizations/{org_id}/actions/{action_id}/approve")
async def approve_action(
    org_id: str,
    action_id: str,
    body: ActionNote = ActionNote(),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    await require_org_by_id(db, user, org_id)
    await _require_approver(db, org_id, user)
    action = await _load(db, org_id, action_id)
    if not await service.transition(db, action, ("ready",), "approved"):
        raise _conflict(action, "approve")
    action.approved_by, action.approved_at = user.id, datetime.utcnow()
    service.add_event(action, "approved", user.id, body.note)
    await db.flush()
    return await _out(db, action)


@router.post("/organizations/{org_id}/actions/{action_id}/execute")
async def execute_action(
    org_id: str, action_id: str, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)
) -> Dict[str, Any]:
    await require_org_by_id(db, user, org_id)
    await _require_approver(db, org_id, user)
    action = await _load(db, org_id, action_id)
    if not await service.transition(db, action, ("approved",), "executing"):
        raise _conflict(action, "apply")
    action.executed_by, action.executed_at = user.id, datetime.utcnow()
    service.add_event(action, "executing", user.id)
    await db.flush()
    if settings.intelligence_scan_synchronous:
        action = await service.run_execute(db, action.id)
    else:
        await db.commit()
        service.schedule("execute", action.id)
    return await _out(db, action)


@router.post("/organizations/{org_id}/actions/{action_id}/rollback")
async def rollback_action(
    org_id: str,
    action_id: str,
    body: ActionNote = ActionNote(),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    await require_org_by_id(db, user, org_id)
    await _require_approver(db, org_id, user)
    action = await _load(db, org_id, action_id)
    if not await service.transition(db, action, ("succeeded", "rollback_failed"), "rolling_back"):
        raise _conflict(action, "roll back")
    action.rolled_back_by = user.id
    service.add_event(action, "rolling_back", user.id, body.note)
    await db.flush()
    if settings.intelligence_scan_synchronous:
        action = await service.run_rollback(db, action.id)
    else:
        await db.commit()
        service.schedule("rollback", action.id)
    return await _out(db, action)


@router.post("/organizations/{org_id}/actions/{action_id}/cancel")
async def cancel_action(
    org_id: str,
    action_id: str,
    body: ActionNote = ActionNote(),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    await require_org_by_id(db, user, org_id)
    action = await _load(db, org_id, action_id)
    if not await service.transition(db, action, ("ready", "dry_run_failed", "approved", "failed"), "cancelled"):
        raise _conflict(action, "cancel")
    service.add_event(action, "cancelled", user.id, body.note)
    await db.flush()
    return await _out(db, action)
