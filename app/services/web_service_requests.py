"""Service helpers for the reseller service-request admin queue web pages.

The reseller submits new-connection / install requests from the portal
(``reseller_service_requests``); staff work them here. List/detail context
builders + the allowed-transition view the detail page uses to render the
status control. Mutations go through ``reseller_service_requests.update_status``
(transition-guarded + reseller-notified).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from sqlalchemy import func, or_
from sqlalchemy.orm import selectinload

from app.models.service_request import (
    ResellerServiceRequest,
    Serviceability,
    ServiceRequestStatus,
)
from app.models.subscriber import Reseller
from app.services import reseller_service_requests
from app.services.common import coerce_uuid
from app.services.list_query import (
    ListDefinition,
    ListFieldDefinition,
    ListQuery,
    PageMeta,
)

if TYPE_CHECKING:
    from sqlalchemy.orm import Session

SERVICE_REQUESTS_LIST = ListDefinition(
    key="admin-service-requests",
    fields=(
        ListFieldDefinition("contact_name", "Contact", searchable=True, sortable=True),
        ListFieldDefinition("created_at", "Submitted", sortable=True),
        ListFieldDefinition("status", "Status", filterable=True, sortable=True),
        ListFieldDefinition("serviceability", "Serviceability", filterable=True),
    ),
    default_sort="created_at",
    default_sort_dir="desc",
)


def list_data(
    db: Session,
    *,
    status: str | None,
    page: int,
    per_page: int,
    search: str | None = None,
    serviceability: str | None = None,
    sort: str = "created_at",
    direction: str = "desc",
    list_query: ListQuery | None = None,
) -> dict[str, object]:
    """Build template context for the service-request queue (newest first)."""
    effective_query = list_query or SERVICE_REQUESTS_LIST.build_query(
        search=search,
        filters={"status": status, "serviceability": serviceability},
        sort_by=sort,
        sort_dir=direction,
        page=page,
        per_page=per_page,
    )
    if effective_query.definition != SERVICE_REQUESTS_LIST:
        raise ValueError("Service request list definition is required")
    status = effective_query.filter_value("status")
    serviceability = effective_query.filter_value("serviceability")
    query = db.query(ResellerServiceRequest)
    if status:
        try:
            query = query.filter(
                ResellerServiceRequest.status == ServiceRequestStatus(status)
            )
        except ValueError:
            status = None
            effective_query = effective_query.with_filters({"status": None})
    if serviceability:
        try:
            query = query.filter(
                ResellerServiceRequest.serviceability == Serviceability(serviceability)
            )
        except ValueError:
            serviceability = None
            effective_query = effective_query.with_filters({"serviceability": None})
    if effective_query.search:
        escaped = (
            effective_query.search.replace("\\", "\\\\")
            .replace("%", "\\%")
            .replace("_", "\\_")
        )
        pattern = f"%{escaped}%"
        query = query.filter(
            or_(
                ResellerServiceRequest.contact_name.ilike(pattern, escape="\\"),
                ResellerServiceRequest.contact_email.ilike(pattern, escape="\\"),
                ResellerServiceRequest.contact_phone.ilike(pattern, escape="\\"),
                ResellerServiceRequest.address.ilike(pattern, escape="\\"),
                ResellerServiceRequest.reseller.has(
                    Reseller.name.ilike(pattern, escape="\\")
                ),
            )
        )
    total = query.count()
    page_meta = PageMeta.from_query(effective_query, total)
    effective_query = effective_query.with_page(page_meta.page)
    sort_column = {
        "created_at": ResellerServiceRequest.created_at,
        "contact_name": ResellerServiceRequest.contact_name,
        "status": ResellerServiceRequest.status,
    }[effective_query.sort_by]
    order = (
        sort_column.asc() if effective_query.sort_dir == "asc" else sort_column.desc()
    )
    requests = (
        query.options(selectinload(ResellerServiceRequest.reseller))
        .order_by(order, ResellerServiceRequest.id.asc())
        .offset(effective_query.offset)
        .limit(effective_query.per_page)
        .all()
    )
    counts = {
        selected_status: int(count)
        for selected_status, count in db.query(
            ResellerServiceRequest.status, func.count(ResellerServiceRequest.id)
        ).group_by(ResellerServiceRequest.status)
    }

    return {
        "requests": requests,
        "statuses": [s.value for s in ServiceRequestStatus],
        "status_filter": status,
        "serviceability_filter": serviceability,
        "new_count": counts.get(ServiceRequestStatus.new, 0),
        "completed_count": counts.get(ServiceRequestStatus.completed, 0),
        "all_count": sum(counts.values()),
        "page": effective_query.page,
        "per_page": effective_query.per_page,
        "total": total,
        "total_pages": page_meta.total_pages,
        "list_query": effective_query,
        "page_meta": page_meta,
    }


def detail_data(db: Session, *, request_id: str) -> dict[str, object] | None:
    """Build template context for a single service request, or None."""
    req = db.get(ResellerServiceRequest, coerce_uuid(request_id))
    if not req:
        return None
    return {
        "req": req,
        "reseller": req.reseller,
        "allowed_next": [
            s.value for s in reseller_service_requests.allowed_next_statuses(req.status)
        ],
    }
