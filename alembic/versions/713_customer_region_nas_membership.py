"""Use manually linked NAS devices for customer region membership.

The old geometry columns remain nullable for rollback evidence; application
code no longer reads or writes them. Existing single NAS links are copied.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "713_customer_region_nas_membership"
down_revision = "712_outage_connectivity_session_indexes"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("SET LOCAL statement_timeout = '30s'")
    op.create_table(
        "customer_region_nas_devices",
        sa.Column("region_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("nas_device_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["region_id"], ["customer_regions.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["nas_device_id"], ["nas_devices.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("region_id", "nas_device_id"),
    )
    op.create_index(
        "ix_customer_region_nas_devices_nas",
        "customer_region_nas_devices",
        ["nas_device_id"],
    )
    op.execute(
        "INSERT INTO customer_region_nas_devices (region_id, nas_device_id) "
        "SELECT id, nas_device_id FROM customer_regions WHERE nas_device_id IS NOT NULL"
    )
    op.alter_column(
        "customer_regions", "latitude", existing_type=sa.Float(), nullable=True
    )
    op.alter_column(
        "customer_regions", "longitude", existing_type=sa.Float(), nullable=True
    )


def downgrade() -> None:
    # New region rows have no geometry. Keep their legacy fields nullable.
    op.drop_index(
        "ix_customer_region_nas_devices_nas", table_name="customer_region_nas_devices"
    )
    op.drop_table("customer_region_nas_devices")
