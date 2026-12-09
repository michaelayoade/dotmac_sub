"""Service helpers for admin system role/permission listing pages."""

from __future__ import annotations

import logging
from dataclasses import dataclass

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.models.rbac import Permission, Role, SystemUserRole
from app.services.list_query import (
    ListDefinition,
    ListFieldDefinition,
    ListQuery,
    PageMeta,
)

logger = logging.getLogger(__name__)

PERMISSIONS_LIST = ListDefinition(
    key="permissions",
    fields=(
        ListFieldDefinition(
            key="key", label="Permission key", searchable=True, sortable=True
        ),
        ListFieldDefinition(key="description", label="Description", searchable=True),
        ListFieldDefinition(key="domain", label="Domain", filterable=True),
    ),
    default_sort="key",
    default_sort_dir="asc",
    default_per_page=15,
    per_page_options=(15, 25, 50, 100),
)


@dataclass(frozen=True, slots=True)
class PermissionsPageData:
    permissions: tuple[Permission, ...]
    domains: tuple[str, ...]
    list_query: ListQuery
    page_meta: PageMeta


def get_roles_page_data(
    db: Session,
    *,
    page: int,
    per_page: int,
) -> dict[str, object]:
    """Return paginated roles and role-user counts."""
    offset = (page - 1) * per_page

    roles = (
        db.execute(
            select(Role).order_by(Role.created_at.desc()).offset(offset).limit(per_page)
        )
        .scalars()
        .all()
    )

    total = (
        db.scalar(
            select(func.count()).select_from(Role).where(Role.is_active.is_(True))
        )
        or 0
    )
    total_pages = (total + per_page - 1) // per_page

    user_counts_rows = db.execute(
        select(
            SystemUserRole.role_id,
            func.count(func.distinct(SystemUserRole.system_user_id)),
        ).group_by(SystemUserRole.role_id)
    ).all()
    user_counts = {str(role_id): count for role_id, count in user_counts_rows}

    return {
        "roles": roles,
        "user_counts": user_counts,
        "page": page,
        "per_page": per_page,
        "total": total,
        "total_pages": total_pages,
    }


def get_permissions_page_data(
    db: Session,
    *,
    query: ListQuery,
) -> PermissionsPageData:
    """Filter the complete permission catalog before counting and paging."""
    filters = []
    if query.search:
        escaped = (
            query.search.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        )
        pattern = f"%{escaped}%"
        filters.append(
            or_(
                Permission.key.ilike(pattern, escape="\\"),
                Permission.description.ilike(pattern, escape="\\"),
            )
        )
    if domain := query.filter_value("domain"):
        escaped_domain = (
            domain.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        )
        filters.append(
            or_(
                Permission.key.ilike(escaped_domain, escape="\\"),
                Permission.key.ilike(f"{escaped_domain}:%", escape="\\"),
            )
        )

    total = db.scalar(select(func.count()).select_from(Permission).where(*filters)) or 0
    page_meta = PageMeta.from_query(query, total)
    normalized_query = query.with_page(page_meta.page)
    permissions = tuple(
        db.execute(
            select(Permission)
            .where(*filters)
            .order_by(Permission.key.asc(), Permission.id.asc())
            .offset(normalized_query.offset)
            .limit(normalized_query.per_page)
        )
        .scalars()
        .all()
    )
    domains = tuple(
        sorted({key.split(":", 1)[0] for key in db.scalars(select(Permission.key))})
    )
    return PermissionsPageData(
        permissions=permissions,
        domains=domains,
        list_query=normalized_query,
        page_meta=page_meta,
    )
