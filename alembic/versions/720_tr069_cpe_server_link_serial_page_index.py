"""Index selected ACS server and CPE-link cohorts for device pages."""

from __future__ import annotations

from alembic import op

revision = "720_tr069_cpe_server_link_serial_page_index"
down_revision = "719_radius_auth_errors_type_page_index"
branch_labels = None
depends_on = None

_INDEX = "ix_tr069_cpe_devices_server_link_serial_id"


def upgrade() -> None:
    if op.get_bind().dialect.name == "postgresql":
        with op.get_context().autocommit_block():
            op.execute(
                f"CREATE INDEX CONCURRENTLY IF NOT EXISTS {_INDEX} "
                "ON tr069_cpe_devices (acs_server_id, cpe_device_id, serial_number, id)"
            )
    else:
        op.execute(
            f"CREATE INDEX IF NOT EXISTS {_INDEX} "
            "ON tr069_cpe_devices (acs_server_id, cpe_device_id, serial_number, id)"
        )


def downgrade() -> None:
    if op.get_bind().dialect.name == "postgresql":
        with op.get_context().autocommit_block():
            op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {_INDEX}")
    else:
        op.execute(f"DROP INDEX IF EXISTS {_INDEX}")
