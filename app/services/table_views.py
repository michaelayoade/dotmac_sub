"""Approved fields and effective presentation policy for main record lists.

Each list contributes a bounded code catalog. Administrators may enable fields
from that catalog; neither settings nor browser preferences can name ORM fields.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from sqlalchemy.orm import Session

from app.models.domain_settings import SettingDomain

CUSTOMER_TABLE_KEY = "admin-customers"
CUSTOMER_POLICY_KEY = "customer_table_columns"
CUSTOMER_POLICY_DOMAIN = SettingDomain.subscriber
SUPPORT_TICKET_TABLE_KEY = "admin-support-tickets"
SUPPORT_POLICY_KEY = "ticket_table_columns"
SUPPORT_POLICY_DOMAIN = SettingDomain("support")
PROJECT_TABLE_KEY = "admin-projects"
PROJECT_POLICY_KEY = "project_table_columns"
PROJECT_POLICY_DOMAIN = SettingDomain.projects
LEAD_TABLE_KEY = "admin-sales-leads"
LEAD_POLICY_KEY = "lead_table_columns"
LEAD_POLICY_DOMAIN = SettingDomain("sales")
QUOTE_TABLE_KEY = "admin-sales-quotes"
QUOTE_POLICY_KEY = "quote_table_columns"
QUOTE_POLICY_DOMAIN = SettingDomain("sales")


@dataclass(frozen=True, slots=True)
class TableColumn:
    key: str
    label: str
    description: str | None = None


@dataclass(frozen=True, slots=True)
class TableDefinition:
    key: str
    module_key: str
    module_label: str
    setting_domain: SettingDomain
    setting_key: str
    columns: tuple[TableColumn, ...]
    default_columns: tuple[str, ...]
    required_columns: frozenset[str]
    max_default_columns: int = 8


@dataclass(frozen=True, slots=True)
class TablePolicy:
    allowed_columns: tuple[str, ...]
    default_columns: tuple[str, ...]

    def as_setting(self) -> dict[str, list[str]]:
        return {
            "allowed_columns": list(self.allowed_columns),
            "default_columns": list(self.default_columns),
        }


CUSTOMERS = TableDefinition(
    key=CUSTOMER_TABLE_KEY,
    module_key="customers",
    module_label="Customers",
    setting_domain=CUSTOMER_POLICY_DOMAIN,
    setting_key=CUSTOMER_POLICY_KEY,
    columns=(
        TableColumn("customer", "Customer", "Includes the connectivity indicator."),
        TableColumn("account", "Account"),
        TableColumn("billing_classification", "Billing classification"),
        TableColumn(
            "nas_location",
            "NAS / Location",
            "Includes NAS, location, IP and PPPoE access details.",
        ),
        TableColumn("region", "Region"),
        TableColumn("billing_status", "Billing status"),
        TableColumn("subscriber_number", "Subscriber number"),
        TableColumn("account_number", "Account number"),
        TableColumn("email", "Email"),
        TableColumn("phone", "Phone"),
        TableColumn("customer_type", "Customer type"),
        TableColumn("pppoe_login", "PPPoE login"),
        TableColumn("nas_name", "NAS device"),
        TableColumn("ipv4", "IPv4 address"),
        TableColumn("pop_site_name", "Location"),
        TableColumn("connectivity", "Connectivity"),
        TableColumn("active_services", "Active services"),
        TableColumn("suspended_services", "Suspended services"),
        TableColumn("business_name", "Business name"),
        TableColumn("is_active", "Account enabled"),
        TableColumn("created_at", "Created"),
        TableColumn("customer_id", "Customer ID"),
    ),
    default_columns=(
        "customer",
        "account",
        "billing_classification",
        "nas_location",
        "region",
        "billing_status",
    ),
    required_columns=frozenset({"customer"}),
)

SUPPORT_TICKETS = TableDefinition(
    key=SUPPORT_TICKET_TABLE_KEY,
    module_key="support",
    module_label="Support Tickets",
    setting_domain=SUPPORT_POLICY_DOMAIN,
    setting_key=SUPPORT_POLICY_KEY,
    columns=(
        TableColumn("number", "Ticket ID", "Includes the ticket title."),
        TableColumn("ticket_type", "Ticket Type"),
        TableColumn("priority", "Priority"),
        TableColumn("status", "Status"),
        TableColumn("customer", "Customer Name"),
        TableColumn("customer_id", "Customer ID"),
        TableColumn("subscriber", "Subscriber"),
        TableColumn("region", "Region"),
        TableColumn("technician", "Assigned Technician"),
        TableColumn("project_manager", "Project Manager"),
        TableColumn("site_coordinator", "Site Coordinator"),
        TableColumn("channel", "Channel"),
        TableColumn("due_at", "Due Date", "Includes the SLA breach indicator."),
        TableColumn("created_at", "Opening Date"),
        TableColumn("title", "Title"),
        TableColumn("assigned_to", "Assigned To"),
        TableColumn("service_team", "Service Team"),
        TableColumn("updated_at", "Last Updated"),
        TableColumn("resolved_at", "Resolved At"),
        TableColumn("closed_at", "Closed At"),
        TableColumn("external_system", "External System"),
        TableColumn("external_reference", "External Reference"),
        TableColumn("ncc_category", "NCC Category"),
        TableColumn("ncc_subcategory", "NCC Subcategory"),
        TableColumn("tags", "Tags"),
        TableColumn("ticket_id", "Ticket UUID"),
    ),
    default_columns=(
        "number",
        "ticket_type",
        "priority",
        "status",
        "customer",
        "technician",
        "due_at",
        "created_at",
    ),
    required_columns=frozenset({"number"}),
)

PROJECTS = TableDefinition(
    key=PROJECT_TABLE_KEY,
    module_key="projects",
    module_label="Projects",
    setting_domain=PROJECT_POLICY_DOMAIN,
    setting_key=PROJECT_POLICY_KEY,
    columns=(
        TableColumn("project", "Project", "Includes the project name."),
        TableColumn("customer", "Customer"),
        TableColumn("type", "Project Type"),
        TableColumn("region", "Region"),
        TableColumn("status", "Status"),
        TableColumn("priority", "Priority"),
        TableColumn("manager", "Manager"),
        TableColumn("due_at", "Due Date"),
        TableColumn("created", "Created"),
        TableColumn("code", "Code"),
        TableColumn("owner", "Owner"),
        TableColumn("project_manager", "Project Manager"),
        TableColumn("start_at", "Start Date"),
        TableColumn("name", "Project Name"),
        TableColumn("number", "Project Number"),
        TableColumn("assistant_manager", "Site Project Coordinator"),
        TableColumn("created_by", "Created By"),
        TableColumn("service_team", "Service Team"),
        TableColumn("completed_at", "Completed At"),
        TableColumn("updated_at", "Last Updated"),
        TableColumn("external_system", "External System"),
        TableColumn("external_reference", "External Reference"),
        TableColumn("customer_address", "Customer Address"),
        TableColumn("subscriber_id", "Customer UUID"),
        TableColumn("lead_id", "Lead UUID"),
        TableColumn("quote_id", "Quote UUID"),
        TableColumn("sales_order_id", "Sales Order UUID"),
        TableColumn("project_id", "Project UUID"),
        TableColumn("tags", "Tags"),
        TableColumn("template_revision", "Template Revision"),
        TableColumn("template_id", "Template UUID"),
    ),
    default_columns=(
        "project",
        "customer",
        "type",
        "region",
        "status",
        "priority",
        "manager",
        "due_at",
        "created",
    ),
    required_columns=frozenset({"project", "created"}),
    max_default_columns=31,
)

LEADS = TableDefinition(
    key=LEAD_TABLE_KEY,
    module_key="leads",
    module_label="Leads",
    setting_domain=LEAD_POLICY_DOMAIN,
    setting_key=LEAD_POLICY_KEY,
    columns=(
        TableColumn("lead", "Lead", "Includes the lead title and mobile contact hint."),
        TableColumn(
            "contact", "Contact", "Includes the contact name and primary detail."
        ),
        TableColumn("status", "Status"),
        TableColumn("estimated_value", "Estimated Value"),
        TableColumn("source", "Source"),
        TableColumn("pipeline_stage", "Pipeline / Stage"),
        TableColumn("owner", "Owner"),
        TableColumn("title", "Title"),
        TableColumn("contact_name", "Contact Name"),
        TableColumn("contact_email", "Contact Email"),
        TableColumn("contact_phone", "Contact Phone"),
        TableColumn("pipeline", "Pipeline"),
        TableColumn("stage", "Stage"),
        TableColumn("probability", "Probability"),
        TableColumn("weighted_value", "Weighted Value"),
        TableColumn("currency", "Currency"),
        TableColumn("expected_close_date", "Expected Close"),
        TableColumn("closed_at", "Closed At"),
        TableColumn("lost_reason", "Lost Reason"),
        TableColumn("region", "Region"),
        TableColumn("address", "Address"),
        TableColumn("created_at", "Created"),
        TableColumn("updated_at", "Last Updated"),
        TableColumn("lead_id", "Lead UUID"),
        TableColumn("party_id", "Party UUID"),
        TableColumn("subscriber_id", "Customer UUID"),
        TableColumn("reseller_id", "Reseller UUID"),
        TableColumn("campaign_id", "Campaign UUID"),
        TableColumn("campaign_recipient_id", "Campaign Recipient UUID"),
        TableColumn("is_active", "Active"),
    ),
    default_columns=(
        "lead",
        "contact",
        "status",
        "estimated_value",
        "source",
        "pipeline_stage",
        "owner",
    ),
    required_columns=frozenset({"lead"}),
    max_default_columns=30,
)

QUOTES = TableDefinition(
    key=QUOTE_TABLE_KEY,
    module_key="quotes",
    module_label="Quotes",
    setting_domain=QUOTE_POLICY_DOMAIN,
    setting_key=QUOTE_POLICY_KEY,
    columns=(
        TableColumn("quote", "Quote"),
        TableColumn("subscriber", "Subscriber"),
        TableColumn("lead", "Lead"),
        TableColumn("status", "Status"),
        TableColumn("total", "Total"),
        TableColumn("expires_at", "Expires"),
        TableColumn("created_at", "Created"),
        TableColumn("subtotal", "Subtotal"),
        TableColumn("discount_amount", "Discount Amount"),
        TableColumn("tax_total", "Tax Total"),
        TableColumn("currency", "Currency"),
        TableColumn("project_type", "Project Type"),
        TableColumn("owner_person_id", "Owner UUID"),
        TableColumn("sent_at", "Sent At"),
        TableColumn("updated_at", "Last Updated"),
        TableColumn("payment_review_status", "Payment Review Status"),
        TableColumn("payment_reviewed_at", "Payment Reviewed At"),
        TableColumn("discount_type", "Discount Type"),
        TableColumn("discount_value", "Discount Value"),
        TableColumn("discount_applied_at", "Discount Applied At"),
        TableColumn("tax_rate", "Tax Rate"),
        TableColumn("is_active", "Active"),
        TableColumn("quote_id", "Quote UUID"),
        TableColumn("subscriber_id", "Subscriber UUID"),
        TableColumn("lead_id", "Lead UUID"),
        TableColumn("discount_revision", "Discount Revision"),
        TableColumn("payment_review_revision", "Payment Review Revision"),
    ),
    default_columns=(
        "quote",
        "subscriber",
        "lead",
        "status",
        "total",
        "expires_at",
        "created_at",
    ),
    required_columns=frozenset({"quote"}),
    max_default_columns=27,
)

TABLES: Mapping[str, TableDefinition] = {
    CUSTOMERS.key: CUSTOMERS,
    SUPPORT_TICKETS.key: SUPPORT_TICKETS,
    PROJECTS.key: PROJECTS,
    LEADS.key: LEADS,
    QUOTES.key: QUOTES,
}
TABLE_MODULES: Mapping[str, TableDefinition] = {
    table.module_key: table for table in TABLES.values()
}
TABLE_POLICY_SETTINGS = frozenset(
    (table.setting_domain, table.setting_key) for table in TABLES.values()
)


def definition(table_key: str) -> TableDefinition:
    """Return a registered table contract, never a caller supplied field list."""

    try:
        return TABLES[table_key]
    except KeyError as exc:
        raise ValueError("Unknown table view") from exc


def module_definition(module_key: str) -> TableDefinition:
    """Return the configured table for a registered settings module."""

    try:
        return TABLE_MODULES[module_key]
    except KeyError as exc:
        raise ValueError("Unknown table module") from exc


def default_policy(table: TableDefinition) -> TablePolicy:
    return TablePolicy(
        allowed_columns=tuple(column.key for column in table.columns),
        default_columns=table.default_columns,
    )


def policy_error(table: TableDefinition, value: object) -> str | None:
    """Validate a persisted admin policy against the code approved catalog."""

    if not isinstance(value, dict) or set(value) != {
        "allowed_columns",
        "default_columns",
    }:
        return "Table columns must contain allowed and default column lists."
    allowed = value["allowed_columns"]
    defaults = value["default_columns"]
    keys = {column.key for column in table.columns}
    if not isinstance(allowed, list) or not isinstance(defaults, list):
        return "Table columns must be lists."
    if any(not isinstance(key, str) for key in allowed + defaults):
        return "Table column keys must be text."
    if not allowed or len(allowed) > len(keys) or len(set(allowed)) != len(allowed):
        return "Choose at least one unique available column."
    if (
        not defaults
        or len(defaults) > table.max_default_columns
        or len(set(defaults)) != len(defaults)
    ):
        return f"Choose one to {table.max_default_columns} unique default columns."
    if not set(allowed) <= keys or not set(defaults) <= set(allowed):
        return "Choose columns from the supported fields."
    if not table.required_columns <= set(defaults):
        return "Required columns must remain available and visible by default."
    return None


def customer_policy_error(value: object) -> str | None:
    return policy_error(CUSTOMERS, value)


def support_policy_error(value: object) -> str | None:
    return policy_error(SUPPORT_TICKETS, value)


def project_policy_error(value: object) -> str | None:
    return policy_error(PROJECTS, value)


def lead_policy_error(value: object) -> str | None:
    return policy_error(LEADS, value)


def quote_policy_error(value: object) -> str | None:
    return policy_error(QUOTES, value)


def policy_from_value(table: TableDefinition, value: object) -> TablePolicy:
    if policy_error(table, value):
        raise ValueError("Configured table columns are invalid")
    assert isinstance(value, dict)
    return TablePolicy(
        allowed_columns=tuple(value["allowed_columns"]),
        default_columns=tuple(value["default_columns"]),
    )


def policy_from_form(
    table: TableDefinition,
    *,
    column_order: str,
    enabled_columns: Sequence[str],
    default_columns: Sequence[str],
) -> TablePolicy:
    """Resolve form choices in display order and reject unknown or stale keys."""

    order = tuple(column_order.split(","))
    known = {column.key for column in table.columns}
    if len(order) != len(known) or set(order) != known:
        raise ValueError("Reload the page before saving table columns.")
    enabled = set(enabled_columns)
    defaults = set(default_columns)
    if len(enabled) != len(enabled_columns) or len(defaults) != len(default_columns):
        raise ValueError("A table column was submitted more than once.")
    value = {
        "allowed_columns": [key for key in order if key in enabled],
        "default_columns": [key for key in order if key in defaults],
    }
    if enabled - known or defaults - known:
        raise ValueError("Unsupported table column.")
    error = policy_error(table, value)
    if error:
        raise ValueError(error)
    return policy_from_value(table, value)


def resolve_policy(db: Session, *, table_key: str) -> TablePolicy:
    from app.services import settings_spec

    table = definition(table_key)
    value = settings_spec.resolve_value(db, table.setting_domain, table.setting_key)
    if value is None:
        return default_policy(table)
    return policy_from_value(table, value)


def ordered_columns(
    table: TableDefinition, policy: TablePolicy
) -> tuple[TableColumn, ...]:
    by_key = {column.key: column for column in table.columns}
    return tuple(by_key[key] for key in policy.allowed_columns)


def editor_columns(
    table: TableDefinition, policy: TablePolicy
) -> tuple[TableColumn, ...]:
    by_key = {column.key: column for column in table.columns}
    tail = (
        column.key
        for column in table.columns
        if column.key not in policy.allowed_columns
    )
    return tuple(by_key[key] for key in (*policy.allowed_columns, *tail))
