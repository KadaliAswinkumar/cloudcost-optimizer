"""Add safe-fix remediation actions.

Revision ID: remediation_20261222_1100
Revises: savings_20261222_0900
Create Date: 2026-12-22 11:00:00
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "remediation_20261222_1100"
down_revision: Union[str, None] = "savings_20261222_0900"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    if "remediation_actions" in set(sa.inspect(op.get_bind()).get_table_names()):
        return
    op.create_table(
        "remediation_actions",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("organization_id", sa.String(length=36), sa.ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False),
        sa.Column("connector_id", sa.String(length=36), sa.ForeignKey("cloud_connectors.id", ondelete="CASCADE"), nullable=False),
        sa.Column("finding_id", sa.String(length=36), nullable=True),
        sa.Column("action_type", sa.String(length=48), nullable=False),
        sa.Column("resource_id", sa.String(length=128), nullable=False),
        sa.Column("resource_name", sa.String(length=256), nullable=True),
        sa.Column("region", sa.String(length=32), nullable=False),
        sa.Column("title", sa.String(length=300), nullable=False),
        sa.Column("mode", sa.String(length=16), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("estimated_monthly_savings", sa.Numeric(14, 2), nullable=False),
        sa.Column("plan_json", sa.JSON(), nullable=False),
        sa.Column("dry_run_json", sa.JSON(), nullable=True),
        sa.Column("result_json", sa.JSON(), nullable=True),
        sa.Column("rollback_json", sa.JSON(), nullable=True),
        sa.Column("events_json", sa.JSON(), nullable=False),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("requested_by", sa.String(length=36), nullable=False),
        sa.Column("approved_by", sa.String(length=36), nullable=True),
        sa.Column("executed_by", sa.String(length=36), nullable=True),
        sa.Column("rolled_back_by", sa.String(length=36), nullable=True),
        sa.Column("approved_at", sa.DateTime(), nullable=True),
        sa.Column("executed_at", sa.DateTime(), nullable=True),
        sa.Column("rolled_back_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_remediation_actions_organization_id", "remediation_actions", ["organization_id"])
    op.create_index("ix_remediation_actions_connector_id", "remediation_actions", ["connector_id"])
    op.create_index("ix_remediation_actions_finding_id", "remediation_actions", ["finding_id"])
    op.create_index("ix_remediation_actions_status", "remediation_actions", ["status"])
    op.create_index("ix_remediation_actions_org_status", "remediation_actions", ["organization_id", "status"])
    op.create_index("ix_remediation_actions_resource", "remediation_actions", ["organization_id", "resource_id"])


def downgrade() -> None:
    op.drop_table("remediation_actions")
