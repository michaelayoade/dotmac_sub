"""Add immutable per-cycle ticket resolution evidence; retain historical closures."""

import sqlalchemy as sa

from alembic import op

revision = "715_ticket_resolution_notes"
down_revision = "714_ncc_filing_profiles"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "support_tickets",
        sa.Column("resolution_cycle", sa.Integer(), nullable=False, server_default="0"),
    )
    op.create_table(
        "ticket_resolution_notes",
        sa.Column("id", sa.UUID(), primary_key=True),
        sa.Column(
            "ticket_id",
            sa.UUID(),
            sa.ForeignKey("support_tickets.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("cycle", sa.Integer(), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column(
            "author_principal_id",
            sa.UUID(),
            sa.ForeignKey("system_users.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("author_name", sa.String(255), nullable=False),
        sa.Column("command_id", sa.UUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "length(trim(body)) > 0", name="ck_ticket_resolution_note_body"
        ),
        sa.CheckConstraint("cycle >= 0", name="ck_ticket_resolution_note_cycle"),
        sa.UniqueConstraint(
            "ticket_id", "command_id", name="uq_ticket_resolution_note_command"
        ),
    )
    op.create_index(
        "ix_ticket_resolution_note_ticket_cycle",
        "ticket_resolution_notes",
        ["ticket_id", "cycle"],
    )
    op.add_column(
        "support_resolution_requests",
        sa.Column("resolution_note_id", sa.UUID(), nullable=True),
    )
    op.create_foreign_key(
        "fk_support_resolution_request_note",
        "support_resolution_requests",
        "ticket_resolution_notes",
        ["resolution_note_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.execute("""
        CREATE FUNCTION refuse_ticket_resolution_note_mutation() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN RAISE EXCEPTION 'Ticket resolution evidence is immutable'; END $$;
        CREATE TRIGGER ticket_resolution_note_immutable BEFORE UPDATE OR DELETE ON ticket_resolution_notes
        FOR EACH ROW EXECUTE FUNCTION refuse_ticket_resolution_note_mutation();
    """)


def downgrade() -> None:
    op.execute("""DO $$ BEGIN IF EXISTS (SELECT 1 FROM ticket_resolution_notes) THEN
        RAISE EXCEPTION 'Preserve resolution evidence; use a forward fix'; END IF; END $$""")
    op.execute(
        "DROP TRIGGER ticket_resolution_note_immutable ON ticket_resolution_notes"
    )
    op.execute("DROP FUNCTION refuse_ticket_resolution_note_mutation()")
    op.drop_constraint(
        "fk_support_resolution_request_note",
        "support_resolution_requests",
        type_="foreignkey",
    )
    op.drop_column("support_resolution_requests", "resolution_note_id")
    op.drop_table("ticket_resolution_notes")
    op.drop_column("support_tickets", "resolution_cycle")
