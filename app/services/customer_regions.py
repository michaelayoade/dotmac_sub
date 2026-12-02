"""Customer region configuration and NAS membership resolver."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import case, func, literal, union_all
from sqlalchemy import select as db_select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload
from sqlalchemy.sql.selectable import CTE

from app.models.catalog import NasDevice, Subscription
from app.models.customer_region import CustomerRegion, customer_region_nas_devices
from app.models.network import OntAssignment
from app.models.subscriber import Address, Subscriber, SubscriberStatus
from app.services.domain_errors import DomainError
from app.services.events import emit_event
from app.services.events.types import EventType
from app.services.owner_commands import (
    CommandContext,
    OwnerCommandDefinition,
    execute_owner_command,
)

DEFAULT_REGION_COLOR = "#0ea5e9"
UNASSIGNED_REGION_FILTER = "unassigned"
WRITE_SCOPE = "gis:area:write"
_SAVE_REGION = OwnerCommandDefinition(
    owner="gis.customer_regions",
    concern="customer region configuration",
    name="save_customer_region",
)
_DISABLE_REGION = OwnerCommandDefinition(
    owner="gis.customer_regions",
    concern="customer region configuration",
    name="disable_customer_region",
)


class CustomerRegionError(DomainError):
    """Stable transport-neutral customer-region failure."""


def _error(suffix: str, message: str, **details: object) -> CustomerRegionError:
    return CustomerRegionError(
        code=f"gis.customer_regions.{suffix}",
        message=message,
        details=details,
    )


@dataclass(frozen=True, slots=True)
class RegionOption:
    id: UUID
    name: str
    color: str


@dataclass(frozen=True, slots=True)
class NasOption:
    id: UUID
    name: str


@dataclass(frozen=True, slots=True)
class RegionAssignment:
    id: UUID
    name: str
    color: str


@dataclass(frozen=True, slots=True)
class RegionCustomerContext:
    subscriber_id: UUID
    nas_device_ids: frozenset[UUID] = frozenset()


@dataclass(frozen=True, slots=True)
class SaveCustomerRegionCommand:
    context: CommandContext
    region_id: UUID | None
    name: str
    color: str
    nas_device_ids: tuple[UUID, ...]
    notes: str | None
    is_active: bool


@dataclass(frozen=True, slots=True)
class DisableCustomerRegionCommand:
    context: CommandContext
    region_id: UUID


@dataclass(frozen=True, slots=True)
class CustomerRegionOutcome:
    region_id: UUID
    name: str
    is_active: bool
    created: bool


@dataclass(frozen=True, slots=True)
class CustomerMapAddressObservation:
    address_id: UUID
    address_line1: str | None
    city: str | None
    latitude: float
    longitude: float
    first_name: str | None
    last_name: str | None
    subscriber_id: UUID
    pop_site_id: UUID | None
    customer_status: SubscriberStatus | None


def customer_map_address_observations(
    db: Session, *, limit: int
) -> list[CustomerMapAddressObservation]:
    """Load the bounded authoritative customer-location cohort for map views."""

    primary_address_id = (
        db_select(Address.id)
        .where(
            Address.subscriber_id == Subscriber.id,
            Address.latitude.isnot(None),
            Address.longitude.isnot(None),
        )
        .order_by(
            case((Address.is_primary.is_(True), 0), else_=1),
            Address.id.asc(),
        )
        .limit(1)
        .correlate(Subscriber)
        .scalar_subquery()
    )
    assigned_service_addresses = db_select(OntAssignment.service_address_id).where(
        OntAssignment.active.is_(True),
        OntAssignment.service_address_id.isnot(None),
    )
    rows = (
        db.query(
            Address.id,
            Address.address_line1,
            Address.city,
            Address.latitude,
            Address.longitude,
            Subscriber.first_name,
            Subscriber.last_name,
            Subscriber.id.label("subscriber_id"),
            Subscriber.pop_site_id,
            Subscriber.status.label("customer_status"),
        )
        .join(Subscriber, Address.subscriber_id == Subscriber.id)
        .filter(
            Address.id == primary_address_id,
            Address.id.in_(assigned_service_addresses),
            Address.latitude.isnot(None),
            Address.longitude.isnot(None),
            Subscriber.is_active.is_(True),
        )
        .order_by(Address.id)
        .limit(limit)
        .all()
    )
    return [
        CustomerMapAddressObservation(
            address_id=row.id,
            address_line1=row.address_line1,
            city=row.city,
            latitude=float(row.latitude),
            longitude=float(row.longitude),
            first_name=row.first_name,
            last_name=row.last_name,
            subscriber_id=row.subscriber_id,
            pop_site_id=row.pop_site_id,
            customer_status=row.customer_status,
        )
        for row in rows
    ]


def customer_map_subscriptions(
    db: Session, *, subscriber_ids: frozenset[UUID]
) -> list[Subscription]:
    """Load subscriptions used by the canonical customer-map observations."""

    if not subscriber_ids:
        return []
    return (
        db.query(Subscription)
        .filter(Subscription.subscriber_id.in_(subscriber_ids))
        .order_by(Subscription.id)
        .all()
    )


def list_regions(db: Session, *, include_inactive: bool = True) -> list[CustomerRegion]:
    query = (
        db.query(CustomerRegion)
        .options(selectinload(CustomerRegion.nas_devices))
        .order_by(CustomerRegion.name.asc())
    )
    if not include_inactive:
        query = query.filter(CustomerRegion.is_active.is_(True))
    return query.all()


def region_options(db: Session) -> list[RegionOption]:
    return [
        RegionOption(id=region.id, name=region.name, color=region.color)
        for region in list_regions(db, include_inactive=False)
    ]


def infrastructure_options(
    db: Session, *, nas_device_ids: tuple[UUID, ...] = ()
) -> list[NasOption]:
    """Resolve labels for selected NAS devices using the existing search input."""
    if not nas_device_ids:
        return []
    rows = (
        db.query(NasDevice.id, NasDevice.name)
        .filter(NasDevice.id.in_(nas_device_ids))
        .order_by(NasDevice.name)
        .all()
    )
    return [NasOption(id=row.id, name=row.name) for row in rows]


def _validate_region_input(*, name: str, color: str) -> tuple[str, str]:
    normalized_name = name.strip()
    if not normalized_name:
        raise _error("invalid_region", "Region name is required", field="name")
    normalized_color = color.strip().lower()
    if len(normalized_color) != 7 or not normalized_color.startswith("#"):
        raise _error(
            "invalid_region",
            "Region color must be a six-digit hex color",
            field="color",
        )
    try:
        int(normalized_color[1:], 16)
    except ValueError as exc:
        raise _error(
            "invalid_region",
            "Region color must be a six-digit hex color",
            field="color",
        ) from exc
    return normalized_name, normalized_color


def save_region(
    db: Session,
    command: SaveCustomerRegionCommand,
) -> CustomerRegionOutcome:
    """Create or update one region in the owner's atomic transaction."""

    def operation() -> CustomerRegionOutcome:
        values = _validate_region_input(name=command.name, color=command.color)
        requested_ids = frozenset(command.nas_device_ids)
        devices = (
            db.scalars(
                db_select(NasDevice)
                .where(NasDevice.id.in_(requested_ids))
                .order_by(NasDevice.name)
            ).all()
            if requested_ids
            else []
        )
        if len(devices) != len(requested_ids):
            raise _error(
                "invalid_region",
                "One or more selected NAS devices no longer exist",
                field="nas_device_ids",
            )
        created = command.region_id is None
        region: CustomerRegion | None
        if command.region_id is None:
            region = CustomerRegion()
        else:
            region = db.scalar(
                db_select(CustomerRegion)
                .where(CustomerRegion.id == command.region_id)
                .with_for_update()
            )
        if region is None:
            raise _error(
                "region_not_found",
                "Region not found",
                region_id=str(command.region_id),
            )
        region.name, region.color = values
        region.nas_devices = list(devices)
        region.notes = (
            command.notes.strip() if command.notes and command.notes.strip() else None
        )
        region.is_active = bool(command.is_active)
        if created:
            db.add(region)
        db.flush()
        emit_event(
            db,
            EventType.customer_region_changed,
            {
                "region_id": str(region.id),
                "change": "created" if created else "updated",
                "is_active": region.is_active,
                "command_id": str(command.context.command_id),
            },
            actor=command.context.actor,
        )
        return CustomerRegionOutcome(
            region_id=region.id,
            name=region.name,
            is_active=region.is_active,
            created=created,
        )

    try:
        return execute_owner_command(
            db,
            definition=_SAVE_REGION,
            context=command.context,
            operation=operation,
        )
    except IntegrityError as exc:
        raise _error(
            "duplicate_name",
            "A region with this name already exists. Choose a unique name.",
            field="name",
        ) from exc


def delete_region(
    db: Session, command: DisableCustomerRegionCommand
) -> CustomerRegionOutcome:
    """Disable a region while retaining its configuration and evidence."""

    def operation() -> CustomerRegionOutcome:
        region = db.scalar(
            db_select(CustomerRegion)
            .where(CustomerRegion.id == command.region_id)
            .with_for_update()
        )
        if region is None:
            raise _error(
                "region_not_found",
                "Region not found",
                region_id=str(command.region_id),
            )
        replayed = not region.is_active
        region.is_active = False
        db.flush()
        if not replayed:
            emit_event(
                db,
                EventType.customer_region_changed,
                {
                    "region_id": str(region.id),
                    "change": "disabled",
                    "is_active": False,
                    "command_id": str(command.context.command_id),
                },
                actor=command.context.actor,
            )
        return CustomerRegionOutcome(
            region_id=region.id,
            name=region.name,
            is_active=False,
            created=False,
        )

    return execute_owner_command(
        db,
        definition=_DISABLE_REGION,
        context=command.context,
        operation=operation,
    )


def get_region(db: Session, *, region_id: UUID) -> CustomerRegion | None:
    """Return one configured region for the read-only admin adapter."""

    return db.get(CustomerRegion, region_id)


def customer_region_assignment_cte() -> CTE:
    """Current membership, including one unassigned row for customers without a linked NAS."""
    memberships = (
        db_select(
            Subscription.subscriber_id.label("subscriber_id"),
            CustomerRegion.id.label("region_id"),
            CustomerRegion.name.label("region_name"),
            CustomerRegion.color.label("region_color"),
        )
        .join(
            customer_region_nas_devices,
            customer_region_nas_devices.c.nas_device_id
            == Subscription.provisioning_nas_device_id,
        )
        .join(
            CustomerRegion, CustomerRegion.id == customer_region_nas_devices.c.region_id
        )
        .where(CustomerRegion.is_active.is_(True))
        .distinct()
        .cte("region_memberships")
    )
    counts = (
        db_select(memberships.c.subscriber_id, func.count().label("region_count"))
        .group_by(memberships.c.subscriber_id)
        .cte("region_membership_counts")
    )
    assigned = db_select(
        memberships.c.subscriber_id,
        memberships.c.region_id,
        memberships.c.region_name,
        memberships.c.region_color,
        counts.c.region_count,
        literal(1).label("assignment_rank"),
    ).join(counts, counts.c.subscriber_id == memberships.c.subscriber_id)
    unassigned = db_select(
        Subscriber.id,
        literal(None, type_=CustomerRegion.id.type),
        literal(None, type_=CustomerRegion.name.type),
        literal(None, type_=CustomerRegion.color.type),
        literal(1),
        literal(1),
    ).where(
        ~db_select(memberships.c.subscriber_id)
        .where(memberships.c.subscriber_id == Subscriber.id)
        .exists()
    )
    return union_all(assigned, unassigned).cte("customer_region_assignments")


def customer_region_exists_clause(region_id: str | UUID | None):
    """Filter customers by membership in the requested region."""
    if not region_id:
        return None
    try:
        normalized_id = UUID(str(region_id))
    except ValueError as exc:
        raise ValueError("region_id must be a valid UUID") from exc
    assignments = customer_region_assignment_cte()
    return (
        db_select(assignments.c.subscriber_id)
        .where(
            assignments.c.subscriber_id == Subscriber.id,
            assignments.c.region_id == normalized_id,
        )
        .exists()
    )


def customer_region_filter_clause(region_id: str | UUID | None):
    if not region_id:
        return None
    assignments = customer_region_assignment_cte()
    if str(region_id).strip().lower() == UNASSIGNED_REGION_FILTER:
        return (
            db_select(assignments.c.subscriber_id)
            .where(
                assignments.c.subscriber_id == Subscriber.id,
                assignments.c.region_id.is_(None),
            )
            .exists()
        )
    return customer_region_exists_clause(region_id)


def resolve_regions(
    regions: Iterable[CustomerRegion], *, nas_device_ids: frozenset[UUID]
) -> tuple[RegionAssignment, ...]:
    """Return every active region linked to a subscription's configured NAS."""
    return tuple(
        RegionAssignment(id=region.id, name=region.name, color=region.color)
        for region in sorted(
            regions, key=lambda value: (value.name.casefold(), str(value.id))
        )
        if region.is_active
        and any(device.id in nas_device_ids for device in region.nas_devices)
    )


def assign_regions(
    db: Session, contexts: Iterable[RegionCustomerContext]
) -> dict[UUID, tuple[RegionAssignment, ...]]:
    regions = list_regions(db, include_inactive=False)
    return {
        context.subscriber_id: assignments
        for context in contexts
        if (
            assignments := resolve_regions(
                regions, nas_device_ids=context.nas_device_ids
            )
        )
    }
