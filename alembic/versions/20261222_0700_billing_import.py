"""Add imported billing data tables.

Revision ID: billing_20261222_0700
Revises: auth_20261222_0500
Create Date: 2026-12-22 07:00:00
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "billing_20261222_0700"
down_revision: Union[str, None] = "auth_20261222_0500"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    tables = set(sa.inspect(op.get_bind()).get_table_names())

    if "finops_billing_imports" not in tables:
        op.create_table(
            "finops_billing_imports",
            sa.Column("id", sa.String(length=36), primary_key=True),
            sa.Column("organization_slug", sa.String(length=80), nullable=False),
            sa.Column("source_type", sa.String(length=32), nullable=False),
            sa.Column("detected_format", sa.String(length=16), nullable=False),
            sa.Column("source_name", sa.String(length=500), nullable=False),
            sa.Column("status", sa.String(length=16), nullable=False),
            sa.Column("rows_read", sa.Integer(), nullable=False),
            sa.Column("rows_skipped", sa.Integer(), nullable=False),
            sa.Column("period_start", sa.Date(), nullable=True),
            sa.Column("period_end", sa.Date(), nullable=True),
            sa.Column("currency", sa.String(length=8), nullable=False),
            sa.Column("total_billed_cost", sa.Numeric(18, 4), nullable=False),
            sa.Column("total_effective_cost", sa.Numeric(18, 4), nullable=False),
            sa.Column("details_json", sa.JSON(), nullable=False),
            sa.Column("error_message", sa.Text(), nullable=True),
            sa.Column("created_by", sa.String(length=36), nullable=True),
            sa.Column("created_at", sa.DateTime(), nullable=False),
        )
        op.create_index("ix_finops_billing_imports_organization_slug", "finops_billing_imports", ["organization_slug"])
        op.create_index("ix_billing_import_org_time", "finops_billing_imports", ["organization_slug", "created_at"])

    if "finops_billing_cost_daily" not in tables:
        op.create_table(
            "finops_billing_cost_daily",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column(
                "import_id",
                sa.String(length=36),
                sa.ForeignKey("finops_billing_imports.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("organization_slug", sa.String(length=80), nullable=False),
            sa.Column("charge_date", sa.Date(), nullable=False),
            sa.Column("billing_month", sa.String(length=7), nullable=False),
            sa.Column("provider", sa.String(length=16), nullable=False),
            sa.Column("billing_account_id", sa.String(length=64), nullable=False),
            sa.Column("sub_account_id", sa.String(length=64), nullable=False),
            sa.Column("sub_account_name", sa.String(length=200), nullable=False),
            sa.Column("service_name", sa.String(length=200), nullable=False),
            sa.Column("service_category", sa.String(length=64), nullable=False),
            sa.Column("region", sa.String(length=64), nullable=False),
            sa.Column("charge_category", sa.String(length=24), nullable=False),
            sa.Column("team", sa.String(length=120), nullable=False),
            sa.Column("currency", sa.String(length=8), nullable=False),
            sa.Column("billed_cost", sa.Numeric(18, 4), nullable=False),
            sa.Column("effective_cost", sa.Numeric(18, 4), nullable=False),
            sa.Column("list_cost", sa.Numeric(18, 4), nullable=False),
            sa.Column("row_count", sa.Integer(), nullable=False),
        )
        op.create_index("ix_finops_billing_cost_daily_import_id", "finops_billing_cost_daily", ["import_id"])
        op.create_index("ix_billing_daily_org_month", "finops_billing_cost_daily", ["organization_slug", "billing_month"])
        op.create_index("ix_billing_daily_org_date", "finops_billing_cost_daily", ["organization_slug", "charge_date"])


def downgrade() -> None:
    op.drop_table("finops_billing_cost_daily")
    op.drop_table("finops_billing_imports")
