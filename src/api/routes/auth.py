"""
Account signup, login and session lookup.
"""

from __future__ import annotations

import re
import secrets
from datetime import datetime
from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from src.api.deps import get_current_user, list_user_organizations
from src.core.database import get_db
from src.core.security import create_access_token, hash_password, verify_password
from src.models.auth import OrganizationMember, User
from src.models.infra_intelligence import Organization

router = APIRouter(prefix="/auth", tags=["Auth"])

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _normalize_email(v: object) -> str:
    email = str(v or "").strip().lower()
    if not _EMAIL_RE.match(email) or len(email) > 254:
        raise ValueError("Enter a valid email address")
    return email


class SignupRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    email: str
    password: str = Field(..., min_length=8, max_length=128)
    company: Optional[str] = Field(None, max_length=200)

    @field_validator("email", mode="before")
    @classmethod
    def normalize_email(cls, v: object) -> str:
        return _normalize_email(v)


class LoginRequest(BaseModel):
    email: str
    password: str = Field(..., min_length=1, max_length=128)

    @field_validator("email", mode="before")
    @classmethod
    def normalize_email(cls, v: object) -> str:
        return _normalize_email(v)


def _slugify(text: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return (slug or "org")[:60]


async def _unique_slug(db: AsyncSession, base: str) -> str:
    slug = base
    while (await db.execute(select(Organization.id).where(Organization.slug == slug))).first():
        slug = f"{base}-{secrets.token_hex(3)}"
    return slug


async def _session_payload(db: AsyncSession, user: User) -> Dict[str, Any]:
    orgs = await list_user_organizations(db, user)
    return {
        "access_token": create_access_token(user.id),
        "token_type": "bearer",
        "user": {"id": user.id, "email": user.email, "name": user.name},
        "organizations": [
            {"id": org.id, "name": org.name, "slug": org.slug, "role": role} for org, role in orgs
        ],
    }


@router.post("/signup", status_code=201)
async def signup(body: SignupRequest, db: AsyncSession = Depends(get_db)) -> Dict[str, Any]:
    if (await db.execute(select(User.id).where(User.email == body.email))).first():
        raise HTTPException(status_code=409, detail="An account with this email already exists.")

    user = User(email=body.email, name=body.name.strip(), password_hash=hash_password(body.password))
    org_name = (body.company or "").strip() or f"{user.name}'s workspace"
    org = Organization(name=org_name, slug=await _unique_slug(db, _slugify(body.company or body.email.split("@")[0])))
    db.add_all([user, org])
    try:
        await db.flush()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(status_code=409, detail="An account with this email already exists.") from None
    db.add(OrganizationMember(organization_id=org.id, user_id=user.id, role="owner"))
    user.last_login_at = datetime.utcnow()
    await db.flush()
    return await _session_payload(db, user)


@router.post("/login")
async def login(body: LoginRequest, db: AsyncSession = Depends(get_db)) -> Dict[str, Any]:
    user = (await db.execute(select(User).where(User.email == body.email))).scalar_one_or_none()
    if user is None or not verify_password(body.password, user.password_hash):
        raise HTTPException(status_code=401, detail="Incorrect email or password.")
    user.last_login_at = datetime.utcnow()
    await db.flush()
    return await _session_payload(db, user)


@router.get("/me")
async def me(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)) -> Dict[str, Any]:
    payload = await _session_payload(db, user)
    payload.pop("access_token")
    payload.pop("token_type")
    return payload
