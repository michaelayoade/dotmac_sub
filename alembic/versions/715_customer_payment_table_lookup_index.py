"""Index customer-scoped payment table reads without blocking writers."""

from __future__ import annotations

from alembic import op

revision = "715_customer_payment_table_lookup_index"
down_revision = "714_ncc_filing_profiles"
branch_labels = None
depends_on = None

_INDEX = "ix_payments_account_active_paid_created"
_COLUMNS = "account_id, is_active, paid_at, created_at"


def upgrade() -> None:
    if op.get_bind().dialect.name == "postgresql":
        with op.get_context().autocommit_block():
            op.execute(
                f"CREATE INDEX CONCURRENTLY IF NOT EXISTS {_INDEX} "
                f"ON payments ({_COLUMNS})"
            )
    else:
        op.execute(f"CREATE INDEX IF NOT EXISTS {_INDEX} ON payments ({_COLUMNS})")


def downgrade() -> None:
    if op.get_bind().dialect.name == "postgresql":
        with op.get_context().autocommit_block():
            op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {_INDEX}")
    else:
        op.execute(f"DROP INDEX IF EXISTS {_INDEX}")
