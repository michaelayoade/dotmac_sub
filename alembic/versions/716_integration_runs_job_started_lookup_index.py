"""Index the bounded latest-run lookup for integration job table pages."""

from __future__ import annotations

from alembic import op

revision = "716_integration_runs_job_started_lookup_index"
down_revision = "715_customer_payment_table_lookup_index"
branch_labels = None
depends_on = None

_INDEX = "ix_integration_runs_job_started_id"
_COLUMNS = "job_id, started_at, id"


def upgrade() -> None:
    if op.get_bind().dialect.name == "postgresql":
        with op.get_context().autocommit_block():
            op.execute(
                f"CREATE INDEX CONCURRENTLY IF NOT EXISTS {_INDEX} "
                f"ON integration_runs ({_COLUMNS})"
            )
    else:
        op.execute(
            f"CREATE INDEX IF NOT EXISTS {_INDEX} ON integration_runs ({_COLUMNS})"
        )


def downgrade() -> None:
    if op.get_bind().dialect.name == "postgresql":
        with op.get_context().autocommit_block():
            op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {_INDEX}")
    else:
        op.execute(f"DROP INDEX IF EXISTS {_INDEX}")
