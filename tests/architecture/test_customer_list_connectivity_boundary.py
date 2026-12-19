"""Customer-list connectivity stays a projection of the RADIUS read owner."""

from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]


def test_customer_list_does_not_read_radius_tables_or_decide_freshness():
    source = (PROJECT_ROOT / "app/services/web_customer_lists.py").read_text(
        encoding="utf-8"
    )
    template = (
        PROJECT_ROOT / "templates/admin/customers/_table_columns.html"
    ).read_text(encoding="utf-8")

    assert "subscription_session_snapshots(db, active_subscriptions)" in source
    assert "RadiusActiveSession" not in source
    assert "RadiusAccountingSession" not in source
    assert "ACTIVE_SESSION_FRESHNESS" not in source
    assert "customer.connectivity.presentation" in template
    assert "customer.connectivity.state" not in template
