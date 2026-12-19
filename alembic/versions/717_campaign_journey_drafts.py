"""Add immutable preview-only journey configuration revisions."""

import sqlalchemy as sa

from alembic import op

revision = "717_campaign_journey_drafts"
down_revision = "716_campaign_command_receipts"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "campaign_journey_draft_revisions",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("code", sa.Text(), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("definition", sa.JSON(), nullable=False),
        sa.Column("command_id", sa.Uuid(), nullable=False),
        sa.Column("actor", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint(
            "tenant_id", "code", "revision", name="uq_journey_draft_revision"
        ),
        sa.UniqueConstraint("tenant_id", "command_id", name="uq_journey_draft_command"),
        sa.CheckConstraint("revision > 0", name="ck_journey_draft_revision_positive"),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name="fk_journey_draft_tenant"
        ),
    )
    op.execute("""
        CREATE FUNCTION reject_journey_draft_mutation() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION 'Journey draft revisions are immutable';
        END;
        $$
    """)
    op.execute("""
        CREATE TRIGGER journey_draft_immutable
        BEFORE UPDATE OR DELETE ON campaign_journey_draft_revisions
        FOR EACH ROW EXECUTE FUNCTION reject_journey_draft_mutation()
    """)


def downgrade() -> None:
    op.drop_table("campaign_journey_draft_revisions")
    op.execute("DROP FUNCTION reject_journey_draft_mutation()")
