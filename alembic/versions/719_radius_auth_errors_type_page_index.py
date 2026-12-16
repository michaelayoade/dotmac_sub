"""Index filtered RADIUS error pages by type, timestamp, and stable ID."""

from __future__ import annotations

from alembic import op

revision = "719_radius_auth_errors_type_page_index"
down_revision = "718_radius_active_sessions_start_lookup_index"
branch_labels = None
depends_on = None

_INDEX = "ix_radius_auth_errors_type_occurred_id"


def upgrade() -> None:
    if op.get_bind().dialect.name == "postgresql":
        with op.get_context().autocommit_block():
            op.execute(
                f"CREATE INDEX CONCURRENTLY IF NOT EXISTS {_INDEX} "
                "ON radius_auth_errors (error_type, occurred_at, id)"
            )
    else:
        op.execute(
            f"CREATE INDEX IF NOT EXISTS {_INDEX} "
            "ON radius_auth_errors (error_type, occurred_at, id)"
        )


def downgrade() -> None:
    if op.get_bind().dialect.name == "postgresql":
        with op.get_context().autocommit_block():
            op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {_INDEX}")
    else:
        op.execute(f"DROP INDEX IF EXISTS {_INDEX}")
