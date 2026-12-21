"""De-duplicate FinOps seed rows and enforce uniqueness per organization.

Concurrent first loads could insert the demo seed rows several times, which broke
lifecycle actions with "Multiple rows were found". This keeps the most recently
updated copy of each row and makes the lookup indexes unique.

Revision ID: finops_20261222_0300
Revises: finops_20260506_1601
Create Date: 2026-12-22 03:00:00
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "finops_20261222_0300"
down_revision: Union[str, None] = "finops_20260506_1601"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


_UNIQUE_KEYS = (
    ("finops_recommendation_actions", "ix_finops_action_rec_org", ["recommendation_id", "organization_slug"]),
    ("finops_ingestion_sources", "ix_finops_source_org_type", ["organization_slug", "source_type"]),
)


def _dedupe(table: str, partition_cols: list[str], order_by: str) -> None:
    cols = ", ".join(partition_cols)
    op.execute(
        f"""
        DELETE FROM {table} WHERE id IN (
            SELECT id FROM (
                SELECT id, ROW_NUMBER() OVER (PARTITION BY {cols} ORDER BY {order_by}) AS rn
                FROM {table}
            ) ranked WHERE rn > 1
        )
        """
    )


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    tables = set(inspector.get_table_names())

    for table, index_name, cols in _UNIQUE_KEYS:
        if table not in tables:
            continue
        _dedupe(table, cols, "updated_at DESC NULLS LAST, created_at DESC NULLS LAST, id")
        existing = {idx["name"] for idx in inspector.get_indexes(table)}
        if index_name in existing:
            op.drop_index(index_name, table_name=table)
        op.create_index(index_name, table, cols, unique=True)

    if "finops_anomaly_events" in tables:
        _dedupe(
            "finops_anomaly_events",
            ["organization_slug", "anomaly_type", "status", "metric_name", "observed_value"],
            "detected_at, id",
        )


def downgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    tables = set(inspector.get_table_names())
    for table, index_name, cols in _UNIQUE_KEYS:
        if table not in tables:
            continue
        op.drop_index(index_name, table_name=table)
        op.create_index(index_name, table, cols, unique=False)
