"""Service helpers for admin system user listing/statistics."""

from __future__ import annotations

import logging
from datetime import datetime
from typing import NotRequired, TypedDict
from urllib.parse import urlencode
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.rbac import Permission, Role, SystemUserPermission, SystemUserRole
from app.models.subscriber import Subscriber, UserType
from app.models.system_user import SystemUser
from app.schemas.status_presentation import StatusTone
from app.services import staff_provisioning
from app.services import system_user_directory as directory
from app.services.domain_errors import DomainError
from app.services.dynamic_filters import (
    DEFAULT_OPERATORS_BY_TYPE,
    OPERATOR_LABELS,
)
from app.services.system_user_directory_policy import (
    USER_DOCTYPE as USER_DOCTYPE,
)
from app.services.system_user_directory_policy import (
    USER_FILTER_SPECS,
    USER_LIST_TYPE_OPTIONS,
    _pending_credential_expression,
    _pending_reseller_credential_expression,
)
from app.services.ui_contracts import Kpi, StateValue

logger = logging.getLogger(__name__)

USER_TYPE_OPTIONS = [("system_user", "System User")]
USER_TYPE_LABELS = {key: label for key, label in USER_LIST_TYPE_OPTIONS}


def customer_experience_user_options(db: Session) -> list[dict[str, str]]:
    """Return active users granted the canonical Customer Experience role."""

    normalized_role = func.replace(
        func.replace(func.lower(func.trim(Role.name)), "_", " "), "-", " "
    )
    rows = (
        db.query(SystemUser)
        .join(SystemUserRole, SystemUserRole.system_user_id == SystemUser.id)
        .join(Role, Role.id == SystemUserRole.role_id)
        .filter(
            SystemUser.is_active.is_(True),
            Role.is_active.is_(True),
            normalized_role == "customer experience",
        )
        .distinct()
        .order_by(SystemUser.first_name.asc(), SystemUser.last_name.asc())
        .all()
    )
    return [
        {
            "id": str(user.id),
            "name": (
                (user.display_name or "").strip()
                or f"{user.first_name} {user.last_name}".strip()
                or user.email
            ),
            "email": user.email or "",
        }
        for user in rows
    ]


def system_user_labels_by_id(
    db: Session, user_ids: set[UUID]
) -> dict[str, dict[str, str]]:
    """Resolve persisted staff ownership without applying picker eligibility.

    Historical records must keep rendering their recorded owner after that user
    becomes inactive or loses the Customer Experience role. Eligibility is a
    write-time concern; this read projection resolves every referenced native
    SystemUser and never invents a label for an unknown UUID.
    """

    outcome = staff_provisioning.resolve_staff_display_identities(
        db,
        query=staff_provisioning.StaffDisplayIdentityQuery(
            user_ids=frozenset(user_ids)
        ),
    )
    return {
        str(identity.user_id): {
            "id": str(identity.user_id),
            "name": identity.display_name,
            "email": identity.email,
        }
        for identity in outcome.identities
    }


def _labels_by_uuid(db: Session, model, label_attr: str, ids: set[str]) -> list[str]:
    values: list[UUID] = []
    for item in ids:
        try:
            values.append(UUID(str(item)))
        except (TypeError, ValueError):
            continue
    if not values:
        return []
    rows = db.execute(select(model).where(model.id.in_(values))).scalars().all()
    labels = [str(getattr(row, label_attr, row.id)) for row in rows]
    return sorted(labels)


def build_user_audit_snapshot(db: Session, user: SystemUser) -> dict[str, object]:
    role_ids = {
        str(role_id)
        for role_id in db.execute(
            select(SystemUserRole.role_id).where(
                SystemUserRole.system_user_id == user.id
            )
        ).scalars()
    }
    permission_ids = {
        str(permission_id)
        for permission_id in db.execute(
            select(SystemUserPermission.permission_id).where(
                SystemUserPermission.system_user_id == user.id
            )
        ).scalars()
    }
    return {
        "first_name": user.first_name,
        "last_name": user.last_name,
        "display_name": user.display_name,
        "email": user.email,
        "phone": user.phone,
        "is_active": user.is_active,
        "roles": _labels_by_uuid(db, Role, "name", role_ids),
        "direct_permissions": _labels_by_uuid(db, Permission, "key", permission_ids),
    }


def normalize_user_type(value: str | None) -> UserType:
    if value in USER_TYPE_LABELS:
        return UserType(value)
    return UserType.system_user


def user_type_label(value: UserType | str | None) -> str:
    if isinstance(value, UserType):
        key = value.value
    elif isinstance(value, str):
        key = value
    else:
        key = UserType.system_user.value
    return USER_TYPE_LABELS.get(key, "System User")


def _admin_role_id(db: Session) -> UUID | None:
    return db.scalar(
        select(Role.id)
        .where(func.lower(Role.name) == "admin")
        .where(Role.is_active.is_(True))
        .limit(1)
    )


def get_user_stats(db: Session) -> dict[str, int]:
    total = (db.scalar(select(func.count()).select_from(SystemUser)) or 0) + (
        db.scalar(
            select(func.count())
            .select_from(Subscriber)
            .where(Subscriber.user_type == UserType.reseller)
        )
        or 0
    )
    active = (
        db.scalar(
            select(func.count())
            .select_from(SystemUser)
            .where(SystemUser.is_active.is_(True))
        )
        or 0
    ) + (
        db.scalar(
            select(func.count())
            .select_from(Subscriber)
            .where(Subscriber.user_type == UserType.reseller)
            .where(Subscriber.is_active.is_(True))
        )
        or 0
    )

    admin_role_id = _admin_role_id(db)
    admins = 0
    if admin_role_id:
        admins = (
            db.scalar(
                select(func.count(func.distinct(SystemUserRole.system_user_id)))
                .select_from(SystemUserRole)
                .where(SystemUserRole.role_id == admin_role_id)
            )
            or 0
        )

    pending = (
        db.scalar(
            select(func.count())
            .select_from(SystemUser)
            .where(_pending_credential_expression())
        )
        or 0
    ) + (
        db.scalar(
            select(func.count())
            .select_from(Subscriber)
            .where(Subscriber.user_type == UserType.reseller)
            .where(_pending_reseller_credential_expression())
        )
        or 0
    )

    return {"total": total, "active": active, "admins": admins, "pending": pending}


def _users_cohort_url(*, status: str | None = None, role_id: UUID | None = None) -> str:
    """Drill-down to the user list filtered to exactly the cohort a KPI counts.

    The list route accepts ``status`` (active/inactive/pending) and ``role`` as
    real filters, so a headline total and the rows it summarises never diverge
    (KPI-parity rule).
    """
    params = {"status": status, "role": str(role_id) if role_id else None}
    query = urlencode({key: value for key, value in params.items() if value})
    return "/admin/system/users" + (f"?{query}" if query else "")


def build_user_kpis(db: Session) -> dict[str, Kpi]:
    """Headline user tiles as KPI contracts drilling into their exact cohort.

    Counts stay owned by :func:`get_user_stats` (also read by the system
    overview); this is a thin presentation projection over them. The admins
    cohort links to the admin role filter only when an admin role exists — its
    count is zero otherwise, so the base list is the honest fallback.
    """
    counts = get_user_stats(db)
    admin_role_id = _admin_role_id(db)
    return {
        "total": Kpi(
            label="Total Users",
            value=StateValue.present(counts["total"]),
            cohort_url=_users_cohort_url(),
        ),
        "active": Kpi(
            label="Active",
            value=StateValue.present(counts["active"]),
            cohort_url=_users_cohort_url(status="active"),
            tone=StatusTone.positive,
        ),
        "admins": Kpi(
            label="Admins",
            value=StateValue.present(counts["admins"]),
            cohort_url=_users_cohort_url(role_id=admin_role_id),
            tone=StatusTone.info,
        ),
        "pending": Kpi(
            label="Pending Invites",
            value=StateValue.present(counts["pending"]),
            cohort_url=_users_cohort_url(status="pending"),
            tone=StatusTone.warning,
        ),
    }


def _serialize_filter_schema(db: Session) -> list[dict[str, object]]:
    roles = list_active_roles(db)
    role_options = [{"value": str(role.id), "label": role.name} for role in roles]

    options_map: dict[str, list[dict[str, str]]] = {
        "user_type": [
            {"value": value, "label": label} for value, label in USER_LIST_TYPE_OPTIONS
        ],
        "status": [
            {"value": "active", "label": "Active"},
            {"value": "inactive", "label": "Inactive"},
            {"value": "pending", "label": "Pending"},
        ],
        "is_active": [
            {"value": "true", "label": "True"},
            {"value": "false", "label": "False"},
        ],
        "mfa_enabled": [
            {"value": "true", "label": "Enabled"},
            {"value": "false", "label": "Disabled"},
        ],
        "role_id": role_options,
    }

    labels = {
        "first_name": "First Name",
        "last_name": "Last Name",
        "display_name": "Display Name",
        "email": "Email",
        "user_type": "User Type",
        "is_active": "Is Active",
        "status": "Status",
        "role_id": "Role",
        "mfa_enabled": "MFA Enabled",
        "created_at": "Created At",
        "updated_at": "Updated At",
        "last_login": "Last Login",
    }

    schema: list[dict[str, object]] = []
    for field_name, spec in USER_FILTER_SPECS.items():
        operators = (
            sorted(spec.operators)
            if spec.operators is not None
            else sorted(DEFAULT_OPERATORS_BY_TYPE.get(spec.field_type, {"="}))
        )
        schema.append(
            {
                "field": field_name,
                "label": labels.get(field_name, field_name.replace("_", " ").title()),
                "type": spec.field_type,
                "operators": [
                    {
                        "value": operator,
                        "label": OPERATOR_LABELS.get(operator, operator),
                    }
                    for operator in operators
                    if operator in OPERATOR_LABELS
                ],
                "options": options_map.get(field_name, []),
            }
        )

    return schema


class DirectoryRoleView(TypedDict):
    id: str
    name: str
    is_active: bool


class UserDirectoryView(TypedDict):
    id: str
    source_type: directory.PrincipalSource
    name: str
    first_name: str
    last_name: str
    display_name: str | None
    email: str
    roles: list[DirectoryRoleView]
    user_type: str
    user_type_label: str
    is_active: bool
    is_pending: bool
    mfa_enabled: bool
    last_login: datetime | None
    created_at: datetime
    updated_at: datetime
    is_bulk_actionable: bool
    manage_url: str | None
    edit_url: str | None
    reseller_id: NotRequired[str | None]
    reseller_detail_url: NotRequired[str | None]


def _directory_views(result: directory.UserDirectoryPage) -> list[UserDirectoryView]:
    output: list[UserDirectoryView] = []
    for row in result.rows:
        staff = row.source == "system_user"
        item = UserDirectoryView(
            id=str(row.id),
            source_type=row.source,
            name=row.name,
            first_name=row.first_name,
            last_name=row.last_name,
            display_name=row.display_name,
            email=row.email,
            roles=[
                DirectoryRoleView(
                    id=str(role.id), name=role.name, is_active=role.is_active
                )
                for role in row.roles
            ],
            user_type=row.user_type.value,
            user_type_label=user_type_label(row.user_type),
            is_active=row.is_active,
            is_pending=row.is_pending,
            mfa_enabled=row.mfa_enabled,
            last_login=row.last_login,
            created_at=row.created_at,
            updated_at=row.updated_at,
            is_bulk_actionable=staff,
            manage_url=f"/admin/system/users/{row.id}" if staff else None,
            edit_url=f"/admin/system/users/{row.id}/edit" if staff else None,
        )
        if not staff:
            item["reseller_id"] = str(row.reseller_id) if row.reseller_id else None
            item["reseller_detail_url"] = (
                f"/admin/resellers/{row.reseller_id}" if row.reseller_id else None
            )
        output.append(item)
    return output


def _directory_result(
    db: Session,
    *,
    search: str | None,
    role_id: str | None,
    status: str | None,
    filters: str | None,
    order_by: str | None,
    order_dir: str | None,
    offset: int,
    limit: int,
    canonical_paging: bool = False,
) -> directory.UserDirectoryPage:
    try:
        query = directory.build_query(
            search=search,
            role=role_id,
            status=status,
            filter_payload=filters,
            sort=order_by,
            direction=order_dir,
            offset=offset,
            limit=limit,
            canonical_paging=canonical_paging,
        )
        return directory.page(db=db, query=query)
    except DomainError as exc:
        raise HTTPException(status_code=400, detail=exc.message) from exc


def list_users(
    db: Session,
    *,
    search: str | None,
    role_id: str | None,
    status: str | None,
    filters: str | None,
    order_by: str | None,
    order_dir: str | None,
    offset: int,
    limit: int,
) -> tuple[list[UserDirectoryView], int]:
    result = _directory_result(
        db,
        search=search,
        role_id=role_id,
        status=status,
        filters=filters,
        order_by=order_by,
        order_dir=order_dir,
        offset=offset,
        limit=limit,
    )
    return _directory_views(result), result.page_meta.total_items


def list_active_roles(db: Session) -> list[Role]:
    roles = (
        db.execute(
            select(Role)
            .where(Role.is_active.is_(True))
            .order_by(Role.name.asc())
            .limit(500)
        )
        .scalars()
        .all()
    )
    return list(roles)


def build_users_page_state(
    db: Session,
    *,
    search: str | None,
    role: str | None,
    status: str | None,
    filters: str | None,
    order_by: str | None,
    order_dir: str | None,
    offset: int,
    limit: int,
    canonical_paging: bool = False,
) -> dict[str, object]:
    result = _directory_result(
        db,
        search=search,
        role_id=role,
        status=status,
        filters=filters,
        order_by=order_by,
        order_dir=order_dir,
        offset=offset,
        limit=limit,
        canonical_paging=canonical_paging,
    )
    users, total = _directory_views(result), result.page_meta.total_items
    return {
        "users": users,
        "list_query": result.list_query,
        "page_meta": result.page_meta,
        "search": search,
        "role": role,
        "status": status,
        "filters": filters,
        "order_by": order_by or "last_name",
        "order_dir": order_dir or "asc",
        "stats": get_user_stats(db),
        "user_kpis": build_user_kpis(db),
        "roles": list_active_roles(db),
        "user_type_options": USER_TYPE_OPTIONS,
        "filter_schema": _serialize_filter_schema(db),
        "pagination": total > limit,
        "total": total,
        "offset": result.offset,
        "limit": limit,
    }
