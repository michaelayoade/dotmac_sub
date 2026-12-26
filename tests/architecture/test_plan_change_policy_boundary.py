"""Plan-change explanations belong to the policy, transport choices to adapters."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from app.plan_change_policy_http import plan_change_policy_http_error
from app.services.plan_change_policy import (
    PlanChangePolicyRejected,
    PlanChangeViolationCode,
    ordered_plan_change_violations,
    plan_change_violation,
)

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize(
    "path",
    ["app/services/plan_change_policy.py", "app/services/subscription_lifecycle.py"],
)
def test_policy_and_preview_have_no_transport_dependency(path: str) -> None:
    tree = ast.parse((ROOT / path).read_text(encoding="utf-8"))
    forbidden = {"fastapi", "starlette", "jinja2", "celery"}
    imports = {
        node.module.split(".")[0]
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom) and node.module
    }
    imports.update(
        alias.name.split(".")[0]
        for node in ast.walk(tree)
        if isinstance(node, ast.Import)
        for alias in node.names
    )
    assert not imports & forbidden
    assert not {node.id for node in ast.walk(tree) if isinstance(node, ast.Name)} & {
        "HTTPException",
        "HTTPStatus",
        "RedirectResponse",
        "TemplateResponse",
    }
    assert not {
        node.attr for node in ast.walk(tree) if isinstance(node, ast.Attribute)
    } & {"commit", "rollback", "status_code"}


def test_legacy_validator_delegates_without_transport_errors() -> None:
    tree = ast.parse(
        (ROOT / "app/services/catalog/subscriptions.py").read_text(encoding="utf-8")
    )
    validator = next(
        node
        for node in tree.body
        if isinstance(node, ast.FunctionDef) and node.name == "_validate_plan_change"
    )
    names = {node.id for node in ast.walk(validator) if isinstance(node, ast.Name)}
    assert "resolve_plan_change_policy" in names
    assert "PlanChangePolicyQuery" in names
    assert "HTTPException" not in names
    assert "plan_change_policy_rejected" not in (
        ROOT / "app/services/subscription_lifecycle.py"
    ).read_text(encoding="utf-8")


@pytest.mark.parametrize("code", list(PlanChangeViolationCode))
def test_every_known_rejection_has_safe_message_and_next_action(
    code: PlanChangeViolationCode,
) -> None:
    violation = plan_change_violation(code)
    assert violation.code is code
    assert violation.message.strip()
    assert violation.next_action.strip()
    assert set(violation.as_dict()) == {"code", "message", "next_action"}
    assert not any(
        word in violation.message.lower()
        for word in ("approval id", "sponsor reference", "cost centre")
    )


def test_order_and_http_projection_preserve_every_reason() -> None:
    treatment = plan_change_violation(PlanChangeViolationCode.billing_treatment)
    inactive = plan_change_violation(PlanChangeViolationCode.inactive_offer)
    violations = ordered_plan_change_violations((inactive, treatment, treatment))
    assert violations == (treatment, inactive)
    error = plan_change_policy_http_error(PlanChangePolicyRejected(violations))
    assert error.status_code == 409
    assert error.detail == {
        **treatment.as_dict(),
        "violations": [treatment.as_dict(), inactive.as_dict()],
        "details": {
            "next_action": treatment.next_action,
            "violations": [treatment.as_dict(), inactive.as_dict()],
        },
    }
    assert (
        treatment.message
        == "This service has a sponsored billing arrangement. Contact support to review it before changing plans."
    )


@pytest.mark.parametrize(
    ("code", "status"),
    [
        (PlanChangeViolationCode.missing_offer, 404),
        (PlanChangeViolationCode.insufficient_funding, 402),
        (PlanChangeViolationCode.service_class, 409),
    ],
)
def test_http_status_is_selected_only_by_the_adapter(
    code: PlanChangeViolationCode, status: int
) -> None:
    error = PlanChangePolicyRejected((plan_change_violation(code),))
    assert not hasattr(error, "status_code")
    assert plan_change_policy_http_error(error).status_code == status


def test_registry_contract_declares_the_exact_rejection_codes() -> None:
    tree = ast.parse(
        (
            ROOT / "app/services/sot_registry/domains/service_intent_control_plane.py"
        ).read_text(encoding="utf-8")
    )
    service = next(
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "SOTService"
        and any(
            k.arg == "name"
            and isinstance(k.value, ast.Constant)
            and k.value.value == "service_intent.plan_change_policy"
            for k in node.keywords
        )
    )
    errors = next(
        node
        for node in ast.walk(service)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "ErrorContract"
    )
    declared = ast.literal_eval(
        next(k.value for k in errors.keywords if k.arg == "domain_codes")
    )
    assert declared == tuple(code.value for code in PlanChangeViolationCode)


def test_both_forms_render_owner_reasons_and_preserve_selection() -> None:
    for path in (
        "templates/customer/services/change_plan.html",
        "templates/reseller/accounts/service_change.html",
    ):
        source = (ROOT / path).read_text(encoding="utf-8")
        assert "action_readiness_panel(policy_readiness_panel" in source
        assert "violation.message" in source
        assert "violation.next_action" in source
        assert "selected_offer_id" in source
        assert "refreshed_quote" in source
        assert "selected-unavailable-plan" in source


def test_failure_projection_requires_authenticated_account_scope() -> None:
    tree = ast.parse(
        (ROOT / "app/services/customer_portal_flow_changes.py").read_text(
            encoding="utf-8"
        )
    )
    helper = next(
        node
        for node in tree.body
        if isinstance(node, ast.FunctionDef)
        and node.name == "get_change_plan_error_context"
    )
    assert "account_id" in {argument.arg for argument in helper.args.kwonlyargs}
    for path in ("app/web/customer/routes.py", "app/services/web_reseller_routes.py"):
        adapter = ast.parse((ROOT / path).read_text(encoding="utf-8"))
        calls = [
            node
            for node in ast.walk(adapter)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "get_change_plan_error_context"
        ]
        assert calls
        assert all(
            "account_id" in {keyword.arg for keyword in call.keywords} for call in calls
        )


def test_service_change_url_and_method_contract_is_preserved() -> None:
    expected = {
        "app/api/me.py": {
            ("get", "/subscriptions/{subscription_id}/service-change"),
            ("get", "/subscriptions/{subscription_id}/service-change/quote"),
            ("post", "/subscriptions/{subscription_id}/service-change"),
        },
        "app/api/reseller.py": {
            (
                "get",
                "/accounts/{account_id}/subscriptions/{subscription_id}/service-change",
            ),
            (
                "get",
                "/accounts/{account_id}/subscriptions/{subscription_id}/service-change/quote",
            ),
            (
                "post",
                "/accounts/{account_id}/subscriptions/{subscription_id}/service-change",
            ),
        },
        "app/web/customer/routes.py": {
            ("get", "/services/{subscription_id}/change"),
            ("get", "/services/{subscription_id}/change/quote"),
            ("post", "/services/{subscription_id}/change"),
        },
        "app/web/reseller/routes.py": {
            (
                "get",
                "/accounts/{account_id}/subscriptions/{subscription_id}/service-change",
            ),
            (
                "get",
                "/accounts/{account_id}/subscriptions/{subscription_id}/service-change/quote",
            ),
            (
                "post",
                "/accounts/{account_id}/subscriptions/{subscription_id}/service-change",
            ),
        },
    }
    for path, routes in expected.items():
        tree = ast.parse((ROOT / path).read_text(encoding="utf-8"))
        actual = {
            (node.func.attr, node.args[0].value)
            for node in ast.walk(tree)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr in {"get", "post"}
            and node.args
            and isinstance(node.args[0], ast.Constant)
            and isinstance(node.args[0].value, str)
        }
        assert routes <= actual


def test_admin_batch_contracts_preserve_typed_policy_violations() -> None:
    tree = ast.parse(
        (ROOT / "app/services/subscription_lifecycle_batch.py").read_text(
            encoding="utf-8"
        )
    )
    for name in ("SubscriptionBatchPreviewItem", "SubscriptionBatchOutcomeItem"):
        contract = next(
            node
            for node in tree.body
            if isinstance(node, ast.ClassDef) and node.name == name
        )
        field = next(
            node
            for node in contract.body
            if isinstance(node, ast.AnnAssign)
            and isinstance(node.target, ast.Name)
            and node.target.id == "policy_violations"
        )
        assert ast.unparse(field.annotation) == "tuple[PlanChangeViolation, ...]"
    for function, source in (
        ("preview_subscription_batch", "preview"),
        ("execute_subscription_batch", "outcome"),
    ):
        owner = next(
            node
            for node in tree.body
            if isinstance(node, ast.FunctionDef) and node.name == function
        )
        assert any(
            isinstance(node, ast.keyword)
            and node.arg == "policy_violations"
            and ast.unparse(node.value) == f"{source}.policy_violations"
            for node in ast.walk(owner)
        )


def test_all_admin_plan_change_screens_render_owner_explanations_and_actions() -> None:
    for name in ("subscription_detail", "subscriptions", "bulk_tariff_change"):
        source = (ROOT / f"templates/admin/catalog/{name}.html").read_text(
            encoding="utf-8"
        )
        assert "policy_violations" in source
        assert "violation.message" in source
        assert "violation.next_action" in source
