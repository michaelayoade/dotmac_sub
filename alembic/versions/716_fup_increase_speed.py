"""Expand the existing FUP rule and runtime tables for increases.

All new fields are nullable. No row backfill or new table is needed. The
nullable inline foreign key lets PostgreSQL skip validating old state rows.
Budget 5s to acquire locks and 30s per statement. Retry the whole revision
after contention clears. Verify the revision, enum and nullable columns before
enabling new rules. Disable boosts, let enforcement restore the lines and
delete the rules before downgrading. PostgreSQL retains the unused enum label.
"""

from alembic import op

revision = "716_fup_increase_speed"
down_revision = "715_bulk_history_query_indexes"
branch_labels = None
depends_on = None


def _limit_ddl() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("SET LOCAL statement_timeout = '30s'")


def upgrade() -> None:
    _limit_ddl()
    # Fresh installs already include these fields via revision 001 create_all.
    # Only the upgraded application uses the label, after this transaction commits.
    op.execute("ALTER TYPE fupaction ADD VALUE IF NOT EXISTS 'increase_speed'")
    op.execute(
        "ALTER TABLE fup_rules ADD COLUMN IF NOT EXISTS speed_increase_percent double precision"
    )
    op.execute(
        """
        ALTER TABLE fup_states
            ADD COLUMN IF NOT EXISTS boost_rule_id uuid REFERENCES fup_rules(id) ON DELETE SET NULL,
            ADD COLUMN IF NOT EXISTS boost_percent double precision,
            ADD COLUMN IF NOT EXISTS boost_direction fupdirection,
            ADD COLUMN IF NOT EXISTS boost_until timestamptz
        """
    )


def downgrade() -> None:
    _limit_ddl()
    op.execute(
        """
        DO $$ BEGIN
            IF EXISTS (
                SELECT 1 FROM fup_rules
                WHERE action::text = 'increase_speed' OR speed_increase_percent IS NOT NULL
            ) OR EXISTS (
                SELECT 1 FROM fup_states
                WHERE boost_rule_id IS NOT NULL OR boost_percent IS NOT NULL
                   OR boost_direction IS NOT NULL OR boost_until IS NOT NULL
            ) THEN
                RAISE EXCEPTION 'Remove speed increases and restore affected lines before downgrade';
            END IF;
        END $$
        """
    )
    op.execute(
        """
        ALTER TABLE fup_states
            DROP COLUMN boost_until,
            DROP COLUMN boost_direction,
            DROP COLUMN boost_percent,
            DROP COLUMN boost_rule_id
        """
    )
    op.execute("ALTER TABLE fup_rules DROP COLUMN speed_increase_percent")
