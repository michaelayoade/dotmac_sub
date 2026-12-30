"""Persist per-offer speed policy and last line reconciliation outcome."""

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "716_catalog_speed_schedule"
down_revision = "715_bulk_history_query_indexes"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "catalog_offers", sa.Column("speed_schedule", postgresql.JSONB(), nullable=True)
    )
    op.create_table(
        "speed_schedule_states",
        sa.Column(
            "subscription_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("subscriptions.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("fingerprint", sa.String(64), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("failures", sa.Integer(), nullable=False),
        sa.Column("retry_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index(
        "ix_speed_schedule_states_retry_at", "speed_schedule_states", ["retry_at"]
    )


def downgrade() -> None:
    op.drop_table("speed_schedule_states")
    op.drop_column("catalog_offers", "speed_schedule")
