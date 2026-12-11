from pathlib import Path

from app.services.sot_registry.registry import service_relationship


def test_ncc_versioned_filing_has_one_registered_profile_owner():
    owner = service_relationship("compliance.ncc_filing_profiles")
    assert owner.contract is not None
    writer = owner.contract.concerns[0]
    assert writer.canonical_writer == owner.name
    assert owner.contract.transaction.mode.value == "owner_managed"


def test_ncc_report_declares_ticket_configuration_as_scope_authority() -> None:
    owner = service_relationship("compliance.ncc_complaints_reporting")
    assert owner.contract is not None
    assert "support.ticket_configuration" in owner.depends_on
    assert any(
        item.name == "configured infrastructure ticket types"
        and item.owner == "support.ticket_configuration"
        for item in owner.contract.authoritative_inputs
    )
    assert (
        "configured infrastructure ticket types"
        in owner.contract.concerns[0].input_names
    )


def test_ncc_filing_surfaces_use_the_same_projection():
    route = Path("app/web/admin/reports.py").read_text(encoding="utf-8")
    delivery = Path("app/services/ncc_report_email.py").read_text(encoding="utf-8")
    assert route.count("ncc_filing.filing_for_report(") == 2
    assert "ncc_filing.filing_for_report(" in delivery
    assert "run.filing_profile_id = filing.version_id" in delivery
    assert "ncc_filing.publish_mapping(" in route
    assert "execute_owner_command(" not in route
    assert "SessionLocal(" not in route
    assert "db_session_adapter.owner_command_session()" in route
    report = Path("app/services/ncc_complaints_report.py").read_text(encoding="utf-8")
    assert "query_conversation_intake(" in report
    assert "from app.models.team_inbox import" not in report
