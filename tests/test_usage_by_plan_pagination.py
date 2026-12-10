"""Fast query checks; deployed-schema acceptance belongs to integration tests."""

from uuid import uuid4

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.services.billing import reporting
from app.services.web_reports_extended import (
    ExtendedReportExportKind,
    ExtendedReportExportQuery,
    build_extended_report_export,
)


def test_usage_by_plan_pages_search_and_export_all_rows() -> None:
    engine = create_engine("sqlite+pysqlite:///:memory:")
    with engine.begin() as connection:
        connection.exec_driver_sql(
            "CREATE TABLE catalog_offers (id TEXT PRIMARY KEY, name TEXT NOT NULL)"
        )
        connection.exec_driver_sql(
            "CREATE TABLE subscriptions (id TEXT PRIMARY KEY, offer_id TEXT NOT NULL)"
        )
        offers = [(uuid4().hex, f"Plan {number:02d}") for number in range(45)]
        connection.exec_driver_sql(
            "INSERT INTO catalog_offers (id, name) VALUES (?, ?)", offers
        )
        connection.exec_driver_sql(
            "INSERT INTO subscriptions (id, offer_id) VALUES (?, ?)",
            [(uuid4().hex, offers[0][0]), (uuid4().hex, offers[0][0])],
        )

    with Session(engine) as db:
        first = reporting.get_subscription_count_by_offer(
            db, query=reporting.UsageByPlanQuery()
        )
        second = reporting.get_subscription_count_by_offer(
            db, query=reporting.UsageByPlanQuery(page=2)
        )
        last = reporting.get_subscription_count_by_offer(
            db, query=reporting.UsageByPlanQuery(page=99)
        )
        searched = reporting.get_subscription_count_by_offer(
            db, query=reporting.UsageByPlanQuery(search="Plan 4")
        )
        export = build_extended_report_export(
            db, ExtendedReportExportQuery(kind=ExtendedReportExportKind.usage_by_plan)
        )
        filtered_export = build_extended_report_export(
            db,
            ExtendedReportExportQuery(
                kind=ExtendedReportExportKind.usage_by_plan, search="Plan 4"
            ),
        )

    assert first.total == 45
    assert len(first.rows) == len(second.rows) == 20
    assert first.rows[0] == reporting.UsageByPlanRow(name="Plan 00", count=2)
    assert first.has_next and not first.has_previous
    assert second.has_previous and second.has_next
    assert last.page == 3 and len(last.rows) == 5 and not last.has_next
    assert [row.name for row in searched.rows] == [
        f"Plan {n:02d}" for n in range(40, 45)
    ]
    assert searched.total == 5
    assert len(export.content.splitlines()) == 46
    assert len(filtered_export.content.splitlines()) == 6
