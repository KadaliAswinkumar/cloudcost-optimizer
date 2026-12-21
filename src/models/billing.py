"""
Imported customer billing data (FOCUS CSV, AWS CUR), stored as daily cost rollups.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Dict, Optional

from sqlalchemy import JSON, Date, DateTime, ForeignKey, Index, Integer, Numeric, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from src.core.database import Base


def _uuid_str() -> str:
    return str(uuid.uuid4())


class BillingImport(Base):
    __tablename__ = "finops_billing_imports"
    __table_args__ = (Index("ix_billing_import_org_time", "organization_slug", "created_at"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    organization_slug: Mapped[str] = mapped_column(String(80), nullable=False, index=True)
    source_type: Mapped[str] = mapped_column(String(32), nullable=False)  # csv_focus | aws_cur
    detected_format: Mapped[str] = mapped_column(String(16), nullable=False, default="unknown")
    source_name: Mapped[str] = mapped_column(String(500), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="completed")
    rows_read: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    rows_skipped: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    period_start: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    period_end: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    currency: Mapped[str] = mapped_column(String(8), nullable=False, default="USD")
    total_billed_cost: Mapped[Decimal] = mapped_column(Numeric(18, 4), nullable=False, default=0)
    total_effective_cost: Mapped[Decimal] = mapped_column(Numeric(18, 4), nullable=False, default=0)
    details_json: Mapped[Dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    error_message: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_by: Mapped[Optional[str]] = mapped_column(String(36), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class BillingCostDaily(Base):
    __tablename__ = "finops_billing_cost_daily"
    __table_args__ = (
        Index("ix_billing_daily_org_month", "organization_slug", "billing_month"),
        Index("ix_billing_daily_org_date", "organization_slug", "charge_date"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    import_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("finops_billing_imports.id", ondelete="CASCADE"), nullable=False, index=True
    )
    organization_slug: Mapped[str] = mapped_column(String(80), nullable=False)
    charge_date: Mapped[date] = mapped_column(Date, nullable=False)
    billing_month: Mapped[str] = mapped_column(String(7), nullable=False)
    provider: Mapped[str] = mapped_column(String(16), nullable=False)
    billing_account_id: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    sub_account_id: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    sub_account_name: Mapped[str] = mapped_column(String(200), nullable=False, default="")
    service_name: Mapped[str] = mapped_column(String(200), nullable=False, default="")
    service_category: Mapped[str] = mapped_column(String(64), nullable=False, default="Other")
    region: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    charge_category: Mapped[str] = mapped_column(String(24), nullable=False, default="Usage")
    team: Mapped[str] = mapped_column(String(120), nullable=False, default="")
    currency: Mapped[str] = mapped_column(String(8), nullable=False, default="USD")
    billed_cost: Mapped[Decimal] = mapped_column(Numeric(18, 4), nullable=False, default=0)
    effective_cost: Mapped[Decimal] = mapped_column(Numeric(18, 4), nullable=False, default=0)
    list_cost: Mapped[Decimal] = mapped_column(Numeric(18, 4), nullable=False, default=0)
    row_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
