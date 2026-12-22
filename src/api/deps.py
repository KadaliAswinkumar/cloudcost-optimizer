"""
Shared request dependencies: authenticated user and organization membership.
"""

from __future__ import annotations

from typing import List, Tuple

from fastapi import Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.config import settings
from src.core.database import get_db
from src.core.security import decode_access_token
from src.models.auth import OrganizationMember, User
from src.models.infra_intelligence import Organization

_bearer = HTTPBearer(auto_error=False)


def _unauthorized() -> HTTPException:
    return HTTPException(
        status_code=401,
        detail="Not signed in or session expired.",
        headers={"WWW-Authenticate": "Bearer"},
    )


async def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),
    db: AsyncSession = Depends(get_db),
) -> User:
    if credentials is None:
        raise _unauthorized()
    user_id = decode_access_token(credentials.credentials)
    if not user_id:
        raise _unauthorized()
    user = await db.get(User, user_id)
    if user is None:
        raise _unauthorized()
    return user


def is_admin(user: User) -> bool:
    return user.email.lower() in settings.admin_email_set


async def require_admin(user: User = Depends(get_current_user)) -> User:
    if not is_admin(user):
        raise HTTPException(status_code=403, detail="Admins only.")
    return user


def _member_org_query(user: User):
    return (
        select(Organization, OrganizationMember.role)
        .join(OrganizationMember, OrganizationMember.organization_id == Organization.id)
        .where(OrganizationMember.user_id == user.id)
    )


async def list_user_organizations(db: AsyncSession, user: User) -> List[Tuple[Organization, str]]:
    res = await db.execute(_member_org_query(user).order_by(Organization.created_at))
    return [(org, role) for org, role in res.all()]


# Not-found rather than forbidden, so callers cannot probe which organizations exist.
async def require_org_by_id(db: AsyncSession, user: User, org_id: str) -> Organization:
    res = await db.execute(_member_org_query(user).where(Organization.id == org_id))
    row = res.first()
    if row is None:
        raise HTTPException(status_code=404, detail="organization not found")
    return row[0]


async def require_org_by_slug(db: AsyncSession, user: User, slug: str) -> Organization:
    res = await db.execute(_member_org_query(user).where(Organization.slug == slug))
    row = res.first()
    if row is None:
        raise HTTPException(status_code=404, detail="organization not found")
    return row[0]


async def authorize_org_slug(
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> None:
    """Router-wide guard: routes name their tenant via organization_slug (query or JSON body)."""
    slug = request.query_params.get("organization_slug")
    is_json = request.headers.get("content-type", "").startswith("application/json")
    if slug is None and is_json and request.method in {"POST", "PUT", "PATCH"}:
        try:
            body = await request.json()
        except ValueError:
            body = None
        if isinstance(body, dict):
            slug = body.get("organization_slug")
    if slug is not None:
        await require_org_by_slug(db, user, str(slug))
