from datetime import UTC, date, datetime, timedelta
from io import BytesIO
from unittest.mock import Mock
from uuid import uuid4
from zipfile import ZipFile
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy.orm import Session

from app.models.domain_settings import DomainSetting
from app.models.ncc_reporting import NccFilingProfileVersion
from app.services import (
    domain_settings,
    ncc_filing,
    ncc_report_email,
    support_ticket_settings,
)
from app.services import ncc_complaints_report as complaints
from app.services.ncc_filing_profile import (
    DateStyle,
    Field,
    FilingInput,
    Issue,
    Mapping,
    Profile,
    ProfileError,
    ReportFacts,
    VerifiedFacts,
    import_profile,
    project_filing,
)
from app.services.ncc_sla_contracts import NccSlaConfiguration, NccSlaMode, NccSlaRule
from app.services.ncc_workbook import COLUMNS
from app.services.owner_commands import CommandContext


@pytest.mark.parametrize("lookup_failed", (False, True))
def test_ncc_scope_cannot_fall_back_to_unverified_infrastructure_settings(
    monkeypatch: pytest.MonkeyPatch, lookup_failed: bool
) -> None:
    db = Mock(spec=Session)

    def configured_setting(*, db: Session, key: str) -> DomainSetting:
        assert db is not None
        assert key == support_ticket_settings.INFRASTRUCTURE_TYPE_KINDS_KEY
        if lookup_failed:
            raise RuntimeError("Settings lookup unavailable")
        return DomainSetting(value_json={"cabinet disconnection": ["unrecognized"]})

    monkeypatch.setattr(
        domain_settings.workflow_settings, "get_optional_by_key", configured_setting
    )
    error = (
        RuntimeError
        if lookup_failed
        else support_ticket_settings.SupportTicketConfigurationError
    )
    day = datetime(2026, 11, 30, tzinfo=UTC)
    with pytest.raises(error):
        complaints.query_report(
            db=db, query=complaints.NccComplaintsReportQuery(start=day, end=day)
        )
    db.execute.assert_not_called()


def _profile() -> Profile:
    return Profile(
        fields=tuple(
            Field(key=key, header=key, requirement="REQUIRED", kind=kind, guidance="")
            for key, kind in (
                ("msisdn", "Text"),
                ("age", "Integer"),
                ("gender", "Dropdown"),
                ("state", "Dropdown"),
                ("lga", "Dropdown"),
                ("category", "Dropdown"),
                ("sub_category_code", "Text"),
                ("ticket_id", "Text"),
                ("created_date_time", "DateTime"),
                ("complaint_type", "Dropdown"),
                ("language", "Dropdown"),
                ("ticket_source", "Dropdown"),
            )
        ),
        issues=(
            Issue(
                code="D2",
                category_code="D",
                category="Data QoS",
                label="D2 - No Internet",
                description="Internet down",
                sla_hours=(),
            ),
        ),
        geography={"LAGOS": ("Ikeja",)},
        dropdowns={
            "gender": ("Female",),
            "language": ("English",),
            "complaint_type": ("First Level",),
            "ticket_source": ("Email",),
        },
        dictionary_sha256="a" * 64,
        template_sha256="b" * 64,
        differences=(),
    )


def _record() -> dict[str, str]:
    return {
        "Ticket ID": "DOTMAC-20261130-1",
        "MSISDN": "2348035551234",
        "Age": "30",
        "Gender": "Female",
        "State": "LAGOS",
        "LGA": "Ikeja",
        "created date time": datetime(2026, 11, 30, 12, 30).strftime(
            DateStyle.dictionary.value
        ),
        "Category": "legacy default",
        "Complaint type": "Second Level",
        "Language": "invented",
    }


def _project(
    original: dict[str, str],
    *,
    include_review: bool = True,
    dates: DateStyle = DateStyle.template,
    profile: Profile | None = None,
):
    facts = ReportFacts(
        ticket_type="No connection",
        recorded_code="",
        intake_channel="email",
        resolution_note="",
    )
    ticket_id = uuid4()
    return project_filing(
        (
            FilingInput(
                ticket_id=ticket_id,
                values=tuple(original.get(key, "") for key in COLUMNS),
                facts=facts,
            ),
        ),
        profile=profile or _profile(),
        mapping=Mapping(
            issues={"No connection": "D2"},
            channels={"email": "Email"},
            dates=dates,
        ),
        reviews={
            ticket_id: VerifiedFacts(
                ticket_id=ticket_id,
                language="English",
                complaint_type="First Level",
            )
        }
        if include_review
        else {},
    )


def test_regulatory_pack_uses_published_issue_for_sla(monkeypatch):
    created = datetime(2026, 11, 30, 10, tzinfo=UTC)
    ticket_id = uuid4()
    raw = {
        "Ticket ID": "DOTMAC-20261130-1",
        "Category": "Billing",
        "category code (auto)": "A",
        "sub category code": "A1 - Billing",
        "Status": "Resolved",
        "Resolved within SLA": "No",
    }
    facts = ReportFacts(
        ticket_type="No connection",
        recorded_code="A1",
        intake_channel="email",
        resolution_note="Restored",
        created_at=created,
        resolved_at=created + timedelta(hours=30),
        ticket_due_at=created + timedelta(hours=12),
    )
    record = complaints.NccComplaintRecord.from_mapping(
        raw, ticket_id=ticket_id, filing_facts=facts, opened_at=created
    )
    snapshot = complaints.NccComplaintsReportSnapshot(
        query=complaints.NccComplaintsReportQuery(
            start=created, end=created + timedelta(days=6)
        ),
        records=(record,),
        by_category=(("Billing", 1),),
        by_status=(("Resolved", 1),),
        unclassified_count=0,
    )
    version = ncc_filing.Version(
        id=uuid4(),
        revision=1,
        effective_week=date(2026, 11, 30),
        profile=_profile(),
        mapping=Mapping(issues={"No connection": "D2"}),
        published_by="compliance",
        preview_week=date(2026, 11, 30),
    )
    session = Mock(spec=Session)
    session.scalars.return_value = [object()]
    monkeypatch.setattr(ncc_filing, "_view", lambda row: version)
    monkeypatch.setattr(ncc_filing, "_reviews", lambda db, *, inputs: {})
    monkeypatch.setattr(
        ncc_filing.ncc_sla_policy,
        "get_configuration",
        lambda db: NccSlaConfiguration({"D": NccSlaRule(NccSlaMode.custom, 48)}, {}),
    )

    projected = ncc_filing.project_pack_snapshot(db=session, snapshot=snapshot)
    mapped = projected.record_mappings()[0]
    assert mapped["Category"] == "Data QoS"
    assert mapped["sub category code"] == "D2 - No Internet"
    assert mapped["Resolved within SLA"] == "Yes"
    assert projected.by_category == (("Data QoS", 1),)


def test_mapped_filing_uses_the_imported_label_review_and_timestamp():
    filing = _project(_record())
    assert filing.blocked == 0
    assert b"D2 - No Internet" in filing.to_csv()
    assert b"30/11/2026 13:30:00" in filing.to_csv()
    assert b"First Level" in filing.to_csv()
    assert b"legacy default" not in filing.to_csv()
    assert b"Second Level" not in filing.to_csv()


@pytest.mark.parametrize(
    ("original", "expected"),
    (
        ("23/11/2026 06:33:57", "23/11/2026 7:33"),
        ("23-11-2026 09:18:00", "23/11/2026 10:18"),
        ("22/11/2026 23:04:00", "23/11/2026 0:04"),
    ),
)
def test_accepted_csv_dates_use_lagos_time_and_one_minute_precision(
    original: str, expected: str
) -> None:
    filing = _project(
        _record() | {"created date time": original}, dates=DateStyle.accepted_csv
    )

    assert filing.blocked == 0
    assert filing.rows[0].values[filing.headers.index("created_date_time")] == expected


def test_accepted_csv_checks_chronology_before_discarding_seconds() -> None:
    base_profile = _profile()
    profile = base_profile.model_copy(
        update={
            "fields": (
                *base_profile.fields,
                Field(
                    key="resolved_date",
                    header="resolved_date",
                    requirement="OPTIONAL",
                    kind="DateTime",
                    guidance="",
                ),
            ),
        }
    )
    filing = _project(
        _record()
        | {
            "created date time": "23/11/2026 06:33:57",
            "Resolved date": "23/11/2026 06:33:04",
        },
        dates=DateStyle.accepted_csv,
        profile=profile,
    )
    row = filing.rows[0]

    assert row.values[filing.headers.index("created_date_time")] == "23/11/2026 7:33"
    assert row.values[filing.headers.index("resolved_date")] == "23/11/2026 7:33"
    assert "Resolution cannot precede complaint creation." in row.errors


def test_filing_rejects_unverified_facts_and_does_not_fill_missing_required_values():
    record = _record() | {"Age": "2025", "MSISDN": "N/A", "LGA": ""}
    row = _project(record, include_review=False).rows[0]
    for field in ("age", "msisdn", "lga", "language", "complaint_type"):
        assert any(field.lower() in error.lower() for error in row.errors)
    assert row.values[4] == ""


def test_review_supplies_a_verified_device_and_case_specific_mapping():
    original = _record() | {"MSISDN": ""}
    facts = ReportFacts(
        ticket_type="", recorded_code="", intake_channel="", resolution_note=""
    )
    ticket_id = uuid4()
    result = project_filing(
        (
            FilingInput(
                ticket_id=ticket_id,
                values=tuple(original.get(key, "") for key in COLUMNS),
                facts=facts,
            ),
        ),
        profile=_profile(),
        mapping=Mapping(dates=DateStyle.template),
        reviews={
            ticket_id: VerifiedFacts(
                ticket_id=ticket_id,
                language="English",
                complaint_type="First Level",
                issue_code="D2",
                intake_source="Email",
                device_id="AL12456",
            )
        },
    )
    assert result.blocked == 0
    assert result.rows[0].values[0] == "AL12456"
    assert result.rows[0].issue_code == "D2"
    assert result.rows[0].source_ticket_id == ticket_id


@pytest.mark.parametrize(
    "change,error_text",
    [
        ({"LGA": "Kano Municipal"}, "selected state"),
        ({"Age": "151"}, "13 to 150"),
        ({"created date time": "yesterday"}, "date format"),
        ({"MSISDN": "RouterABC"}, "verified ISP device ID"),
    ],
)
def test_invalid_required_values_block_even_when_ticket_facts_are_verified(
    change: dict[str, str], error_text: str
):
    filing = _project(_record() | change)
    assert filing.blocked == 1
    assert any(error_text in error for error in filing.rows[0].errors)


@pytest.mark.parametrize("scenario", ["invalid", "stale", "valid"])
def test_publish_owner_revalidates_the_reviewed_week(
    monkeypatch: pytest.MonkeyPatch, scenario: str
):
    week = date(2026, 11, 30)
    profile = _profile()
    mapping = Mapping(dates=DateStyle.template)
    version_id = uuid4()
    version = ncc_filing.Version(
        id=version_id,
        revision=1,
        effective_week=None,
        profile=profile,
        mapping=mapping,
        published_by=None,
        preview_week=None,
    )
    current = _record()
    if scenario == "invalid":
        current["Age"] = ""
    filing = _project(current)
    preview = ncc_filing.Preview(version=version, week=week, filing=filing, reviews={})
    row = NccFilingProfileVersion(
        id=version_id,
        revision=1,
        profile=profile.model_dump(mode="json"),
        mapping=mapping.model_dump(mode="json"),
    )
    session = Mock(spec=Session)
    session.scalar.return_value = None
    monkeypatch.setattr(ncc_filing, "_load", Mock(return_value=row))
    monkeypatch.setattr(ncc_filing, "_preview", Mock(return_value=preview))
    audit = Mock(return_value=version_id)
    monkeypatch.setattr(ncc_filing, "_stage_change", audit)
    monkeypatch.setattr(
        ncc_filing,
        "execute_owner_command",
        lambda db, *, definition, context, operation: operation(),
    )
    command = ncc_filing.PublishMapping(
        context=CommandContext.system(
            actor="compliance", scope=ncc_filing.OWNER, reason="NCC test"
        ),
        version_id=version_id,
        revision=1,
        week=week,
        effective_week=week,
        preview_digest="x" * 64 if scenario == "stale" else filing.fingerprint(),
    )

    if scenario == "valid":
        assert ncc_filing.publish_mapping(db=session, command=command) == version_id
        assert row.effective_week == week
        assert row.preview_sha256 == filing.fingerprint()
        audit.assert_called_once()
    else:
        with pytest.raises(ncc_filing.NccFilingError):
            ncc_filing.publish_mapping(db=session, command=command)
        assert row.effective_week is None
        audit.assert_not_called()


def test_scheduled_filing_uses_lagos_week_even_when_schedule_uses_a_different_timezone():
    # Sunday in the schedule timezone, already Monday in Lagos.
    scheduled = datetime(2026, 12, 6, 18, 30, tzinfo=ZoneInfo("America/New_York"))
    start, end, _label = ncc_report_email._completed_reporting_week_window(scheduled)
    assert start == datetime(2026, 11, 29, 23, tzinfo=UTC)
    assert end == datetime(2026, 12, 6, 22, 59, 59, 999999, tzinfo=UTC)


def test_column_chooser_and_details_render_the_published_filing_values():
    record = _record()
    filing = _project(record)
    item = complaints.NccComplaintRecord.from_mapping(
        record,
        ticket_id=filing.rows[0].source_ticket_id,
        filing_facts=ReportFacts(
            ticket_type="No connection",
            recorded_code="",
            intake_channel="email",
            resolution_note="",
        ),
    )
    snapshot = complaints.NccComplaintsReportSnapshot(
        query=complaints.NccComplaintsReportQuery(
            start=datetime(2026, 11, 29, 23, tzinfo=UTC),
            end=datetime(2026, 12, 6, 22, tzinfo=UTC),
        ),
        records=(item,),
        by_category=(),
        by_status=(),
        unclassified_count=0,
    )
    page = complaints.paginate_report(
        snapshot,
        list_query=complaints.NCC_COMPLAINTS_LIST_DEFINITION.build_query(
            search=None, filters={}, page=1
        ),
    )
    table = complaints.project_complaints_table_page(table_page=page, filing=filing)
    assert table.rows[0].filable
    assert {
        field.label: field.value
        for group in table.rows[0].detail_groups
        for field in group.fields
    }["Category"] == "Data QoS"
    assert (
        next(
            column for column in table.columns if column.key == "MSISDN"
        ).default_visible
        is False
    )


def test_malformed_workbook_xml_returns_a_filing_import_error():
    archive = BytesIO()
    with ZipFile(archive, "w") as workbook:
        workbook.writestr("xl/workbook.xml", "<invalid")
    with pytest.raises(ProfileError, match="standard worksheets"):
        import_profile(dictionary=archive.getvalue(), template=b"")
