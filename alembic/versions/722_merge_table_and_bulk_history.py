"""Join table standardization and bulk notification history migration lineages."""

revision = "722_merge_table_and_bulk_history"
down_revision = ("721_openvpn_client_store", "715_bulk_history_query_indexes")
branch_labels = None
depends_on = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
