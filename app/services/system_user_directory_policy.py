"""Canonical system/reseller directory filter policy, including legacy asymmetries."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from sqlalchemy import exists, func, or_, select
from sqlalchemy.sql.elements import ColumnElement

from app.models.auth import MFAMethod, UserCredential
from app.models.rbac import SystemUserRole
from app.models.subscriber import Subscriber
from app.models.system_user import SystemUser
from app.services.dynamic_filters import (
    FilterCondition,
    FilterFieldSpec,
    FilterQuery,
    FilterValidationError,
)

USER_LIST_TYPE_OPTIONS = [
    ("system_user", "System User"),
    ("reseller", "Reseller User"),
]


USER_DOCTYPE = "User"


def _pending_credential_expression() -> ColumnElement[bool]:
    active_credential = exists(
        select(UserCredential.id)
        .where(UserCredential.system_user_id == SystemUser.id)
        .where(UserCredential.is_active.is_(True))
    )
    pending_credential = exists(
        select(UserCredential.id)
        .where(UserCredential.system_user_id == SystemUser.id)
        .where(UserCredential.is_active.is_(True))
        .where(UserCredential.must_change_password.is_(True))
    )
    return or_(~active_credential, pending_credential)


def _pending_reseller_credential_expression() -> ColumnElement[bool]:
    active_credential = exists(
        select(UserCredential.id)
        .where(UserCredential.subscriber_id == Subscriber.id)
        .where(UserCredential.is_active.is_(True))
    )
    pending_credential = exists(
        select(UserCredential.id)
        .where(UserCredential.subscriber_id == Subscriber.id)
        .where(UserCredential.is_active.is_(True))
        .where(UserCredential.must_change_password.is_(True))
    )
    return or_(~active_credential, pending_credential)


def _parse_uuid_value(value: object) -> UUID:
    try:
        return UUID(str(value))
    except (TypeError, ValueError) as exc:
        raise FilterValidationError("Expected a valid UUID value") from exc


def _parse_uuid_list(value: object) -> list[UUID]:
    if isinstance(value, list):
        items = value
    elif isinstance(value, tuple):
        items = list(value)
    elif isinstance(value, str):
        items = [item.strip() for item in value.split(",") if item.strip()]
    else:
        raise FilterValidationError("Expected an array value")
    if not items:
        raise FilterValidationError("Array filter value cannot be empty")
    return [_parse_uuid_value(item) for item in items]


def _role_filter_expression(operator: str, value: object) -> ColumnElement[bool]:
    if operator == "is":
        token = str(value).strip().lower() if value is not None else ""
        if token in {"", "null", "none", "nil"}:
            return ~exists(
                select(SystemUserRole.id).where(
                    SystemUserRole.system_user_id == SystemUser.id
                )
            )
        raise FilterValidationError("Role field supports only 'is null'")

    if operator == "is not":
        token = str(value).strip().lower() if value is not None else ""
        if token in {"", "null", "none", "nil"}:
            return exists(
                select(SystemUserRole.id).where(
                    SystemUserRole.system_user_id == SystemUser.id
                )
            )
        raise FilterValidationError("Role field supports only 'is not null'")

    if operator == "=":
        role_id = _parse_uuid_value(value)
        return exists(
            select(SystemUserRole.id)
            .where(SystemUserRole.system_user_id == SystemUser.id)
            .where(SystemUserRole.role_id == role_id)
        )

    if operator == "!=":
        role_id = _parse_uuid_value(value)
        return ~exists(
            select(SystemUserRole.id)
            .where(SystemUserRole.system_user_id == SystemUser.id)
            .where(SystemUserRole.role_id == role_id)
        )

    if operator == "in":
        role_ids = _parse_uuid_list(value)
        return exists(
            select(SystemUserRole.id)
            .where(SystemUserRole.system_user_id == SystemUser.id)
            .where(SystemUserRole.role_id.in_(role_ids))
        )

    if operator == "not in":
        role_ids = _parse_uuid_list(value)
        return ~exists(
            select(SystemUserRole.id)
            .where(SystemUserRole.system_user_id == SystemUser.id)
            .where(SystemUserRole.role_id.in_(role_ids))
        )

    raise FilterValidationError(f"Operator '{operator}' is not allowed for role_id")


def _status_filter_expression(operator: str, value: object) -> ColumnElement[bool]:
    status_value = str(value).strip().lower()
    if status_value not in {"active", "inactive", "pending"}:
        raise FilterValidationError("Status must be one of: active, inactive, pending")

    expr: ColumnElement[bool]
    if status_value == "active":
        expr = SystemUser.is_active.is_(True)
    elif status_value == "inactive":
        expr = SystemUser.is_active.is_(False)
    else:
        expr = _pending_credential_expression()

    if operator == "=":
        return expr
    if operator == "!=":
        return ~expr
    raise FilterValidationError("Status field supports only '=' and '!='")


def _mfa_filter_expression(operator: str, value: object) -> ColumnElement[bool]:
    mfa_exists = exists(
        select(MFAMethod.id)
        .where(MFAMethod.system_user_id == SystemUser.id)
        .where(MFAMethod.enabled.is_(True))
        .where(MFAMethod.is_active.is_(True))
    )

    value_text = str(value).strip().lower() if value is not None else ""
    target: ColumnElement[bool]
    if value_text in {"true", "1", "yes", "on"}:
        target = mfa_exists
    elif value_text in {"false", "0", "no", "off"}:
        target = ~mfa_exists
    else:
        raise FilterValidationError("mfa_enabled expects a boolean value")

    if operator in {"=", "is"}:
        return target
    if operator in {"!=", "is not"}:
        return ~target
    raise FilterValidationError("mfa_enabled supports '=', '!=', 'is', and 'is not'")


def _last_login_expression() -> ColumnElement[datetime | None]:
    return (
        select(func.max(UserCredential.last_login_at))
        .where(UserCredential.system_user_id == SystemUser.id)
        .scalar_subquery()
    )


USER_FILTER_SPECS: dict[str, FilterFieldSpec] = {
    "first_name": FilterFieldSpec(
        field="first_name", expression=SystemUser.first_name, field_type="text"
    ),
    "last_name": FilterFieldSpec(
        field="last_name", expression=SystemUser.last_name, field_type="text"
    ),
    "display_name": FilterFieldSpec(
        field="display_name", expression=SystemUser.display_name, field_type="text"
    ),
    "email": FilterFieldSpec(
        field="email", expression=SystemUser.email, field_type="text"
    ),
    "user_type": FilterFieldSpec(
        field="user_type",
        expression=SystemUser.user_type,
        field_type="select",
        options={item[0] for item in USER_LIST_TYPE_OPTIONS},
    ),
    "is_active": FilterFieldSpec(
        field="is_active", expression=SystemUser.is_active, field_type="boolean"
    ),
    "status": FilterFieldSpec(
        field="status",
        field_type="select",
        options={"active", "inactive", "pending"},
        operators={"=", "!="},
        builder=_status_filter_expression,
    ),
    "role_id": FilterFieldSpec(
        field="role_id",
        field_type="uuid",
        operators={"=", "!=", "in", "not in", "is", "is not"},
        builder=_role_filter_expression,
    ),
    "mfa_enabled": FilterFieldSpec(
        field="mfa_enabled",
        field_type="boolean",
        operators={"=", "!=", "is", "is not"},
        builder=_mfa_filter_expression,
    ),
    "created_at": FilterFieldSpec(
        field="created_at", expression=SystemUser.created_at, field_type="datetime"
    ),
    "updated_at": FilterFieldSpec(
        field="updated_at", expression=SystemUser.updated_at, field_type="datetime"
    ),
    "last_login": FilterFieldSpec(
        field="last_login", expression=_last_login_expression(), field_type="datetime"
    ),
}


def _legacy_filters(
    *, search: str | None, role_id: str | None, status: str | None
) -> FilterQuery:
    and_rows: list[FilterCondition] = []
    or_rows: list[FilterCondition] = []

    if search and search.strip():
        query = search.strip()
        or_rows.extend(
            [
                FilterCondition(USER_DOCTYPE, "first_name", "like", query),
                FilterCondition(USER_DOCTYPE, "last_name", "like", query),
                FilterCondition(USER_DOCTYPE, "email", "like", query),
                FilterCondition(USER_DOCTYPE, "display_name", "like", query),
            ]
        )

    if role_id:
        and_rows.append(FilterCondition(USER_DOCTYPE, "role_id", "=", role_id))

    if status:
        and_rows.append(FilterCondition(USER_DOCTYPE, "status", "=", status))

    return FilterQuery(and_filters=and_rows, or_filters=or_rows)


def _merge_filter_queries(*queries: FilterQuery) -> FilterQuery:
    and_filters: list[FilterCondition] = []
    or_filters: list[FilterCondition] = []
    or_groups: list[list[FilterCondition]] = []
    for query in queries:
        and_filters.extend(query.and_filters)
        or_filters.extend(query.or_filters)
        or_groups.extend(query.or_groups)
    return FilterQuery(
        and_filters=and_filters, or_filters=or_filters, or_groups=or_groups
    )
