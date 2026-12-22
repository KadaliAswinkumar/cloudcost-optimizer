"""Add savings scan leads and reports.

Revision ID: savings_20261222_0900
Revises: billing_20261222_0700
Create Date: 2026-12-22 09:00:00
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "savings_20261222_0900"
down_revision: Union[str, None] = "billing_20261222_0700"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    tables = set(sa.inspect(op.get_bind()).get_table_names())

    if "savings_leads" not in tables:
        op.create_table(
            "savings_leads",
            sa.Column("id", sa.String(length=36), primary_key=True),
            sa.Column("name", sa.String(length=120), nullable=False),
            sa.Column("email", sa.String(length=254), nullable=False),
            sa.Column("company", sa.String(length=200), nullable=False),
            sa.Column("phone", sa.String(length=32), nullable=True),
            sa.Column("monthly_spend_band", sa.String(length=32), nullable=False),
            sa.Column("clouds", sa.String(length=64), nullable=False),
            sa.Column("message", sa.Text(), nullable=True),
            sa.Column("status", sa.String(length=16), nullable=False),
            sa.Column("report_id", sa.String(length=36), nullable=True),
            sa.Column("notes", sa.Text(), nullable=True),
            sa.Column("ip_hash", sa.String(length=64), nullable=False),
            sa.Column("created_at", sa.DateTime(), nullable=False),
            sa.Column("updated_at", sa.DateTime(), nullable=False),
        )
        op.create_index("ix_savings_leads_email", "savings_leads", ["email"])
        op.create_index("ix_savings_leads_created", "savings_leads", ["created_at"])
        op.create_index("ix_savings_leads_ip_time", "savings_leads", ["ip_hash", "created_at"])

    if "savings_reports" not in tables:
        op.create_table(
            "savings_reports",
            sa.Column("id", sa.String(length=36), primary_key=True),
            sa.Column("token", sa.String(length=64), nullable=False),
            sa.Column("source", sa.String(length=24), nullable=False),
            sa.Column("organization_slug", sa.String(length=80), nullable=True),
            sa.Column("lead_id", sa.String(length=36), nullable=True),
            sa.Column("company", sa.String(length=200), nullable=True),
            sa.Column("currency", sa.String(length=8), nullable=False),
            sa.Column("monthly_spend", sa.Numeric(18, 2), nullable=False),
            sa.Column("monthly_savings", sa.Numeric(18, 2), nullable=False),
            sa.Column("payload_json", sa.JSON(), nullable=False),
            sa.Column("created_by", sa.String(length=36), nullable=True),
            sa.Column("created_at", sa.DateTime(), nullable=False),
        )
        op.create_index("ix_savings_reports_token", "savings_reports", ["token"], unique=True)
        op.create_index("ix_savings_reports_organization_slug", "savings_reports", ["organization_slug"])
        op.create_index("ix_savings_reports_lead_id", "savings_reports", ["lead_id"])


def downgrade() -> None:
    op.drop_table("savings_reports")
    op.drop_table("savings_leads")
