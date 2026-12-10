"""Explicit canonical staff evidence for resolution workflow test inputs."""

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.system_user import SystemUser
from app.services.owner_commands import owner_command_active


def resolution_staff_id(db: Session) -> UUID:
    staff = db.scalar(
        select(SystemUser).where(SystemUser.email == "resolution-agent@example.test")
    )
    if staff is None:
        staff = SystemUser(
            first_name="Resolution",
            last_name="Agent",
            email="resolution-agent@example.test",
        )
        db.add(staff)
        db.flush()
    identity = staff.id
    if not owner_command_active(db):
        db.commit()
    return identity
