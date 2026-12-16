"""Typed, bounded staff/reseller directory owned by auth.user_directory."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import date, datetime
from typing import Literal, TypeAlias
from typing import cast as type_cast
from uuid import UUID

from sqlalchemy import case, exists, func, literal, or_, select, union_all
from sqlalchemy.orm import Session
from sqlalchemy.sql.elements import ColumnElement
from sqlalchemy.sql.selectable import CTE

from app.models.auth import MFAMethod, UserCredential
from app.models.rbac import Role, SystemUserRole
from app.models.subscriber import Subscriber, UserType
from app.models.system_user import SystemUser
from app.services import system_user_directory_policy as policy
from app.services.domain_errors import DomainError
from app.services.dynamic_filters import (
    FilterCondition,
    FilterFieldSpec,
    FilterQuery,
    FilterValidationError,
    _coerce_list,
    _coerce_scalar,
    build_filter_expression,
    parse_filter_payload,
)
from app.services.list_query import (
    ListDefinition,
    ListFieldDefinition,
    ListQuery,
    PageMeta,
)

FilterScalar: TypeAlias = str | int | float | bool | date | datetime | UUID | None
FilterValue: TypeAlias = FilterScalar | tuple[FilterScalar, ...]
PrincipalSource: TypeAlias = Literal["system_user", "reseller"]

USER_DIRECTORY_LIST = ListDefinition(
    key="admin-system-users",
    fields=(
        ListFieldDefinition("search", "Search", searchable=True),
        ListFieldDefinition("role", "Role", filterable=True),
        ListFieldDefinition("status", "Status", filterable=True),
        ListFieldDefinition("filters", "Advanced filters", filterable=True),
        ListFieldDefinition("first_name", "First name", sortable=True),
        ListFieldDefinition("last_name", "Last name", sortable=True),
        ListFieldDefinition("email", "Email", sortable=True),
        ListFieldDefinition("created_at", "Created", sortable=True),
        ListFieldDefinition("updated_at", "Updated", sortable=True),
    ),
    default_sort="last_name",
    per_page_options=(5, 10, 25, 50, 100, 500),
)


@dataclass(frozen=True, slots=True)
class UserFilterRule:
    doctype: str
    field: str
    operator: str
    value: FilterValue


@dataclass(frozen=True, slots=True)
class UserFilterRules:
    and_rules: tuple[UserFilterRule, ...]
    or_rules: tuple[UserFilterRule, ...]
    or_groups: tuple[tuple[UserFilterRule, ...], ...]


@dataclass(frozen=True, slots=True)
class UserDirectoryQuery:
    list_query: ListQuery
    rules: UserFilterRules
    offset: int | None


@dataclass(frozen=True, slots=True)
class DirectoryRole:
    id: UUID
    name: str
    is_active: bool


@dataclass(frozen=True, slots=True)
class UserDirectoryRow:
    id: UUID
    source: PrincipalSource
    name: str
    first_name: str
    last_name: str
    display_name: str | None
    email: str
    user_type: UserType
    is_active: bool
    is_pending: bool
    mfa_enabled: bool
    last_login: datetime | None
    created_at: datetime
    updated_at: datetime
    roles: tuple[DirectoryRole, ...]
    reseller_id: UUID | None


@dataclass(frozen=True, slots=True)
class UserDirectoryPage:
    rows: tuple[UserDirectoryRow, ...]
    list_query: ListQuery
    page_meta: PageMeta
    offset: int


def _scalar(value: object) -> FilterScalar:
    if value is None or isinstance(
        value, (str, int, float, bool, date, datetime, UUID)
    ):
        return value
    raise FilterValidationError("Filter values must be scalar values or scalar arrays")


def _rule(item: FilterCondition) -> UserFilterRule:
    value = (
        tuple(_scalar(value) for value in item.value)
        if isinstance(item.value, (list, tuple))
        else _scalar(item.value)
    )
    return UserFilterRule(item.doctype, item.field, item.operator, value)


def _legacy_rules(rules: UserFilterRules) -> FilterQuery:
    def condition(rule: UserFilterRule) -> FilterCondition:
        value = list(rule.value) if isinstance(rule.value, tuple) else rule.value
        return FilterCondition(rule.doctype, rule.field, rule.operator, value)

    return FilterQuery(
        and_filters=[condition(item) for item in rules.and_rules],
        or_filters=[condition(item) for item in rules.or_rules],
        or_groups=[[condition(item) for item in group] for group in rules.or_groups],
    )


def build_query(
    *,
    search: str | None,
    role: str | None,
    status: str | None,
    filter_payload: str | None,
    sort: str | None,
    direction: str | None,
    offset: int,
    limit: int,
    canonical_paging: bool = False,
) -> UserDirectoryQuery:
    try:
        if offset < 0 or not 5 <= limit <= 500:
            raise FilterValidationError(
                "User page requires a nonnegative offset and 5 to 500 rows"
            )
        definition = USER_DIRECTORY_LIST
        if limit not in definition.per_page_options:
            # Preserve arbitrary legacy limit values without offering hundreds
            # of page-size options in the shared controls.
            definition = replace(
                definition,
                per_page_options=tuple(sorted((*definition.per_page_options, limit))),
            )
        state = definition.build_query(
            search=search,
            filters={"role": role, "status": status, "filters": filter_payload},
            sort_by=sort or "last_name",
            sort_dir=direction or "asc",
            page=offset // limit + 1,
            per_page=limit,
        )
        parsed = policy._merge_filter_queries(
            parse_filter_payload(filter_payload, default_doctype=policy.USER_DOCTYPE),
            policy._legacy_filters(search=search, role_id=role, status=status),
        )
        rules = UserFilterRules(
            tuple(_rule(item) for item in parsed.and_filters),
            tuple(_rule(item) for item in parsed.or_filters),
            tuple(tuple(_rule(item) for item in group) for group in parsed.or_groups),
        )
        build_filter_expression(
            _legacy_rules(rules),
            doctype=policy.USER_DOCTYPE,
            field_specs=policy.USER_FILTER_SPECS,
        )
    except (ValueError, TypeError) as exc:
        raise DomainError(
            code="auth.user_directory.invalid_query", message=str(exc), retryable=False
        ) from exc
    return UserDirectoryQuery(
        list_query=state, rules=rules, offset=None if canonical_paging else offset
    )


def _reseller_specs() -> dict[str, FilterFieldSpec]:
    pending = policy._pending_reseller_credential_expression()
    status = case(
        (pending, "pending"),
        (Subscriber.is_active.is_(True), "active"),
        else_="inactive",
    )
    mfa = exists(
        select(MFAMethod.id).where(
            MFAMethod.subscriber_id == Subscriber.id,
            MFAMethod.enabled.is_(True),
            MFAMethod.is_active.is_(True),
        )
    )
    last_login = (
        select(func.max(UserCredential.last_login_at))
        .where(UserCredential.subscriber_id == Subscriber.id)
        .correlate(Subscriber)
        .scalar_subquery()
    )
    expressions = {
        "first_name": Subscriber.first_name,
        "last_name": Subscriber.last_name,
        "display_name": Subscriber.display_name,
        "email": Subscriber.email,
        "user_type": literal("reseller"),
        "is_active": Subscriber.is_active,
        "status": status,
        "mfa_enabled": mfa,
        "created_at": Subscriber.created_at,
        "updated_at": Subscriber.updated_at,
        "last_login": last_login,
    }

    def role_filter(operator: str, value: object) -> ColumnElement[bool]:
        # Reseller logins have no staff roles, exactly as the former row matcher.
        return literal(operator in ("!=", "not in", "is"))

    specs: dict[str, FilterFieldSpec] = {}
    for name, original in policy.USER_FILTER_SPECS.items():
        if name == "role_id":
            specs[name] = replace(original, builder=role_filter)
            continue
        column = type_cast(ColumnElement[object], expressions[name])

        def builder(
            operator: str,
            value: object,
            *,
            column: ColumnElement[object] = column,
            field_type: str = original.field_type,
        ) -> ColumnElement[bool]:
            # Python reseller matching treated LIKE input literally and used
            # ordinary nullable comparisons; retain that established behavior.
            if operator in ("like", "not like"):
                matched = func.lower(func.coalesce(column, "")).contains(
                    str(_coerce_scalar(value, "text")).lower(), autoescape=True
                )
                return matched if operator == "like" else ~matched
            if operator in ("in", "not in"):
                values = _coerce_list(value, field_type)
                nonnull = [item for item in values if item is not None]
                matched = or_(
                    column.is_(None) if None in values else literal(False),
                    func.coalesce(column.in_(nonnull), False),
                )
                return matched if operator == "in" else ~matched
            if operator == "!=":
                scalar = _coerce_scalar(value, field_type)
                return (
                    column.is_not(None)
                    if scalar is None
                    else or_(column.is_(None), column != scalar)
                )
            expression = build_filter_expression(
                FilterQuery(
                    and_filters=[
                        FilterCondition(policy.USER_DOCTYPE, "value", operator, value)
                    ]
                ),
                doctype=policy.USER_DOCTYPE,
                field_specs={
                    "value": FilterFieldSpec(
                        field="value",
                        expression=column,
                        field_type=field_type,
                        operators={operator},
                    )
                },
            )
            assert expression is not None
            return expression

        specs[name] = replace(original, expression=column, builder=builder)
    return specs


def _identities(query: UserDirectoryQuery) -> CTE:
    rules = _legacy_rules(query.rules)
    staff_filter = build_filter_expression(
        rules, doctype=policy.USER_DOCTYPE, field_specs=policy.USER_FILTER_SPECS
    )
    reseller_filter = build_filter_expression(
        rules, doctype=policy.USER_DOCTYPE, field_specs=_reseller_specs()
    )
    staff = select(
        literal("system_user").label("source"),
        SystemUser.id.label("principal_id"),
        SystemUser.first_name,
        SystemUser.last_name,
        SystemUser.email,
        SystemUser.created_at,
        SystemUser.updated_at,
    )
    if staff_filter is not None:
        staff = staff.where(staff_filter)
    reseller = select(
        literal("reseller").label("source"),
        Subscriber.id.label("principal_id"),
        Subscriber.first_name,
        Subscriber.last_name,
        Subscriber.email,
        Subscriber.created_at,
        Subscriber.updated_at,
    ).where(Subscriber.user_type == UserType.reseller)
    if reseller_filter is not None:
        reseller = reseller.where(reseller_filter)
    return union_all(staff, reseller).cte("filtered_user_identities")


@dataclass(slots=True)
class _Credentials:
    last_login: datetime | None = None
    active: bool = False
    must_change: bool = False


def page(*, db: Session, query: UserDirectoryQuery) -> UserDirectoryPage:
    identities = _identities(query)
    total = int(db.scalar(select(func.count()).select_from(identities)) or 0)
    state = query.list_query
    metadata = PageMeta.from_query(state, total)
    if query.offset is None:
        state = state.with_page(metadata.page)
        effective_offset = state.offset
    else:
        # Legacy offset windows remain exact, including non-page-aligned offsets.
        effective_offset = query.offset
        metadata = replace(
            metadata,
            start_item=effective_offset + 1
            if total and effective_offset < total
            else 0,
            end_item=min(effective_offset + state.per_page, total)
            if effective_offset < total
            else 0,
            has_previous=effective_offset > 0,
            has_next=effective_offset + state.per_page < total,
        )
    primary: ColumnElement[object] = type_cast(
        ColumnElement[object], identities.c[state.sort_by]
    )
    if state.sort_by not in ("created_at", "updated_at"):
        primary = func.lower(primary)
    fields = (
        primary,
        func.lower(identities.c.last_name),
        func.lower(identities.c.first_name),
        identities.c.principal_id,
    )
    descending = state.sort_dir == "desc"
    ordering = tuple(
        field.desc().nulls_first() if descending else field.asc().nulls_last()
        for field in fields
    )
    selected = tuple(
        db.execute(
            select(identities.c.source, identities.c.principal_id)
            .order_by(
                *ordering, case((identities.c.source == "system_user", 0), else_=1)
            )
            .limit(state.per_page)
            .offset(effective_offset)
        )
    )
    staff_ids = tuple(
        row.principal_id for row in selected if row.source == "system_user"
    )
    reseller_ids = tuple(
        row.principal_id for row in selected if row.source == "reseller"
    )
    staff = (
        {
            row.id: row
            for row in db.scalars(
                select(SystemUser).where(SystemUser.id.in_(staff_ids))
            )
        }
        if staff_ids
        else {}
    )
    resellers = (
        {
            row.id: row
            for row in db.scalars(
                select(Subscriber).where(Subscriber.id.in_(reseller_ids))
            )
        }
        if reseller_ids
        else {}
    )
    credentials: dict[tuple[PrincipalSource, UUID], _Credentials] = {}
    mfa: set[tuple[PrincipalSource, UUID]] = set()
    roles: dict[UUID, list[DirectoryRole]] = {}
    if selected:
        for row in db.execute(
            select(
                UserCredential.system_user_id,
                UserCredential.subscriber_id,
                UserCredential.is_active,
                UserCredential.must_change_password,
                UserCredential.last_login_at,
            ).where(
                or_(
                    UserCredential.system_user_id.in_(staff_ids),
                    UserCredential.subscriber_id.in_(reseller_ids),
                )
            )
        ):
            source: PrincipalSource = (
                "system_user" if row.system_user_id is not None else "reseller"
            )
            identifier = (
                row.system_user_id
                if row.system_user_id is not None
                else row.subscriber_id
            )
            if identifier is None:
                continue
            info = credentials.setdefault((source, identifier), _Credentials())
            if row.is_active:
                info.active = True
                info.must_change = info.must_change or bool(row.must_change_password)
            if row.last_login_at is not None and (
                info.last_login is None or row.last_login_at > info.last_login
            ):
                info.last_login = row.last_login_at
        for mfa_row in db.execute(
            select(MFAMethod.system_user_id, MFAMethod.subscriber_id).where(
                or_(
                    MFAMethod.system_user_id.in_(staff_ids),
                    MFAMethod.subscriber_id.in_(reseller_ids),
                ),
                MFAMethod.enabled.is_(True),
                MFAMethod.is_active.is_(True),
            )
        ):
            source = "system_user" if mfa_row.system_user_id is not None else "reseller"
            identifier = (
                mfa_row.system_user_id
                if mfa_row.system_user_id is not None
                else mfa_row.subscriber_id
            )
            if identifier is not None:
                mfa.add((source, identifier))
    if staff_ids:
        for role_row in db.execute(
            select(SystemUserRole.system_user_id, Role.id, Role.name, Role.is_active)
            .join(Role, Role.id == SystemUserRole.role_id)
            .where(SystemUserRole.system_user_id.in_(staff_ids))
            .order_by(SystemUserRole.assigned_at.desc())
        ):
            roles.setdefault(role_row.system_user_id, []).append(
                DirectoryRole(role_row.id, role_row.name, role_row.is_active)
            )
    output: list[UserDirectoryRow] = []
    for ref in selected:
        source = "system_user" if ref.source == "system_user" else "reseller"
        model = (
            staff[ref.principal_id]
            if source == "system_user"
            else resellers[ref.principal_id]
        )
        info = credentials.get((source, model.id), _Credentials())
        name = model.display_name or f"{model.first_name} {model.last_name}".strip()
        output.append(
            UserDirectoryRow(
                id=model.id,
                source=source,
                name=(name or model.email) if source == "reseller" else name,
                first_name=model.first_name,
                last_name=model.last_name,
                display_name=model.display_name,
                email=model.email,
                user_type=model.user_type or UserType.system_user,
                is_active=bool(model.is_active),
                is_pending=not info.active or info.must_change,
                mfa_enabled=(source, model.id) in mfa,
                last_login=info.last_login,
                created_at=model.created_at,
                updated_at=model.updated_at,
                roles=tuple(roles.get(model.id, ())) if source == "system_user" else (),
                reseller_id=model.reseller_id
                if isinstance(model, Subscriber)
                else None,
            )
        )
    return UserDirectoryPage(
        rows=tuple(output),
        list_query=state,
        page_meta=metadata,
        offset=effective_offset,
    )
