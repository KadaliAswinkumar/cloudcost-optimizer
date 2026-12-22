"""
Safe-fix actions: a planned change to one cloud resource with dry run, approval and rollback.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any, Dict, List, Optional

from sqlalchemy import JSON, DateTime, ForeignKey, Index, Numeric, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from src.core.database import Base

# ready = dry run passed, waiting for approval
ACTION_STATUSES = (
    "dry_run_failed", "ready", "approved", "executing", "succeeded", "failed",
    "rolling_back", "rolled_back", "rollback_failed", "cancelled",
)
ACTIVE_STATUSES = ("dry_run_failed", "ready", "approved", "executing", "succeeded", "rolling_back", "rollback_failed")


def _uuid_str() -> str:
    return str(uuid.uuid4())


class RemediationAction(Base):
    __tablename__ = "remediation_actions"
    __table_args__ = (
        Index("ix_remediation_actions_org_status", "organization_id", "status"),
        Index("ix_remediation_actions_resource", "organization_id", "resource_id"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    organization_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("organizations.id", ondelete="CASCADE"), index=True
    )
    connector_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("cloud_connectors.id", ondelete="CASCADE"), index=True
    )
    finding_id: Mapped[Optional[str]] = mapped_column(String(36), nullable=True, index=True)
    action_type: Mapped[str] = mapped_column(String(48), nullable=False)
    resource_id: Mapped[str] = mapped_column(String(128), nullable=False)
    resource_name: Mapped[Optional[str]] = mapped_column(String(256), nullable=True)
    region: Mapped[str] = mapped_column(String(32), nullable=False)
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    mode: Mapped[str] = mapped_column(String(16), nullable=False)  # aws | simulated
    status: Mapped[str] = mapped_column(String(24), nullable=False, index=True)
    estimated_monthly_savings: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False, default=0)
    plan_json: Mapped[Dict[str, Any]] = mapped_column(JSON, nullable=False)
    dry_run_json: Mapped[Optional[Dict[str, Any]]] = mapped_column(JSON, nullable=True)
    result_json: Mapped[Optional[Dict[str, Any]]] = mapped_column(JSON, nullable=True)
    rollback_json: Mapped[Optional[Dict[str, Any]]] = mapped_column(JSON, nullable=True)
    events_json: Mapped[List[Dict[str, Any]]] = mapped_column(JSON, nullable=False, default=list)
    error_message: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    requested_by: Mapped[str] = mapped_column(String(36), nullable=False)
    approved_by: Mapped[Optional[str]] = mapped_column(String(36), nullable=True)
    executed_by: Mapped[Optional[str]] = mapped_column(String(36), nullable=True)
    rolled_back_by: Mapped[Optional[str]] = mapped_column(String(36), nullable=True)
    approved_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    executed_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    rolled_back_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
