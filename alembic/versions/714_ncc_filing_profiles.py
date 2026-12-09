"""Persist uploaded NCC filing profiles and publication evidence."""

from __future__ import annotations

from uuid import uuid4

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "714_ncc_filing_profiles"
down_revision = "713_customer_region_nas_membership"
branch_labels = None
depends_on = None

_PERMISSION = "reports:ncc:mapping:write"


def _protect_tenant_table(table: str) -> None:
    op.execute(f"ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE public.{table} FORCE ROW LEVEL SECURITY")
    op.execute(f"""
        CREATE POLICY {table}_tenant_isolation ON public.{table}
        USING (tenant_id = public.app_current_tenant_id())
        WITH CHECK (tenant_id = public.app_current_tenant_id())
        """)
    op.execute(f"REVOKE ALL ON public.{table} FROM PUBLIC, app_user, platform_api")
    op.execute(
        f"GRANT SELECT, INSERT, UPDATE ON public.{table} TO app_user, platform_api"
    )


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("SET LOCAL statement_timeout = '30s'")
    op.create_table(
        "ncc_filing_profile_versions",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("profile", postgresql.JSONB(), nullable=False),
        sa.Column("mapping", postgresql.JSONB(), nullable=False),
        sa.Column("dictionary_workbook", sa.LargeBinary(), nullable=False),
        sa.Column("validated_template", sa.LargeBinary(), nullable=False),
        sa.Column("created_by", sa.String(320), nullable=False),
        sa.Column("command_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("effective_week", sa.Date()),
        sa.Column("published_at", sa.DateTime(timezone=True)),
        sa.Column("published_by", sa.String(320)),
        sa.Column("preview_week", sa.Date()),
        sa.Column("preview_sha256", sa.String(64)),
        sa.UniqueConstraint(
            "tenant_id", "effective_week", name="uq_ncc_filing_profile_week"
        ),
        sa.UniqueConstraint(
            "tenant_id", "command_id", name="uq_ncc_filing_profile_command"
        ),
        sa.CheckConstraint("revision > 0", name="ck_ncc_filing_profile_revision"),
        sa.CheckConstraint(
            "(effective_week IS NULL AND published_at IS NULL AND published_by IS NULL "
            "AND preview_week IS NULL AND preview_sha256 IS NULL) OR "
            "(effective_week IS NOT NULL AND published_at IS NOT NULL AND published_by IS NOT NULL "
            "AND preview_week IS NOT NULL AND preview_sha256 IS NOT NULL)",
            name="ck_ncc_filing_profile_publication",
        ),
    )
    op.create_table(
        "ncc_filing_ticket_reviews",
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("ticket_id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.ForeignKeyConstraint(
            ["ticket_id"], ["public.support_tickets.id"], name="fk_ncc_review_ticket"
        ),
        sa.Column("facts", postgresql.JSONB(), nullable=False),
        sa.Column("verified_by", sa.String(320), nullable=False),
        sa.Column("verified_at", sa.DateTime(timezone=True), nullable=False),
    )
    # The squashed baseline builds ORM metadata before the hosted tenants table exists.
    # Add these named constraints explicitly for both upgrade paths.
    for table in ("ncc_filing_profile_versions", "ncc_filing_ticket_reviews"):
        op.create_foreign_key(
            f"fk_{table}_tenant",
            table,
            "tenants",
            ["tenant_id"],
            ["id"],
            source_schema="public",
            referent_schema="public",
        )
        _protect_tenant_table(table)
    op.add_column(
        "ncc_weekly_report_runs",
        sa.Column("filing_profile_id", postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.create_foreign_key(
        "fk_ncc_run_filing_profile",
        "ncc_weekly_report_runs",
        "ncc_filing_profile_versions",
        ["filing_profile_id"],
        ["id"],
    )
    op.get_bind().execute(
        sa.text(
            "INSERT INTO permissions (id, key, description, is_active, is_ui_assignable, created_at, updated_at) "
            "VALUES (:id, :key, :description, true, true, now(), now()) ON CONFLICT (key) DO NOTHING"
        ),
        {
            "id": uuid4(),
            "key": _PERMISSION,
            "description": "Manage and publish NCC filing mappings",
        },
    )


def downgrade() -> None:
    raise RuntimeError(
        "NCC filing profile versions and publication evidence must be preserved."
    )
