"""Service helpers for billing collection-account web routes."""

from __future__ import annotations

import logging
from uuid import UUID

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session
from sqlalchemy.sql.elements import ColumnElement

from app.models.billing import CollectionAccount, CollectionAccountType
from app.services import billing as billing_service
from app.services import display_format
from app.services.billing import configuration as billing_config_service
from app.services.list_query import (
    ListDefinition,
    ListFieldDefinition,
    ListQuery,
    PageMeta,
)

logger = logging.getLogger(__name__)

COLLECTION_ACCOUNTS_LIST = ListDefinition(
    key="billing-collection-accounts",
    fields=(
        ListFieldDefinition("name", "Name", searchable=True, sortable=True),
        ListFieldDefinition("created_at", "Created", sortable=True),
        ListFieldDefinition("show_inactive", "Show inactive", filterable=True),
        ListFieldDefinition("account_type", "Type", filterable=True),
    ),
    default_sort="created_at",
)


def _default_currency(db) -> str:
    return display_format.default_currency(db)


def list_data(
    db: Session,
    *,
    show_inactive: bool,
    list_query: ListQuery | None = None,
) -> dict[str, object]:
    effective_query = list_query or COLLECTION_ACCOUNTS_LIST.build_query(
        search=None,
        filters={"show_inactive": "true" if show_inactive else None},
    )
    if effective_query.definition != COLLECTION_ACCOUNTS_LIST:
        raise ValueError("Collection accounts list definition is required")
    inactive_value = effective_query.filter_value("show_inactive")
    if inactive_value and inactive_value != "true":
        raise ValueError("Unsupported inactive filter")
    type_value = effective_query.filter_value("account_type")
    if type_value and type_value not in {
        value.value for value in CollectionAccountType
    }:
        raise ValueError("Unsupported collection account type")
    conditions: list[ColumnElement[bool]] = []
    if not inactive_value:
        conditions.append(CollectionAccount.is_active.is_(True))
    if type_value:
        conditions.append(
            CollectionAccount.account_type == CollectionAccountType(type_value)
        )
    if effective_query.search:
        escaped = (
            effective_query.search.replace("\\", "\\\\")
            .replace("%", "\\%")
            .replace("_", "\\_")
        )
        pattern = f"%{escaped}%"
        conditions.append(
            or_(
                CollectionAccount.name.ilike(pattern, escape="\\"),
                CollectionAccount.bank_name.ilike(pattern, escape="\\"),
                CollectionAccount.account_last4.ilike(pattern, escape="\\"),
            )
        )
    total = db.scalar(select(func.count(CollectionAccount.id)).where(*conditions)) or 0
    page_meta = PageMeta.from_query(effective_query, total)
    effective_query = effective_query.with_page(page_meta.page)
    sort_column = {
        "name": CollectionAccount.name,
        "created_at": CollectionAccount.created_at,
    }[effective_query.sort_by]
    order = (
        sort_column.asc() if effective_query.sort_dir == "asc" else sort_column.desc()
    )
    accounts = db.scalars(
        select(CollectionAccount)
        .where(*conditions)
        .order_by(order, CollectionAccount.id.asc())
        .offset(effective_query.offset)
        .limit(effective_query.per_page)
    ).all()
    return {
        "accounts": accounts,
        "account_types": [item.value for item in CollectionAccountType],
        "show_inactive": bool(inactive_value),
        "default_currency": _default_currency(db),
        "list_query": effective_query,
        "page_meta": page_meta,
    }


def edit_data(db, *, account_id: str) -> dict[str, object] | None:
    account = billing_service.collection_accounts.get(db, account_id)
    if not account:
        return None
    return {
        "account": account,
        "account_types": [item.value for item in CollectionAccountType],
        "default_currency": _default_currency(db),
    }


def create_collection_account_from_form(
    db,
    *,
    name: str,
    account_type: str,
    currency: str,
    bank_name: str | None,
    account_name: str | None,
    account_number: str | None,
    sort_code: str | None,
    accounting_code: str | None,
    presentment_priority: int,
    notes: str | None,
):
    return billing_config_service.create_collection_account(
        db=db,
        name=name,
        account_type=account_type,
        currency=currency,
        bank_name=bank_name,
        account_name=account_name,
        account_number=account_number,
        sort_code=sort_code,
        accounting_code=accounting_code,
        presentment_priority=presentment_priority,
        notes=notes,
    )


def update_collection_account_from_form(
    db,
    *,
    account_id: UUID,
    name: str,
    account_type: str,
    currency: str,
    bank_name: str | None,
    account_name: str | None,
    account_number: str | None,
    sort_code: str | None,
    accounting_code: str | None,
    presentment_priority: int,
    notes: str | None,
):
    return billing_config_service.update_collection_account(
        db=db,
        account_id=account_id,
        name=name,
        account_type=account_type,
        currency=currency,
        bank_name=bank_name,
        account_name=account_name,
        account_number=account_number,
        sort_code=sort_code,
        accounting_code=accounting_code,
        presentment_priority=presentment_priority,
        notes=notes,
    )
