"""Record reviewed release of reversed service-extension time credit.

Revision ID: 714_extension_credit_release
Revises: 713_customer_region_nas_membership
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "714_extension_credit_release"
down_revision: str = "713_customer_region_nas_membership"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("SET LOCAL statement_timeout = '30s'")
    op.create_table(
        "service_extension_time_credit_releases",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("extension_entry_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("reversal_entry_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("reviewed_by", sa.String(length=64), nullable=False),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("supporting_ref", sa.String(length=200), nullable=False),
        sa.Column("review_fingerprint_sha256", sa.String(length=64), nullable=False),
        sa.Column("idempotency_key_sha256", sa.String(length=64), nullable=False),
        sa.Column("command_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("correlation_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["extension_entry_id"],
            ["service_extension_entries.id"],
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["reversal_entry_id"],
            ["service_extension_reversal_entries.id"],
            ondelete="RESTRICT",
        ),
        sa.UniqueConstraint(
            "extension_entry_id", name="uq_service_extension_time_credit_release_entry"
        ),
    )


def downgrade() -> None:
    if op.get_bind().scalar(
        sa.text("SELECT EXISTS (SELECT 1 FROM service_extension_time_credit_releases)")
    ):
        raise RuntimeError(
            "Review recorded time-credit releases before removing their table."
        )
    op.drop_table("service_extension_time_credit_releases")
