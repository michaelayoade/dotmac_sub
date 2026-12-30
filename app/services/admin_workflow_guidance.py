"""One operator-facing explanation for each Admin workflow.

This projection deliberately explains the workflow without deciding whether an
action is allowed.  Routes and domain owners remain authoritative for that.
The route selector is an auditable link between a page and its guide; changing
an Admin workflow requires updating this module in the same pull request.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Iterable
from dataclasses import dataclass

from app.services.integrations.registry import (
    META_CONNECTION_ADMIN_PATH,
    META_CONNECTION_READ_PERMISSION,
)
from app.services.sales.service import LEAD_READ_PERMISSION, LEAD_WRITE_PERMISSION


@dataclass(frozen=True, slots=True)
class AdminWorkflowGuidance:
    """Plain-language, read-only guidance for one staff workflow."""

    id: str
    category: str
    title: str
    audience: str
    purpose: str
    route_prefixes: tuple[str, ...]
    steps: tuple[str, ...]
    route_templates: tuple[str, ...] = ()
    excluded_route_prefixes: tuple[str, ...] = ()
    notes: tuple[str, ...] = ()

    def match_specificity(self, path: str) -> int | None:
        """Return selector specificity, preferring exact route templates."""
        if any(
            path == excluded or path.startswith(f"{excluded}/")
            for prefix in self.excluded_route_prefixes
            if (excluded := prefix.rstrip("/"))
        ):
            return None
        scores = [
            len(normalized_prefix)
            for prefix in self.route_prefixes
            if (normalized_prefix := prefix.rstrip("/"))
            and (path == normalized_prefix or path.startswith(f"{normalized_prefix}/"))
        ]
        scores.extend(
            10_000 + _template_specificity(template)
            for template in self.route_templates
            if _matches_route_template(path, template)
        )
        return max(scores, default=None)

    def matches_path(self, path: str) -> bool:
        return self.match_specificity(path) is not None


@dataclass(frozen=True, slots=True)
class AdminHelpAction:
    """One documented page action and its permission-aware instructions."""

    id: str
    title: str
    steps: tuple[str, ...]
    permission: str = ""


@dataclass(frozen=True, slots=True)
class AdminHelpNavigationSection:
    """One Admin-sidebar destination and its ordered help pages."""

    id: str
    label: str
    guide_ids: tuple[str, ...]
    permission: str = ""
    any_permissions: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class AdminKnowledgeProjectionQuery:
    """Permission scope for one read-only knowledge projection."""

    permission_keys: frozenset[str]


@dataclass(frozen=True, slots=True)
class AdminKnowledgeAction:
    """One permitted action included in an AI knowledge document."""

    id: str
    title: str
    steps: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class AdminKnowledgeDocument:
    """Permission-filtered Help Center content safe for knowledge retrieval."""

    id: str
    category: str
    title: str
    audience: str
    purpose: str
    actions: tuple[AdminKnowledgeAction, ...]
    notes: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class AdminKnowledgeProjection:
    """Immutable knowledge documents and their deployed-source watermark."""

    documents: tuple[AdminKnowledgeDocument, ...]
    source_watermark: str


@dataclass(frozen=True, slots=True)
class AdminKnowledgeRetrievalQuery:
    """Bounded lexical retrieval over one permission-filtered projection."""

    permission_keys: frozenset[str]
    query: str
    category: str = ""
    limit: int = 5


@dataclass(frozen=True, slots=True)
class AdminKnowledgeMatch:
    """One permitted knowledge document ranked for a normalized query."""

    document: AdminKnowledgeDocument
    score: int
    matched_terms: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class AdminKnowledgeRetrieval:
    """Deterministic retrieval result suitable for an advisory AI context."""

    query_terms: tuple[str, ...]
    matches: tuple[AdminKnowledgeMatch, ...]
    source_watermark: str


@dataclass(frozen=True, slots=True)
class _ActionSpec:
    id: str
    title: str
    step_indexes: tuple[int, ...]
    permission: str = ""


def _action(
    id: str,
    title: str,
    *step_indexes: int,
    permission: str = "",
) -> _ActionSpec:
    return _ActionSpec(
        id=id,
        title=title,
        step_indexes=tuple(step_indexes),
        permission=permission,
    )


def _matches_route_template(path: str, template: str) -> bool:
    """Match exact path segments, ``{name}`` placeholders, and a final ``**``."""
    path_parts = tuple(part for part in path.strip("/").split("/") if part)
    template_parts = tuple(part for part in template.strip("/").split("/") if part)
    for index, expected in enumerate(template_parts):
        if expected == "**":
            return index == len(template_parts) - 1
        if index >= len(path_parts):
            return False
        if expected.startswith("{") and expected.endswith("}"):
            continue
        if path_parts[index] != expected:
            return False
    return len(path_parts) == len(template_parts)


def _template_specificity(template: str) -> int:
    parts = tuple(part for part in template.strip("/").split("/") if part)
    literal_parts = sum(
        part != "**" and not (part.startswith("{") and part.endswith("}"))
        for part in parts
    )
    return literal_parts * 100 + len(parts)


def _guide(
    id: str,
    category: str,
    title: str,
    audience: str,
    purpose: str,
    routes: tuple[str, ...],
    *steps: str,
    route_templates: tuple[str, ...] = (),
    excluded_route_prefixes: tuple[str, ...] = (),
    notes: tuple[str, ...] = (),
) -> AdminWorkflowGuidance:
    return AdminWorkflowGuidance(
        id=id,
        category=category,
        title=title,
        audience=audience,
        purpose=purpose,
        route_prefixes=routes,
        steps=steps,
        route_templates=route_templates,
        excluded_route_prefixes=excluded_route_prefixes,
        notes=notes,
    )


# This is the canonical content inventory.  Keep steps short: the live form,
# preview, permitted actions, values, and outcomes remain the source of truth.
WORKFLOW_GUIDANCE: tuple[AdminWorkflowGuidance, ...] = (
    _guide(
        "admin-workspace",
        "Getting started",
        "Navigate the admin workspace",
        "All staff",
        "Find the right place to start customer work.",
        (),
        "Choose a work area from the sidebar.",
        "Review What's New first, then use Needs attention for live support and onboarding work that requires a decision.",
        "Use Collections this month and Overdue as the financial headline links; open a KPI to review its exact cohort before acting.",
        "Use System overview for infrastructure and audit activity rather than treating those facts as customer-attention work.",
        "Start from Customers for a person or service, and Billing for an invoice, payment, proof, credit, or reconciliation item.",
        "Open the customer detail page for work affecting one customer.",
        "Confirm the customer and owning record before using an action.",
        "Read previews, check billing and service effects, enter a clear reason, and verify the visible result.",
        route_templates=("/admin/dashboard",),
        notes=(
            "Use visible actions on the owning record; do not work from memory.",
            "Help shows only the sections, guides, and actions your role may use. Missing content does not grant access.",
            "If a session-expired page appears, use Refresh page so the same Admin page reloads with a fresh token.",
            "When unsure, stop and escalate with the record link and preview result.",
        ),
    ),
    _guide(
        "automation-center",
        "Administration",
        "Review the Automation Center",
        "Administrators and automation operators",
        "Review central automation and create workflows from code-approved options.",
        (
            "/admin/automation",
            "/admin/automation/workflows",
            "/admin/automation/client-scripts/manage",
            "/admin/automation/server-scripts",
            "/admin/automation/rules/new",
            "/admin/automation/scripts/new",
            "/admin/automation/scripts/{script_id}",
            "/admin/automation/scripts/{script_id}/edit",
            "/admin/automation/runs",
        ),
        "Confirm that your role has Automation Center access before opening the hub.",
        "Choose Workflows, Client scripts, Server scripts, or Execution history for the task you need to complete.",
        "In Workflows, choose the module and one or more owner-produced events shown by the form; workflow is the user-facing name for a central rule.",
        "Use AND, OR, and NOT condition groups to express broad matches and exceptions, such as excluding a particular ticket status.",
        "For system-backed condition values, type into the lookup field and choose a returned option; the list is loaded on demand from current system records and configuration.",
        "For recurring work, choose a scheduled event, set an interval or cron cadence and time zone, and keep scheduled triggers together; add a notification action when an operator or customer needs an update.",
        "Add only declared conditions and typed actions, then save the workflow as a draft before activation.",
        "In Client scripts, bind browser JavaScript to one registered module target and form event; use the restricted form API.",
        "Open a script to inspect its active source and SHA-256 hash. Edit creates or replaces an unpublished draft version; it does not overwrite the active version.",
        "Publish a reviewed draft to activate it for future forms, or pause a published script immediately when its behavior needs to stop. Retire only when the script should never run again.",
        "In Server scripts, bind JavaScript to one registered target and server event; request typed owner actions instead of direct database writes.",
        "Review runtime readiness before publication: server scripts require the isolated digest-pinned runtime and typed owner-command adapter.",
        "Review recent execution evidence in run history to find failed runs, then open a run to inspect the affected record, steps, and error details.",
        "If you have retry permission, continue a failed run; successful steps are skipped, and the retry result is recorded.",
        notes=(
            "Workflow and rule refer to the same central event-to-action mechanism; the technical /rules routes remain for compatibility.",
            "To review repeated temporary access, choose Network Access Control Plane → Test Connection created, set the preceding 7-day count greater than 5, and select Notify Finance with the intended team. Expired grants remain in the creation count; queued email still requires delivery confirmation.",
            "The hub is a directory. Module ownership diagnostics are not part of the operator workspace.",
            "Run history is read-only, while continuing a failed run requires the separate retry permission.",
            "A target may be scriptable before it is workflow-executable; each mechanism has its own declared capability list.",
            "Custom fields are managed in the Custom Fields center rather than by automation scripts.",
            "Server scripts use JavaScript but never run in the application process and cannot bypass module owners.",
            "Client source is browser-delivered and must contain no secrets. It runs in an opaque-origin sandbox with no parent DOM or network access; a sandbox failure blocks form validation.",
        ),
    ),
    _guide(
        "custom-fields-center",
        "Administration",
        "Manage custom fields",
        "Tenant administrators",
        "Add governed information fields to explicitly registered module records without changing their database schema.",
        ("/admin/custom-fields",),
        "Confirm that your role has hub access and the field-definition permission needed for the intended action.",
        "Choose a registered target, create a typed draft, and define its validation and placement.",
        "Review the draft contract before activating it; structural rules lock after activation.",
        "Retire a field instead of deleting it so existing values and audit history remain attributable.",
        "Enter an active field value in the custom-fields section of an eligible module's creation form when creating its record.",
        "Review the saved custom-field values on the record detail page and update them only when your role has the module and field permissions.",
        notes=(
            "Registered targets cover subscribers, projects, support tickets, work orders, leads, quotes, and sales orders; both central and module permissions apply.",
            "Active fields configured for a registered target appear on that target's creation form and detail page; inactive or unauthorized fields remain hidden.",
            "Legacy subscriber custom fields remain separately owned and are not migrated or dual-written.",
            "Sensitive values require separate read and write permissions and never appear in domain events.",
        ),
    ),
    _guide(
        "find-customer",
        "Customers",
        "Find a customer",
        "Support, billing, operations",
        "Locate and confirm a customer before acting.",
        (),
        "Search by name, phone, email, account number, business name, or known identifier.",
        "Use filters to narrow the list, including Unassigned under Region when following a regional performance link, then select the matching customer's name to open their details.",
        "Confirm contact details, billing account, service address, active service, and recent history.",
        "For bulk deletion, review the preview and confirm the selected customers, eligible count, and skipped accounts before continuing. If the impact has changed, preview again before confirming.",
        "Review the bulk result for each customer. Earlier successful deletions remain complete when a later customer is skipped or blocked; repeated selections and unknown customer types do not count as deletions.",
        notes=(
            "Billing Status shows the account lifecycle. Connectivity Status shows Online in green for a fresh active-service session, Away in amber for a stale open session, Offline in red when active services have no open session, and No active service in gray when none is active.",
            "Open a customer by selecting their name; the list has no per-row action menu.",
            "Use Choose columns to add or remove approved list fields and arrange their order. Reset restores the administrator's current defaults. Your selection is saved for your staff account in this browser; an administrator may remove fields from the picker for everyone.",
            "If records are similar, stop and compare the billing account and subscription before changing anything.",
            "The customer table and totals load after the filters. If loading fails, use Load the list directly to retry the same filters.",
            "Before a filtered bulk action, confirm the region and status filters still describe the intended customers in the preview.",
        ),
        route_templates=("/admin/customers",),
    ),
    _guide(
        "create-customer",
        "Customers",
        "Create a customer",
        "Sales, onboarding, support",
        "Create an individual or business customer ready for service or billing.",
        (),
        "Choose Individual or Business.",
        "Enter verified identity, contact, address, and service-location information.",
        "Review the profile, then create the billing account or continue to subscription setup when needed.",
        route_templates=("/admin/customers/new", "/admin/customers/wizard"),
        notes=(
            "Do not use placeholder identity data for a production customer.",
            "Payment-portal access during a suspension is not set on this form. "
            "Network operations grant it per service through the captive access "
            "policy, and only on routers whose walled garden is ready.",
        ),
    ),
    _guide(
        "customer-detail",
        "Customers",
        "Understand the customer detail page",
        "All staff",
        "Use one page to review customer, service, network, billing, ticket, and timeline context.",
        (),
        "Use Account for profile and portal access, Service for subscriptions, Network for access, Billing for financial evidence, Tickets for support, and Timeline for history.",
        "In Account > Contact details, Managed by shows the assigned reseller below Connection Type. Main means no external reseller manages this customer; staff with reseller read access can open a named reseller from that row or the current reseller link on the customer edit form.",
        "In Service > Statistics, availability uses the same UTC calculation period as usage: Current runs from service activation to now, Last covers the rolling window from 60 to 30 days ago, and Custom includes the selected end date. If usage has no resolved period, availability is unavailable. Hover or click the icon on an availability card to see active service time, connected time, confirmed provider outages, and unexplained time. Uptime is provisional when connection evidence is incomplete; unconfirmed complaints and customer device power-off do not add provider downtime.",
        "In Billing, use Extensions to review pending, applied, canceled, and reversed service-extension requests; billing-date impact appears when an extension has been applied.",
        "In Payment intents, Cancel stale intent appears only for an expired bank-transfer intent whose exact submitted proof is still unreviewed and has not created a payment.",
        "Open the linked proof, confirm from bank evidence that no payment was received, enter a clear reason, and confirm the cancellation.",
        "For portal access, confirm the contact details and impersonate only when a valid support reason requires it.",
        "Use Timeline to review recent events. Previous and Next replace only the timeline while keeping the customer page in place; if loading fails, keep the visible evidence and retry before acting.",
        "Open the specific record before performing a state-changing action.",
        "After confirming a customer message, use the send status panel to follow recipient preparation and delivery. If confirmation is lost, keep the send reference and choose Check status before submitting another send.",
        "If a prepaid funding quarantine banner appears, prepaid service cannot be created or activated until Finance captures the account's opening balance through the runbook the banner names. Only when the customer must be connected first, an admin may grant an activation override with a clear reason; revoke it once the opening is captured.",
        "To recover a customer's lost MFA device, confirm their identity and use Reset MFA in Account. A successful reset removes their factors and recovery codes and ends their active sessions; ask them to sign in again and set MFA up from the portal profile page.",
        "Before permanently deleting a customer, confirm the account and deactivate it. Business accounts and bulk deletions also require all subscriptions to be removed through their proper workflow.",
        "If deletion is blocked by linked financial, recovery, or history records, review those records with the responsible team. If the account is busy or changed during deletion, refresh it and retry; for bulk deletion, obtain a fresh preview and confirmation.",
        notes=(
            "Timeline and ledger entries are evidence; review them before deciding on a correction.",
            "Opening the customer page does not look up or save new coordinates. If Location not set appears, use the explicit location action and save confirmed coordinates; viewing the page does not update the account.",
            "A successful deletion removes the customer account and its login records, releases active IP assignments, retires active customer equipment, and saves the audit record together. If any part fails, these changes are all undone. Retained equipment and network history remain, along with the underlying person or organization record.",
            "Deletion cannot be used to erase linked financial or retained history records. An individual customer with a remaining subscription is also blocked from deletion.",
            "An activation override only admits prepaid activation. The account stays funding-quarantined, excluded from balance-based suspension and restoration, and still counts in the quarantine alert until its opening is captured.",
            "Authorized staff can open Test Connection below the Invoice icon in All Subscriptions to grant temporary full service access for troubleshooting; review the configured system-wide duration and expiry before activation. If testing finishes early, use End Test Connection on that subscription with a reason and confirmation.",
            "Canceling a stale intent rejects its linked proof and cancels the intent together, allowing the customer to start a new payment. Verified or paid evidence cannot be canceled here.",
            "The action requires permission to cancel payment intents and review payment proofs.",
            "Customer pages use a short-lived notification-choice snapshot; use the bulk notification setup workflow when provider templates need to be refreshed.",
            "Impersonation is privileged and audited. Never use it to bypass normal approval or billing controls.",
            "MFA setup requires the customer's own active session; it cannot be completed while impersonating them. Repeating a reset while MFA factors and recovery material remain cleared does not end sessions created afterward.",
        ),
        route_templates=(
            "/admin/customers/{customer_type}/{customer_id}/**",
            "/admin/customers/{subscriber_id}/availability",
            "/admin/customers/{subscriber_id}/subscriptions/{subscription_id}/sla-review",
        ),
    ),
    _guide(
        "subscription-test-connection",
        "Subscriptions",
        "Test a customer's connection",
        "Customer Experience Manager, Finance Manager, authorized engineers",
        "Temporarily enable full subscription access while troubleshooting connectivity.",
        (),
        "In the customer's All Subscriptions list, open Test Connection below the Invoice icon on the affected subscription.",
        "Review the administrator-configured system-wide duration and expected expiry before activation; initiators cannot override the duration for an individual subscription.",
        "Check the prerequisites and activate only for the displayed configured duration. The Test Connection permission is required.",
        "Check the delivery status: pending means network application is still underway; applied confirms delivery; failed requires investigation before treating service as restored.",
        "Test connectivity during the displayed interval. Outstanding bills, prolonged debt, and a missing billing baseline do not restrict this temporary access.",
        "At expiry or after an early end, current normal subscription and billing rules apply again. Review Timeline for the initiating and ending staff, activation time, duration, expected expiry, end time, and reason.",
        "If testing finishes early, use End Test Connection on that subscription line, enter a reason, and confirm the impact. The grant ends immediately; network rules and live sessions may take a moment to update.",
        route_templates=(
            "/admin/customers/{customer_type}/{customer_id}/subscriptions/{subscription_id}/test-connection",
            "/admin/customers/{customer_type}/{customer_id}/subscriptions/{subscription_id}/test-connection/end",
        ),
        notes=(
            "Test Connection does not pay invoices, change the billing baseline, or permanently change the subscription's commercial state.",
            "Security holds and missing or ambiguous network provisioning remain blockers; the configured network must support automatic expiry before activation is enabled.",
        ),
    ),
    _guide(
        "new-subscription",
        "Subscriptions",
        "Create a new subscription",
        "Sales, provisioning, operations",
        "Add a service to an existing customer.",
        (),
        "Confirm the customer and choose the service offer or plan.",
        "Enter required billing, service-location, and provisioning details.",
        "Review before saving, then confirm subscription, billing, and access state.",
        notes=(
            "A subscription is the service record, not an invoice or an access move.",
            "Creating a subscription requires the subscription:create permission.",
            "A service login and password typed here are kept for this service and used at activation. Changing them later needs the subscription:credential:update permission, updates RADIUS, and disconnects the live session only after RADIUS accepts the change.",
        ),
        route_templates=("/admin/catalog/subscriptions/new",),
    ),
    _guide(
        "service-access",
        "Subscriptions",
        "Change customer service access",
        "Network operations, provisioning",
        "Move the network access assignment for a subscription.",
        (),
        "Open the affected subscription and choose the service access move action.",
        "Review current access, router, NAS, IP, RADIUS, and session information.",
        "Select the target, provide the required reason, confirm, and verify Network afterwards.",
        route_templates=("/admin/catalog/subscriptions/{subscription_id}/access/move",),
        notes=("This is not a plan change or billing correction.",),
    ),
    _guide(
        "subscription-lifecycle",
        "Subscriptions",
        "Manage subscription lifecycle",
        "Billing, support, operations",
        "Review or change a subscription without confusing plan, lifecycle, and network-access actions.",
        (),
        "Open the subscription and choose the lifecycle action that matches the decision.",
        "Enter timing and a clear reason.",
        "Review billing and access consequences before confirming, then reopen the subscription to verify.",
        "For a plan change, select the target plan and effective timing, then confirm only when the preview matches the approved request.",
        route_templates=(
            "/admin/catalog/subscriptions",
            "/admin/catalog/subscriptions/{subscription_id}/**",
        ),
        notes=(
            "Do not use a second subscription to hide an accidental activation; use the correction workflow.",
            "Viewing the list and detail requires subscription:read; opening or saving the edit form requires subscription:update.",
            "A plan change replaces the plan; it does not move network access.",
            "Each lifecycle action needs its own permission: cancel and expire need subscription:cancel; suspend, pause, disable and vacation hold need subscription:suspend; activate, restore, resume and vacation resume need subscription:activate; renew and change plan need subscription:update.",
            "Subscription correction cancels the mistaken subscription and restores the prior one, so it needs subscription:update, subscription:cancel and subscription:activate together.",
            "Bulk actions need the matching key (activate and restore: subscription:activate; suspend: subscription:suspend; cancel: subscription:cancel; change plan: subscription:update). Bulk tariff change execute stays admin-only because it re-prices a whole offer's subscriber base.",
            "The edit page shows Send Credentials and Replace IPv4 only to users with subscription:update; users with only the additional-IP permission do not see them.",
            "The edit page never shows the stored service password. Leave the Service Password field blank to keep it, or enter a new one to replace it. Use Reveal only when you need the current password: it requires subscription:credential:reveal, and every reveal is recorded in the audit log.",
        ),
    ),
    _guide(
        "network-access",
        "Network and access",
        "Review customer network access",
        "Support, NOC, field operations",
        "Investigate service-access symptoms with customer context.",
        (),
        "Review service lifecycle, active access, outage indicators, credentials, IP information, router or NAS, and service location.",
        "Open or update a ticket when the issue needs tracked follow-up or field work.",
        "For a shared outage, open Network → Outages, use Previous and Next in Down now to inspect every root-cause page, and select Create infrastructure ticket on the open outage row before issuing field work; a failed page load keeps the current devices visible so you can retry.",
        "The infrastructure ticket has no subscriber and is linked to the outage; use the linked ticket and the outage row Resolve action for canonical follow-up.",
        "On Network Map, use Import Map to stage a KML or KMZ file for review, or Export Map to download the permitted layers; staging does not change the canonical map.",
        "On Network Map, use All layers or None to change layer visibility at once, or use an individual layer checkbox to show only the network assets needed for the investigation; wait for the asset count to finish loading before treating an empty view as evidence that data is missing.",
        "Review each staged feature's name, geometry, suggested asset type, and blocker; correct classifications before submission.",
        "Submit eligible new point assets into the existing proposal review. Route geometry and other blocked features stay staged until their separate review is complete.",
        "On the fiber map, submit supported FDH and closure moves for review; the canonical map position changes only after approval.",
        "On Fiber Change Requests, search and page pending fiber requests and pending Map V2 proposals in their separate queues. Only an independent reviewer with network:fiber:review can approve or reject a Map V2 proposal; approval applies the proposed canonical asset change.",
        "On the FDH cabinet ledger, use the active-cabinet list and page controls to find a cabinet, then use its editor for non-location details.",
        "When assigning a customer IPv4 address in IP Management, select the exact customer and subscription before saving. A subscriber-only IPv4 assignment is refused; device and management addresses belong on the device record.",
        notes=(
            "Billing locks and lifecycle state can also affect access; check Service and Billing as well.",
            "Map imports accept optional asset IDs when available and keep unsupported or sensitive features blocked for review.",
            "Layer visibility changes are local to the map view and do not modify canonical network data.",
        ),
        route_templates=(
            "/admin/network/fiber-change-requests",
            "/admin/network",
            "/admin/network/map",
            "/admin/network/ip-management/ipv4-assign",
        ),
    ),
    _guide(
        "fiber-evidence-lists",
        "Network and access",
        "Browse fiber evidence queues",
        "NOC and fiber operations",
        "Find a specific source identity or ONT review without loading every evidence row.",
        (),
        "On connectivity and point identity coverage, search the staged source list and use Previous or Next to inspect further pages. The fast list shows source facts only; choose Run complete audit before reading coverage, lifecycle, or readiness gates.",
        "On Field verification, search and page through source identities to inspect their current field evidence. Run complete audit for the full priority ordering, counts, and report digest; page-specific rows do not establish cutover readiness.",
        "On the Field verification map, the map opens first and then loads the complete source overlay. Wait for the feature count and report hashes before inspecting evidence; if the report cannot load, reload the page to retry. Filters change only the visible map, not the complete report.",
        "On Fiber trace, search by customer, account, ONT serial, or subscription ID, then page through all matches before selecting one service to trace.",
        "On ONT identity reviews, choose the observation, batch, decision, or candidate tab, then search and page within that queue. Batch rows preview three decisions; View all opens the matching decision search. The full assignment audit runs only when the candidate tab is opened.",
        notes=(
            "The complete fiber audits and their digests remain exhaustive and read-only; a filtered or paged source list never changes their gates.",
        ),
        route_templates=(
            "/admin/network/fiber-connectivity-coverage",
            "/admin/network/fiber-identity-coverage",
            "/admin/network/fiber-field-verification",
            "/admin/network/fiber-field-verification-map",
            "/admin/network/fiber-trace",
            "/admin/network/ont-identity-reviews",
        ),
    ),
    _guide(
        "fiber-inventory",
        "Network and access",
        "Find fiber plant assets",
        "NOC and fiber operations",
        "Find a cabinet, splitter, strand, or splice closure and inspect its owner-backed record.",
        (
            "/admin/network/fiber-plant",
            "/admin/network/fdh-cabinets",
            "/admin/network/splitters",
            "/admin/network/strands",
            "/admin/network/splice-closures",
        ),
        "On Fiber Plant, select the asset tab you need. The page loads that tab's first bounded result page when selected; each tab has its own search and page controls.",
        "Search by an asset name or identifier, then use Previous and Next to inspect all matching rows. Search and page changes retain the selected asset type in the URL.",
        "Open an asset for its details. Imported source identifiers and fingerprints appear under evidence details; ordinary notes remain readable text.",
        notes=(
            "The consolidated Fiber Plant ledger includes inactive assets and labels their state. Standalone lists retain their active-only scope.",
            "An empty search result describes the selected tab and filter; clear the search before concluding an asset is absent.",
        ),
    ),
    _guide(
        "core-device-inventory",
        "Network and access",
        "Find core devices",
        "NOC and network operations",
        "Find a core device without losing the meaning of filtered inventory totals.",
        (),
        "Use the Core Devices search and filters to narrow the inventory, then page through the matching devices.",
        "The summary cards count the full filtered inventory, while the table shows only the current page. Keep the filters when changing pages.",
        route_templates=("/admin/network/core-devices",),
    ),
    _guide(
        "detected-outages",
        "Network and access",
        "Review detected outages",
        "NOC and network operations",
        "Review debounced classifier incidents, then inspect live candidates and affected customers without running the whole fleet diagnosis on every page load.",
        ("/admin/network/detected-outages",),
        "Review the persisted suspected, confirmed, and clearing incidents first. Use Previous and Next to inspect the 50-row pages; the number beside the heading describes the current page.",
        "Customer Connectivity loads when selected or reached on the page. In By equipment, changing BTS, cabinet, or node type refreshes the full active equipment list automatically and clears the previous selection. Search by name when useful, then choose equipment to inspect mapped customers. Filter to those without a live session or without an open service-down ticket; this list pages 50 customers at a time.",
        "Use No live session 24h+ to review active subscriptions whose known or estimated downtime has reached 24 hours. It shows the mapped BTS and duration in days, hours, and minutes, with the longest duration first. Choose 10, 20, 50, or 100 rows and use the numbered pages to reach the full cohort; customers without a known start are excluded.",
        "Open the live network diagnosis when needed. The larger node health chart shows each classified state's count and share beside the chart and shows raw, un-debounced candidates separately from persisted incidents. If the live request or Customer Connectivity fails, keep using the incident list and retry the affected view.",
        "Select Diagnose on a candidate to inspect one domain. Page through customers 50 at a time, and on an OLT choose Load branch alerts to inspect one PON at a time.",
        "For a confirmed or clearing incident, authorized staff can open Notify to preview the affected audience and policy before confirming a send. The preview does not dispatch a notification.",
        notes=(
            "A monitoring fault means live customer sessions contradict the device check; investigate the monitoring path rather than treating it as a network outage.",
            "The persisted incident lifecycle remains the source of truth; a raw live candidate has not passed debounce.",
            "Customer Connectivity keeps customers without a live session visible after equipment recovery. A missing session alone does not confirm provider downtime. The start time comes from the confirmed outage ledger when available; a last recorded RADIUS disconnect is labeled as an estimate. Ticket details require support:ticket:read.",
        ),
    ),
    _guide(
        "network-monitoring",
        "Network and access",
        "Review network monitoring",
        "NOC and network operations",
        "Find current network exceptions and open the matching investigation view.",
        ("/admin/network/monitoring",),
        "Read the four snapshot cards and their observation time, then open NOC or Alarms for the affected cohort.",
        "Review the bounded open-alarm preview under Needs attention; use Full queue for the complete triage list.",
        "Select Check PON outages only when you need the fleetwide outage scan.",
        "Select Load site & VPN status or Load latest bandwidth when that evidence is needed; a failed panel can be retried independently.",
        "Open Devices to search the paginated inventory; older monitoring search links lead to this view.",
        "Select devices and choose a bulk action only after confirming the intended scope and consequences.",
        notes=(
            "The overview reads current owner-resolved counts; its snapshot time is the read time, not the timestamp of every underlying observation.",
            "Device bulk actions require monitoring:write. Device-detail links require network:device:read.",
        ),
    ),
    _guide(
        "router-health",
        "Network and access",
        "Read router health findings",
        "NOC, network operations",
        "Spot routers that need attention from the Health badge, then open a router to read what is wrong, why it matters and how to fix it.",
        ("/admin/network/routers",),
        "On the router list, read the Health column: it shows the most urgent open finding (Critical, High, Medium or Low), OK when nothing is open, or No data when Sub has neither a configuration snapshot nor a runtime poll for that router. Use the Health filter to list only one level.",
        "A Shadow label means findings are visible here and in the alert console but do not send notifications yet; an owner switches this on through the audited router health alert mode setting.",
        "Open a router and go to Health. Each finding shows its title, the impact, the evidence Sub observed, the fix, any known issue noted by policy, and when it was first and last seen. Open target takes you to the router or NAS the finding is about.",
        "The page also shows the last configuration snapshot and the last runtime poll. A stale time is itself a finding, so check it before trusting a clear badge.",
        "Findings come from stored configuration snapshots, the CoA service path, and a read-only status poll of the router. Fixing the router clears the finding on the next run; there is nothing to acknowledge here.",
        notes=(
            "The reconciler never changes a router. Every fix is a separate, human-approved router change.",
            "Router health does not use the Status column, which is a separate inventory field.",
            "Known exceptions (for example a retired BGP peer) live in the audited router health policy setting and expire on their date; an expired exception shows the finding again.",
            "Evidence includes management addresses, so the detail needs the router:read permission.",
        ),
    ),
    _guide(
        "ip-pool-labels",
        "Network and access",
        "Label IP pools",
        "Network team",
        "Give every IP pool a purpose, a main site and the NAS it is served by, so IP rules can later be applied by label.",
        ("/admin/network/ip-management/pools",),
        "Open IP Management, then Pools. Use the Unlabelled (N of M) button to list pools that still need labels; the count covers every pool, including inactive ones. The goal is zero unlabelled pools.",
        "Open a pool and choose Edit. Set Purpose: Customer is for subscriber addresses, Customer (NAT / CGNAT) is for subscriber addresses behind NAT, Infrastructure is for links, loopbacks and router or server addresses, and Management is for device management such as OLT or ONT management.",
        "Set Site to the pool's main site. For a pool served at several sites, pick the main one.",
        "Set Served by NAS to the NAS devices the pool is exclusive to; select several if needed. When a pool has no saved NAS yet, the list is pre-filled with the NAS from the current pool scope and RADIUS pool tags. That is only a suggestion: nothing is saved until you submit the form.",
        "A pool counts as unlabelled when Purpose or Site is empty, or when it is active, a Customer or Customer (NAT) pool, and has no NAS selected.",
        "Inactive pools can be opened and labelled, but only the labels change; the pool stays inactive and its other settings are not edited.",
        notes=(
            "Labels do not change how addresses are allocated, assigned or sent to RADIUS.",
            "Labels can be edited again at any time.",
        ),
    ),
    _guide(
        "cross-app-drift",
        "Network and access",
        "Review cross-app drift and router posture",
        "Operations, network operations",
        "See where Sub and its sibling apps disagree on shared facts, and see the router posture summary beside it.",
        ("/admin/drift",),
        "Read the severity tiles first, then filter the findings table by status, severity, check, entity or owner.",
        "Each drift finding names the condition, the entity, who owns the fix and the evidence; resolve the underlying disagreement at its owner and the finding closes on the next detection run.",
        "Above the filters, Router posture counts open router health findings by priority. With the router:read permission it also lists the most urgent ones with their impact, evidence and fix; without it you see counts only.",
        "Open a router from a posture finding to see every finding and the last snapshot and runtime poll times for that router.",
        notes=(
            "Router posture is read-only and separate from the drift table; router health findings are never written as drift findings.",
        ),
    ),
    _guide(
        "olt-operational-health",
        "Network and access",
        "Interpret OLT operational health",
        "NOC, network operations",
        "Compare OLT status in the inventory and investigate the same evidence on an OLT detail page.",
        ("/admin/network/olts",),
        "Start with the Working or Not working badge; administrative Active or Inactive is a separate inventory lifecycle.",
        "On the detail page, compare the native OLT poll, Ping, and SNMP evidence and open each timestamp tooltip when recency matters.",
        "Treat Expired or Not current evidence as historical, not as proof that the OLT is currently reachable.",
        "Use Refresh Telemetry or the explicit test actions when current verification is required, then reload the inventory comparison.",
        "On the detail page, the SSH host key line shows the recorded fingerprint and, after a mismatch, the fingerprint the OLT presented now; an administrator who has verified that fingerprint out of band can use Trust this fingerprint to pin exactly that key.",
        notes=(
            "A fresh successful native OLT poll can confirm operation even when an older ping or linked monitoring record is stale.",
            "A linked monitoring record contributes fallback evidence only while that record is active and its polling observation is current.",
        ),
    ),
    _guide(
        "ont-wifi-pppoe-actions",
        "Network and access",
        "Push WiFi, PPPoE, and resync changes to an ONT",
        "NOC, field operations",
        "Update a customer's WiFi or PPPoE settings on their ONT, or recover a device stuck out of sync after a failed push.",
        (
            "/admin/network/onts",
            "/admin/network/dispatch-reconciliation",
            "/admin/network/tr069",
        ),
        "Confirm the exact ONT by serial number, account, and OLT/port before changing anything.",
        "Use Set WiFi Password or Set WiFi SSID for a routine change; it is queued through the ONT configuration lifecycle (the same owner as the Configure tab) and delivered at the device's next check-in. Fields you do not change, such as channel and security mode, are carried forward.",
        "Force-Push WiFi Password now behaves exactly like Set WiFi Password: there is no direct push to the device. If the customer reports the change did not take effect, check the Configuration tab status and use Retry current configuration or Verify readback.",
        "Use Force Resync only after a previous attempt failed and you have checked it is safe to retry — this re-attempts the whole reconcile against the device, not just the one field you changed.",
        "If the device is on a known-slow OLT shelf, ask for the longer wait-time option so a slow OLT does not cut the change off partway through.",
        "When a configuration shows Failed or interrupted, use Verify readback on the Configuration tab to check whether the device already has the wanted settings; it only reads the device and needs the ONT to have informed ACS since the failure.",
        "A command whose delivery could not be confirmed shows Review current device state on the ONT's Operations tab and in Network > Dispatch reconciliation. Check the device first, then use Close dispatch to record whether it landed, was superseded, or is no longer wanted, with your evidence.",
        "If the Configuration tab lists the fields that still differed at the last readback, those are names only (never values); Verify readback first refreshes just the WAN or Wi-Fi part of the device it checks, so it reflects the device now rather than ACS's older copy.",
        "Use Re-bind TR-069 (OLT) on the Configuration tab for an ONT that has stopped contacting ACS. It re-issues the OLT's TR-069 server-profile bind through the management configuration lifecycle and changes no saved settings.",
        "Reboot with the automatic option falls back to an OLT reboot only when ACS has no reboot already waiting; if one is queued you are told it will run on the ONT's next check-in and no second reboot is sent.",
        "The ONT overview shows how old the OLT reading is. Readings older than the configured age (6 hours by default) are refreshed in the background, a few ONTs per OLT at a time, and never while another operation is running on that OLT.",
        notes=(
            "Close dispatch only records your verdict, evidence and name against the dispatch row. It never contacts the device, retries anything, or changes the operation's outcome; use Retry current configuration or Verify readback for device work. Do not paste passwords or keys into the evidence.",
            "When setting PPPoE, leave the WAN connection index blank unless you know it: Sub then selects an existing internet WAN container on the ONT or creates one, and never uses the management container. Creating one can take several minutes (until the ONT's next check-in); the change then resumes on its own.",
            "The ONT configuration lifecycle is the only writer of ONT, OLT and ACS state. The Service Ports tab is read-only (use Repair via configuration to open the Configure tab), the old Provision ONT button and the Configure Management IP action are retired and answer HTTP 410, and the Management IP dialog now queues its change through the lifecycle's Management section. Use Configure for every service change.",
            "Bind Internet WAN is break-glass: it writes straight to the device, is available to administrators only, needs a written reason of at least 10 characters, and is recorded in the audit log. Prefer the Configure tab's WAN section.",
            "On the TR-069 page, device jobs such as reboot and the Configure Device push are also break-glass: administrators only, labelled Break-glass, and refused without a reason of at least 10 characters that is audited before the action runs. A direct push is not recorded as desired configuration, so confirm the ONT's Configuration tab shows no drift afterwards. Linking a device, Create ONT and firmware updates are not break-glass.",
            "Force Resync is refused on purpose when the last attempt left the ONT out of sync — that is a deliberate checkpoint asking you to confirm it is safe before retrying, not a bug.",
            "A failed push does not necessarily mean nothing happened on the device; check the ONT's actual status before assuming it is still on the old settings.",
            "Retry current configuration works directly from the ONT detail page's Configuration tab. Each page view issues a fresh one-time retry key, so a retry is accepted once, and a second submission of the same page is ignored as a duplicate; reload the page to get a new key.",
            "In Assign Subscriber, select the subscriber before choosing a service subscription. Clearing the subscriber also clears and disables the subscription choices; select a subscriber again to reload its services.",
        ),
    ),
    _guide(
        "cpe-detail-wifi-actions",
        "Network and access",
        "Change WiFi SSID or password from a CPE's detail page",
        "NOC, field operations",
        "Update the WiFi SSID or password for the ONT behind a specific CPE inventory record, from that CPE's own detail page.",
        ("/admin/network/cpes",),
        "This action resolves the exact, currently active TR-069 identity for this one CPE record, then routes the change through the same owner as the ONT Configure tab — it never writes to the device directly.",
        "It will refuse, with a specific reason, if the CPE has no linked ONT, the ONT has no active service assignment, or more than one TR-069 identity or assignment is active for it at once — do not treat that as a bug; it means the identity is ambiguous and needs review before a WiFi change can be trusted.",
        "You need both network:cpe:write and network:ont:write to use this action — it exists because the change is actually applied by the ONT owner, not the CPE record itself.",
        "Unchanged WiFi fields (channel, security mode, on/off) are carried forward from the ONT's current settings automatically; you do not need to re-enter them.",
        notes=(
            "A refusal naming a missing or ambiguous identity is not something to retry blindly — check Network Explorer's assignment-drift review queue and the CPE's TR-069 link before trying again.",
            "This is the same durable, tracked delivery path as the ONT Configure tab's WiFi actions: the change is saved and applied at the device's next check-in through the normal reconcile lifecycle, not written to the device from this page directly.",
        ),
    ),
    _guide(
        "work-order-expenses",
        "Operations",
        "Record a work-order expense",
        "Field operations staff and expense managers",
        "Create, review, and track an expense claim against the exact work order.",
        (),
        "Open the exact work order and review its customer, linked ticket or project task, scope, assignment, and operational context before recording an expense.",
        (
            "Choose New Expense Claim from any work order you can open; the form "
            "becomes available after a technician is assigned and ERP categories "
            "are available."
        ),
        "Choose the intended approver from ERP's current eligible list.",
        "Use the masked ERP payment profile or choose different details for this expense, then verify the beneficiary, bank, and account before submitting.",
        "Enter the purpose, date, currency, and item details; attach required receipt evidence before submitting. The work-order route supplies the identity and cannot be edited in the form.",
        "Submission stages the claim for ERP draft creation; a manager then approves or rejects it after checking the work order, category, receipt, approver, and payment-destination evidence.",
        "Return to the work order to track draft submission, manager decision delivery, required receipt delivery, ERP acceptance, and payment separately.",
        notes=(
            "Only your claims appear in this card. A submitted claim may already have an ERP draft, but it is not approved or released for payment until the manager decision is delivered.",
            "Different payment details apply only to this expense and do not change the technician's ERP profile.",
            "The selected approver alone can approve or reject the submitted expense; ERP remains authoritative for eligibility, account verification, reimbursement, and payment.",
            "Only masked payment details are displayed. If ERP verification is unavailable or expires, verify again before submitting.",
            "Required uploaded receipts remain private and must reach the ERP claim before delivery is accepted.",
            "A submitted claim is not approved, a sent delivery is not ERP acceptance, and reimbursement and payment remain in ERP. Field completion or supervisor acceptance does not approve or pay an expense.",
        ),
        route_templates=("/admin/dispatch/work-orders/{work_order_id}",),
    ),
    _guide(
        "material-requests",
        "Operations",
        "Review and cancel material requests",
        "Field operations and material-request reviewers",
        "Track a field material request and request cancellation without overriding ERP stock authority.",
        ("/admin/operations/material-requests",),
        "Search the queue by project, ticket, or work-order reference; keep filters while changing pages or page size.",
        "Open the request and confirm its work context, requested items, priority, source warehouse, and current status.",
        "On a new request, use Sync items beside Add line when a newly active ERP item is missing, then continue the entered lines.",
        "Compare the local request state with ERP delivery, reference, and observed status before taking action; follow the separate material approval and fulfillment workflow.",
        "When cancellation is available, enter a clear reason and submit it once.",
        "For a request already accepted by ERP, treat Cancellation pending as an acknowledgement wait; refresh later for ERP's final outcome.",
        notes=(
            "ERP owns stock availability, serial allocation, issuance, and whether an accepted request can still be canceled. A submitted request, preparation recommendation, or completed visit is not proof of issued stock.",
            "Sync items refreshes the ERP item list only; it preserves entered request lines and does not refresh warehouse or stock quantities.",
            "Do not retry a pending cancellation or treat it as canceled until ERP confirms that no stock was issued.",
        ),
    ),
    _guide(
        "project-template-plans",
        "Projects",
        "Configure project template tasks and subtasks",
        "Project managers, operations administrators",
        "Define the reusable task plan that future projects receive.",
        ("/admin/projects/templates",),
        "Open the intended project template and choose Edit Tasks.",
        "Add top-level tasks, then use Add subtask for completion checks that belong under a task.",
        "Keep each subtask after its parent and select dependencies only from earlier work in the plan.",
        "Review work-order automation and evidence requirements for every task that can create field work.",
        "Save the plan as a new revision, then confirm the revision and hierarchy on the template detail page.",
        notes=(
            "Saving a template revision does not alter projects that already use the template.",
            "A parent task cannot be completed until all of its active subtasks are done.",
            "A project receives the new revision when it is created with the template or when an operator explicitly changes that project's template.",
        ),
    ),
    _guide(
        "project-task-subtasks",
        "Projects",
        "Manage project tasks and project-specific subtasks",
        "Project managers, operations",
        "Track project work and add completion checks that apply only to one project.",
        ("/admin/projects/tasks",),
        "Open the project task that owns the work and review its status, dependencies, field work, and existing subtasks.",
        "Choose Add Subtask, confirm the project and parent task, then describe the project-specific completion check.",
        "Complete every active subtask before completing its parent task. For enrolled field work, use Apply accepted field completion on the task after all registered visit requirements and reviewed replacements have current accepted evidence; then apply accepted field completion separately on the project.",
        "When changing a project's template, review the selected revision and task counts before saving.",
        "After a template change, use the current task plan for new work and open Previous template plan only when historical evidence is needed.",
        route_templates=(
            "/admin/projects/{project_ref}/tasks/{task_ref}/accepted-field-completion",
        ),
        notes=(
            "An ad-hoc subtask belongs only to this project and does not change the reusable template.",
            "Changing or clearing a project's template preserves ad-hoc work and retains the former generated plan as read-only history.",
            "Previous-plan tasks cannot be edited or used to create new field work, but their existing linked work remains available.",
        ),
    ),
    _guide(
        "project-authoring",
        "Projects",
        "Create and update projects",
        "Project managers, operations",
        "Create project work against the correct customer account or infrastructure.",
        (),
        "Open New Project or edit the project that owns the work.",
        "Search for an active customer by name, account ID, account number, subscriber number, or email, then choose the matching result.",
        "Clear the customer field when the project is intentionally not linked to a customer.",
        "For Cable Rerun, fiber or radio installation, relocation, or cross-connect infrastructure work, choose the infrastructure type, enter at least two characters, and select the matching result. Check its name and location or device details; customerless rollout needs a surveyed site or asset anchor before field issuance.",
        "Leave Infrastructure blank for customer-only work. A cable rerun can reference both a customer and infrastructure, or neither while planning.",
        "Select the appropriate template, save, and check the infrastructure on the project detail page. A template enabled for vendor work and either a customer or infrastructure prepares the vendor work record.",
        "Assign an active vendor through the vendor workflow when its work record is active and in draft.",
        "Review the project type, status, priority, team, schedule, and customer before saving. For physical work, open the Fiber or Radio engineering links, publish the approval policy, draft the exact project/task scope and acceptance criteria, obtain review of that revision, then use Issue infrastructure work.",
        notes=(
            "On the Projects list, use Columns to choose and order approved fields. Reset restores the current Project defaults. Your view is saved for this staff account in this browser; a settings administrator controls which fields are offered. CSV export follows the selected order.",
            "The visible customer label is search text; the selected customer account is the identity saved with the project.",
            "Typing an infrastructure name alone does not select it. Changing the search clears the previous selection; use Clear infrastructure to remove it.",
            "For an older unscoped project, review and save its infrastructure and vendor-enabled template. Do not guess the target from the project name.",
            "Assigned or published work cannot be retargeted through ordinary project edits. A draft vendor work record cannot lose its last customer, infrastructure, or buildout reference.",
            "Selecting infrastructure does not assign a vendor or approve a quote or payment.",
            "Engineering reviewer independence is an explicit versioned approval-policy choice; use the current configured policy. Scope changes require fresh approval. New physical issuance is blocked while the project is on hold or the task is blocked or done.",
            "Completion-review policy is separate from engineering approval. Enroll the exact visit criteria and use the configured reviewer independence; execution completion alone does not complete the task or project.",
            "Apply accepted field completion explicitly to the task and then the project after all registered requirements, including exact reviewed replacement chains, are accepted. This does not commission assets, provision service, restore an outage, begin billing, or pay claims.",
        ),
        route_templates=(
            "/admin/projects",
            "/admin/projects/new",
            "/admin/projects/{project_ref}",
            "/admin/projects/{project_ref}/edit",
            "/admin/projects/{project_ref}/engineering/**",
            "/admin/projects/{project_ref}/accepted-field-completion",
            "/admin/completion-review/projects/{project_ref}/policy",
        ),
        excluded_route_prefixes=(
            "/admin/projects/customers",
            "/admin/projects/infrastructure-options",
            "/admin/projects/tasks",
            "/admin/projects/templates",
            "/admin/projects/export.csv",
        ),
    ),
    _guide(
        "sales-quotes",
        "Sales",
        "Create and manage sales Quotes",
        "Sales and account managers",
        "Prepare a pricing proposal for a genuine Lead or an existing Customer.",
        ("/admin/sales/quotes",),
        "Open New Quote and search at least two characters for exactly one Lead or Customer.",
        "Choose Lead only when the proposal belongs to an open sales opportunity; choose Customer when the account already exists.",
        "Confirm the selected result, Project Type, line items, discount, tax, expiry, and optional install location before creating the Quote.",
        "For an installation estimate awaiting staff review, confirm the customer, pinned installation address, feasibility result, price, deposit, and expiry.",
        "Choose Approve for payment when the estimate is correct, or reject it with a clear reason. Confirm the page shows Approved and the customer notification has been queued.",
        "Send the Quote for review, then use acceptance only after the customer agrees to the commercial terms.",
        notes=(
            "On the Quotes list, use Columns to select and order approved fields. Reset restores the current defaults. The view is saved for this staff account in this browser; a settings administrator controls the offered fields. Created remains sortable when shown.",
            "A Customer-backed Quote uses the selected Subscriber account directly and does not create a Lead or require a Party binding.",
            "Accepting a Lead-backed Quote converts its reviewed identity and marks that Lead Won; accepting a Customer-backed Quote reuses the existing active Subscriber. Both continue through the same sales-order and implementation workflow.",
            "Typing text alone does not select a recipient. Choose an exact typeahead result; changing the text clears the previous selection.",
            "Before payment review, use the Quote detail line controls to edit a Draft or Sent line, or open Remove and confirm the deletion. Each action applies only to the displayed Quote.",
            "Customers can see an installation estimate while it is under review, but payment remains unavailable.",
            "Approval records the reviewer, time, revision, and exact Quote snapshot. Material Quote changes require a new review.",
        ),
    ),
    _guide(
        "sales-orders",
        "Sales",
        "Fund and prepare a sales order for service",
        "Sales, finance, provisioning, operations",
        "Record customer funding without starting service or allocating network resources too early.",
        ("/admin/sales/sales-order",),
        "Confirm the customer, commercial lines, installation amount, tax, total, payment state, and outstanding balance.",
        "Use Record Payment to open Finance's customer-account payment workflow with the outstanding balance suggested.",
        "Review and confirm the receipt in Finance; do not set Paid from the sales-order editor.",
        "Confirm the installation invoice and allocation. Any remaining amount stays as customer account credit.",
        "Treat Paid as funding evidence only: it does not create a subscription, recurring invoice, credential, service order, add-on, or IP assignment.",
        "When installation and network details are ready, create the subscription from the customer workflow and explicitly select the offer, service address, access details, and IP requirements.",
        notes=(
            "Pending subscription creation may keep service start and next-billing dates empty; generate the initial invoice only when billing should begin.",
            "After a receipt or waiver exists, do not edit or delete the commercial document. Use the appropriate Finance refund, credit-note, or adjustment workflow.",
            "Payment state, subscription lifecycle, and network provisioning are separate decisions owned by their respective workflows.",
        ),
    ),
    _guide(
        "billing-overview",
        "Billing",
        "Understand customer billing",
        "Billing, support, finance",
        "Review the customer’s current financial position before acting.",
        (),
        "Open the customer Billing tab or the relevant billing list.",
        "Review invoices, payments, proofs, credits, extensions, balances, and ledger evidence. The ledger CSV includes invoice_number alongside separate debit and credit amounts; a blank invoice reference means the row has no linked invoice number.",
        "Open the specific record that explains the issue before taking action.",
        notes=(
            "Do not use one workflow to imitate another: payments, credits, voids, write-offs, and extensions have different meanings.",
        ),
        route_templates=("/admin/billing",),
    ),
    _guide(
        "billing-accounts",
        "Billing",
        "Review and change an account billing mode",
        "Billing staff and billing leads",
        "Review an account and safely change it between prepaid and postpaid.",
        ("/admin/billing/accounts",),
        "Open the billing account and confirm the customer, current billing mode, services, prices, credit, receivables, and next billing dates.",
        "Review every readiness item. Resolve missing or unclear pricing, unsupported packages, open treatments, pending plan changes, draft invoices, or active enforcement locks before continuing.",
        "Choose the opposite billing mode, enter a clear approval reason, and confirm only the preview you reviewed.",
        "After confirmation, verify that the account and every current service show the same billing mode and that existing credit, invoices, and paid service dates are unchanged.",
        notes=(
            "The conversion is account-wide; it does not change one service by itself.",
            "A stale preview is rejected. Reload the account and review the new evidence.",
            "Missing or unclear prices require review and do not change the customer's current service or activity by themselves.",
        ),
    ),
    _guide(
        "invoice",
        "Billing",
        "Create, issue, and correct invoices",
        "Billing staff",
        "Manage a customer invoice through its proper lifecycle.",
        ("/admin/billing/invoices",),
        "Create or open the invoice and verify customer, account, lines, amounts, dates, tax, and memo. On the invoice list, account, customer, status, and UTC creation-date filters narrow the same result set together; clearing filters preserves the account entry scope. The issue date defaults to today; selecting a historical invoice date requires billing:invoice:update permission.",
        "After selecting the customer account, check the tax control. If the account has an active configured VAT rate, the form shows that rate and locks manual tax selection because the invoice owner applies the account VAT exactly once. Accounts without configured VAT keep manual tax selection, while a VAT-exempt customer is not charged the configured account rate.",
        "Save drafts first; issue and send only after review.",
        "Use Void only when an invoice should never have existed; use Write Off for valid debt that will not be collected.",
        notes=(
            "Eligible postpaid single-line drafts are now issued by the Starter billing ledger: the invoice number and ledger position come from Starter, and this page mirrors them. If Starter issuance is refused, the draft stays unissued — resolve the named evidence gap instead of retrying edits.",
            "Issued invoices use post-issue actions, not direct edits.",
            "The Unpaid view includes collectible issued, partially paid, and overdue balances; it excludes drafts, proformas, and zero-balance invoices.",
        ),
    ),
    _guide(
        "credit",
        "Billing",
        "Manage customer credit",
        "Billing staff, billing leads",
        "Issue, apply, or reverse approved credit safely.",
        ("/admin/billing/credits",),
        "Select the billing account and enter the approved amount and clear reason.",
        "Review the preview for invoice, ledger, balance, funding, and access effects.",
        "Confirm and verify the Billing tab afterwards.",
        notes=(
            "Do not record a fake payment to reduce an invoice; use approved credit.",
        ),
    ),
    _guide(
        "service-extension",
        "Billing",
        "Extend customer service",
        "Billing, support, operations",
        "Grant or reverse approved temporary service coverage.",
        ("/admin/billing/service-extensions",),
        "Set the reason, dates or days, and affected customer or subscription scope.",
        "Review billing-date and access effects before confirming.",
        "The system currently blocks the requester from applying their own extension. If Apply is blocked, read the reason and next step on the result page; review prior compensation or the current billing date before retrying, and give billing or operations the reference ID when asked.",
        "Use cancellation for pending extensions and reversal for applied extensions.",
        "Verify the request state and any recorded billing-date impact from the customer Billing tab under Extensions.",
        notes=("Do not manually edit billing dates to undo an extension.",),
    ),
    _guide(
        "service-period-review",
        "Billing",
        "Review prepaid payments and outage proposals",
        "Finance reviewers and approvers",
        "Resolve held prepaid purchase money and approve evidenced outage time.",
        ("/admin/billing/service-period-review",),
        "Open Service period review from Service Extensions. Confirm the account, subscription, provider reference, age, and reason for review.",
        "Compare collected, refunded, and held amounts with provider evidence. Held purchase money is reserved for that purchase and is separate from available account credit.",
        "Use the permitted purchase recovery action with a clear reason only after reviewing the current evidence. Verified unpaid failures may release checkout; unknown outcomes and late captures require review.",
        "For an outage proposal, review the finalized downtime, funded coverage, previous time credits, proposed seconds, and resulting service date. An authorized approver must be different from the maker and enter a clear approval reason.",
        "Confirm only the current reviewed proposal, then verify the resulting purchase or outage state and customer billing history. If the evidence changed, reload and review again.",
        notes=(
            "An outage event creates a proposal; it does not grant service time before Finance approval.",
            "Recovery does not charge the customer again or manufacture a refund. Use the existing provider-confirmed refund workflow when needed.",
            "Unclear historical extension credits require reviewed attestation before another overlapping award.",
        ),
    ),
    _guide(
        "subledger-opening-correction",
        "Billing",
        "Correct a customer subledger opening balance",
        "Finance reviewers and billing leads",
        "Correct a wrong migrated opening balance for one account and currency, with a reviewed preview and an audit trail.",
        (),
        "Open the correction from the account's subledger opening panel and confirm the account, currency, and current opening amount.",
        "Enter the corrected opening amount, a clear reason, and the review reference that supports it, then request a preview.",
        "Review the preview of the resulting opening and balance change; correct any highlighted field and preview again, because nothing is changed until you confirm.",
        "Tick the confirmation and confirm only the preview you reviewed; if the evidence changed, reload and review again.",
        "Return to the account and verify the opening panel, the ledger, and the audit record show the correction.",
        notes=(
            "A stale preview or confirmation is rejected; the opening is never changed by the preview itself.",
            "Only staff with the opening correction permission can use this page.",
        ),
        route_templates=(
            "/admin/billing/accounts/{account_id}/subledger-opening/{currency}/correction",
            "/admin/billing/accounts/{account_id}/subledger-opening/{currency}/correction/**",
        ),
    ),
    _guide(
        "payments",
        "Payments",
        "Record and allocate payments",
        "Billing staff",
        "Record confirmed money and apply it to the right invoices.",
        ("/admin/billing/payments",),
        "Confirm external payment evidence, then enter amount, currency, method, date, reference, and memo. The payment date defaults to today; use the actual receipt date for historical payments, never a future date, and verify the same date in the preview before confirming.",
        "When arriving from a sales order, verify the customer and suggested outstanding balance before previewing the account-level receipt.",
        "Review the preview, duplicate-reference and duplicate-evidence warnings, allocation, and service effects before confirming.",
        "When verified prepaid credit covers the complete renewal charge, the system creates and pays one invoice for that service period, grants the matching coverage, and updates the next billing date together.",
        "If the complete prepaid charge is unavailable, no renewal invoice is created and the billing date is not moved.",
        "Acknowledge duplicate risk only when the reviewed bank evidence proves the payment is distinct.",
        "Use allocation for existing unallocated value; it does not create new money.",
        "Filter the Payments or Unallocated Payments list by customer, status, method, or dates. Leave either date blank to omit that boundary; leave both blank for all dates. Export CSV uses the same filters across the complete result; large exports stream in bounded batches, so download once and allow the file to finish.",
        notes=(
            "Use Payment Proof review for customer-uploaded transfer receipts; never bypass a duplicate warning by changing the reference.",
            "Do not create a manual invoice or manually change the next billing date to imitate a prepaid renewal.",
            "For a non-pending payment, the selected date is recorded as paid_at at midnight UTC. A pending payment has no paid_at timestamp until it is received.",
        ),
    ),
    _guide(
        "payment-proofs",
        "Payments",
        "Review payment proofs",
        "Billing reviewers",
        "Verify or reject customer-uploaded transfer receipts.",
        ("/admin/billing/payment-proofs",),
        "Compare the receipt and claimed transfer with bank evidence and duplicate warnings.",
        "Verify and record the confirmed amount, or reject with a clear reason.",
        "Verified customer payments are automatically applied to the oldest eligible issued, partially paid, or overdue invoices; reviewers cannot keep usable credit unapplied while eligible debt remains.",
        "Check the resulting proof, payment, invoice, and Billing tab.",
        notes=(
            "Never verify a transfer from the image alone.",
            "Paying historical prepaid debt settles that receivable without moving its recorded period or restoring current service; current renewals retain their normal service effects.",
        ),
    ),
    _guide(
        "payment-reconciliation",
        "Payments",
        "Reconcile payments and bank statements",
        "Billing, finance",
        "Match internal payment records with external settlement evidence.",
        ("/admin/billing/payments/reconciliation",),
        "Choose the relevant date range and review unmatched batches or duplicates.",
        "Open the related payment, proof, invoice, or account before correcting anything.",
        "Use the specific import, allocation, refund, reversal, or proof-correction workflow.",
        notes=("Do not change balances until bank-side facts are clear.",),
    ),
    _guide(
        "support-tickets",
        "Support",
        "Work customer support tickets",
        "Support, operations",
        "Track customer issues with the right account, service, network, and billing context.",
        ("/admin/support/tickets", "/admin/tickets"),
        "Find the customer and check existing tickets or shared incidents before recording a complaint or service request. For an infrastructure ticket, leave the customer blank and choose the affected BTS, cabinet, access point, or shared network node from inventory; use the entered name when inventory is unavailable, and enter core links manually. If an active shared outage already has a canonical ticket with a different type or service team, open the identified existing ticket and continue the work there instead of creating a duplicate.",
        "Link customer tickets to the relevant subscription, invoice, payment, proof, or network facts. Infrastructure tickets stay customerless, show only the affected-customer count when it can be calculated, and do not require a missing-inventory reason or later reconciliation. For a shared incident, use Review incident correlation to select the exact affected native service and record a reason; each customer complaint remains a separate support case.",
        "Use ordinary ticket editing for status, priority, description, and assignment details.",
        "Assign or reassign an engineer, manager, service team, or additional assignee from the ticket edit workflow.",
        "When adding an internal note or customer reply, submit once and wait while the button is disabled; if attachment or form validation returns the page, correct the displayed issue and submit again.",
        "For an infrastructure ticket, open Create Infrastructure Work Order, confirm the affected infrastructure when asked, and enter the field reason and instructions. An active assigned-team member or global administrator with the required permissions can issue it. Open the created order in dispatch to assign a technician.",
        "After reviewing field outcomes, open Customer confirmation on the ticket and request resolution against the current accepted evidence. Record the customer response through the support workflow; a dispute requires follow-up, and visit feedback remains separate from ticket confirmation.",
        notes=(
            "Tickets track communication and follow-up; they do not own billing or service state changes.",
            "On the ticket list, use Columns to choose and order approved fields. Reset restores the current Support defaults. The view is saved for your staff account in this browser; a settings administrator controls which fields are offered. Export follows the selected columns.",
            "Automatic ticket actions are configured as Automation Center rules. The separate legacy ticket automation page was retired and no longer changes tickets.",
            "Execution completion is followed by the configured supervisor review, then a separate customer confirmation request. Confirmation and grace closure recheck the current evidence; changed scope or acceptance requires a fresh request. Customer feedback does not replace these decisions or restore service.",
            "Ticket assignment uses the same ticket-update authority as the rest of the edit workflow. Customer tickets use Create Work Order; infrastructure tickets use Create Infrastructure Work Order when their saved origin or configured manual type permits it. One ticket may need zero, one, or many visits; ticket assignment does not assign the attending technician.",
        ),
    ),
    _guide(
        "ticket-sla-report",
        "Support",
        "Review current ticket SLA workload",
        "Support leads, managers",
        "Identify currently open tickets that are already breaching their SLA.",
        ("/admin/reports/ticket-sla",),
        "Read each total and breakdown as currently breaching divided by currently open tickets.",
        "Select a service team or region to open the matching not-closed ticket queue; any selected report dates remain created-date filters on that queue.",
        "Use Historical SLA Starts and the breach queue only as historical evidence, not as the current open workload.",
        notes=(
            "Closed, canceled, and merged tickets do not contribute to the current-open breakdowns.",
            "Unassigned Region means the open ticket has no region value; open the drilldown to review and repair its ticket data.",
        ),
    ),
    _guide(
        "ncc-complaints-report",
        "Reports",
        "Export NCC complaints",
        "Customer experience managers, compliance staff",
        "Prepare the weekly NCC complaints CSV for Box submission.",
        (
            "/admin/reports/ncc-complaints",
            "/admin/reports/ncc-complaints/mappings",
            "/admin/reports/ncc-weekly-runs",
        ),
        "Use the default completed Monday-Sunday reporting week unless NCC has explicitly named another date range.",
        "Use Needs filing review to filter tickets not yet filable. Review the customer ticket values and resolve every FAIL before exporting.",
        "Scan the compact table for filing status, ticket, customer, subject, category, opening date, complaint status, and SLA result. Open Details on a row to review its remaining NCC fields.",
        "Use Choose columns to show the fields needed for this review. Show all reveals every table field, and Reset to default restores the compact view; these choices stay in this browser across pages and reporting weeks.",
        "Download the CSV and confirm the filename follows the required week format, such as 36_2026_COMPLAINTS_DOTMAC.csv.",
        "Upload exactly one CSV file to the provider folder in Box.",
        notes=(
            "Only tickets linked to a customer appear. Types marked Infrastructure in Ticket Settings, tickets with explicit infrastructure selections, and customerless tickets are excluded.",
            "Do not submit the validation workbook or any file with multiple sheets.",
            "Scheduled NCC delivery preserves the same single CSV artifact for the completed reporting week.",
            "With NCC mapping write access, open Filing mappings and import both the NCC data dictionary and validated template as a draft.",
            "Map Selfcare ticket values, then preview a completed Monday-Sunday week with complaints. Resolve all errors before publishing the mapping for its effective week.",
        ),
    ),
    _guide(
        "ncc-regulatory-pack",
        "Reports",
        "Review NCC annual financials",
        "Finance and compliance staff",
        "Review the ERP figures for Section F of the annual NCC return.",
        (),
        "Open Reports, choose NCC Regulatory Pack, then select Financial Report. Choose a reporting year and select View report. The default is the last completed calendar year.",
        "Confirm the period and the financial position date. Expand the tables for profit or loss, assets, liabilities, equity, and expenses.",
        "Review missing amounts or balance warnings against the source report in ERP. Confirm the account categories against NCC requirements before filing.",
        "Use Print / Save PDF for a copy of the financial report, or View JSON for the pack data for the selected year.",
        route_templates=("/admin/reports/ncc-pack",),
        notes=(
            "The Overview shows availability for all returns. The financial report can load when another return is unavailable.",
        ),
    ),
    _guide(
        "support-csat-report",
        "Support",
        "Review support CSAT",
        "Support leads, managers",
        "Review customer satisfaction evidence for resolved support interactions.",
        ("/admin/reports/support-csat",),
        "Filter by date range, rating, source, status, agent, or service team.",
        "Open the linked ticket or inbox conversation when the rating needs operational follow-up.",
        "Export CSV only for authorized support review or management reporting.",
        notes=(
            "CSAT rows are historical snapshots; do not reinterpret them from current assignment state.",
        ),
    ),
    _guide(
        "smtp-senders",
        "System",
        "Configure SMTP senders",
        "System administrators, support leads, NOC leads, sales leads",
        "Create verified outbound identities for service teams and mailbox routes.",
        ("/admin/system/email",),
        "Open Settings Hub > Notifications > Email / SMTP. Confirm the settings-encryption keyring is provisioned in OpenBao before entering a sender password.",
        "Create one sender key for each required identity, such as support, NOC, or sales, and enter its verified From address and SMTP credentials.",
        "Test the sender, make it active, and set a default only when it should be the application-wide fallback.",
        "Open Team Inbox settings and assign the intended Reply sender to each mailbox route.",
        "Send a controlled reply from each route and confirm the delivered From address matches that team.",
        notes=(
            "The OpenBao field is secret/settings/crypto#settings_encryption_keyring; bootstrap it before saving secret-valued settings, then recreate API and Celery processes.",
            "A sender profile does not select itself for a team. The mailbox route's Reply sender owns that mapping.",
            "Do not use support as the default to conceal a missing NOC or sales sender mapping.",
        ),
    ),
    _guide(
        "team-inbox",
        "Support",
        "Use the team inbox",
        "Support, operations",
        "Review and filter customer conversations without losing route, channel, or assignment context.",
        ("/admin/inbox",),
        "Use All for active human-actionable work, AI Intake for conversations still owned by AI, Queue for durable handoffs waiting for capacity, and History for resolved or older conversations.",
        "Use search, lifecycle, assignment, channel, team, and activity filters to narrow the selected ownership view. Assigned to me updates the conversation list while keeping the open conversation in place; the active filters reflect the list that actually loaded.",
        "While AI is handling a conversation or waiting for the customer, review it read-only; normal reply, note, assignment, status, ticket, macro, and bulk actions remain unavailable.",
        "When authorized human intervention is intentional, choose Take Over Conversation and confirm it before replying; an ordinary reply never takes ownership away from AI.",
        "After AI hands the conversation to the human queue, the first eligible reply claims it for that agent. If another agent already owns it, the reply is not sent and the Inbox names the current owner.",
        "Before resolving, identify whether the sender is the Customer, a Lead, or a representative. For spam linked to neither a Customer nor a Lead, choose Status > Resolve as spam. Conflicting identity and sales enquiries awaiting a required Lead link must be corrected first. When the sender represents someone else, select the exact participant and existing Customer or active Lead, then record the reason; this links only the current conversation and does not make the sender that person or create a global contact route.",
        "To link the sender to an existing Customer, open Contact details and click Existing Customer to load likely matches. If none is right, type at least two characters to search all active Customers by name, email, phone, company, account number, subscriber number, or Customer ID, then choose the exact result before selecting Link Customer.",
        "Keep the Inbox visible while available; its authenticated heartbeat refreshes your routing presence but never overrides Away, On break, or Offline.",
        "Open the conversation or linked ticket before acting, then return to the same filtered queue context.",
        "On Channel routing, save and validate an AI intake draft before activation; review the exact channel scope, allowed tools, playbook, tone, follow-up limits, and customer-wait handoff interval. When editing an existing AI route, review its team, confidence, priority, and active state; Keep current preserves an inactive team unless you explicitly choose an active replacement. Use Disable or Reactivate for state changes; if the route changed since the page loaded, reload before trying again.",
        "On Routing > Mailbox routes, choose Edit route for an existing address. Review its destination team, priority, primary setting, and Reply sender before saving. Address or team changes affect future inbound messages; existing conversations keep their assigned team. If the route changed since the page loaded, reload and review it again before saving.",
        "In Queue messaging, keep heartbeats off unless reassurance is explicitly required; when enabled, use different non-position wording and a longer interval than position checks.",
        notes=(
            "Inbox overview queue counts refresh from a shared projection every 15 seconds, while actor and team assignment totals use indexed reply-window state and refresh every 30 seconds. During cache or database recovery, the last successful counts may remain visible for up to five minutes. If assignment totals exceed the interactive read budget, those totals show as unavailable while conversations remain accessible; refresh later to retry them.",
            "If the Inbox, a conversation, or its contact details cannot finish loading, refresh or reopen that view to retry.",
            "Historical inbox views load bounded pages and may show that more results are available before an exact final total is known.",
            "A displayed queue position is the customer's current rank in that team, not the durable admission sequence; position messages are sent only when that rank moves forward.",
            "Normal self-assignment and manager assignment cannot skip an older queued conversation or exceed the selected agent's active-conversation capacity.",
            "Reply auto-claim uses the same active team membership, availability, capacity, and queue-order checks as assignment.",
            "AI-owned conversations have a separate AI Intake count and do not contribute to normal human workload counts until handoff, queueing, or assignment.",
            "Take Over stops the active AI session and acquires the conversation through the existing Team Inbox assignment rules; if it fails, refresh and leave AI ownership unchanged.",
            "When Resolve asks you to identify a sender, open Review Identity to see the exact matching contact records and why they match. Choose the correct Customer or Lead, then return to the conversation to check Resolve again.",
            "If none of the records is correct, request a correction with a reason. An administrator checks the wrong contact details, clears the request when the match is gone, and then Create Lead becomes available if the conversation has no other identity blocker.",
            "Awaiting-customer AI sessions remain resumable for ten minutes. After that, normal assignment selects an available agent or admits the conversation to the team's FIFO queue.",
            "SLA policies define response and resolution targets, working hours, and warning time. Use a unique policy name and check the saved values before relying on them.",
            "Turning an SLA policy off prevents it being selected for new conversations; existing conversation deadlines continue. Scheduled checks record each warning once, before the response deadline.",
            "In Manager AI, select a Conversation or use Period Review with a period and any channel or status filters, then submit your question with Ask AI.",
            "Read the response under Answer; emphasis and lists are formatted, while HTML-like text remains plain text. Verify AI advice against the source conversations before acting.",
        ),
    ),
)


# These guides complete the Help Center's Admin-sidebar inventory. They are
# also available to contextual path lookup when they describe a concrete page.
HELP_ONLY_GUIDANCE: tuple[AdminWorkflowGuidance, ...] = (
    _guide(
        "workqueue",
        "Workqueue",
        "Work assigned through the workqueue",
        "Support and operations staff",
        "Find, prioritize, and complete work assigned to you or your team.",
        (),
        "Open Workqueue and use the ownership, status, priority, and age filters to narrow the list.",
        "Open an item to confirm its customer, assignment, due state, and linked operational record.",
        "Complete the work in the owning ticket, conversation, or work-order page, then return to refresh the queue.",
        route_templates=("/admin/workqueue",),
    ),
    _guide(
        "surveys",
        "Surveys",
        "Create and manage surveys",
        "Customer experience staff",
        "Create customer surveys, publish them, and review responses.",
        ("/admin/surveys",),
        "Search or filter the survey list, then open a survey to review its questions and response status.",
        "Choose New Survey, enter its name and purpose, add the required questions, and save it.",
        "Open the saved survey to copy its public response link or activate or close collection. Read the feedback report for satisfaction, reliability, downtime, and improvement priorities. Each chart shows its answer count and excluded or missing answers; percentages describe submitted answers, not unique customers. Expand an individual submission to read its answers, including answers to removed questions. The report includes all saved submissions; the response list shows the latest 200.",
        "Export responses only when the intended audience and date range are correct.",
    ),
    _guide(
        "sales-overview",
        "Sales",
        "Use the sales workspace",
        "Sales and account staff",
        "Move leads, quotes, and funded orders through the correct sales workflow.",
        (),
        "Open Leads to find, create, qualify, assign, or update a prospect. Use Created date to select All time, Last 7 days, Last 30 days, or Custom range, then click Filter. Custom ranges require both dates and include both endpoints; all dates use UTC. Reset clears the filters.",
        "Open Quotes to prepare and send reviewed commercial terms for a Lead or Customer.",
        "Open Sales Orders to review funding and hand approved work to the service workflow.",
        "Verify the customer or lead identity before changing stage, pricing, or ownership.",
        route_templates=("/admin/sales", "/admin/sales/leads"),
        notes=(
            "On the Leads list, use Columns to select and order approved fields. Reset restores the current defaults. The view is saved for this staff account in this browser; a settings administrator chooses which fields are available.",
        ),
    ),
    _guide(
        "sales-lead-intake",
        "Sales",
        "Manage lead intake templates",
        "Sales staff",
        "Review the invitation rollout and maintain the templates sent to new Meta prospects.",
        ("/admin/sales/lead-intake",),
        "Open Lead intake templates to review published versions and the automatic-send rollout state.",
        "Choose New template, select the customer type, write the invitation and confirmation copy, include {link} in the invitation message, choose the target Sales service team, and save a draft.",
        "Open a draft to review its copy, owner, pipeline, and stage before publishing. Published versions are immutable; start a new draft to revise the content.",
        "Retire a published version only when it should stop being selected. Confirm that both customer types have a published template and the rollout setting is enabled before expecting automatic sends.",
        notes=(
            "Saving a draft does not turn on automatic invitations. The rollout state shown on the list remains authoritative.",
        ),
    ),
    _guide(
        "service-requests",
        "Service Requests",
        "Review service requests",
        "Provisioning and operations staff",
        "Review customer service requests and move eligible work into provisioning.",
        ("/admin/service-requests",),
        "Filter requests by state and open the exact request to review customer, service, location, and timing.",
        "Confirm required customer and network information before accepting or rejecting the request.",
        "Use the available transition, record a clear reason, and verify the resulting provisioning state.",
    ),
    _guide(
        "referrals",
        "Referrals",
        "Manage customer referrals",
        "Sales and customer-experience staff",
        "Review referral evidence and convert eligible referrals without losing their origin.",
        ("/admin/referrals",),
        "Search or filter referrals and open the matching referral record.",
        "Confirm the referrer, referred contact, campaign, and current reward or conversion state.",
        "Update the referral or convert it only after the customer identity and eligibility are confirmed.",
        "Review the resulting Lead or Customer link and reward state.",
    ),
    _guide(
        "catalog-overview",
        "Catalog",
        "Manage the service catalog",
        "Product, billing, and provisioning staff",
        "Manage offers, plans, add-ons, and subscription-facing catalog rules.",
        ("/admin/catalog",),
        "Choose Offers, Plans, Add-ons, or Subscriptions for the item you need to review.",
        "Search and filter the list, then open the exact catalog record to confirm pricing, billing, availability, and lifecycle state.",
        "When creating or editing a tariff, enter speeds in Mbps and compare them with the selected RADIUS profile notice before saving; verify the effective plan rate on the detail page.",
        "Deactivate instead of deleting an item that is already referenced by customer service history.",
        "Open Speed Schedules, select one or more offers, then set the adjustment, days, local hours and time zone. Preview the affected lines and rates before saving. This replaces each selected offer's schedule. To restore normal speeds, clear the enable option and confirm the preview.",
        notes=(
            "Check live sessions after each switch. Existing fair usage and collections restrictions still apply.",
        ),
    ),
    _guide(
        "vpn",
        "VPN",
        "Manage VPN services",
        "Network operations staff",
        "Review VPN customers, sessions, gateways, and configuration safely.",
        ("/admin/network/vpn",),
        "Search for the customer, service, gateway, or session involved in the request.",
        "Open the exact VPN record and review assignment, connection state, address, and recent evidence.",
        "Use the permitted configuration or lifecycle action, confirm the target and reason, then verify the result.",
    ),
    _guide(
        "work-orders",
        "Work Orders",
        "Manage work orders",
        "Dispatch and field-operations staff",
        "Create, assign, schedule, and track field work.",
        (),
        "Search the work-order list by work order, customer, or site, or filter by status. The four summary tiles open Active, Scheduled, In progress, and Completed cohorts; use All to reset filters and review the total.",
        "Open a work order to confirm its customer or shared infrastructure target, linked ticket or project task, scope, location, and current assignment. The assigned actor uses the job brief to check task instructions, affected customers, directions, and explicitly linked assets.",
        "Use Create Work Order for a customer visit, or start from an eligible project task to retain its subscriber, project, and task link. Enter the title, type, priority, schedule, site, description, and any required additional information. Correct highlighted fields in the same form if validation fails; reopen a task whose link is no longer valid. Creation does not assign the attending technician. As supervisor, review site/access instructions, skills, safety, and material needs, then use the separate classification form for explicit purpose and fiber or radio technology.",
        "Select one active native technician or vendor organization. For a vendor, use Choose attending technician to select the active member who will attend. Review the assignment preview and current work state, then confirm. If the work changed, refresh the preview before trying again.",
        "Track visit acceptance, departure, arrival, start, pause/hold, and completion separately from supervisor acceptance. Retain notes, photos, required signature or permitted signature-unavailable reason, and authored criterion evidence; open completion review to review submitted criteria against the exact enrolled revision.",
        "For shared outages, open the outage console, confirm the incident, issued/current affected-subscription scope, infrastructure ticket, and team assignment, then issue infrastructure field work with a clear reason. Fiber and radio infrastructure visits can serve multiple customers without an individual customer target.",
        route_templates=(
            "/admin/dispatch/work-orders",
            "/admin/dispatch/work-orders/{work_order_id}/completion-review/**",
            "/admin/dispatch/visit-followups/**",
        ),
        notes=(
            "If additional information fails after creation, the resulting page names the created work order. Open that record to correct the information; do not submit Create Work Order again.",
            "Shared outage work has no individual customer target; verify the outage scope and infrastructure location before issuing it.",
            "A customerless manually named infrastructure ticket can also issue a work order without an outage link. Its affected infrastructure name is retained on the work order. Assign the technician after creation through this dispatch page.",
            "For unable-to-complete or rejected visits, open Failed visit followups at /admin/dispatch/visit-followups. Record the responsible native team, optional member, due time, reason, and triage/revisit/no-revisit decision. Review failed-visit replacement in completion review and link the exact approved coverage; a new visit or note alone does not discharge the failed scope or book an appointment.",
            "Publish an explicit completion-review policy and enroll native or engineering work before reviewing its authored criteria. Reviewer independence follows the configured policy; signature exceptions are evidence, not customer acceptance. Preparation suggestions do not enforce technology-specific thresholds.",
            "For shared complaints, every issued scope covering the selected service needs current accepted evidence or an exact reviewed replacement before support confirmation. Field acceptance does not establish network restoration or close every complaint.",
            "Customer schedule, estimated arrival, reviewed attending-person identity, chat, and tracking appear only when their own access and availability rules permit. Customer updates may be pending or failed; an estimated arrival is not a promise and a queued notification is not proof of delivery.",
            "Vendor Field access follows the current confirmed assignment and selected attending member. Reassignment or deactivated membership removes access; imported vendor labels do not assign work. Vendors see only their authorized job destinations and explicitly related assets, with directions checked against current access; they have no GPS tracking or whole-network map access.",
        ),
    ),
    _guide(
        "field-live-map",
        "Field Live Map",
        "Use the field live map",
        "Dispatch and field-operations staff",
        "Review current technician locations and movement evidence for dispatch decisions.",
        ("/admin/dispatch/live-map",),
        "Use the map filters to select the team, technician, status, or time period you need.",
        "Select a map marker to confirm the technician, observation time, and linked work context.",
        "Open movement playback when historical travel evidence is required.",
        "Treat missing or stale location evidence as unavailable rather than assuming a current position. Staff tracking requires its own permission and consent; vendor execution does not request GPS tracking or send location pings.",
    ),
    _guide(
        "vendor-records",
        "Vendors",
        "Manage vendor records",
        "Inventory and network operations staff",
        "Maintain vendor identity, contacts, capabilities, and operational context.",
        ("/admin/vendors",),
        "Search the vendor list and open the exact supplier or contractor record.",
        "Review contacts, capabilities, projects, routes, quotes, invoices, and current status.",
        "Create or edit a vendor using verified business and contact information.",
        "Creating a vendor queues supplier setup in ERP. A saved vendor does not confirm the ERP supplier is ready; ask Finance or integration operations to check an expected supplier that is still missing.",
        "Deactivate a vendor only after checking active work and financial dependencies.",
        excluded_route_prefixes=("/admin/vendors/operations", "/admin/vendors/routes"),
    ),
    _guide(
        "vendor-reviews",
        "Vendors",
        "Review vendor quotes and delivery",
        "Inventory, project, and finance reviewers",
        "Review vendor submissions against their project, field, and financial evidence.",
        ("/admin/vendors/operations",),
        "Choose the relevant review queue and open the exact vendor submission.",
        "Compare scope, quantities, route or field evidence, quote, invoice, and approval history.",
        "Approve or reject only the review assigned to your role and record a clear reason.",
        "Verify the resulting vendor and project status after the decision.",
    ),
    _guide(
        "vendor-routes",
        "Vendors",
        "Review and propose map routes and assets",
        "Network and fiber reviewers",
        "Review vendor submissions and create staff-owned map proposals before accepting network work.",
        ("/admin/vendors/routes",),
        "Filter the route queue or open Fiber Plant Map, then choose the exact route or asset proposal.",
        "Review geometry, endpoints, project or work-order links when present, evidence, and existing network conflicts.",
        "When creating a staff proposal, choose Propose Route or Asset; project and work order links are optional, and no vendor quote is required.",
        "Approve or reject the pending proposal with a clear reason, then verify the resulting network or project state.",
        route_templates=("/admin/network/fiber", "/admin/network/fiber-map/new"),
        notes=(
            "Staff-owned proposals remain separate from vendor quote submissions and stay pending until an authorized reviewer decides.",
            "If a work order already belongs to an installation project, linking the work order can populate that project association; otherwise the proposal may remain unscoped.",
            "On a project route page, network map data and project routes load separately and each shows its own status. Saved project routes can still appear if network map data fails. If project route data fails, refresh before drawing a staff proposal.",
        ),
    ),
    _guide(
        "reports-overview",
        "Reports",
        "Use operational reports",
        "Authorized reporting and operational staff",
        "Choose, filter, review, and export an authoritative operational report.",
        (),
        "Choose the report that matches the business question you need to answer.",
        "Set the date range, team, status, or other scope before reviewing totals and rows.",
        "Open linked records when a total or exception needs investigation.",
        "Export only the filtered scope you are authorized to use.",
        "For Upcoming Charges, choose the postpaid or prepaid view, narrow the cohort with the available filters, and use the optional month/year or summary view when you need a focused planning period.",
        "For Network Usage, select both dates to limit ONT records by their last update. The infrastructure totals remain a current snapshot; clear the dates to see the latest available records.",
        "For Customers, apply the date and status filters before comparing KPIs; reveal the detailed cohort to inspect usage, growth, and regional breakdown, then export the same scope if authorized.",
        "For Online Activity, review the subscriber name beside its number and read Last activity in WAT; the relative hint updates while the page is open, and CSV retains the UTC timestamp.",
        "For Agent Performance and My Performance, choose a preset period or Custom. From and To appear only for Custom and both dates are required before applying it; preset dates are calculated from the selected period.",
        route_templates=("/admin/reports",),
    ),
    _guide(
        "customer-retention-report",
        "Reports",
        "Review customer retention",
        "Authorized billing and customer operations staff",
        "Compare period churn and recovery while reviewing the live billing-risk queue.",
        (),
        "Choose both calendar dates and apply the period to the retention metrics.",
        "Review churn and recovery counts with their cohort sizes and evidence note.",
        "Search the live billing-risk queue and open a customer profile for investigation.",
        "Export the current queue when authorized; its scope is the search, not the metric dates.",
        route_templates=("/admin/customer-retention",),
    ),
    _guide(
        "churn-report",
        "Reports",
        "Review subscriber churn",
        "Authorized customer reporting and operations staff",
        "Compare cancellation and suspension activity over a controlled calendar period.",
        (),
        "Choose Last 1 month, Last 3 months, or Custom range before reviewing the report.",
        "Use Event type to compare cancellations, suspensions, or both; custom ranges require a start and end date.",
        "Review the KPI totals and period-matched trend together before drawing a conclusion.",
        "Review recent event timestamps and cancellation or suspension reasons within the selected scope.",
        "Export only the currently selected event type and date range when the filtered evidence is needed outside the report.",
        route_templates=("/admin/reports/churn",),
        notes=(
            "The chart and recent-event list use the selected calendar window in the application timezone.",
            "Legacy subscriber rows without trusted lifecycle evidence remain visible through the compatibility fallback and should be backfilled before treating them as a complete historical record.",
        ),
    ),
    _guide(
        "regional-performance-report",
        "Reports",
        "Review regional performance",
        "Billing, operations, network management",
        "Compare revenue, service, customer status, and connection type across configured regions.",
        ("/admin/reports/regional-performance",),
        "Choose the current-month default or enter an inclusive date range. Leave Region blank to include all configured regions, or choose one region to narrow the report.",
        "Use Show POP sites by region beside Export CSV to switch to the POP/BTS totals view; use Show regional overview to return to the customer view. The selected filters and export follow the current view.",
        "Read revenue and collection figures as period-bound financial facts; customer status, connection type, active service, and region assignment are current-state values.",
        "In the customer overview, use the region link in the detail table to inspect the matching customer list, including Unassigned when subscription NAS mapping needs review. In the POP site view, read one totals row per region.",
        "Confirm the selected period, region, and customer-state totals before exporting the report.",
        "Export only the filtered scope you are authorized to use.",
        notes=(
            "A customer linked to multiple regions appears in each. Customer-wide invoice and payment amounts are split equally across those regions; changing NAS links can change historical grouping.",
            "In the POP site view, customer counts follow subscription NAS links; customer-wide financial amounts are split equally among the customer's linked regions.",
            "Wireless and Wired counts come from the customer's explicit Connection Type field; Unspecified means the field still needs manual classification.",
        ),
    ),
    _guide(
        "gis",
        "GIS / Map",
        "Manage service locations and map layers",
        "GIS and network staff",
        "Review and maintain authoritative service-location and map information.",
        ("/admin/gis",),
        "Search the map or use its filters to locate the customer, area, layer, or pending request.",
        "Open a feature to review its coordinates, ownership, source, and current status.",
        "Review pending customer pin corrections before accepting or rejecting them.",
        "Create or edit locations, areas, and layers only from verified geographic evidence.",
    ),
    _guide(
        "customer-regions",
        "GIS / Map",
        "Configure customer regions",
        "GIS and network administrators",
        "Link NAS devices to named regions so subscription NAS assignments determine customer membership.",
        ("/admin/customer-regions",),
        "Open Customer Regions from the Settings Hub and review active and disabled regions.",
        "Create or edit a region, search for NAS devices, add each required device, and remove incorrect devices before saving.",
        "Check the resulting customer list and regional report. A customer with subscriptions on NAS devices in two regions appears in both.",
        "Disable a region when it should stop assigning customers while retaining its configuration for review.",
        notes=(
            "Customers without a subscription NAS linked to an active region are Unassigned.",
            "Region write actions require gis:area:write. Map-view users can review the configuration without changing it.",
        ),
    ),
    _guide(
        "integrations",
        "Integrations",
        "Manage integrations",
        "System administrators",
        "Configure and monitor external connectors without treating them as local authority.",
        ("/admin/integrations",),
        "Choose the connector or provider and review its current configuration, health, and last activity.",
        "Configure the approved endpoint and credentials using the designated secret storage.",
        "Test or validate the connection before enabling it for normal delivery.",
        "Use sync and failure evidence to investigate problems without repeatedly sending the same operation.",
        "Retired connector jobs remain available for history, but cannot be configured or run again. Create a current connector installation for any approved retained capability.",
        "For an installed Nextcloud Talk integration, open Manage, confirm its approved server, and enter the existing notifier username and app password. Saving credentials requires both settings and secrets write access.",
        "Choose Save and validate credentials to check the notifier connection without sending a notification. A failed connection check keeps this Talk integration disabled; correct the credentials and save again.",
        notes=(
            "The WhatsApp marketplace Install and installed Manage actions both open the WhatsApp configuration screen. Existing bookmarks to the older WhatsApp integration route are redirected to that same screen.",
            "Nextcloud Talk credential setup keeps the approved server, notification policy, and global notification setting unchanged. It does not create a Nextcloud account.",
            "Configured means a credential reference is stored, not that its current connection is healthy. If storage is unavailable, contact your administrator and retry the same request.",
        ),
    ),
    _guide(
        "notifications",
        "Notifications",
        "Manage notifications",
        "Communications and system administrators",
        "Manage templates, policies, delivery queues, and notification evidence.",
        ("/admin/notifications",),
        "Choose Templates, Policies, Queue, or Delivery Logs for the task you need to perform. Queue and History breadcrumbs link back to Templates; History opens Bulk history.",
        "Search and open the exact notification record before editing or retrying anything.",
        "Create or edit templates and policies, choose the purpose that matches the customer message, preview the result, then save and verify it.",
        "For manual customer-page sends, suspended or blocked accounts may receive only account, billing, service, or credentials messages; canceled and disabled accounts receive none.",
        "For customer bulk messages, Accepted and Preparing describe recipient preparation; queued delivery requests, provider submissions, confirmed deliveries, and failures appear separately in the send status panel. A send receipt belongs to the signed-in staff account that confirmed it; use that same account when checking its status.",
        "A broker outage leaves an accepted request for automatic recovery. A failed preparation requires reviewing the reason and a new preview before another confirmed send.",
        "Review delivery failure evidence before retrying or canceling a queued notification.",
        "Before a controlled payment email adoption, review the receipt and invoice-paid comparison report, including both template IDs, purpose, conditions, and active state.",
        "An authorized operator can copy both reviewed payment email templates once, then rerun the comparison. Resolve conflicts before retrying; customer delivery uses the current templates until the separate cutover.",
        notes=(
            "Bulk history shows receipt-backed sends from all staff members. Each row names the initiating staff member from their account when available. Initiated at is when the system accepted the send request; provider acceptance is not confirmed delivery. Filter by template or reference, channel, status, and UTC request dates.",
            "An Incomplete evidence row means receipt metadata or linked delivery evidence is missing. Unknown totals are not zero deliveries. Other sends remain accessible; contact an administrator to reconcile the evidence without resending messages.",
            "Open Details for recipient outcomes. Search recipients or filter their delivery status, then use Previous, Next, and the Rows selector below the table. Filters apply before pagination; the summary totals always cover the complete send. Suppressed and skipped totals are separate from delivery failures.",
            "After the reviewed payment email cutover, Template Studio's published versions own receipt and invoice-paid email wording. The old email content is sealed; notification purpose, conditions, and active routing remain in Sub.",
            "Payment email publication is an authorized operator API operation, not a control on this page. It requires the expected published version; reload and review the current version if another publication changed it.",
            "One eligible receipt and invoice-paid notice proved to come from the same payment may share one email. Collection can wait up to 60 seconds and delivery still observes quiet hours. The receipt reference and link remain in the email; payment SMS is sent individually.",
            "The authorized one-way composition pause stops new pairing and its invoice-paid producer. Already queued payment emails finish with their frozen content and source coverage. Template Studio remains the email content owner, old content stays sealed, and pause does not restore or resume the legacy email path.",
        ),
    ),
    _guide(
        "provisioning",
        "Provisioning",
        "Manage provisioning work",
        "Provisioning and network operations staff",
        "Review service provisioning state, appointments, workflows, and reconciliation work.",
        ("/admin/provisioning",),
        "Filter provisioning records by state, service, customer, workflow, or age.",
        "Open the exact record and review prerequisites, operations, failures, and next action.",
        "Use the permitted activate, migrate, reconcile, schedule, or retry action only after reviewing its preview.",
        "Follow the operation until verified completion; queued or delivered work is not final success.",
    ),
    _guide(
        "system-overview",
        "System Overview",
        "Administer the system",
        "System and security administrators",
        "Review system health and administer modules, users, roles, jobs, audit, and maintenance tools.",
        ("/admin/system",),
        "Choose the system area that owns the configuration or evidence you need.",
        "Review current health, effective settings, permissions, audit evidence, or job state before changing anything.",
        "Use the specific user, role, module, scheduler, import, export, restore, or maintenance workflow.",
        "Verify the result and audit record; use destructive tools only with an approved operational plan.",
        notes=(
            "Deactivate a staff account before deleting it. Delete removes its credentials, factors, sessions, grants and staff-bound API keys only when linked history permits it; its native identity history is retained. A failed deletion leaves the selected accounts and keys unchanged.",
            "Restoring a deleted subscriber brings back only the logins that the delete switched off, with their existing passwords. Logins that were already inactive stay inactive, and the page shows how many were left that way.",
            "The ad-hoc database inspector was retired. Use the reviewed reports, exports and audit views instead of free-form queries.",
            "Saving or deleting a secret records an audit entry first; if the entry cannot be written the secret is left unchanged. Request auditing can no longer be switched off in settings.",
            "Bulk Delete skips active or missing users and repeated selections. Its deleted count reports distinct accounts; one linked-record blocker prevents the whole batch from being deleted. Review the blocked records before trying again.",
            "For API keys, choose a clear purpose, narrow scopes and an expiry. System-owned keys are shared with permissioned administrators; subscriber-owned keys appear alongside those shared keys for their owner.",
            "Create and Rotate show the secret once in the submitted page. Copy it securely before leaving; it is never included in a redirect URL. Rotation replaces the old secret immediately; revocation disables the key.",
            "A failed save does not present a new secret or a successful change. Review current state and audit evidence before retrying an uncertain request. Creation limits guide web requests and can be exceeded by concurrent or other administration requests.",
            "On Roles and Permissions, use the page controls to move through the complete list. Permission search and domain filters apply before paging; page links keep the selected scope.",
        ),
        excluded_route_prefixes=("/admin/system/email",),
    ),
    _guide(
        "system-users-list",
        "System Overview",
        "Find and review system users",
        "System and security administrators",
        "Find staff and reseller portal users before opening an account or taking an access action.",
        (),
        "Search by name or email, or apply role, status, and other filters to narrow the list.",
        "Review the matching total and use Next or Previous to move through the results; each page shows 25 users by default.",
        "Choose a different rows-per-page size when needed. Search, filters, and sort order stay active while moving between pages.",
        "Open the intended account from its row, then review its details before changing access.",
        route_templates=("/admin/system/users",),
        notes=(
            "Page links keep the current search and filters in the address, so refresh, Back, and Forward return to the selected page.",
            "If a page cannot load, the current rows remain visible; retry the request after reviewing the error.",
        ),
    ),
    _guide(
        "system-user-mfa-removal",
        "System Overview",
        "Remove a staff member's MFA after a lost device",
        "Administrators holding the assign-roles permission",
        "Let a staff member sign in again after losing their authenticator, with a recorded reason and an email notice to them.",
        ("/admin/system/users",),
        "Verify the person first through a contact channel already on file, never the channel the request arrived on, and open a ticket.",
        "Open the staff user and choose Disable MFA, then enter a reason of 3 to 500 characters that records how you verified them and the ticket reference.",
        "Confirm: all of the user's MFA factors and unused recovery codes are removed, their sessions end, and the user is emailed that the removal happened and who did it.",
        "Check the audit record, and ask the user to set MFA up again; sign-in goes straight to enrolment only when forced admin MFA is on.",
        notes=(
            "You must hold the admin role and the assign-roles permission; you cannot remove your own MFA, and you cannot remove the MFA of another administrator.",
            "If an administrator loses their device, use the break-glass procedure in the MFA lost-device runbook instead.",
        ),
    ),
    _guide(
        "reseller-user-mfa-removal",
        "Resellers",
        "Remove a reseller user's MFA after a lost device",
        "Administrators holding the reseller-write permission",
        "Let a reseller portal user sign in again after losing their authenticator, with a recorded reason and an email notice to them.",
        ("/admin/resellers",),
        "Verify the person first through a contact channel already on file, never the channel the request arrived on, and open a ticket.",
        "Open the reseller, find the user under Portal access, choose More, then Remove MFA, and enter a reason of 3 to 500 characters with the verification and ticket reference.",
        "Confirm: the user's MFA factors and unused recovery codes are removed, their sessions end, and the user is emailed that the removal happened.",
        "Check the audit record and ask the user to set MFA up again from their account security settings.",
        notes=(
            "You must hold the admin role and the reseller-write permission, and the user must belong to the reseller whose page you are on; you cannot remove your own MFA.",
            "The action appears only for reseller users, not for customers linked to the reseller.",
            "If removal fails unexpectedly, the page shows a safe general message; use the protected logs and audit evidence for investigation instead of exposing internal details to the user.",
        ),
    ),
    _guide(
        "ticket-settings",
        "Settings",
        "Configure infrastructure ticket types",
        "Support administrators",
        "Choose which ticket categories create customerless infrastructure tickets and which targets staff can select.",
        ("/admin/system/ticket-settings",),
        "Review the Ticket Types list and its Infrastructure ticket type checkboxes. The existing infrastructure categories appear here even before settings have been saved.",
        "Add or remove a ticket type, then mark each infrastructure category and choose its allowed target kinds: base station, cabinet, network node, access point, or manual name. Choose either network node or access point for one category.",
        (
            "Save and Cancel appear after a draft change or an inline ticket-type edit. "
            "Save Ticket Settings submits the full draft; Cancel reloads the saved settings. "
            "If saving fails, correct the retained draft in the selected section and save again. "
            "Reopen the ticket form to confirm the available categories and infrastructure choices."
        ),
        notes=(
            "A manual target permits an unlinked customerless ticket and a ticket-backed infrastructure work order. An inventory selection uses the canonical outage ticket and audience.",
            "Removing a type or its manual kind affects new selection and legacy fallback. Tickets with saved explicit manual origin and tickets linked to an outage retain their infrastructure identity.",
            "A category shared with customer-facing intake still uses the customer work-order path when the ticket has an explicit customer target.",
        ),
    ),
    _guide(
        "settings",
        "Settings",
        "Manage application settings",
        "System administrators",
        "Review and change effective application configuration.",
        (
            "/admin/settings",
            "/admin/system/settings-hub",
            "/admin/system/config",
            "/admin/system/branding",
            "/admin/system/company-info",
        ),
        "Open Settings Hub and choose System, Security & Access, Billing Setup, Network, Notifications, Catalog & Subscribers, Operations, Integrations & AI, or Logs & Audit. Search for the setting or open its section, then review its effective value, source, and save scope.",
        "Change only the intended setting and read its validation or operational warning.",
        "Save that section, then reopen it to confirm the effective value. Unchanged inherited values stay inherited; leave a stored secret blank to keep it. If validation fails, correct the retained non-secret inputs and enter a replacement secret again only if needed.",
        "Use audit and health evidence when a saved setting does not produce the expected behavior.",
        notes=(
            "Test Connection duration is under Network > Test Connection. Review the default duration, maximum and deadline-enforcement verification before saving.",
            "SMTP and sender actions are under Notifications > Email / SMTP. Branding and company details keep their dedicated editors under System; customer bank accounts are under Billing Setup. The former system settings page and its action routes are retired; use the hub destinations.",
            "The Starter ledger live (D1) switch on the Billing Setup tab is read-only in the general form. Change it only with its own Save switch button; turning it on needs the separate billing:starter_ledger_live:write permission, turning it off needs only system settings write, and every attempt is audited.",
        ),
    ),
    _guide(
        "table-columns-settings",
        "Settings",
        "Configure table columns",
        "System administrators",
        "Choose which approved list fields staff can show and which appear by default.",
        ("/admin/system/table-columns",),
        "Open Settings Hub > Table Columns and choose the module. Customers, Support Tickets, Projects, Leads, and Quotes each have their own column policy on this page.",
        "Review the supported fields. Enable the fields staff may choose, drag them into the intended picker order, and select defaults up to the module limit in the order you want them to appear.",
        "Keep the required Customer, Ticket ID, Project and Created, Lead, or Quote fields among the module defaults, then save and reopen the module to verify the allowed fields and default order.",
        "Open the corresponding list to check the picker. Existing staff choices keep their order where still allowed; Reset adopts the current defaults.",
        notes=(
            "Reading the page requires system settings read permission; saving requires system settings write permission. A stale save is refused so you can reload and review another administrator's change.",
            "Customer, NAS / Location, Ticket ID, Due Date, Project, Lead, and Contact include grouped facts or indicators. Disabling a separate field does not remove the same fact from a grouped column.",
            "The setting changes list presentation only. It does not change filters or access permissions. Support ticket and Project exports follow selected, admin-approved columns.",
        ),
    ),
    _guide(
        "ncc-report-sla-settings",
        "Settings",
        "Set NCC report resolution deadlines",
        "System administrators and compliance staff with settings access",
        "Choose the deadline used to mark resolved NCC complaints as within SLA.",
        ("/admin/system/settings-hub/ncc-sla",),
        "Open Settings Hub, choose Operations, then open NCC report SLA settings. Review the NCC codes and names imported on the filing mappings page.",
        "For each category, choose ticket due date or custom hours from ticket creation.",
        "For each subcategory, choose inherit category, ticket due date, or its own custom hours. Save the rules.",
        "Open the NCC report and check the SLA result for resolved complaints mapped to those codes. Check a new CSV or pack if needed.",
        notes=(
            "A rule applies to a category or subcategory, never to just one ticket. The filing mapping chooses each ticket's NCC code.",
            "Saved rules affect newly generated NCC outputs. An already queued weekly CSV keeps its original contents.",
            "If another administrator changed the rules while this page was open, reload before saving.",
        ),
    ),
    _guide(
        "walled-garden",
        "Settings",
        "Manage walled-garden allowed resources",
        "Network and settings administrators",
        "Choose which named resources suspended subscribers can still reach while captive, and check whether routers carry them.",
        ("/admin/system/config/walled-garden",),
        "Review the derived captive portal entry, each configured resource and its hosts, and whether it is enabled.",
        "Add a resource or edit an existing one's label, kind, and hosts; correct any highlighted field and save again, because nothing is saved while a field is invalid.",
        "Enable, disable, or remove a resource; if the page reports that the setting changed, reload it and repeat the change.",
        "Check Router readiness: a saved change is desired state only, and routers report missing or still-present resources until the walled-garden module is re-applied.",
        notes=(
            "The portal entry comes from the Captive Portal URL and IP on the RADIUS Configuration page and cannot be edited here.",
            "Resource keys cannot change after creation because routers carry them in rule tags; remove and re-add a resource to rename its key.",
        ),
    ),
    _guide(
        "customer-connection-types",
        "Settings",
        "Manage customer connection types",
        "System and customer administrators",
        "Manage the reusable connection types that classify each customer's last-mile connection.",
        ("/admin/system/customer-connection-types",),
        "Review each configured type, its active state, display order, and assigned customer count.",
        "Add a type or edit its name, description, display order, and active state; its stable code does not change after creation.",
        "Deactivate a type when it should no longer be offered for new customer assignments.",
        "Verify that active types are available on customer forms and that existing inactive assignments remain visible.",
        notes=(
            "Adding, editing, activating, or deactivating a type requires system settings write permission.",
            "Deactivation preserves existing customer assignments and their readable labels.",
        ),
    ),
    _guide(
        "meta-connection",
        "Meta connection",
        "Manage the Meta connection",
        "Communications and system administrators",
        "Connect and monitor approved Facebook and Instagram messaging accounts.",
        (META_CONNECTION_ADMIN_PATH,),
        "Review the current Meta application, Page, Instagram account, token health, and last activity.",
        "Start or renew the connection only with the approved business account and required permissions.",
        "Confirm the selected assets before completing the connection.",
        "Use health and delivery evidence to investigate expired access or missing messages.",
    ),
)


_ACTION_SPECS: dict[str, tuple[_ActionSpec, ...]] = {
    "automation-center": (
        _action("review-automation-access", "Review Automation Center access", 0),
        _action("choose-automation-workspace", "Choose the automation workspace", 1),
        _action("choose-automation-event", "Choose a module and event", 2),
        _action("save-automation-workflow", "Save a workflow draft", 3, 4, 5, 6),
        _action("create-automation-client-script", "Create a client script draft", 7),
        _action(
            "inspect-automation-script",
            "Inspect the active script and draft version",
            8,
        ),
        _action(
            "control-automation-script-lifecycle",
            "Publish, pause, resume, or retire a script",
            9,
        ),
        _action("create-automation-server-script", "Create a server script draft", 10),
        _action(
            "review-automation-runtime-boundary",
            "Review isolated runtime and owner-command limits",
            11,
        ),
        _action("review-automation-runs", "Review run history and failure details", 12),
        _action("retry-automation-run", "Continue a failed automation run", 13),
    ),
    "custom-fields-center": (
        _action("review-custom-field-access", "Review custom-field access", 0),
        _action("define-custom-field", "Define a typed custom-field draft", 1),
        _action("review-custom-field-contract", "Review the field contract", 2),
        _action("retire-custom-field", "Retire a custom field safely", 3),
        _action(
            "enter-custom-field-on-create",
            "Enter a custom field during record creation",
            4,
        ),
        _action(
            "review-custom-field-on-detail", "Review a custom field on record detail", 5
        ),
    ),
    "admin-workspace": (
        _action("choose-work-area", "Choose the right work area", 0, 1, 2, 3),
        _action("start-customer-work", "Start customer work", 4, 5, 6),
        _action("verify-result", "Verify the result", 7),
    ),
    "find-customer": (
        _action("search-customers", "Search and filter customers", 0, 1),
        _action("open-customer", "Open and confirm a customer", 2),
        _action(
            "bulk-delete-customers",
            "Preview and confirm bulk deletion",
            3,
            4,
            permission="customer:delete",
        ),
    ),
    "create-customer": (
        _action("choose-customer-type", "Choose the customer type", 0),
        _action(
            "enter-customer-details",
            "Enter customer details",
            1,
            permission="customer:write",
        ),
        _action(
            "create-customer", "Create the customer", 2, permission="customer:write"
        ),
    ),
    "customer-detail": (
        _action("review-customer", "Review customer information", 0, 1, 3),
        _action("review-statistics", "Review customer availability", 2),
        _action(
            "cancel-stale-intent",
            "Cancel an eligible stale payment intent",
            4,
            5,
            permission="billing:payment_intent:cancel",
        ),
        _action(
            "support-portal-access",
            "Support the customer through portal access",
            6,
            permission="subscriber:impersonate",
        ),
        _action("review-history", "Review customer history", 7, 8),
        _action(
            "check-customer-send-status",
            "Check customer message send status",
            9,
            permission="communications:customer:send",
        ),
        _action(
            "prepaid-activation-override",
            "Handle a prepaid funding quarantine",
            10,
            permission="billing:prepaid_funding:activation_override",
        ),
        _action(
            "reset-customer-mfa",
            "Recover a customer's lost MFA device",
            11,
            permission="customer:write",
        ),
        _action(
            "delete-customer",
            "Permanently delete an eligible customer",
            12,
            13,
            permission="customer:delete",
        ),
    ),
    "subscription-test-connection": (
        _action("review-test-duration", "Review the Test Connection duration", 0, 1),
        _action(
            "activate-test-connection",
            "Activate and verify Test Connection",
            2,
            3,
            4,
            permission="subscription:test_connection",
        ),
        _action("review-test-expiry", "Review expiry and account history", 5),
        _action(
            "end-test-connection",
            "End a running Test Connection early",
            6,
            permission="subscription:test_connection",
        ),
    ),
    "new-subscription": (
        _action("select-service", "Select the customer service", 0),
        _action(
            "enter-subscription-details",
            "Enter subscription details",
            1,
            permission="catalog:write",
        ),
        _action(
            "create-subscription",
            "Create and verify the subscription",
            2,
            permission="catalog:write",
        ),
    ),
    "service-access": (
        _action(
            "open-access-move",
            "Open the service-access move",
            0,
            permission="catalog:write",
        ),
        _action("review-access", "Review current network access", 1),
        _action(
            "move-access",
            "Move and verify service access",
            2,
            permission="catalog:write",
        ),
    ),
    "subscription-lifecycle": (
        _action("review-subscription", "Review subscription lifecycle", 0),
        _action(
            "change-lifecycle",
            "Change subscription lifecycle",
            1,
            2,
            permission="catalog:write",
        ),
        _action(
            "change-plan", "Change the subscription plan", 3, permission="catalog:write"
        ),
    ),
    "network-monitoring": (
        _action("review-monitoring-snapshot", "Review the monitoring snapshot", 0),
        _action("investigate-monitoring-alarm", "Investigate open alarms", 1),
        _action("scan-pon-outages", "Check PON outages", 2),
        _action("load-monitoring-evidence", "Load site, VPN, or bandwidth evidence", 3),
        _action("search-monitoring-devices", "Search monitored devices", 4),
        _action(
            "act-on-monitoring-devices",
            "Act on selected devices",
            5,
            permission="monitoring:write",
        ),
    ),
    "network-access": (
        _action("investigate-access", "Investigate customer network access", 0),
        _action(
            "track-follow-up",
            "Create or update tracked follow-up",
            1,
            permission="support:ticket:update",
        ),
        _action("review-shared-outage", "Review a shared outage", 2),
        _action(
            "confirm-infrastructure-ticket",
            "Confirm infrastructure ticket follow-up",
            3,
            permission="support:ticket:create",
        ),
        _action("transfer-network-map", "Import or export a Network Map file", 4),
        _action(
            "toggle-network-map-layers",
            "Toggle Network Map layer visibility",
            5,
        ),
        _action(
            "review-network-map-import",
            "Review staged map features",
            6,
            permission="network:fiber:import",
        ),
        _action(
            "submit-network-map-import",
            "Submit eligible point proposals",
            7,
            permission="network:fiber:import",
        ),
        _action(
            "review-fiber-map-movement",
            "Review fiber map movement",
            8,
            permission="network:fiber:read",
        ),
        _action(
            "review-fiber-change-proposals",
            "Review Map V2 asset proposals",
            9,
            permission="network:fiber:review",
        ),
        _action(
            "find-fdh-cabinet",
            "Find an FDH cabinet",
            10,
            permission="network:fiber:read",
        ),
        _action(
            "assign-customer-ipv4",
            "Assign a customer IPv4 address",
            11,
            permission="network:ip:write",
        ),
    ),
    "fiber-evidence-lists": (
        _action("browse-coverage", "Browse staged source coverage", 0),
        _action("browse-field-evidence", "Browse field evidence", 1),
        _action("browse-field-map", "Browse the field verification map", 2),
        _action("trace-service", "Find and trace a fiber service", 3),
        _action("browse-ont-reviews", "Browse ONT review queues", 4),
    ),
    "fiber-inventory": (
        _action(
            "find-fiber-asset",
            "Find a fiber plant asset",
            0,
            1,
            permission="network:fiber:read",
        ),
        _action(
            "inspect-fiber-evidence",
            "Inspect asset details and evidence",
            2,
            permission="network:fiber:read",
        ),
    ),
    "core-device-inventory": (
        _action(
            "find-core-device",
            "Find a core device",
            0,
            1,
            permission="network:device:read",
        ),
    ),
    "detected-outages": (
        _action(
            "review-incidents",
            "Review classifier incidents",
            0,
            permission="monitoring:read",
        ),
        _action(
            "review-customer-connectivity",
            "Review customer connectivity",
            1,
            2,
            permission="monitoring:read",
        ),
        _action("load-live", "Load live diagnosis", 3, permission="monitoring:read"),
        _action(
            "diagnose-domain", "Diagnose a domain", 4, permission="monitoring:read"
        ),
        _action(
            "preview-notification",
            "Preview an outage notification",
            5,
            permission="monitoring:outage_notify:send",
        ),
    ),
    "router-health": (
        _action(
            "scan-router-health", "Scan router health", 0, 1, permission="router:read"
        ),
        _action(
            "read-router-findings",
            "Read a router's health findings",
            2,
            3,
            permission="router:read",
        ),
        _action(
            "know-fix-clears", "Know when a finding clears", 4, permission="router:read"
        ),
    ),
    "ip-pool-labels": (
        _action(
            "find-unlabelled-pools",
            "Find unlabelled pools",
            0,
            4,
            permission="network:ip:read",
        ),
        _action(
            "label-a-pool",
            "Label a pool",
            1,
            2,
            3,
            5,
            permission="network:ip:write",
        ),
    ),
    "cross-app-drift": (
        _action("review-drift", "Review drift findings", 0, 1),
        _action("review-router-posture", "Review router posture", 2, 3),
    ),
    "olt-operational-health": (
        _action("compare-olts", "Compare OLT health", 0),
        _action("inspect-olt-evidence", "Inspect OLT evidence", 1, 2),
        _action(
            "refresh-olt-telemetry",
            "Refresh OLT telemetry",
            3,
            permission="network:olt:write",
        ),
        _action(
            "trust-olt-ssh-host-key",
            "Trust a presented OLT SSH host key",
            4,
            permission="network:olt:write",
        ),
    ),
    "ont-wifi-pppoe-actions": (
        _action("confirm-ont", "Confirm the correct ONT", 0),
        _action(
            "change-wifi", "Change WiFi settings", 1, 2, permission="network:ont:write"
        ),
        _action(
            "resync-ont", "Force an ONT resync", 3, 4, permission="network:ont:write"
        ),
        _action(
            "verify-ont-readback",
            "Verify a failed configuration by readback",
            5,
            permission="network:ont:write",
        ),
        _action(
            "close-stuck-dispatch",
            "Close a dispatch that needs reconciliation",
            6,
            permission="network:ont:write",
        ),
        _action("read-drift-fields", "Read which fields still differ", 7),
        _action(
            "rebind-tr069",
            "Re-bind TR-069 for a silent ONT",
            8,
            9,
            permission="network:ont:write",
        ),
        _action("check-olt-reading-age", "Check how old the OLT reading is", 10),
    ),
    "cpe-detail-wifi-actions": (
        _action(
            "change-cpe-wifi",
            "Change WiFi from the CPE page",
            0,
            3,
            permission="network:ont:write",
        ),
        _action(
            "resolve-cpe-identity",
            "Resolve missing or ambiguous CPE identity",
            1,
            permission="network:cpe:write",
        ),
        _action("confirm-permissions", "Confirm the required access", 2),
    ),
    "work-order-expenses": (
        _action("review-work-order", "Review the work order", 0),
        _action("start-expense", "Start an expense claim", 1, 2),
        _action("complete-expense", "Complete and submit the expense", 3, 4),
        _action("track-expense", "Track approval and ERP delivery", 5, 6),
    ),
    "material-requests": (
        _action("review-material-request", "Review a material request", 0, 1, 3),
        _action(
            "sync-material-items",
            "Refresh the ERP item list",
            2,
            permission="operations:material_request:write",
        ),
        _action(
            "cancel-material-request",
            "Request cancellation",
            4,
            permission="operations:material_request:write",
        ),
        _action("track-cancellation", "Track cancellation", 5),
    ),
    "project-template-plans": (
        _action("open-template-plan", "Open a project template plan", 0),
        _action(
            "build-template-plan",
            "Build tasks and subtasks",
            1,
            2,
            permission="project:write",
        ),
        _action(
            "configure-automation",
            "Configure work-order automation",
            3,
            permission="project:write",
        ),
        _action(
            "save-template-plan",
            "Save the template plan",
            4,
            permission="project:write",
        ),
    ),
    "project-task-subtasks": (
        _action("review-project-tasks", "Review project tasks", 0),
        _action(
            "manage-project-subtasks",
            "Manage project subtasks",
            1,
            2,
            permission="project:write",
        ),
        _action(
            "manage-task-dependencies",
            "Manage task dependencies",
            3,
            permission="project:write",
        ),
        _action("verify-task-plan", "Verify the task plan", 4),
    ),
    "project-authoring": (
        _action("find-project", "Find and open a project", 0, 1),
        _action(
            "create-project", "Create a project", 2, 3, 4, permission="project:write"
        ),
        _action(
            "edit-project", "Edit an eligible project", 5, 6, permission="project:write"
        ),
        _action("verify-project", "Verify the project", 7),
    ),
    "sales-quotes": (
        _action(
            "create-quote", "Create a quote", 0, 1, 2, permission=LEAD_WRITE_PERMISSION
        ),
        _action(
            "review-estimate",
            "Review an installation estimate",
            3,
            4,
            permission=LEAD_WRITE_PERMISSION,
        ),
        _action(
            "send-accept-quote",
            "Send and accept a quote",
            5,
            permission=LEAD_WRITE_PERMISSION,
        ),
    ),
    "sales-orders": (
        _action("review-sales-order", "Review a sales order", 0),
        _action(
            "record-funding",
            "Record customer funding",
            1,
            2,
            permission="billing:payment:create",
        ),
        _action("confirm-allocation", "Confirm invoice allocation", 3),
        _action(
            "prepare-service",
            "Prepare the funded order for service",
            4,
            5,
            permission="catalog:write",
        ),
    ),
    "billing-overview": (
        _action("open-billing", "Open customer billing", 0),
        _action("review-billing", "Review financial records", 1),
        _action("investigate-billing-record", "Investigate a billing record", 2),
    ),
    "billing-accounts": (
        _action("review-billing-account", "Review the billing account", 0),
        _action("resolve-mode-blockers", "Resolve conversion blockers", 1),
        _action(
            "confirm-billing-mode",
            "Confirm the billing-mode change",
            2,
            permission="billing:mode:write",
        ),
        _action("verify-billing-mode", "Verify the billing-mode change", 3),
    ),
    "invoice": (
        _action(
            "create-review-invoice",
            "Create and review an invoice",
            0,
            1,
            permission="billing:invoice:create",
        ),
        _action(
            "issue-invoice",
            "Issue and send an invoice",
            2,
            permission="billing:invoice:update",
        ),
        _action(
            "correct-invoice",
            "Void or write off an invoice",
            3,
            permission="billing:invoice:update",
        ),
    ),
    "credit": (
        _action(
            "prepare-credit",
            "Prepare customer credit",
            0,
            permission="billing:credit_note:create",
        ),
        _action("review-credit", "Review the credit preview", 1),
        _action(
            "apply-credit",
            "Apply and verify credit",
            2,
            permission="billing:credit_note:create",
        ),
    ),
    "service-extension": (
        _action(
            "prepare-extension",
            "Prepare a service extension",
            0,
            permission="billing:extension:create",
        ),
        _action("review-extension", "Review extension effects", 1),
        _action(
            "apply-extension",
            "Apply or investigate an extension",
            2,
            permission="billing:extension:apply",
        ),
        _action(
            "cancel-reverse-extension",
            "Cancel or reverse an extension",
            3,
            permission="billing:extension:reverse",
        ),
        _action("verify-extension", "Verify extension history", 4),
    ),
    "service-period-review": (
        _action("review-held-receipt", "Review held purchase money", 0, 1),
        _action(
            "recover-purchase",
            "Recover a reviewed purchase",
            2,
            permission="billing:prepaid_reconciliation:repair",
        ),
        _action(
            "approve-outage",
            "Approve an outage proposal",
            3,
            permission="billing:outage_compensation:approve",
        ),
        _action("verify-period-review", "Verify the reviewed result", 4),
    ),
    "subledger-opening-correction": (
        _action("review-opening-correction", "Review the opening", 0),
        _action(
            "preview-opening-correction",
            "Enter and preview a correction",
            1,
            2,
            permission="billing:customer_subledger_opening:correct",
        ),
        _action(
            "confirm-opening-correction",
            "Confirm a reviewed correction",
            3,
            permission="billing:customer_subledger_opening:correct",
        ),
        _action("verify-opening-correction", "Verify the correction", 4),
    ),
    "payments": (
        _action(
            "filter-export-payments",
            "Filter or export payments",
            7,
            permission="billing:payment:read",
        ),
        _action(
            "record-payment",
            "Record a payment",
            0,
            1,
            permission="billing:payment:create",
        ),
        _action("review-payment", "Review duplicate and allocation evidence", 2, 5),
        _action(
            "apply-prepaid-renewal",
            "Apply an eligible prepaid renewal",
            3,
            4,
            permission="billing:payment:create",
        ),
        _action(
            "allocate-payment",
            "Allocate existing payment value",
            6,
            permission="billing:payment:update",
        ),
    ),
    "payment-proofs": (
        _action("review-payment-proof", "Review payment proof", 0),
        _action(
            "decide-payment-proof",
            "Verify or reject payment proof",
            1,
            2,
            permission="billing:proof:verify",
        ),
        _action("verify-proof-result", "Verify the resulting records", 3),
    ),
    "payment-reconciliation": (
        _action("filter-reconciliation", "Filter reconciliation evidence", 0),
        _action("investigate-reconciliation", "Investigate an unmatched item", 1),
        _action(
            "resolve-reconciliation",
            "Use the correct resolution workflow",
            2,
            permission="billing:ledger:write",
        ),
    ),
    "support-tickets": (
        _action("find-ticket", "Find or create the correct ticket", 0, 1),
        _action(
            "update-ticket",
            "Update ticket details",
            2,
            permission="support:ticket:update",
        ),
        _action(
            "assign-ticket",
            "Assign or reassign the ticket",
            3,
            permission="support:ticket:update",
        ),
        _action(
            "add-comment",
            "Add an internal note or customer reply",
            4,
            permission="support:ticket:update",
        ),
        _action(
            "issue-infrastructure-field-work",
            "Create an infrastructure work order",
            5,
            permission="operations:dispatch:write",
        ),
        _action(
            "complete-follow-up",
            "Record completed follow-up",
            6,
            permission="support:ticket:update",
        ),
    ),
    "ticket-sla-report": (
        _action("read-current-sla", "Read the current SLA workload", 0),
        _action("open-sla-drilldown", "Open a matching ticket queue", 1),
        _action("review-sla-history", "Review historical SLA evidence", 2),
    ),
    "ncc-complaints-report": (
        _action("select-report-week", "Select the reporting week", 0),
        _action("validate-complaints", "Validate complaint rows", 1, 2),
        _action("choose-complaint-columns", "Choose table columns", 3),
        _action(
            "export-ncc-csv", "Export the NCC CSV", 4, permission="reports:ncc:export"
        ),
        _action(
            "submit-ncc-csv",
            "Submit the CSV to Box",
            5,
            permission="reports:ncc:export",
        ),
    ),
    "ncc-regulatory-pack": (
        _action("select-financial-year", "Select a reporting year", 0),
        _action("review-ncc-financials", "Review the annual financial figures", 1, 2),
        _action(
            "export-ncc-financials",
            "Print the financial report or view JSON",
            3,
            permission="reports:ncc:export",
        ),
    ),
    "support-csat-report": (
        _action("filter-csat", "Filter CSAT evidence", 0),
        _action("investigate-csat", "Investigate a CSAT response", 1),
        _action(
            "export-csat", "Export CSAT results", 2, permission="reports:support:read"
        ),
    ),
    "smtp-senders": (
        _action(
            "prepare-sender-security",
            "Prepare sender security",
            0,
            permission="system:settings:write",
        ),
        _action(
            "create-smtp-sender",
            "Create an SMTP sender",
            1,
            2,
            permission="system:settings:write",
        ),
        _action(
            "assign-reply-sender",
            "Assign a reply sender",
            3,
            permission="system:settings:write",
        ),
        _action(
            "test-reply-sender",
            "Test the sender mapping",
            4,
            permission="system:settings:write",
        ),
    ),
    "team-inbox": (
        _action("filter-inbox", "Filter the Inbox", 0, 1),
        _action("review-ai-conversation", "Review an AI-owned conversation", 2),
        _action(
            "take-over-conversation",
            "Take over a conversation",
            3,
            permission="support:ticket:update",
        ),
        _action(
            "claim-reply",
            "Claim and reply to a conversation",
            4,
            permission="support:ticket:update",
        ),
        _action("identify-participant", "Identify the customer or participant", 5, 6),
        _action("manage-presence", "Maintain routing presence", 7),
        _action("open-related-work", "Open related work", 8),
        _action(
            "configure-channel-routing",
            "Configure channel routing",
            9,
            permission="system:settings:write",
        ),
        _action(
            "edit-mailbox-route",
            "Edit a mailbox route",
            10,
            permission="support:ticket:update",
        ),
        _action(
            "configure-queue-messaging",
            "Configure queue messaging",
            11,
            permission="system:settings:write",
        ),
    ),
    "workqueue": (
        _action("filter-workqueue", "Filter the workqueue", 0),
        _action("review-work-item", "Review a work item", 1),
        _action(
            "complete-work-item",
            "Complete the owning work",
            2,
            permission="support:ticket:update",
        ),
    ),
    "surveys": (
        _action("review-surveys", "Find and review surveys", 0),
        _action("create-survey", "Create a survey", 1, permission="customer:write"),
        _action(
            "publish-survey",
            "Publish or close a survey",
            2,
            permission="customer:write",
        ),
        _action(
            "export-survey", "Export survey responses", 3, permission="customer:write"
        ),
    ),
    "sales-overview": (
        _action("manage-leads", "Manage leads", 0, permission=LEAD_WRITE_PERMISSION),
        _action("manage-quotes", "Manage quotes", 1, permission=LEAD_WRITE_PERMISSION),
        _action("review-sales-orders", "Review sales orders", 2),
        _action("verify-sales-identity", "Verify sales identity", 3),
    ),
    "sales-lead-intake": (
        _action("review-lead-intake", "Review lead intake rollout", 0),
        _action(
            "draft-lead-intake",
            "Create a lead intake draft",
            1,
            permission=LEAD_WRITE_PERMISSION,
        ),
        _action(
            "publish-lead-intake",
            "Review and publish a draft",
            2,
            permission=LEAD_WRITE_PERMISSION,
        ),
        _action(
            "retire-lead-intake",
            "Retire a published version",
            3,
            permission=LEAD_WRITE_PERMISSION,
        ),
    ),
    "service-requests": (
        _action("find-service-request", "Find and review a service request", 0),
        _action("validate-service-request", "Validate request information", 1),
        _action(
            "decide-service-request",
            "Accept or reject a service request",
            2,
            permission="provisioning:write",
        ),
    ),
    "referrals": (
        _action("find-referral", "Find a referral", 0),
        _action("review-referral", "Review referral evidence", 1),
        _action(
            "convert-referral",
            "Update or convert a referral",
            2,
            permission=LEAD_WRITE_PERMISSION,
        ),
        _action("verify-referral", "Verify conversion and reward state", 3),
    ),
    "catalog-overview": (
        _action("choose-catalog-area", "Choose a catalog area", 0),
        _action("review-catalog-item", "Review a catalog item", 1),
        _action(
            "manage-catalog-item",
            "Create or edit a catalog item",
            2,
            permission="catalog:write",
        ),
        _action(
            "retire-catalog-item",
            "Deactivate a catalog item",
            3,
            permission="catalog:write",
        ),
        _action(
            "schedule-offer-speeds",
            "Preview and apply a speed schedule",
            4,
            permission="catalog:billing_write",
        ),
    ),
    "vpn": (
        _action("find-vpn-service", "Find a VPN service", 0),
        _action("review-vpn-service", "Review VPN evidence", 1),
        _action(
            "manage-vpn-service",
            "Configure or change VPN service",
            2,
            permission="network:vpn:write",
        ),
    ),
    "work-orders": (
        _action("find-work-order", "Find a work order", 0),
        _action("review-work-order", "Review a work order", 1),
        _action(
            "plan-work-order",
            "Create or plan a work order",
            2,
            permission="operations:dispatch:write",
        ),
        _action(
            "assign-work-order",
            "Review and confirm technician or vendor assignment",
            3,
            permission="operations:dispatch:assign",
        ),
        _action("track-work-order", "Track work-order delivery", 4),
        _action(
            "issue-outage-work-order",
            "Issue shared-outage field work",
            5,
            permission="operations:dispatch:write",
        ),
    ),
    "field-live-map": (
        _action("filter-field-map", "Filter the field map", 0),
        _action("inspect-technician-location", "Inspect technician location", 1),
        _action("playback-movement", "Review movement playback", 2),
        _action("check-location-freshness", "Check location freshness", 3),
    ),
    "vendor-records": (
        _action("find-vendor", "Find a vendor", 0),
        _action("review-vendor", "Review vendor information", 1),
        _action(
            "manage-vendor", "Create or edit a vendor", 2, permission="inventory:write"
        ),
        _action("check-supplier-setup", "Check ERP supplier setup", 3),
        _action(
            "deactivate-vendor", "Deactivate a vendor", 4, permission="inventory:write"
        ),
    ),
    "vendor-reviews": (
        _action("open-vendor-review", "Open a vendor review", 0),
        _action("compare-vendor-evidence", "Compare vendor evidence", 1),
        _action(
            "decide-vendor-review",
            "Approve or reject a submission",
            2,
            permission="inventory:write",
        ),
        _action("verify-vendor-review", "Verify the review result", 3),
    ),
    "vendor-routes": (
        _action("find-vendor-route", "Find a route or asset proposal", 0),
        _action("review-vendor-route", "Review route or asset evidence", 1),
        _action(
            "create-admin-map-proposal",
            "Create a staff map proposal",
            2,
            permission="network:fiber:write",
        ),
        _action(
            "decide-vendor-route",
            "Approve or reject a route",
            3,
            permission="network:fiber:write",
        ),
    ),
    "reports-overview": (
        _action("choose-report", "Choose a report", 0),
        _action("filter-report", "Filter report results", 1, 4),
        _action("investigate-report", "Investigate a report item", 2),
        _action(
            "export-report", "Export a report", 3, permission="reports:billing:export"
        ),
        _action("review-network-report", "Review network report scope", 5),
        _action("review-customer-report", "Review customer report details", 6),
        _action("review-online-activity", "Review subscriber activity", 7),
        _action("choose-agent-performance-period", "Choose a performance period", 8),
    ),
    "churn-report": (
        _action("choose-churn-window", "Choose the churn date range", 0),
        _action("filter-churn-events", "Filter cancellation or suspension events", 1),
        _action("review-churn-evidence", "Review churn totals and trend", 2, 3),
        _action(
            "export-churn-report",
            "Export the filtered churn report",
            4,
            permission="customer:read",
        ),
    ),
    "customer-retention-report": (
        _action("choose-retention-period", "Choose the retention dates", 0),
        _action("review-retention-metrics", "Review churn and recovery metrics", 1),
        _action("investigate-retention-queue", "Investigate a customer", 2),
        _action(
            "export-retention-queue",
            "Export the current billing-risk queue",
            3,
            permission="reports:billing:export",
        ),
    ),
    "regional-performance-report": (
        _action("filter-regional-report", "Filter regional performance", 0),
        _action("switch-regional-report-view", "Switch customer or POP site view", 1),
        _action("review-regional-metrics", "Review regional metrics", 2, 4),
        _action("open-regional-customers", "Open regional customers", 3),
        _action(
            "export-regional-report",
            "Export the regional report",
            5,
            permission="reports:billing:export",
        ),
    ),
    "gis": (
        _action("find-map-feature", "Find a map feature", 0),
        _action("review-map-feature", "Review map evidence", 1),
        _action(
            "review-pin-correction",
            "Review a pin correction",
            2,
            permission="gis:location_request:review",
        ),
        _action(
            "manage-map-data",
            "Create or edit map data",
            3,
            permission="gis:location:write",
        ),
    ),
    "customer-regions": (
        _action("review-region-configuration", "Review region configuration", 0),
        _action(
            "edit-region-configuration",
            "Create or edit a region",
            1,
            permission="gis:area:write",
        ),
        _action(
            "review-region-membership",
            "Review region membership",
            2,
        ),
        _action(
            "disable-region",
            "Disable a region",
            3,
            permission="gis:area:write",
        ),
    ),
    "integrations": (
        _action("review-integration", "Review an integration", 0),
        _action(
            "configure-integration",
            "Configure an integration",
            1,
            5,
            6,
            permission="system:settings:write",
        ),
        _action(
            "test-integration",
            "Test and enable an integration",
            2,
            permission="system:settings:write",
        ),
        _action("investigate-integration", "Investigate integration failures", 3),
        _action("retired-integration-jobs", "Handle retired connector jobs", 4),
    ),
    "notifications": (
        _action("choose-notification-area", "Choose a notification area", 0),
        _action("find-notification", "Find a notification record", 1),
        _action(
            "manage-notification",
            "Create or edit notification content",
            2,
            permission="notification:write",
        ),
        _action(
            "send-customer-notification",
            "Send a manual customer notification",
            3,
            permission="communications:customer:send",
        ),
        _action(
            "check-bulk-send-status",
            "Check bulk message preparation and delivery",
            4,
            5,
            permission="communications:customer:send",
        ),
        _action(
            "resolve-notification",
            "Review or retry delivery",
            6,
            permission="notification:write",
        ),
        _action(
            "review-payment-email-adoption",
            "Review payment email adoption evidence",
            7,
            permission="notification:read",
        ),
        _action(
            "adopt-payment-email-templates",
            "Copy reviewed payment email templates",
            8,
            permission="notification:write",
        ),
    ),
    "provisioning": (
        _action("find-provisioning-work", "Find provisioning work", 0),
        _action("review-provisioning-work", "Review provisioning evidence", 1),
        _action(
            "run-provisioning-action",
            "Run a provisioning action",
            2,
            permission="provisioning:write",
        ),
        _action("track-provisioning", "Track provisioning to completion", 3),
    ),
    "system-overview": (
        _action("choose-system-area", "Choose a system area", 0),
        _action("review-system-state", "Review system state", 1),
        _action(
            "administer-system",
            "Administer system configuration",
            2,
            permission="system:settings:write",
        ),
        _action("verify-system-change", "Verify and audit a system change", 3),
    ),
    "table-columns-settings": (
        _action("open-table-columns", "Choose a table module", 0),
        _action(
            "configure-table-columns",
            "Set available and default columns",
            1,
            2,
            permission="system:settings:write",
        ),
        _action("verify-table-columns", "Verify the saved table view", 3),
    ),
    "system-users-list": (
        _action("find-system-users", "Find users", 0),
        _action("page-system-users", "Move between user pages", 1),
        _action("size-system-users", "Choose a page size", 2),
        _action("open-system-user", "Review a user account", 3),
    ),
    "system-user-mfa-removal": (
        _action("verify-staff-requester", "Verify the requester", 0),
        _action(
            "remove-staff-mfa",
            "Remove a staff member's MFA",
            1,
            permission="rbac:assign",
        ),
        _action("confirm-staff-mfa-removal", "Confirm the removal", 2),
        _action("follow-up-staff-mfa", "Audit and re-enrol", 3),
    ),
    "reseller-user-mfa-removal": (
        _action("verify-reseller-requester", "Verify the requester", 0),
        _action(
            "remove-reseller-mfa",
            "Remove a reseller user's MFA",
            1,
            permission="reseller:write",
        ),
        _action("confirm-reseller-mfa-removal", "Confirm the removal", 2),
        _action("follow-up-reseller-mfa", "Audit and re-enrol", 3),
    ),
    "ticket-settings": (
        _action("review-ticket-types", "Review ticket type policy", 0),
        _action(
            "configure-infrastructure-types",
            "Configure infrastructure ticket types",
            1,
            permission="system:settings:write",
        ),
        _action("verify-ticket-types", "Save and verify ticket settings", 2),
    ),
    "settings": (
        _action("choose-settings-area", "Choose a settings area", 0),
        _action("review-effective-setting", "Review an effective setting", 1),
        _action(
            "change-setting", "Change a setting", 2, permission="system:settings:write"
        ),
        _action("investigate-setting", "Investigate setting behavior", 3),
    ),
    "ncc-report-sla-settings": (
        _action("review-ncc-sla", "Review NCC codes and rules", 0),
        _action(
            "set-ncc-category-sla",
            "Set category deadlines",
            1,
            permission="system:settings:write",
        ),
        _action(
            "set-ncc-subcategory-sla",
            "Set subcategory deadlines",
            2,
            permission="system:settings:write",
        ),
        _action("check-ncc-sla-report", "Check new NCC outputs", 3),
    ),
    "walled-garden": (
        _action("review-walled-garden", "Review allowed resources", 0),
        _action(
            "save-walled-garden-resource",
            "Add or edit a resource",
            1,
            permission="system:settings:write",
        ),
        _action(
            "toggle-walled-garden-resource",
            "Enable, disable, or remove a resource",
            2,
            permission="system:settings:write",
        ),
        _action("check-walled-garden-readiness", "Check router readiness", 3),
    ),
    "customer-connection-types": (
        _action(
            "review-customer-connection-types",
            "Review customer connection types",
            0,
        ),
        _action(
            "save-customer-connection-type",
            "Add or edit a customer connection type",
            1,
            permission="system:settings:write",
        ),
        _action(
            "deactivate-customer-connection-type",
            "Deactivate a customer connection type",
            2,
            permission="system:settings:write",
        ),
        _action(
            "verify-customer-connection-types",
            "Verify customer connection type availability",
            3,
        ),
    ),
    "meta-connection": (
        _action("review-meta-connection", "Review the Meta connection", 0),
        _action(
            "connect-meta",
            "Connect or renew Meta",
            1,
            2,
            permission="system:settings:write",
        ),
        _action("investigate-meta", "Investigate Meta connection problems", 3),
    ),
}


HELP_NAVIGATION: tuple[AdminHelpNavigationSection, ...] = (
    AdminHelpNavigationSection(
        "dashboard",
        "Dashboard",
        ("admin-workspace",),
        any_permissions=(
            "billing:invoice:read",
            "monitoring:read",
            "customer:read",
        ),
    ),
    AdminHelpNavigationSection(
        "automation",
        "Automation Center",
        ("automation-center",),
        "automation:hub:read",
    ),
    AdminHelpNavigationSection(
        "customers",
        "Customers",
        ("find-customer", "create-customer", "customer-detail"),
        "customer:read",
    ),
    AdminHelpNavigationSection(
        "support", "Support", ("support-tickets",), "support:ticket:read"
    ),
    AdminHelpNavigationSection(
        "workqueue", "Workqueue", ("workqueue",), "support:ticket:read"
    ),
    AdminHelpNavigationSection(
        "inbox", "Inbox", ("team-inbox",), "support:ticket:read"
    ),
    AdminHelpNavigationSection("surveys", "Surveys", ("surveys",), "customer:read"),
    AdminHelpNavigationSection(
        "sales",
        "Sales",
        ("sales-overview", "sales-lead-intake", "sales-quotes", "sales-orders"),
        LEAD_READ_PERMISSION,
    ),
    AdminHelpNavigationSection(
        "service-requests",
        "Service Requests",
        ("service-requests",),
        "provisioning:read",
    ),
    AdminHelpNavigationSection(
        "referrals", "Referrals", ("referrals",), LEAD_READ_PERMISSION
    ),
    AdminHelpNavigationSection(
        "projects",
        "Projects",
        ("project-authoring", "project-template-plans", "project-task-subtasks"),
        "project:read",
    ),
    AdminHelpNavigationSection(
        "billing",
        "Billing",
        (
            "billing-overview",
            "billing-accounts",
            "invoice",
            "credit",
            "service-extension",
            "service-period-review",
            "subledger-opening-correction",
            "payments",
            "payment-proofs",
            "payment-reconciliation",
        ),
        "billing_account:read",
    ),
    AdminHelpNavigationSection(
        "catalog",
        "Catalog",
        (
            "catalog-overview",
            "new-subscription",
            "subscription-test-connection",
            "subscription-lifecycle",
            "service-access",
        ),
        "catalog:read",
    ),
    AdminHelpNavigationSection(
        "network",
        "Network",
        (
            "network-access",
            "detected-outages",
            "fiber-evidence-lists",
            "fiber-inventory",
            "core-device-inventory",
            "network-monitoring",
            "router-health",
            "ip-pool-labels",
            "cross-app-drift",
            "olt-operational-health",
            "ont-wifi-pppoe-actions",
            "cpe-detail-wifi-actions",
            "vpn",
        ),
        "network:hub:read",
    ),
    AdminHelpNavigationSection(
        "work-orders",
        "Work Orders",
        ("work-orders", "work-order-expenses"),
        "operations:dispatch:read",
    ),
    AdminHelpNavigationSection(
        "material-requests",
        "Material Requests",
        ("material-requests",),
        "operations:material_request:read",
    ),
    AdminHelpNavigationSection(
        "field-live-map",
        "Field Live Map",
        ("field-live-map",),
        "operations:dispatch:read",
    ),
    AdminHelpNavigationSection(
        "vendors",
        "Vendors",
        ("vendor-records", "vendor-reviews", "vendor-routes"),
        any_permissions=("inventory:read", "network:fiber:read"),
    ),
    AdminHelpNavigationSection(
        "reports",
        "Reports",
        (
            "reports-overview",
            "customer-retention-report",
            "churn-report",
            "regional-performance-report",
            "ticket-sla-report",
            "ncc-complaints-report",
            "ncc-regulatory-pack",
            "support-csat-report",
        ),
        any_permissions=(
            "reports:billing:read",
            "reports:network:read",
            "reports:support:read",
            "customer:read",
            "reports:ncc:read",
        ),
    ),
    AdminHelpNavigationSection(
        "gis", "GIS / Map", ("gis", "customer-regions"), "gis:map:view"
    ),
    AdminHelpNavigationSection(
        "integrations", "Integrations", ("integrations",), "system:settings:read"
    ),
    AdminHelpNavigationSection(
        "notifications", "Notifications", ("notifications",), "notification:read"
    ),
    AdminHelpNavigationSection(
        "provisioning", "Provisioning", ("provisioning",), "provisioning:read"
    ),
    AdminHelpNavigationSection(
        "system",
        "System Overview",
        (
            "system-overview",
            "system-users-list",
            "system-user-mfa-removal",
            "reseller-user-mfa-removal",
        ),
        "system:settings:read",
    ),
    AdminHelpNavigationSection(
        "settings",
        "Settings",
        (
            "settings",
            "table-columns-settings",
            "ncc-report-sla-settings",
            "ticket-settings",
            "walled-garden",
            "customer-connection-types",
            "smtp-senders",
            "custom-fields-center",
        ),
        "system:settings:read",
    ),
    AdminHelpNavigationSection(
        "meta",
        "Meta connection",
        ("meta-connection",),
        META_CONNECTION_READ_PERMISSION,
    ),
)


# Only sections containing pages with different read scopes need an override.
# Other pages inherit their Admin-sidebar section's visibility.
HELP_GUIDE_VIEW_PERMISSIONS: dict[str, tuple[str, ...]] = {
    "detected-outages": ("monitoring:read",),
    "system-users-list": ("rbac:roles:read",),
    "network-monitoring": ("monitoring:read",),
    "billing-accounts": ("billing:account:read",),
    "invoice": ("billing:invoice:read",),
    "credit": ("billing:credit_note:read",),
    "service-extension": ("billing:extension:read",),
    "service-period-review": ("billing:extension:read",),
    "subledger-opening-correction": ("billing:customer_subledger_opening:correct",),
    "payments": ("billing:payment:read",),
    "payment-proofs": ("billing:proof:read",),
    "payment-reconciliation": ("billing:ledger:read",),
    "vendor-records": ("inventory:read",),
    "vendor-reviews": ("inventory:read", "finance:ap:read"),
    "vendor-routes": ("network:fiber:read",),
    "fiber-evidence-lists": ("network:fiber:read",),
    "fiber-inventory": ("network:fiber:read",),
    "core-device-inventory": ("network:device:read",),
    "ticket-sla-report": ("reports:support:read",),
    "churn-report": ("customer:read",),
    "customer-retention-report": ("reports:billing:read",),
    "regional-performance-report": ("reports:billing:read",),
    "ncc-complaints-report": ("reports:ncc:read",),
    "ncc-regulatory-pack": ("reports:ncc:read",),
    "support-csat-report": ("reports:support:read",),
    "customer-regions": ("gis:map:view",),
}


def guidance_for_path(path: str) -> AdminWorkflowGuidance | None:
    """Return the most-specific guide for an Admin page path."""
    matches = (
        (specificity, guide)
        for guide in all_guidance()
        if (specificity := guide.match_specificity(path)) is not None
    )
    return max(matches, key=lambda match: match[0], default=(0, None))[1]


def help_actions_for(guide: AdminWorkflowGuidance) -> tuple[AdminHelpAction, ...]:
    """Resolve one guide's action sections from its canonical ordered steps."""
    specs = _ACTION_SPECS.get(guide.id, ())
    return tuple(
        AdminHelpAction(
            id=spec.id,
            title=spec.title,
            steps=tuple(guide.steps[index] for index in spec.step_indexes),
            permission=spec.permission,
        )
        for spec in specs
    )


def guidance_by_id(guide_id: str) -> AdminWorkflowGuidance | None:
    needle = guide_id.strip()
    return next((guide for guide in all_guidance() if guide.id == needle), None)


def help_navigation() -> tuple[AdminHelpNavigationSection, ...]:
    return HELP_NAVIGATION


def search_guidance(
    *, query: str = "", category: str = ""
) -> tuple[AdminWorkflowGuidance, ...]:
    needle = query.strip().casefold()
    selected_category = category.strip().casefold()

    def matches(guide: AdminWorkflowGuidance) -> bool:
        text = " ".join(
            (guide.title, guide.purpose, *guide.steps, *guide.notes)
        ).casefold()
        return (
            not selected_category or guide.category.casefold() == selected_category
        ) and (not needle or needle in text)

    return tuple(guide for guide in all_guidance() if matches(guide))


def guidance_categories() -> tuple[str, ...]:
    categories = {guide.category for guide in all_guidance()}
    return tuple(
        sorted(
            categories,
            key=lambda category: (category != "Getting started", category.casefold()),
        )
    )


def build_knowledge_projection(
    query: AdminKnowledgeProjectionQuery,
) -> AdminKnowledgeProjection:
    """Project only guides and action steps visible to the supplied role."""

    permission_keys = query.permission_keys
    guide_by_id = {guide.id: guide for guide in all_guidance()}
    documents: list[AdminKnowledgeDocument] = []
    for section in HELP_NAVIGATION:
        section_visible = (
            (not section.permission and not section.any_permissions)
            or section.permission in permission_keys
            or bool(permission_keys.intersection(section.any_permissions))
        )
        if not section_visible:
            continue
        for guide_id in section.guide_ids:
            required = HELP_GUIDE_VIEW_PERMISSIONS.get(guide_id, ())
            if required and not permission_keys.intersection(required):
                continue
            guide = guide_by_id[guide_id]
            actions = tuple(
                AdminKnowledgeAction(
                    id=action.id,
                    title=action.title,
                    steps=action.steps,
                )
                for action in help_actions_for(guide)
                if not action.permission or action.permission in permission_keys
            )
            documents.append(
                AdminKnowledgeDocument(
                    id=guide.id,
                    category=guide.category,
                    title=guide.title,
                    audience=guide.audience,
                    purpose=guide.purpose,
                    actions=actions,
                    notes=guide.notes,
                )
            )

    digest = hashlib.sha256()
    digest.update(b"ui.admin_workflow_guidance.knowledge.v1\n")
    for document in documents:
        for value in (
            document.id,
            document.category,
            document.title,
            document.audience,
            document.purpose,
        ):
            digest.update(value.encode("utf-8"))
            digest.update(b"\0")
        for action in document.actions:
            digest.update(action.id.encode("utf-8"))
            digest.update(b"\0")
            digest.update(action.title.encode("utf-8"))
            digest.update(b"\0")
            for step in action.steps:
                digest.update(step.encode("utf-8"))
                digest.update(b"\0")
        for note in document.notes:
            digest.update(note.encode("utf-8"))
            digest.update(b"\0")
        digest.update(b"\n")
    return AdminKnowledgeProjection(
        documents=tuple(documents),
        source_watermark=digest.hexdigest(),
    )


_KNOWLEDGE_TERM = re.compile(r"[a-z0-9][a-z0-9_-]{1,63}")
_KNOWLEDGE_STOP_WORDS = frozenset(
    {
        "a",
        "an",
        "and",
        "for",
        "from",
        "how",
        "in",
        "is",
        "of",
        "on",
        "the",
        "to",
        "with",
    }
)


def _knowledge_terms(value: str) -> tuple[str, ...]:
    terms = (
        term
        for term in _KNOWLEDGE_TERM.findall(value.casefold()[:500])
        if term not in _KNOWLEDGE_STOP_WORDS
    )
    return tuple(dict.fromkeys(terms))[:16]


def _knowledge_match(
    document: AdminKnowledgeDocument,
    terms: tuple[str, ...],
) -> AdminKnowledgeMatch | None:
    weighted_text = (
        (document.title, 8),
        (document.category, 6),
        (document.purpose, 4),
        (document.audience, 2),
        *((action.title, 5) for action in document.actions),
        *((step, 2) for action in document.actions for step in action.steps),
        *((note, 1) for note in document.notes),
    )
    normalized = tuple((text.casefold(), weight) for text, weight in weighted_text)
    matched_terms = tuple(
        term for term in terms if any(term in text for text, _weight in normalized)
    )
    if not matched_terms:
        return None
    score = sum(
        weight for text, weight in normalized for term in matched_terms if term in text
    )
    return AdminKnowledgeMatch(
        document=document,
        score=score,
        matched_terms=matched_terms,
    )


def retrieve_knowledge(
    query: AdminKnowledgeRetrievalQuery,
) -> AdminKnowledgeRetrieval:
    """Rank only role-visible, deploy-versioned workflow knowledge.

    This is deliberately lexical and stateless. It neither calls an AI provider
    nor persists an index, prompt, answer, or customer record.
    """

    projection = build_knowledge_projection(
        AdminKnowledgeProjectionQuery(permission_keys=query.permission_keys)
    )
    terms = _knowledge_terms(query.query)
    selected_category = query.category.strip().casefold()
    if not terms:
        return AdminKnowledgeRetrieval(
            query_terms=(),
            matches=(),
            source_watermark=projection.source_watermark,
        )
    matches = tuple(
        match
        for document in projection.documents
        if not selected_category or document.category.casefold() == selected_category
        if (match := _knowledge_match(document, terms)) is not None
    )
    ordered = tuple(
        sorted(
            matches,
            key=lambda item: (
                -item.score,
                item.document.title.casefold(),
                item.document.id,
            ),
        )[: max(1, min(int(query.limit), 50))]
    )
    return AdminKnowledgeRetrieval(
        query_terms=terms,
        matches=ordered,
        source_watermark=projection.source_watermark,
    )


def all_guidance() -> Iterable[AdminWorkflowGuidance]:
    return (*WORKFLOW_GUIDANCE, *HELP_ONLY_GUIDANCE)
