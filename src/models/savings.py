"""
Savings scan leads and generated savings reports.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any, Dict, Optional

from sqlalchemy import JSON, DateTime, Index, Numeric, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from src.core.database import Base


def _uuid_str() -> str:
    return str(uuid.uuid4())


class SavingsLead(Base):
    __tablename__ = "savings_leads"
    __table_args__ = (
        Index("ix_savings_leads_created", "created_at"),
        Index("ix_savings_leads_ip_time", "ip_hash", "created_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    email: Mapped[str] = mapped_column(String(254), nullable=False, index=True)
    company: Mapped[str] = mapped_column(String(200), nullable=False)
    phone: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    monthly_spend_band: Mapped[str] = mapped_column(String(32), nullable=False)
    clouds: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    message: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    # new | report_ready | contacted | qualified | won | lost
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="new")
    report_id: Mapped[Optional[str]] = mapped_column(String(36), nullable=True)
    notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    ip_hash: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class SavingsReport(Base):
    __tablename__ = "savings_reports"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    # Unguessable share token; anyone with the link can view the report.
    token: Mapped[str] = mapped_column(String(64), nullable=False, unique=True, index=True)
    source: Mapped[str] = mapped_column(String(24), nullable=False)  # lead_upload | org_billing | admin_upload
    organization_slug: Mapped[Optional[str]] = mapped_column(String(80), nullable=True, index=True)
    lead_id: Mapped[Optional[str]] = mapped_column(String(36), nullable=True, index=True)
    company: Mapped[Optional[str]] = mapped_column(String(200), nullable=True)
    currency: Mapped[str] = mapped_column(String(8), nullable=False, default="INR")
    monthly_spend: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False, default=0)
    monthly_savings: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False, default=0)
    payload_json: Mapped[Dict[str, Any]] = mapped_column(JSON, nullable=False)
    created_by: Mapped[Optional[str]] = mapped_column(String(36), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
