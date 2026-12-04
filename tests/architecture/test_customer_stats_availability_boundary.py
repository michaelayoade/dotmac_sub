"""Guard the admin Statistics availability boundary."""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_availability_owner_keeps_session_gaps_out_of_provider_downtime():
    source = (ROOT / "app/services/topology/customer_availability.py").read_text()
    assert "RadiusAccountingSession" not in source
    assert "RadiusActiveSession" not in source
    assert (
        "row.downtime_seconds"
        not in source.split("def query_customer_availability", 1)[1]
    )


def test_stats_cards_are_shared_and_routes_use_the_same_owner():
    template = (ROOT / "templates/customer/usage/_content.html").read_text()
    cards = template.split("{% macro availability_duration", 1)[1].split(
        "{% if usage_enable_records_chart %}", 1
    )[0]
    assert cards.count("{% if usage_theme == 'admin' %}") >= 2
    assert "service.uptime_lower_seconds" in cards
    assert "service.confirmed_downtime_seconds" in cards
    assert "availability_stats.services" in cards
    assert "availability_stats.service if availability_stats else none" not in cards
    assert 'aria-label="Customer statistics and service availability"' in cards
    assert "sm:grid-cols-2 xl:grid-cols-3" in cards
    assert cards.count('aria-label="How uptime was calculated"') == 1
    assert cards.count('aria-label="How downtime was calculated"') == 1
    card_positions = [
        cards.index(f">{label}</p>")
        for label in (
            "Total Usage",
            "Download",
            "Upload",
            "Daily average",
            "Uptime",
            "Downtime",
        )
    ]
    assert card_positions == sorted(card_positions)
    for label in ("Total Usage", "Download", "Upload", "Daily average"):
        card = cards.split(f">{label}</p>", 1)[1].split("</div>", 1)[0]
        assert "<details" not in card
    route = (ROOT / "app/web/admin/customers.py").read_text()
    stats_route = route.split("def person_detail_stats(", 1)[1].split("@router.get", 1)[
        0
    ]
    assert "query_customer_statistics_availability(" in stats_route
    assert "StatisticsPeriod(usage_result.period.value)" in stats_route
    assert "usage_start_at=usage_result.effective_start_at" in stats_route
    assert "usage_end_at=usage_result.effective_end_at" in stats_route
    assert "usage_result.date_range.start_date" in stats_route
    assert "usage_result.date_range.end_date" in stats_route
    assert "query_customer_availability(" not in stats_route
    assert "AvailabilitySnapshot" not in stats_route
    portal_route = (
        (ROOT / "app/web/customer/routes.py")
        .read_text()
        .split("def customer_usage(", 1)[1]
        .split("@router.get", 1)[0]
    )
    assert "query_usage_page(" in portal_route
    assert "query_customer_statistics_availability(" in portal_route
    assert "require_customer_subscriber_id(" in portal_route
    assert "StatisticsPeriod(usage_result.period.value)" in portal_route
    assert "usage_start_at=usage_result.effective_start_at" in portal_route
    assert "usage_end_at=usage_result.effective_end_at" in portal_route


def test_statistics_owner_uses_only_authoritative_period_evidence():
    source = (ROOT / "app/services/customer_service_level.py").read_text()
    query = source.split("def query_customer_statistics_availability(", 1)[1].split(
        "def _complete_verdict", 1
    )[0]
    assert "lifecycle_history_for_period(" in query
    assert "_availability_evidence(" in query
    assert "get_current_path" not in query
    assert "Ticket" not in query
    assert "AvailabilitySnapshot" not in query
    assert "statistics_period_bounds(query)" in query
    assert "for subscription in subscriptions" in query
    assert "latest_activity = max(" in query
    assert "services=(selected[1],) if selected is not None else ()" in query
