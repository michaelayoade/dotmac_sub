"""Fast unit coverage for the billing-owned plan report projection."""

from sqlalchemy.orm import Session

from app.models.catalog import AccessType, CatalogOffer, PriceBasis, ServiceType
from app.services.billing import reporting
from app.services.web_reports_extended import (
    ExtendedReportExportKind,
    ExtendedReportExportQuery,
    build_extended_report_export,
)


def test_usage_by_plan_pages_search_and_exports_all_matching_rows(
    db_session: Session,
) -> None:
    db_session.add_all(
        CatalogOffer(
            name=f"Plan {number:02d}",
            service_type=ServiceType.residential,
            access_type=AccessType.fiber,
            price_basis=PriceBasis.flat,
        )
        for number in range(45)
    )
    db_session.flush()

    first = reporting.get_subscription_count_by_offer(
        db_session, query=reporting.UsageByPlanQuery(page=1)
    )
    second = reporting.get_subscription_count_by_offer(
        db_session, query=reporting.UsageByPlanQuery(page=2)
    )
    last = reporting.get_subscription_count_by_offer(
        db_session, query=reporting.UsageByPlanQuery(page=99)
    )
    searched = reporting.get_subscription_count_by_offer(
        db_session, query=reporting.UsageByPlanQuery(search="Plan 4", page=1)
    )
    export = build_extended_report_export(
        db_session,
        query=ExtendedReportExportQuery(kind=ExtendedReportExportKind.usage_by_plan),
    )
    filtered_export = build_extended_report_export(
        db_session,
        query=ExtendedReportExportQuery(
            kind=ExtendedReportExportKind.usage_by_plan,
            search="Plan 4",
        ),
    )

    assert first.total == 45
    assert len(first.rows) == len(second.rows) == 20
    assert first.rows[-1].name == "Plan 19"
    assert second.rows[0].name == "Plan 20"
    assert first.page == 1 and second.page == 2
    assert second.has_next
    assert last.page == 3 and len(last.rows) == 5
    assert [row.name for row in searched.rows] == [
        f"Plan {n:02d}" for n in range(40, 45)
    ]
    assert searched.total == 5
    assert len(export.content.splitlines()) == 46
    assert not reporting.get_subscription_count_by_offer(
        db_session, query=reporting.UsageByPlanQuery(search="%")
    ).rows
    assert len(filtered_export.content.splitlines()) == 6
