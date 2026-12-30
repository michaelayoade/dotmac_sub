import re
from pathlib import Path

from app.services.admin_workflow_guidance import (
    HELP_NAVIGATION,
    HELP_ONLY_GUIDANCE,
    WORKFLOW_GUIDANCE,
    AdminKnowledgeProjectionQuery,
    AdminKnowledgeRetrievalQuery,
    build_knowledge_projection,
    guidance_categories,
    guidance_for_path,
    help_actions_for,
    retrieve_knowledge,
    search_guidance,
)
from scripts.architecture.workflow_guidance_gate import validation_errors


def test_every_guide_has_plain_language_content_and_a_route() -> None:
    assert len(WORKFLOW_GUIDANCE) >= 20
    for guide in WORKFLOW_GUIDANCE:
        assert guide.id
        assert guide.title
        assert guide.purpose
        assert guide.steps
        selectors = (*guide.route_prefixes, *guide.route_templates)
        assert selectors
        assert all(route.startswith("/admin") for route in selectors)
        assert all(
            route.startswith("/admin") for route in guide.excluded_route_prefixes
        )


def test_work_order_and_lead_intake_guidance_matches_the_updated_admin_flows() -> None:
    work_orders = guidance_for_path("/admin/dispatch/work-orders")
    assert work_orders is not None
    assert work_orders.id == "work-orders"
    work_order_copy = " ".join((*work_orders.steps, *work_orders.notes))
    assert "eligible project task" in work_order_copy
    assert "do not submit Create Work Order again" in work_order_copy

    lead_intake = guidance_for_path("/admin/sales/lead-intake/new")
    assert lead_intake is not None
    assert lead_intake.id == "sales-lead-intake"
    assert "rollout state" in " ".join((*lead_intake.steps, *lead_intake.notes))
    assert len(help_actions_for(lead_intake)) == 4


def test_automation_center_guidance_explains_the_read_only_boundary() -> None:
    guide = guidance_for_path("/admin/automation")

    assert guide is not None
    assert guide.id == "automation-center"
    content = " ".join((*guide.steps, *guide.notes)).lower()
    assert "workflows" in content
    assert "client scripts" in content
    assert "server scripts" in content
    assert "recent execution evidence" in content
    assert "read-only" in content
    assert "custom fields" in content


def test_survey_guidance_explains_report_scope_and_individual_answers() -> None:
    guide = guidance_for_path("/admin/surveys/survey-id")

    assert guide is not None
    assert guide.id == "surveys"
    content = " ".join(guide.steps).lower()
    for phrase in (
        "feedback report",
        "satisfaction",
        "reliability",
        "excluded or missing answers",
        "not unique customers",
        "expand an individual submission",
        "removed questions",
        "all saved submissions",
        "latest 200",
    ):
        assert phrase in content


def test_ncc_guidance_explains_customer_scope_and_filing_review() -> None:
    guide = guidance_for_path("/admin/reports/ncc-complaints")

    assert guide is not None
    assert guide.id == "ncc-complaints-report"
    content = " ".join((*guide.steps, *guide.notes)).lower()
    assert "customer ticket values" in content
    assert "infrastructure" in content
    assert "customerless tickets are excluded" in content
    assert "not yet filable" in content
    assert "choose columns" in content
    assert "open details" in content
    assert "show all" in content
    assert "reset to default" in content
    assert guidance_for_path("/admin/reports/ncc-complaints/mappings") == guide
    assert "ncc data dictionary and validated template" in content
    assert "resolve all errors before publishing" in content
    assert {action.id for action in help_actions_for(guide)} == {
        "select-report-week",
        "validate-complaints",
        "choose-complaint-columns",
        "export-ncc-csv",
        "submit-ncc-csv",
    }


def test_ncc_financial_guidance_respects_view_and_export_permissions() -> None:
    guide = guidance_for_path("/admin/reports/ncc-pack")
    assert guide is not None
    assert guide.id == "ncc-regulatory-pack"

    reporting_only = build_knowledge_projection(
        AdminKnowledgeProjectionQuery(frozenset({"reports:billing:read"}))
    )
    assert guide.id not in {document.id for document in reporting_only.documents}

    reader = build_knowledge_projection(
        AdminKnowledgeProjectionQuery(frozenset({"reports:ncc:read"}))
    )
    reader_guide = next(
        document for document in reader.documents if document.id == guide.id
    )
    assert {action.id for action in reader_guide.actions} == {
        "select-financial-year",
        "review-ncc-financials",
    }

    exporter = build_knowledge_projection(
        AdminKnowledgeProjectionQuery(
            frozenset({"reports:ncc:read", "reports:ncc:export"})
        )
    )
    export_guide = next(
        document for document in exporter.documents if document.id == guide.id
    )
    assert "export-ncc-financials" in {action.id for action in export_guide.actions}


def test_subscription_lifecycle_guide_includes_plan_changes() -> None:
    guide = guidance_for_path("/admin/catalog/subscriptions/123")
    assert guide is not None
    assert guide.id == "subscription-lifecycle"
    assert "subscription-lifecycle" in {
        article.id for article in search_guidance(query="plan")
    }
    assert "Subscriptions" in guidance_categories()


def test_test_connection_guidance_explains_early_end() -> None:
    guide = guidance_for_path(
        "/admin/customers/person/customer-id/subscriptions/subscription-id/test-connection/end"
    )
    assert guide is not None
    assert guide.id == "subscription-test-connection"
    action = next(
        item for item in help_actions_for(guide) if item.id == "end-test-connection"
    )
    assert action.permission == "subscription:test_connection"
    assert "reason" in " ".join(action.steps).lower()
    assert "network rules" in " ".join(action.steps).lower()


def test_getting_started_is_the_first_help_category() -> None:
    categories = guidance_categories()

    assert categories[:2] == ("Getting started", "Administration")


def test_ai_knowledge_projection_is_permission_filtered_and_deterministic() -> None:
    customer_read = build_knowledge_projection(
        AdminKnowledgeProjectionQuery(
            permission_keys=frozenset({"customer:read"}),
        )
    )
    repeated = build_knowledge_projection(
        AdminKnowledgeProjectionQuery(
            permission_keys=frozenset({"customer:read"}),
        )
    )

    document_ids = {document.id for document in customer_read.documents}
    assert "find-customer" in document_ids
    assert "billing-overview" not in document_ids
    assert "team-inbox" not in document_ids
    assert customer_read.source_watermark == repeated.source_watermark
    assert len(customer_read.source_watermark) == 64


def test_ai_knowledge_projection_removes_unpermitted_action_steps() -> None:
    read_only = build_knowledge_projection(
        AdminKnowledgeProjectionQuery(
            permission_keys=frozenset({"support:ticket:read"}),
        )
    )
    writer = build_knowledge_projection(
        AdminKnowledgeProjectionQuery(
            permission_keys=frozenset({"support:ticket:read", "support:ticket:update"}),
        )
    )

    read_inbox = next(
        document for document in read_only.documents if document.id == "team-inbox"
    )
    write_inbox = next(
        document for document in writer.documents if document.id == "team-inbox"
    )
    read_action_ids = {action.id for action in read_inbox.actions}
    write_action_ids = {action.id for action in write_inbox.actions}
    assert "take-over-conversation" not in read_action_ids
    assert "claim-reply" not in read_action_ids
    assert "take-over-conversation" in write_action_ids
    assert "claim-reply" in write_action_ids
    assert read_only.source_watermark != writer.source_watermark


def test_ai_knowledge_retrieval_ranks_only_permitted_action_content() -> None:
    read_only = retrieve_knowledge(
        AdminKnowledgeRetrievalQuery(
            permission_keys=frozenset({"support:ticket:read"}),
            query="claim reply",
        )
    )
    writer = retrieve_knowledge(
        AdminKnowledgeRetrievalQuery(
            permission_keys=frozenset({"support:ticket:read", "support:ticket:update"}),
            query="claim reply",
        )
    )

    assert writer.matches
    assert writer.matches[0].document.id == "team-inbox"
    assert writer.matches[0].score > 0
    assert writer.matches[0].matched_terms == ("claim", "reply")
    assert all(
        action.id != "claim-reply"
        for match in read_only.matches
        for action in match.document.actions
    )
    assert any(
        action.id == "claim-reply"
        for match in writer.matches
        for action in match.document.actions
    )
    assert writer.source_watermark != read_only.source_watermark


def test_ai_knowledge_retrieval_is_bounded_deterministic_and_stateless() -> None:
    query = AdminKnowledgeRetrievalQuery(
        permission_keys=frozenset({"customer:read"}),
        query="customer account service",
        limit=2,
    )

    first = retrieve_knowledge(query)
    repeated = retrieve_knowledge(query)
    empty = retrieve_knowledge(
        AdminKnowledgeRetrievalQuery(
            permission_keys=query.permission_keys,
            query="the and how",
        )
    )

    assert first == repeated
    assert len(first.matches) <= 2
    assert first.query_terms == ("customer", "account", "service")
    assert empty.query_terms == ()
    assert empty.matches == ()
    assert len(empty.source_watermark) == 64


def test_network_monitoring_guidance_covers_deferred_views_and_permissions() -> None:
    overview = guidance_for_path("/admin/network/monitoring")
    devices = guidance_for_path("/admin/network/monitoring/devices")
    assert overview is not None and devices is not None
    assert overview.id == devices.id == "network-monitoring"
    content = " ".join((*overview.steps, *overview.notes)).lower()
    for phrase in (
        "snapshot",
        "pon outages",
        "load site & vpn status",
        "paginated inventory",
        "monitoring:write",
        "network:device:read",
    ):
        assert phrase in content
    actions = help_actions_for(overview)
    assert actions[-1].permission == "monitoring:write"


def test_network_guidance_explains_independent_map_proposal_review() -> None:
    guide = guidance_for_path("/admin/network/fiber-change-requests")

    assert guide is not None
    assert guide.id == "network-access"
    content = " ".join((*guide.steps, *guide.notes)).lower()
    assert "map v2 proposals" in content
    assert "independent reviewer" in content
    assert "network:fiber:review" in content
    assert "canonical asset change" in content


def test_inventory_guidance_describes_paged_owner_backed_lists() -> None:
    fiber = guidance_for_path("/admin/network/fiber-plant")
    cabinet = guidance_for_path("/admin/network/fdh-cabinets/example")
    core = guidance_for_path("/admin/network/core-devices")

    assert fiber is not None and fiber.id == "fiber-inventory"
    assert cabinet == fiber
    assert core is not None and core.id == "core-device-inventory"
    assert "each tab has its own search and page controls" in " ".join(fiber.steps)
    assert "inactive assets" in " ".join(fiber.notes)
    assert "full filtered inventory" in " ".join(core.steps)


def test_network_guidance_explains_map_layer_visibility_controls() -> None:
    guide = guidance_for_path("/admin/network/map")

    assert guide is not None
    content = " ".join((*guide.steps, *guide.notes)).lower()
    assert "all layers or none" in content
    assert "individual layer checkbox" in content
    assert "do not modify canonical network data" in content


def test_network_guidance_explains_ipv4_subscription_requirement() -> None:
    guide = guidance_for_path("/admin/network/ip-management/ipv4-assign")

    assert guide is not None
    assert guide.id == "network-access"
    content = " ".join((*guide.steps, *guide.notes)).lower()
    assert "select the exact customer and subscription" in content
    assert "subscriber-only ipv4 assignment is refused" in content
    assert "device record" in content


def test_specific_workflow_routes_override_or_reject_broad_sections() -> None:
    expected = {
        "/admin/dashboard": "admin-workspace",
        "/admin/customers": "find-customer",
        "/admin/customers/wizard": "create-customer",
        "/admin/customers/person/customer-id": "customer-detail",
        "/admin/customers/person/customer-id/subscriptions/subscription-id/test-connection": "subscription-test-connection",
        "/admin/catalog/subscriptions/new": "new-subscription",
        "/admin/catalog/subscriptions/subscription-id": "subscription-lifecycle",
        "/admin/catalog/subscriptions/subscription-id/access/move": "service-access",
        "/admin/network": "network-access",
        "/admin/dispatch/work-orders/work-order-id": "work-order-expenses",
        "/admin/projects/project-id/edit": "project-authoring",
        "/admin/projects/tasks/task-id": "project-task-subtasks",
        "/admin/projects/templates/template-id/tasks/editor": "project-template-plans",
        "/admin/sales/sales-order/order-id": "sales-orders",
        "/admin/billing": "billing-overview",
        "/admin/billing/payments/reconciliation": "payment-reconciliation",
        "/admin/support/tickets/ticket-id": "support-tickets",
        "/admin/system/ticket-settings": "ticket-settings",
        "/admin/system/table-columns": "table-columns-settings",
        "/admin/system/table-columns/customers": "table-columns-settings",
        "/admin/inbox/manager-ai": "team-inbox",
        "/admin/network/olts": "olt-operational-health",
    }
    for path, guide_id in expected.items():
        guide = guidance_for_path(path)
        assert guide is not None
        assert guide.id == guide_id

    for unrelated_path in (
        "/admin/support/automation",
        "/admin/support/assignment-rules",
    ):
        assert guidance_for_path(unrelated_path) is None


def test_table_columns_guidance_explains_admin_and_staff_views() -> None:
    guide = guidance_for_path("/admin/system/table-columns")
    assert guide is not None
    content = " ".join((*guide.steps, *guide.notes)).lower()
    assert "settings hub > table columns" in content
    assert "select defaults up to the module limit" in content
    assert "existing staff choices" in content
    assert "system settings write permission" in content
    assert any(
        action.permission == "system:settings:write"
        for action in help_actions_for(guide)
    )
    assert any(
        "table-columns-settings" in section.guide_ids for section in HELP_NAVIGATION
    )


def test_customer_detail_guidance_explains_service_extension_states() -> None:
    guide = next(item for item in WORKFLOW_GUIDANCE if item.id == "customer-detail")

    content = " ".join((*guide.steps, *guide.notes)).lower()
    for state in ("pending", "applied", "canceled", "reversed"):
        assert state in content
    assert "billing-date impact" in content


def test_customer_detail_guidance_explains_stale_payment_intent_cancellation() -> None:
    guide = guidance_for_path("/admin/customers/person/customer-id/payment-intents")

    assert guide is not None
    assert guide.id == "customer-detail"
    content = " ".join((*guide.steps, *guide.notes)).lower()
    assert "cancel stale intent" in content
    assert "exact submitted proof" in content
    assert "no payment was received" in content
    assert "rejects its linked proof and cancels the intent together" in content
    assert "allowing the customer to start a new payment" in content


def test_project_guidance_explains_customer_typeahead_selection() -> None:
    guide = guidance_for_path("/admin/projects/new")

    assert guide is not None
    assert guide.id == "project-authoring"
    content = " ".join((*guide.steps, *guide.notes)).lower()
    assert "account id" in content
    assert "choose the matching result" in content
    assert "clear the customer field" in content
    assert "selected customer account" in content


def test_project_template_and_subtask_guidance_explains_revision_scope() -> None:
    template_guide = guidance_for_path(
        "/admin/projects/templates/template-id/tasks/editor"
    )
    task_guide = guidance_for_path("/admin/projects/tasks/task-id")

    assert template_guide is not None
    assert template_guide.id == "project-template-plans"
    template_content = " ".join((*template_guide.steps, *template_guide.notes)).lower()
    assert "new revision" in template_content
    assert "does not alter projects that already use the template" in template_content
    assert "all of its active subtasks are done" in template_content

    assert task_guide is not None
    assert task_guide.id == "project-task-subtasks"
    task_content = " ".join((*task_guide.steps, *task_guide.notes)).lower()
    assert "only to one project" in task_guide.purpose.lower()
    assert "preserves ad-hoc work" in task_content
    assert "read-only history" in task_content


def test_sales_quote_guidance_explains_direct_customer_subject() -> None:
    guide = guidance_for_path("/admin/sales/quotes/new")

    assert guide is not None
    assert guide.id == "sales-quotes"
    content = " ".join((*guide.steps, *guide.notes)).lower()
    assert "exactly one lead or customer" in content
    assert "does not create a lead" in content
    assert "does not" in content and "party binding" in content
    assert "reuses the existing active subscriber" in content
    assert "approve for payment" in content
    assert "material quote changes require a new review" in content


def test_sales_order_guidance_separates_funding_from_service_setup() -> None:
    guide = guidance_for_path("/admin/sales/sales-order/order-id")

    assert guide is not None
    assert guide.id == "sales-orders"
    content = " ".join((*guide.steps, *guide.notes)).lower()
    assert "record payment" in content
    assert "customer account credit" in content
    assert "does not create a subscription" in content
    assert "ip assignment" in content
    assert "create the subscription" in content
    assert "initial invoice only when billing should begin" in content


def test_manager_ai_guidance_explains_question_and_answer_workflow() -> None:
    guide = guidance_for_path("/admin/inbox/manager-ai")

    assert guide is not None
    assert guide.id == "team-inbox"
    content = " ".join((*guide.steps, *guide.notes)).lower()
    assert "period review" in content
    assert "ask ai" in content
    assert "response under answer" in content
    assert "html-like text remains plain text" in content
    assert "verify ai advice" in content


def test_team_inbox_guidance_explains_lazy_customer_link_search() -> None:
    guide = guidance_for_path("/admin/inbox/conversation-id")

    assert guide is not None
    assert guide.id == "team-inbox"
    content = " ".join((*guide.steps, *guide.notes)).lower()
    assert "click existing customer to load likely matches" in content
    assert "type at least two characters" in content
    assert "search all active customers" in content
    assert "choose the exact result" in content
    assert "link customer" in content


def test_team_inbox_guidance_explains_unavailable_assignment_totals() -> None:
    guide = guidance_for_path("/admin/inbox")

    assert guide is not None
    assert guide.id == "team-inbox"
    content = " ".join((*guide.steps, *guide.notes)).lower()
    assert "assignment totals" in content
    assert "show as unavailable" in content
    assert "conversations remain accessible" in content


def test_smtp_sender_guidance_explains_keyring_and_mailbox_route_mapping() -> None:
    guide = guidance_for_path("/admin/system/email")

    assert guide is not None
    assert guide.id == "smtp-senders"
    content = " ".join((*guide.steps, *guide.notes)).lower()
    assert "settings-encryption keyring" in content
    assert "secret/settings/crypto#settings_encryption_keyring" in content
    assert "reply sender" in content
    assert "mailbox route" in content
    assert "recreate api and celery" in content


def test_workflow_change_without_guidance_update_fails_gate() -> None:
    assert validation_errors(
        (__import__("pathlib").PurePosixPath("app/web/admin/reports.py"),)
    )
    assert not validation_errors(
        (
            __import__("pathlib").PurePosixPath("app/web/admin/reports.py"),
            __import__("pathlib").PurePosixPath(
                "app/services/admin_workflow_guidance.py"
            ),
        )
    )


def test_service_extension_guidance_explains_blocked_apply() -> None:
    guide = guidance_for_path("/admin/billing/service-extensions/example/apply")

    assert guide is not None
    assert guide.id == "service-extension"
    content = " ".join(guide.steps).lower()
    assert "blocks the requester from applying their own extension" in content
    assert "reference id" in content
    assert "prior compensation" in content


def test_regional_performance_guidance_explains_blank_region_scope() -> None:
    guide = guidance_for_path("/admin/reports/regional-performance")

    assert guide is not None
    assert guide.id == "regional-performance-report"
    content = " ".join(guide.steps).lower()
    assert "leave region blank" in content
    assert "all configured regions" in content
    assert "show pop sites by region" in content
    assert "export follow the current view" in content


def test_project_infrastructure_guide_is_linked_and_searchable() -> None:
    for path in ("/admin/projects", "/admin/projects/new", "/admin/projects/123/edit"):
        guide = guidance_for_path(path)
        assert guide is not None
        assert guide.id == "project-authoring"
    assert "project-authoring" in {
        guide.id for guide in search_guidance(query="cable rerun")
    }


def test_vendor_route_guidance_covers_optional_admin_proposals() -> None:
    guide = guidance_for_path("/admin/network/fiber-map/new")
    fiber_map_guide = guidance_for_path("/admin/network/fiber")

    assert guide is not None
    assert guide.id == "vendor-routes"
    assert fiber_map_guide is not None
    assert fiber_map_guide.id == "vendor-routes"
    content = " ".join((*guide.steps, *guide.notes)).lower()
    assert "project and work order links are optional" in content
    assert "no vendor quote is required" in content
    assert "staff-owned proposals remain separate" in content


def test_field_verification_map_guidance_explains_loading_and_retry() -> None:
    guide = guidance_for_path("/admin/network/fiber-field-verification-map")

    assert guide is not None
    assert guide.id == "fiber-evidence-lists"
    content = " ".join(guide.steps).lower()
    assert "loads the complete source overlay" in content
    assert "reload the page to retry" in content
    assert "filters change only the visible map" in content


def test_support_ticket_guidance_separates_editing_from_assignment() -> None:
    guide = guidance_for_path("/admin/support/tickets/123")

    assert guide is not None
    assert guide.id == "support-tickets"
    content = " ".join((*guide.steps, *guide.notes)).lower()
    assert "ordinary ticket editing" in content
    assert "ticket-update authority" in content
    assert "assignment details" in content
    assert "submit once" in content
    assert "button is disabled" in content
    assert "attachment or form validation" in content
    assert "infrastructure tickets stay customerless" in content
    assert "affected-customer count" in content
    assert "core links manually" in content


def test_ticket_sla_report_guidance_explains_current_scope_and_drilldowns() -> None:
    guide = guidance_for_path("/admin/reports/ticket-sla")

    assert guide is not None
    assert guide.id == "ticket-sla-report"
    content = " ".join((*guide.steps, *guide.notes)).lower()
    assert "currently breaching divided by currently open" in content
    assert "matching not-closed ticket queue" in content
    assert "closed, canceled, and merged tickets do not contribute" in content
    assert "unassigned region" in content


def test_support_csat_report_guidance_is_route_specific() -> None:
    guide = guidance_for_path("/admin/reports/support-csat")

    assert guide is not None
    assert guide.id == "support-csat-report"
    content = " ".join((*guide.steps, *guide.notes)).lower()
    assert "historical snapshots" in content
    assert "export csv" in content


def test_payment_guidance_explains_funded_prepaid_renewal() -> None:
    guide = guidance_for_path("/admin/billing/payments/123")

    assert guide is not None
    assert guide.id == "payments"
    content = " ".join((*guide.steps, *guide.notes)).lower()
    assert "creates and pays one invoice" in content
    assert "complete prepaid charge is unavailable" in content
    assert "billing date is not moved" in content


def test_invoice_guidance_explains_configured_account_vat_lock() -> None:
    guide = guidance_for_path("/admin/billing/invoices/new")

    assert guide is not None
    assert guide.id == "invoice"
    content = " ".join((*guide.steps, *guide.notes)).lower()
    assert "active configured vat rate" in content
    assert "locks manual tax selection" in content
    assert "applies the account vat exactly once" in content
    assert "without configured vat keep manual tax selection" in content
    assert "vat-exempt customer is not charged" in content

    actions = {action.id: action for action in help_actions_for(guide)}
    create_content = " ".join(actions["create-review-invoice"].steps).lower()
    assert "locks manual tax selection" in create_content


def test_admin_guidance_uses_one_accessible_centered_modal() -> None:
    layout = Path("templates/layouts/admin.html").read_text(encoding="utf-8")
    control = Path("templates/components/ui/workflow_help.html").read_text(
        encoding="utf-8"
    )
    placement = Path("static/js/admin-workflow-help.js").read_text(encoding="utf-8")
    billing = Path("templates/admin/billing/index.html").read_text(encoding="utf-8")

    assert "{% block workflow_guidance %}" in layout
    assert (
        '{% from "components/ui/workflow_help.html" import workflow_help_control with context %}'
        in layout
    )
    assert "data-admin-workflow-help-staging" in layout
    assert "admin-workflow-help.js" in layout
    assert "data-admin-workflow-help-control" in control
    assert 'document.querySelectorAll("main h1")' in placement
    assert '[role="dialog"], [hidden], [x-cloak]' in placement
    assert "data-admin-workflow-title-group" in placement
    assert "htmx:afterSwap" in placement
    assert 'aria-label="How this page works: {{ workflow_guide.title }}"' in control
    assert 'aria-haspopup="dialog"' in control
    assert 'aria-modal="true"' in control
    assert 'x-trap.inert.noscroll="workflowHelpOpen"' in control
    assert "items-center justify-center" in control
    assert 'button_class="h-10 w-10"' in control
    assert "h-7 w-7" in control
    assert "bg-slate-100" in control
    assert "dark:bg-slate-800" in control
    assert "{{ workflow_guide.purpose }}" in control
    assert "Page Overview" in control
    assert "admin_help_actions_for(workflow_guide)" in control
    assert "Showing actions available to your role" in control
    assert "if not action.permission or can(request, action.permission)" in control
    assert "?article={{ workflow_guide.id|urlencode }}" in control
    assert "billingHelpOpen" not in billing


def test_period_review_guidance_explains_manual_approval_and_reserved_cash() -> None:
    guide = guidance_for_path("/admin/billing/service-period-review")
    assert guide is not None
    assert guide.id == "service-period-review"
    assert (
        guidance_for_path(
            "/admin/billing/service-period-review/outage/decision-id/approve"
        )
        is guide
    )
    content = " ".join((*guide.steps, *guide.notes)).lower()
    for requirement in (
        "held purchase money",
        "provider evidence",
        "unknown outcomes",
        "different from the maker",
        "before finance approval",
        "evidence changed",
    ):
        assert requirement in content
    actions = {action.id: action for action in help_actions_for(guide)}
    assert actions["approve-outage"].permission == "billing:outage_compensation:approve"
    assert (
        actions["recover-purchase"].permission
        == "billing:prepaid_reconciliation:repair"
    )


def test_every_help_guide_has_complete_action_sections() -> None:
    guides = (*WORKFLOW_GUIDANCE, *HELP_ONLY_GUIDANCE)
    assert len(guides) >= 79
    for guide in guides:
        actions = help_actions_for(guide)
        assert actions, guide.id
        assert len({action.id for action in actions}) == len(actions)
        covered_steps = tuple(step for action in actions for step in action.steps)
        assert sorted(covered_steps) == sorted(guide.steps), guide.id
        assert all(action.title and action.steps for action in actions)


def test_help_navigation_matches_sidebar_destinations_and_contextual_lookup() -> None:
    labels = {section.label for section in HELP_NAVIGATION}
    sidebar = Path("templates/components/navigation/admin_sidebar.html").read_text(
        encoding="utf-8"
    )
    sidebar_labels = set(re.findall(r'(?<!sub)nav_link\("([^"]+)"', sidebar))
    sidebar_labels.remove("Help center")
    sidebar_labels.add("Vendors")

    assert labels == sidebar_labels
    guide_ids = {guide.id for guide in (*WORKFLOW_GUIDANCE, *HELP_ONLY_GUIDANCE)}
    navigation_guide_ids = {
        guide_id for section in HELP_NAVIGATION for guide_id in section.guide_ids
    }
    assert navigation_guide_ids == guide_ids
    for path, guide_id in (
        ("/admin/workqueue", "workqueue"),
        ("/admin/surveys", "surveys"),
    ):
        guide = guidance_for_path(path)
        assert guide is not None
        assert guide.id == guide_id


def test_help_center_uses_sidebar_sections_and_action_anchors() -> None:
    help_template = Path("templates/admin/help/index.html").read_text(encoding="utf-8")

    assert "<details" in help_template
    assert "group.articles" in help_template
    assert "selected_article.actions" in help_template
    assert 'href="#action-{{ action.id }}"' in help_template
    assert 'id="action-{{ action.id }}"' in help_template
    assert "Showing actions available to your role" not in help_template


def test_customer_list_uses_shared_workflow_help_placement() -> None:
    customer_list = Path("templates/admin/customers/index.html").read_text(
        encoding="utf-8"
    )

    assert "workflow_guidance" not in customer_list
    assert "workflow_help_control" not in customer_list


def test_olt_guidance_explains_canonical_status_and_evidence_freshness() -> None:
    guide = guidance_for_path("/admin/network/olts/olt-id")

    assert guide is not None
    assert guide.id == "olt-operational-health"
    content = " ".join((*guide.steps, *guide.notes)).lower()
    assert "working or not working" in content
    assert "administrative active or inactive" in content
    assert "fresh successful native olt poll" in content
    assert "linked monitoring record" in content
    assert "active" in content and "current" in content


def test_walled_garden_page_has_its_own_guide() -> None:
    guide = guidance_for_path("/admin/system/config/walled-garden")
    assert guide is not None
    assert guide.id == "walled-garden"
    settings = guidance_for_path("/admin/system/config/radius")
    assert settings is not None
    assert settings.id == "settings"


def test_ticket_settings_guidance_explains_infrastructure_policy() -> None:
    guide = guidance_for_path("/admin/system/ticket-settings")
    assert guide is not None
    assert guide.id == "ticket-settings"
    content = " ".join((*guide.steps, *guide.notes)).lower()
    assert "manual target" in content
    assert "saved explicit manual origin" in content
    assert "correct the retained draft" in content
    assert "cancel reloads the saved settings" in content
    actions = {action.id: action for action in help_actions_for(guide)}
    assert (
        actions["configure-infrastructure-types"].permission == "system:settings:write"
    )


def test_customer_connection_types_page_has_its_own_guide() -> None:
    guide = guidance_for_path("/admin/system/customer-connection-types")

    assert guide is not None
    assert guide.id == "customer-connection-types"
    content = " ".join((*guide.steps, *guide.notes)).lower()
    assert "deactivation preserves existing customer assignments" in content
    actions = {action.id: action for action in help_actions_for(guide)}
    assert (
        actions["save-customer-connection-type"].permission == "system:settings:write"
    )
    assert (
        actions["deactivate-customer-connection-type"].permission
        == "system:settings:write"
    )


def test_subledger_opening_correction_pages_have_their_own_guide() -> None:
    base = "/admin/billing/accounts/11111111-1111-1111-1111-111111111111"
    for suffix in ("", "/preview", "/confirm"):
        path = f"{base}/subledger-opening/NGN/correction{suffix}"
        guide = guidance_for_path(path)
        assert guide is not None, path
        assert guide.id == "subledger-opening-correction", path
    account = guidance_for_path(base)
    assert account is not None
    assert account.id == "billing-accounts"


def test_mfa_removal_guides_state_the_controls() -> None:
    staff = guidance_for_path("/admin/system/users/abc")
    assert staff is not None and staff.id == "system-user-mfa-removal"
    staff_text = " ".join((*staff.steps, *staff.notes)).lower()
    for phrase in ("reason", "admin role", "your own mfa", "emailed", "break-glass"):
        assert phrase in staff_text
    reseller = guidance_for_path("/admin/resellers/abc")
    assert reseller is not None and reseller.id == "reseller-user-mfa-removal"
    assert "portal access" in " ".join(reseller.steps).lower()


def test_system_users_list_guidance_explains_pagination() -> None:
    guide = guidance_for_path("/admin/system/users")
    assert guide is not None and guide.id == "system-users-list"
    content = " ".join((*guide.steps, *guide.notes)).lower()
    for phrase in ("25 users", "next", "previous", "filters", "back"):
        assert phrase in content


def test_router_health_guidance_covers_badge_shadow_and_read_only_boundary() -> None:
    guide = guidance_for_path("/admin/network/routers")

    assert guide is not None
    assert guide.id == "router-health"
    content = " ".join((*guide.steps, *guide.notes)).lower()
    for phrase in (
        "health column",
        "no data",
        "shadow",
        "impact",
        "evidence",
        "fix",
        "never changes a router",
        "router:read",
    ):
        assert phrase in content
    assert guidance_for_path("/admin/network/routers/some-id") == guide
    drift = guidance_for_path("/admin/drift")
    assert drift is not None
    assert drift.id == "cross-app-drift"
    assert "router posture" in " ".join(drift.steps).lower()


def test_detected_outages_guidance_covers_lazy_routes_and_permissions() -> None:
    for path in (
        "/admin/network/detected-outages",
        "/admin/network/detected-outages/live",
        "/admin/network/detected-outages/detail",
        "/admin/network/detected-outages/branches",
        "/admin/network/detected-outages/notify",
    ):
        guide = guidance_for_path(path)
        assert guide is not None and guide.id == "detected-outages"
    content = " ".join((*guide.steps, *guide.notes)).lower()
    assert "persisted" in content
    assert "un-debounced" in content
    assert "50" in content
    assert "one pon at a time" in content
    assert "retry" in content
    permissions = {action.permission for action in help_actions_for(guide)}
    assert permissions == {"monitoring:read", "monitoring:outage_notify:send"}


def test_installed_talk_guide_explains_save_validation_and_unchanged_delivery():
    guide = guidance_for_path("/admin/integrations/nextcloud-talk/installation-id")
    assert guide is not None and guide.id == "integrations"
    content = " ".join((*guide.steps, *guide.notes))
    assert "existing notifier username and app password" in content
    assert "both settings and secrets write access" in content
    assert "without sending a notification" in content
    assert "global notification setting unchanged" in content


def test_ip_pool_labelling_guide_is_route_specific() -> None:
    from app.services import admin_workflow_guidance as guidance

    guide = guidance.guidance_for_path("/admin/network/ip-management/pools")
    assert guide is not None and guide.id == "ip-pool-labels"
    content = " ".join((guide.purpose, *guide.steps, *guide.notes))
    for needle in ("NAT", "main site", "Unlabelled", "inactive"):
        assert needle in content


def test_settings_hub_pages_explain_section_saves_and_preservation() -> None:
    for path in (
        "/admin/system/settings-hub",
        "/admin/system/settings-hub/edit/test-connection",
        "/admin/system/settings-hub/bank-accounts",
        "/admin/system/branding",
        "/admin/system/company-info",
    ):
        guide = guidance_for_path(path)
        assert guide is not None and guide.id == "settings"
        content = " ".join((*guide.steps, *guide.notes))
        for phrase in (
            "Settings Hub",
            "inherited",
            "stored secret blank",
            "Test Connection",
            "Billing Setup",
        ):
            assert phrase in content
    smtp = guidance_for_path("/admin/system/email")
    assert smtp is not None and smtp.id == "smtp-senders"
    assert "Settings Hub > Notifications" in " ".join(smtp.steps)


def test_notification_guidance_explains_bulk_history_and_recipient_filters() -> None:
    guide = guidance_for_path("/admin/notifications/bulk-message-history/example")
    assert guide is not None and guide.id == "notifications"
    text = " ".join((*guide.steps, *guide.notes))
    assert "Bulk history" in text
    assert "Initiated at" in text
    assert "provider acceptance is not confirmed delivery" in text
    assert "Filters apply before pagination" in text
    assert "summary totals always cover the complete send" in text


def test_catalog_speed_schedule_instructions() -> None:
    guide = guidance_for_path("/admin/catalog/speed-schedules")
    assert guide is not None
    assert any("Speed Schedules" in step for step in guide.steps)
