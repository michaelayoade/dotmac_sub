"""Authoritative POP/BTS site to NAS assignment and read projection."""

from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.models.audit import AuditActorType
from app.models.catalog import NasDevice, Subscription
from app.models.network_monitoring import PopSite
from app.services.audit_adapter import AuditActor, stage_audit_event
from app.services.audit_helpers import resolve_actor_label_from_db
from app.services.domain_errors import DomainError
from app.services.events import emit_event
from app.services.events.types import EventType
from app.services.owner_commands import (
    CommandContext,
    OwnerCommandDefinition,
    execute_owner_command,
)

WRITE_SCOPE = "network:pop:write"
_SAVE_LINKS = OwnerCommandDefinition(
    owner="network.pop_site_nas_links",
    concern="POP site NAS assignment",
    name="save_pop_site_nas_links",
)


@dataclass(frozen=True, slots=True)
class SavePopSiteNasLinksCommand:
    context: CommandContext
    site_id: UUID
    nas_ids: tuple[UUID, ...]
    expected_nas_ids: tuple[UUID, ...]
    actor_id: UUID


@dataclass(frozen=True, slots=True)
class PopSiteNasLinksOutcome:
    site_id: UUID
    linked_ids: tuple[UUID, ...]
    added_ids: tuple[UUID, ...]
    removed_ids: tuple[UUID, ...]


@dataclass(frozen=True, slots=True)
class PopSiteNasPage:
    devices: tuple[NasDevice, ...]
    page: int
    per_page: int
    total: int
    total_pages: int
    search: str


@dataclass(frozen=True, slots=True)
class PopSiteNasListQuery:
    site_id: UUID
    page: int = 1
    per_page: int = 5
    search: str = ""


def _error(suffix: str, message: str) -> DomainError:
    return DomainError(
        code=f"network.pop_site_nas_links.{suffix}",
        message=message,
        retryable=False,
    )


def linked_nas_devices(db: Session, *, site_id: UUID) -> tuple[NasDevice, ...]:
    return tuple(
        db.scalars(
            select(NasDevice)
            .where(NasDevice.pop_site_id == site_id)
            .order_by(NasDevice.name, NasDevice.id)
        ).all()
    )


def count_linked_services(db: Session, *, site_id: UUID) -> int:
    """Count services provisioned through NAS devices linked to this site."""
    return int(
        db.scalar(
            select(func.count(Subscription.id))
            .join(NasDevice, Subscription.provisioning_nas_device_id == NasDevice.id)
            .where(NasDevice.pop_site_id == site_id)
        )
        or 0
    )


def page_linked_nas_devices(
    db: Session, *, query: PopSiteNasListQuery
) -> PopSiteNasPage:
    if query.per_page not in (5, 10, 50, 100) or query.page < 1:
        raise ValueError("Unsupported NAS page or page size")
    search = query.search.strip()
    if len(search) > 120:
        raise ValueError("NAS search is too long")
    filters = [NasDevice.pop_site_id == query.site_id]
    if search:
        pattern = f"%{search}%"
        filters.append(
            or_(
                NasDevice.name.ilike(pattern),
                NasDevice.code.ilike(pattern),
                NasDevice.ip_address.ilike(pattern),
                NasDevice.management_ip.ilike(pattern),
            )
        )
    total = int(db.scalar(select(func.count(NasDevice.id)).where(*filters)) or 0)
    total_pages = max(1, (total + query.per_page - 1) // query.per_page)
    page = min(query.page, total_pages)
    devices = tuple(
        db.scalars(
            select(NasDevice)
            .where(*filters)
            .order_by(NasDevice.name, NasDevice.id)
            .offset((page - 1) * query.per_page)
            .limit(query.per_page)
        ).all()
    )
    return PopSiteNasPage(devices, page, query.per_page, total, total_pages, search)


def save_pop_site_nas_links(
    db: Session, command: SavePopSiteNasLinksCommand
) -> PopSiteNasLinksOutcome:
    """Replace this site's NAS set atomically, refusing stale or foreign links."""

    def operation() -> PopSiteNasLinksOutcome:
        if command.context.scope != WRITE_SCOPE:
            raise _error("invalid_scope", "POP site write permission is required.")
        actor_label = resolve_actor_label_from_db(
            db, str(command.actor_id), AuditActorType.user
        )
        if not actor_label:
            raise _error("invalid_actor", "The staff account could not be resolved.")
        site = db.scalar(
            select(PopSite).where(PopSite.id == command.site_id).with_for_update()
        )
        if site is None:
            raise _error("site_not_found", "POP/BTS site was not found.")
        requested = set(command.nas_ids)
        if len(requested) != len(command.nas_ids):
            raise _error("duplicate_nas", "Each NAS device may be selected once.")
        current = set(
            db.scalars(
                select(NasDevice.id).where(NasDevice.pop_site_id == site.id)
            ).all()
        )
        if current != set(command.expected_nas_ids):
            raise _error(
                "stale_links", "NAS links changed. Reload the edit page and try again."
            )
        affected = sorted(current | requested)
        devices = (
            list(
                db.scalars(
                    select(NasDevice)
                    .where(NasDevice.id.in_(affected))
                    .order_by(NasDevice.id)
                    .with_for_update()
                ).all()
            )
            if affected
            else []
        )
        by_id = {device.id: device for device in devices}
        locked_current = set(
            db.scalars(
                select(NasDevice.id).where(NasDevice.pop_site_id == site.id)
            ).all()
        )
        if locked_current != current:
            raise _error(
                "stale_links", "NAS links changed. Reload the edit page and try again."
            )
        if requested - by_id.keys():
            raise _error("nas_not_found", "A selected NAS device was not found.")
        if any(
            by_id[nas_id].pop_site_id not in (None, site.id) for nas_id in requested
        ):
            raise _error(
                "nas_at_other_site",
                "A selected NAS belongs to another site. Remove it there first.",
            )
        added = tuple(sorted(requested - current))
        removed = tuple(sorted(current - requested))
        for nas_id in added:
            by_id[nas_id].pop_site_id = site.id
        for nas_id in removed:
            by_id[nas_id].pop_site_id = None
        if added or removed:
            db.flush()
            for nas_id in (*added, *removed):
                emit_event(
                    db,
                    EventType.nas_device_updated,
                    {
                        "device_id": str(nas_id),
                        "name": by_id[nas_id].name,
                        "pop_site_id": str(site.id) if nas_id in added else None,
                        "command_id": str(command.context.command_id),
                    },
                    actor=command.context.actor,
                )
            stage_audit_event(
                db,
                action="update_nas_links",
                entity_type="pop_site",
                entity_id=str(site.id),
                actor=AuditActor.user(str(command.actor_id), label=actor_label),
                metadata={
                    "added_nas_ids": [str(value) for value in added],
                    "removed_nas_ids": [str(value) for value in removed],
                },
            )
        return PopSiteNasLinksOutcome(site.id, tuple(sorted(requested)), added, removed)

    return execute_owner_command(
        db, definition=_SAVE_LINKS, context=command.context, operation=operation
    )
