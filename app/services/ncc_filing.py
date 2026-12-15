"""Own uploaded NCC filing profiles, mapping decisions, and validated publication."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from enum import StrEnum
from typing import TypeAlias
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.models.ncc_reporting import NccFilingProfileVersion, NccFilingTicketReview
from app.services import ncc_complaints_report, ncc_sla_policy, ncc_workbook
from app.services.audit_adapter import AuditActor, stage_audit_event
from app.services.domain_errors import DomainError
from app.services.events import EventType, emit_event
from app.services.ncc_filing_profile import (
    DateStyle,
    Filing,
    FilingInput,
    IssueSource,
    Mapping,
    Profile,
    ProfileError,
    VerifiedFacts,
    import_profile,
    project_filing,
    resolve_issue,
    valid_device_identifier,
)
from app.services.ncc_sla_contracts import resolved_within_sla
from app.services.operator_tenant import operator_tenant_id
from app.services.owner_commands import (
    CommandContext,
    OwnerCommandDefinition,
    execute_owner_command,
)

OWNER = "compliance.ncc_filing_profiles"
CONCERN = "NCC filing profile lifecycle"
PERMISSION = "reports:ncc:mapping:write"
LAGOS = ZoneInfo("Africa/Lagos")


class NccFilingError(DomainError):
    """Filing profile commands and queries report a stable domain error."""


def _error(message: str) -> NccFilingError:
    return NccFilingError(code=f"{OWNER}.invalid_profile", message=message)


@dataclass(frozen=True)
class ImportWorkbooks:
    context: CommandContext
    dictionary: bytes
    template: bytes


@dataclass(frozen=True)
class MappingSettings:
    dates: DateStyle
    issue_source: IssueSource


@dataclass(frozen=True)
class IssueMapping:
    source_value: str
    code: str


@dataclass(frozen=True)
class IntakeMapping:
    source_value: str
    channel: str


Edit: TypeAlias = MappingSettings | IssueMapping | IntakeMapping | VerifiedFacts


@dataclass(frozen=True)
class UpdateMapping:
    context: CommandContext
    version_id: UUID
    revision: int
    edit: Edit
    week: date


@dataclass(frozen=True)
class PublishMapping:
    context: CommandContext
    version_id: UUID
    revision: int
    week: date
    effective_week: date
    preview_digest: str


@dataclass(frozen=True)
class Version:
    id: UUID
    revision: int
    effective_week: date | None
    profile: Profile
    mapping: Mapping
    published_by: str | None
    preview_week: date | None


@dataclass(frozen=True)
class Preview:
    version: Version
    week: date
    filing: Filing
    reviews: dict[UUID, VerifiedFacts]

    @property
    def can_publish(self) -> bool:
        return (
            bool(self.filing.rows)
            and not self.filing.blocked
            and self.version.mapping.dates is not None
        )


@dataclass(frozen=True)
class ReportFiling:
    csv: bytes
    row_count: int
    not_filable_count: int
    version_id: UUID | None
    filing: Filing | None


def _view(row: NccFilingProfileVersion) -> Version:
    return Version(
        row.id,
        row.revision,
        row.effective_week,
        Profile.model_validate(row.profile),
        Mapping.model_validate(row.mapping),
        row.published_by,
        row.preview_week,
    )


def _load(
    db: Session, version_id: UUID, *, lock: bool = False
) -> NccFilingProfileVersion:
    query = select(NccFilingProfileVersion).where(
        NccFilingProfileVersion.id == version_id,
        NccFilingProfileVersion.tenant_id == operator_tenant_id(),
    )
    row = db.scalar(query.with_for_update() if lock else query)
    if row is None:
        raise _error("The selected mapping version could not be found.")
    return row


def get_version(db: Session, *, version_id: UUID) -> Version:
    return _view(_load(db, version_id))


def list_versions(db: Session) -> tuple[Version, ...]:
    return tuple(
        _view(row)
        for row in db.scalars(
            select(NccFilingProfileVersion)
            .where(NccFilingProfileVersion.tenant_id == operator_tenant_id())
            .order_by(NccFilingProfileVersion.created_at.desc())
            .limit(30)
        )
    )


def _require_draft(row: NccFilingProfileVersion, revision: int) -> None:
    if row.effective_week is not None:
        raise _error(
            "Published mappings are immutable. Upload the workbooks to create a new draft."
        )
    if row.revision != revision:
        raise _error("This draft has changed. Reload it before editing or publishing.")


class MappingChange(StrEnum):
    imported = "imported"
    edited = "edited"
    ticket_verified = "ticket_verified"
    published = "published"


def _require_scope(context: CommandContext) -> None:
    if context.scope != OWNER or not context.actor.strip() or len(context.actor) > 320:
        raise _error("The command requires an identified NCC mapping operator.")


def _stage_change(
    db: Session,
    *,
    row: NccFilingProfileVersion,
    context: CommandContext,
    action: MappingChange,
) -> UUID:
    metadata = {
        "schema_version": 1,
        "version_id": str(row.id),
        "revision": row.revision,
        "action": action.value,
        "effective_week": row.effective_week.isoformat()
        if row.effective_week
        else None,
        "command_id": str(context.command_id),
        "correlation_id": str(context.correlation_id),
    }
    stage_audit_event(
        db,
        action=f"ncc.filing_mapping_{action}",
        entity_type="ncc_filing_profile_version",
        entity_id=str(row.id),
        actor=AuditActor.user(context.actor),
        metadata=metadata,
    )
    emit_event(db, EventType.ncc_filing_profile_changed, metadata, actor=context.actor)
    return row.id


def _lock_filing_control(db: Session) -> None:
    # The host's only operator shares one namespace for publication and case review.
    db.execute(text("SELECT pg_advisory_xact_lock(719759918714)"))


def import_workbooks(db: Session, *, command: ImportWorkbooks) -> UUID:
    _require_scope(command.context)
    try:
        profile = import_profile(
            dictionary=command.dictionary, template=command.template
        )
    except ProfileError as exc:
        raise _error(str(exc)) from exc

    def operation() -> UUID:
        _lock_filing_control(db)
        prior_id = db.scalar(
            select(NccFilingProfileVersion.id).where(
                NccFilingProfileVersion.command_id == command.context.command_id,
                NccFilingProfileVersion.tenant_id == operator_tenant_id(),
            )
        )
        if prior_id is not None:
            return prior_id
        previous = db.scalar(
            select(NccFilingProfileVersion)
            .where(
                NccFilingProfileVersion.effective_week.is_not(None),
                NccFilingProfileVersion.tenant_id == operator_tenant_id(),
            )
            .order_by(NccFilingProfileVersion.effective_week.desc())
            .limit(1)
        )
        initial = Mapping()
        if previous is not None:
            previous_mapping = Mapping.model_validate(previous.mapping)
            issue_codes = {item.code for item in profile.issues}
            allowed_channels = set(profile.dropdowns["ticket_source"])
            initial = Mapping(
                issue_source=previous_mapping.issue_source,
                issues={
                    key: value
                    for key, value in previous_mapping.issues.items()
                    if value in issue_codes
                },
                channels={
                    key: value
                    for key, value in previous_mapping.channels.items()
                    if value in allowed_channels
                },
            )
        row = NccFilingProfileVersion(
            tenant_id=operator_tenant_id(),
            profile=profile.model_dump(mode="json"),
            mapping=initial.model_dump(mode="json"),
            dictionary_workbook=command.dictionary,
            validated_template=command.template,
            created_by=command.context.actor,
            command_id=command.context.command_id,
        )
        db.add(row)
        db.flush()
        return _stage_change(
            db, row=row, context=command.context, action=MappingChange.imported
        )

    return execute_owner_command(
        db,
        definition=OwnerCommandDefinition(OWNER, CONCERN, "import_workbooks"),
        context=command.context,
        operation=operation,
    )


def _edit(
    view: Version, edit: MappingSettings | IssueMapping | IntakeMapping
) -> Mapping:
    mapping = view.mapping
    if isinstance(edit, MappingSettings):
        return mapping.model_copy(
            update={
                "dates": edit.dates,
                "issue_source": edit.issue_source,
                "issues": mapping.issues
                if edit.issue_source == mapping.issue_source
                else {},
            }
        )
    if isinstance(edit, IssueMapping):
        value = edit.source_value.strip()
        if (
            not value
            or len(value) > 120
            or edit.code not in {issue.code for issue in view.profile.issues}
        ):
            raise _error("Choose a ticket value and a valid NCC issue code.")
        return mapping.model_copy(
            update={"issues": {**mapping.issues, value: edit.code}}
        )
    if isinstance(edit, IntakeMapping):
        value = edit.source_value.strip()
        if (
            not value
            or len(value) > 80
            or edit.channel not in view.profile.dropdowns["ticket_source"]
        ):
            raise _error("Choose an original ticket channel and a valid NCC channel.")
        return mapping.model_copy(
            update={"channels": {**mapping.channels, value: edit.channel}}
        )

    raise AssertionError("Unsupported mapping edit.")


def _review_ticket(
    db: Session,
    *,
    row: NccFilingProfileVersion,
    command: UpdateMapping,
    facts: VerifiedFacts,
) -> UUID:
    view = _view(row)
    if (
        facts.language not in view.profile.dropdowns["language"]
        or facts.complaint_type not in view.profile.dropdowns["complaint_type"]
        or (
            facts.issue_code
            and facts.issue_code not in {item.code for item in view.profile.issues}
        )
        or (
            facts.intake_source
            and facts.intake_source not in view.profile.dropdowns["ticket_source"]
        )
        or len(facts.note) > 500
        or (facts.device_id and not valid_device_identifier(facts.device_id))
        or len(facts.escalation_reference) > 100
        or (
            facts.complaint_type == "Second Level"
            and not facts.escalation_reference.strip()
        )
    ):
        raise _error(
            "Enter valid ticket facts. Second Level requires an NCC escalation reference, and an ISP device ID must be alphanumeric."
        )
    snapshot = ncc_complaints_report.query_report(db=db, query=_window(command.week))
    if not any(
        item.filing_input and item.filing_input.ticket_id == facts.ticket_id
        for item in snapshot.records
    ):
        raise _error(
            "The verified ticket must uniquely identify a complaint in this reporting week."
        )
    payload = facts.model_dump(mode="json")
    statement = insert(NccFilingTicketReview).values(
        tenant_id=operator_tenant_id(),
        ticket_id=facts.ticket_id,
        facts=payload,
        verified_by=command.context.actor,
        verified_at=datetime.now(UTC),
    )
    db.execute(
        statement.on_conflict_do_update(
            index_elements=[
                NccFilingTicketReview.tenant_id,
                NccFilingTicketReview.ticket_id,
            ],
            set_={
                "facts": statement.excluded.facts,
                "verified_by": statement.excluded.verified_by,
                "verified_at": statement.excluded.verified_at,
            },
        )
    )
    stage_audit_event(
        db,
        action="ncc.filing_ticket_verified",
        entity_type="ncc_filing_ticket_review",
        entity_id=str(facts.ticket_id),
        actor=AuditActor.user(command.context.actor),
        metadata={"complaint_type": facts.complaint_type, "language": facts.language},
    )
    return _stage_change(
        db, row=row, context=command.context, action=MappingChange.ticket_verified
    )


def update_mapping(db: Session, *, command: UpdateMapping) -> UUID:
    _require_scope(command.context)

    def operation() -> UUID:
        if isinstance(command.edit, VerifiedFacts):
            _lock_filing_control(db)
        row = _load(db, command.version_id, lock=True)
        if isinstance(command.edit, VerifiedFacts):
            if row.revision != command.revision:
                raise _error(
                    "The mapping changed. Reload it before verifying ticket facts."
                )
            if row.effective_week is not None and row.effective_week > command.week:
                raise _error("Select a week on or after this mapping's effective date.")
            return _review_ticket(db, row=row, command=command, facts=command.edit)
        _require_draft(row, command.revision)
        row.mapping = _edit(_view(row), command.edit).model_dump(mode="json")
        row.revision += 1
        return _stage_change(
            db, row=row, context=command.context, action=MappingChange.edited
        )

    return execute_owner_command(
        db,
        definition=OwnerCommandDefinition(OWNER, CONCERN, "update_mapping"),
        context=command.context,
        operation=operation,
    )


def completed_week() -> date:
    today = datetime.now(LAGOS).date()
    return today - timedelta(days=today.weekday() + 7)


def _week_of(value: datetime) -> date:
    day = value.astimezone(LAGOS).date()
    return day - timedelta(days=day.weekday())


def _window(week: date) -> ncc_complaints_report.NccComplaintsReportQuery:
    if week.weekday() != 0 or week > completed_week() or week < date(2000, 1, 1):
        raise _error("Choose the Monday of a completed reporting week.")
    start = datetime.combine(week, time.min, tzinfo=LAGOS).astimezone(UTC)
    return ncc_complaints_report.NccComplaintsReportQuery(
        start, start + timedelta(days=7, microseconds=-1)
    )


def _reviews(
    db: Session, *, inputs: tuple[FilingInput, ...]
) -> dict[UUID, VerifiedFacts]:
    ticket_ids = [item.ticket_id for item in inputs]
    if not ticket_ids:
        return {}
    return {
        row.ticket_id: VerifiedFacts.model_validate(row.facts)
        for row in db.scalars(
            select(NccFilingTicketReview).where(
                NccFilingTicketReview.ticket_id.in_(ticket_ids),
                NccFilingTicketReview.tenant_id == operator_tenant_id(),
            )
        )
    }


def _filing_inputs(
    snapshot: ncc_complaints_report.NccComplaintsReportSnapshot,
) -> tuple[FilingInput, ...]:
    inputs = tuple(
        row.filing_input for row in snapshot.records if row.filing_input is not None
    )
    if len(inputs) != snapshot.total_complaints:
        raise _error("A complaint is missing its native ticket identity.")
    return inputs


def _preview(db: Session, *, version: Version, week: date) -> Preview:
    snapshot = ncc_complaints_report.query_report(db=db, query=_window(week))
    inputs = _filing_inputs(snapshot)
    reviews = _reviews(db, inputs=inputs)
    return Preview(
        version=version,
        week=week,
        filing=project_filing(
            inputs,
            profile=version.profile,
            mapping=version.mapping,
            reviews=reviews,
            sla_configuration=ncc_sla_policy.get_configuration(db),
        ),
        reviews=reviews,
    )


def preview_version(db: Session, *, version_id: UUID, week: date) -> Preview:
    return _preview(db, version=get_version(db, version_id=version_id), week=week)


def publish_mapping(db: Session, *, command: PublishMapping) -> UUID:
    _require_scope(command.context)

    def operation() -> UUID:
        # Serialize publication even when the target weeks or drafts differ.
        _lock_filing_control(db)
        row = _load(db, command.version_id, lock=True)
        if (
            row.effective_week == command.effective_week
            and row.preview_sha256 == command.preview_digest
            and row.preview_week == command.week
            and row.published_by == command.context.actor
            and row.revision == command.revision
        ):
            return row.id
        _require_draft(row, command.revision)
        if (
            command.effective_week.weekday() != 0
            or command.effective_week < command.week
        ):
            raise _error(
                "The effective date must be a Monday on or after the preview week."
            )
        latest_week = db.scalar(
            select(NccFilingProfileVersion.effective_week)
            .where(
                NccFilingProfileVersion.effective_week.is_not(None),
                NccFilingProfileVersion.tenant_id == operator_tenant_id(),
            )
            .order_by(NccFilingProfileVersion.effective_week.desc())
            .limit(1)
        )
        if latest_week is not None and command.effective_week <= latest_week:
            raise _error("Use a week after the latest published mapping.")
        preview = _preview(db, version=_view(row), week=command.week)
        if not preview.can_publish:
            raise _error(
                "Publishing requires a non-empty weekly preview with every required field valid."
            )
        if preview.filing.fingerprint() != command.preview_digest:
            raise _error(
                "The reviewed report has changed. Review the refreshed preview before publishing."
            )
        row.effective_week = command.effective_week
        row.preview_week = command.week
        row.preview_sha256 = command.preview_digest
        row.published_by = command.context.actor
        row.published_at = datetime.now(UTC)
        return _stage_change(
            db, row=row, context=command.context, action=MappingChange.published
        )

    return execute_owner_command(
        db,
        definition=OwnerCommandDefinition(OWNER, CONCERN, "publish_mapping"),
        context=command.context,
        operation=operation,
    )


def filing_for_report(
    db: Session, *, snapshot: ncc_complaints_report.NccComplaintsReportSnapshot
) -> ReportFiling:
    start_week = _week_of(snapshot.query.start)
    end_week = _week_of(snapshot.query.end)
    row = db.scalar(
        select(NccFilingProfileVersion)
        .where(
            NccFilingProfileVersion.effective_week <= end_week,
            NccFilingProfileVersion.tenant_id == operator_tenant_id(),
        )
        .order_by(NccFilingProfileVersion.effective_week.desc())
        .limit(1)
    )
    if row is None:
        legacy = ncc_workbook.template_export_rows(snapshot.record_mappings())
        blocked = sum(
            not ncc_workbook.validation_status(item).startswith("[OK]")
            for item in legacy
        )
        return ReportFiling(
            ncc_workbook.build_csv(legacy, list(ncc_workbook.TEMPLATE_COLUMNS)),
            len(legacy),
            blocked,
            None,
            None,
        )
    if start_week != end_week or snapshot.query != _window(start_week):
        raise _error(
            "Select one Monday–Sunday week for a filing with a published mapping."
        )
    version = _view(row)
    inputs = _filing_inputs(snapshot)
    filing = project_filing(
        inputs,
        profile=version.profile,
        mapping=version.mapping,
        reviews=_reviews(db, inputs=inputs),
        sla_configuration=ncc_sla_policy.get_configuration(db),
    )
    return ReportFiling(
        filing.to_csv(), len(filing.rows), filing.blocked, row.id, filing
    )


def project_pack_snapshot(
    db: Session, *, snapshot: ncc_complaints_report.NccComplaintsReportSnapshot
) -> ncc_complaints_report.NccComplaintsReportSnapshot:
    """Apply each complaint week's published NCC mapping to pack report rows."""
    versions = tuple(
        _view(row)
        for row in db.scalars(
            select(NccFilingProfileVersion)
            .where(
                NccFilingProfileVersion.tenant_id == operator_tenant_id(),
                NccFilingProfileVersion.effective_week.is_not(None),
                NccFilingProfileVersion.effective_week <= _week_of(snapshot.query.end),
            )
            .order_by(NccFilingProfileVersion.effective_week.desc())
        )
    )
    if not versions:
        return snapshot
    inputs = _filing_inputs(snapshot)
    reviews = _reviews(db, inputs=inputs)
    config = ncc_sla_policy.get_configuration(db)
    mapped_records: list[ncc_complaints_report.NccComplaintRecord] = []
    by_category: Counter[str] = Counter()
    unclassified = 0
    for record in snapshot.records:
        source = record.filing_input
        if source is None or record.opened_at is None:
            raise _error(
                "A complaint is missing its native ticket identity or opening date."
            )
        week = _week_of(record.opened_at)
        version = next(
            (
                item
                for item in versions
                if item.effective_week is not None and item.effective_week <= week
            ),
            None,
        )
        if version is None:
            mapped_records.append(record)
            category = record.as_mapping()["Category"]
        else:
            issue = resolve_issue(
                profile=version.profile,
                mapping=version.mapping,
                facts=source.facts,
                verified=reviews.get(source.ticket_id),
            )
            values = record.as_mapping()
            values["Category"] = issue.category if issue else ""
            values["category code (auto)"] = issue.category_code if issue else ""
            values["sub category code"] = issue.label if issue else ""
            values["Description (auto)"] = issue.description if issue else ""
            values["Resolved within SLA"] = resolved_within_sla(
                config=config,
                category_code=issue.category_code if issue else "",
                issue_code=issue.code if issue else "",
                status=values["Status"],
                created_at=source.facts.created_at,
                resolved_at=source.facts.resolved_at,
                ticket_due_at=source.facts.ticket_due_at,
            )
            values["VALIDATION STATUS"] = ncc_workbook.validation_status(values)
            mapped_records.append(
                ncc_complaints_report.NccComplaintRecord.from_mapping(
                    values,
                    ticket_id=source.ticket_id,
                    filing_facts=source.facts,
                    opened_at=record.opened_at,
                )
            )
            category = values["Category"]
        if category:
            by_category[category] += 1
        else:
            unclassified += 1
    return ncc_complaints_report.NccComplaintsReportSnapshot(
        query=snapshot.query,
        records=tuple(mapped_records),
        by_category=tuple(sorted(by_category.items())),
        by_status=snapshot.by_status,
        unclassified_count=unclassified,
    )


def report_for_pack(
    db: Session, *, start: datetime, end: datetime
) -> ncc_complaints_report.NccComplaintsReportSnapshot:
    """Read native complaints and apply published per-week filing mappings."""
    snapshot = ncc_complaints_report.query_report(
        db=db, query=ncc_complaints_report.NccComplaintsReportQuery(start, end)
    )
    return project_pack_snapshot(db=db, snapshot=snapshot)


def overview_for_report(
    db: Session,
    *,
    snapshot: ncc_complaints_report.NccComplaintsReportSnapshot,
    active: ReportFiling | None,
    filing_error: str,
    cohort: ncc_complaints_report.NccComplaintFilter | None,
    category: str,
    observed_at: datetime,
) -> ncc_complaints_report.NccComplaintOverview:
    """Build comparable views using the filing versions in force for each week."""
    comparison_query = ncc_complaints_report.preceding_complaints_week(
        window=snapshot.query, observed_at=observed_at
    )
    prior = (
        ncc_complaints_report.query_report(db=db, query=comparison_query)
        if comparison_query is not None
        else None
    )
    comparable_categories = None
    if prior is not None and active is not None:
        prior_filing = filing_for_report(db=db, snapshot=prior)
        if prior_filing.version_id == active.version_id:
            comparable_categories = ncc_complaints_report.NccComplaintAssessmentIndex(
                filing=prior_filing.filing
            )
    return ncc_complaints_report.project_complaint_overview(
        snapshot=snapshot,
        assessment=ncc_complaints_report.NccComplaintAssessmentIndex(
            filing=active.filing if active else None, filing_error=filing_error
        ),
        cohort=cohort,
        category=category,
        prior=prior,
        comparable_categories=comparable_categories,
    )
