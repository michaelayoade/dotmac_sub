"""Index subscription-scoped session lookups for the outage connectivity list."""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "712_outage_connectivity_session_indexes"
down_revision: str | None = "711_repair_inbox_reply_window_index"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_INDEXES = (
    (
        "ix_radius_accounting_sessions_subscription_end",
        "radius_accounting_sessions",
        ("subscription_id", "session_end"),
    ),
    (
        "ix_radius_active_sessions_subscription_id",
        "radius_active_sessions",
        ("subscription_id",),
    ),
)


def _index_state(
    bind: sa.engine.Connection, name: str, table: str, columns: tuple[str, ...]
) -> tuple[bool, bool, bool, bool] | None:
    row = bind.execute(
        sa.text(
            """
            SELECT table_class.relname AS table_name,
                   access_method.amname AS access_method,
                   index_data.indisvalid AS valid,
                   index_data.indisready AS ready,
                   index_data.indislive AS live,
                   index_data.indisunique AS unique_index,
                   index_data.indnkeyatts AS key_count,
                   index_data.indnatts AS total_columns,
                   index_data.indexprs IS NULL AS no_expressions,
                   index_data.indpred IS NULL AS no_predicate,
                   ARRAY(
                       SELECT pg_get_indexdef(index_class.oid, position, true)
                       FROM generate_series(1, index_data.indnkeyatts) AS position
                   ) AS key_columns,
                   EXISTS (
                       SELECT 1 FROM pg_stat_progress_create_index
                       WHERE index_relid = index_class.oid
                   ) AS building
            FROM pg_class AS index_class
            JOIN pg_namespace AS namespace
              ON namespace.oid = index_class.relnamespace
            JOIN pg_index AS index_data
              ON index_data.indexrelid = index_class.oid
            JOIN pg_class AS table_class
              ON table_class.oid = index_data.indrelid
            JOIN pg_am AS access_method
              ON access_method.oid = index_class.relam
            WHERE namespace.nspname = 'public' AND index_class.relname = :name
            """
        ),
        {"name": name},
    ).one_or_none()
    if row is None:
        return None
    owned_shape = (
        row.table_name == table
        and row.access_method == "btree"
        and row.live
        and not row.unique_index
        and row.key_count == len(columns)
        and row.total_columns == len(columns)
        and row.no_expressions
        and row.no_predicate
        and tuple(row.key_columns) == columns
    )
    return owned_shape, bool(row.valid), bool(row.ready), bool(row.building)


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        for name, table, columns in _INDEXES:
            op.create_index(name, table, list(columns))
        return

    with op.get_context().autocommit_block():
        op.execute("SET lock_timeout = '60s'")
        op.execute("SET statement_timeout = '15min'")
        try:
            for name, table, columns in _INDEXES:
                state = _index_state(bind, name, table, columns)
                if state is not None:
                    owned_shape, valid, ready, building = state
                    if not owned_shape or building:
                        raise RuntimeError(f"public.{name} is not an idle owned index")
                    if valid and ready:
                        continue
                    op.execute(f"DROP INDEX CONCURRENTLY public.{name}")
                op.execute(
                    f"CREATE INDEX CONCURRENTLY {name} ON public.{table} "
                    f"({', '.join(columns)})"
                )
                if _index_state(bind, name, table, columns) != (
                    True,
                    True,
                    True,
                    False,
                ):
                    raise RuntimeError(f"public.{name} is not valid and ready")
        finally:
            op.execute("RESET statement_timeout")
            op.execute("RESET lock_timeout")


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        with op.get_context().autocommit_block():
            for name, _table, _columns in reversed(_INDEXES):
                op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS public.{name}")
    else:
        for name, table, _columns in reversed(_INDEXES):
            op.drop_index(name, table_name=table)
