"""Persist committed campaign command outcomes for staff retries."""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "716_campaign_command_receipts"
down_revision = "715_bulk_history_query_indexes"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_index(
        "ix_campaign_recipients_notification",
        "campaign_recipients",
        ["notification_id"],
    )
    op.add_column(
        "communication_suppressions",
        sa.Column("review_version", sa.Integer(), nullable=False, server_default="0"),
    )
    op.create_table(
        "campaign_command_receipts",
        sa.Column("actor_id", sa.String(120), primary_key=True),
        sa.Column("request_key", sa.String(120), primary_key=True),
        sa.Column("fingerprint", sa.String(64), nullable=False),
        sa.Column("result", sa.JSON(), nullable=False),
    )


def downgrade() -> None:
    op.drop_index(
        "ix_campaign_recipients_notification", table_name="campaign_recipients"
    )
    op.drop_table("campaign_command_receipts")
    op.drop_column("communication_suppressions", "review_version")
