"""Persist committed campaign command outcomes for staff retries."""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "715_campaign_command_receipts"
down_revision = "714_ncc_filing_profiles"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "campaign_command_receipts",
        sa.Column("actor_id", sa.String(120), primary_key=True),
        sa.Column("request_key", sa.String(120), primary_key=True),
        sa.Column("fingerprint", sa.String(64), nullable=False),
        sa.Column("result", sa.JSON(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("campaign_command_receipts")
