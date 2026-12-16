"""Index actor-scoped bulk history and confirmed delivery evidence without blocking writes."""

from dataclasses import dataclass

import sqlalchemy as sa

from alembic import op

revision = "715_bulk_history_query_indexes"
down_revision = "714_ncc_filing_profiles"
branch_labels = None
depends_on = None


@dataclass(frozen=True)
class HistoryIndex:
    name: str
    table: str
    columns: tuple[str, ...]


INDEXES = (
    HistoryIndex(
        "ix_system_jobs_bulk_history_scope",
        "system_jobs",
        ("job_type", "owner_actor_id"),
    ),
    HistoryIndex(
        "ix_notification_deliveries_history_lookup",
        "notification_deliveries",
        ("notification_id", "status", "is_active", "occurred_at"),
    ),
)


def _ensure_job_ledger() -> None:
    """Expand only when this previously unregistered legacy table is absent."""
    bind = op.get_bind()
    if sa.inspect(bind).has_table("system_jobs"):
        return
    op.create_table(
        "system_jobs",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("job_type", sa.String(80), nullable=False),
        sa.Column("job_id", sa.String(120), nullable=False),
        sa.Column("status", sa.String(40), nullable=False),
        sa.Column("module", sa.String(120)),
        sa.Column("owner_actor_id", sa.String(120)),
        sa.Column("owner_email", sa.String(255)),
        sa.Column("progress_percent", sa.Integer()),
        sa.Column("error", sa.Text()),
        sa.Column("queued_at", sa.DateTime(timezone=True)),
        sa.Column("started_at", sa.DateTime(timezone=True)),
        sa.Column("completed_at", sa.DateTime(timezone=True)),
        sa.Column("payload_json", sa.JSON()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("job_type", "job_id", name="uq_system_jobs_type_job_id"),
    )
    for column in ("job_type", "status", "owner_actor_id", "owner_email"):
        op.create_index("ix_system_jobs_" + column, "system_jobs", [column])


def upgrade() -> None:
    _ensure_job_ledger()
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        for index in INDEXES:
            op.create_index(index.name, index.table, list(index.columns))
        return
    with op.get_context().autocommit_block():
        op.execute("SET lock_timeout = '60s'")
        op.execute("SET statement_timeout = '15min'")
        try:
            for index in INDEXES:
                existing = next(
                    (
                        item
                        for item in sa.inspect(bind).get_indexes(index.table)
                        if item["name"] == index.name
                    ),
                    None,
                )
                if existing is not None:
                    valid = bind.scalar(
                        sa.text(
                            "SELECT indisvalid AND indisready FROM pg_index WHERE indexrelid=to_regclass(:name)"
                        ),
                        {"name": "public." + index.name},
                    )
                    if (
                        tuple(existing["column_names"]) != index.columns
                        or existing["unique"]
                        or existing.get("dialect_options", {}).get("postgresql_where")
                        or not valid
                    ):
                        raise RuntimeError(
                            "History index is invalid or has an unexpected shape; follow BULK_HISTORY_QUERY_RECOVERY.md"
                        )
                    continue
                op.create_index(
                    index.name,
                    index.table,
                    list(index.columns),
                    postgresql_concurrently=True,
                )
        finally:
            op.execute("RESET statement_timeout")
            op.execute("RESET lock_timeout")


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        with op.get_context().autocommit_block():
            for index in reversed(INDEXES):
                op.drop_index(
                    index.name, table_name=index.table, postgresql_concurrently=True
                )
    else:
        for index in reversed(INDEXES):
            op.drop_index(index.name, table_name=index.table)
