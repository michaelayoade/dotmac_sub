"""The filtered plan count remains a typed billing-owned read."""

from inspect import signature

from app.services import web_reports_extended
from app.services.billing import reporting
from app.services.sot_registry.registry import owning_service_for


def test_usage_by_plan_query_has_one_registered_read_owner() -> None:
    owner = owning_service_for("subscription movement and per-offer report counts")
    assert owner is not None
    assert owner.name == "financial.billing_reporting"

    query = signature(reporting.get_subscription_count_by_offer)
    assert query.parameters["query"].annotation == "UsageByPlanQuery"
    assert query.return_annotation == "UsageByPlanResult"

    presenter = signature(web_reports_extended.get_usage_by_plan_data)
    assert presenter.parameters["query"].annotation == (
        "billing_reporting.UsageByPlanQuery"
    )
    assert presenter.return_annotation == "billing_reporting.UsageByPlanResult"
