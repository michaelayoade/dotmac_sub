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
    pack = Path("app/services/ncc_regulatory_pack.py").read_text(encoding="utf-8")
    assert "ncc_filing.report_for_pack(" in pack
    assert "ncc_complaints_report.build_report(" not in pack
    assert "run.filing_profile_id = filing.version_id" in delivery
    assert "ncc_filing.publish_mapping(" in route
    assert "execute_owner_command(" not in route
    assert "SessionLocal(" not in route
    assert "db_session_adapter.owner_command_session()" in route
    report = Path("app/services/ncc_complaints_report.py").read_text(encoding="utf-8")
    assert "query_conversation_intake(" in report
    assert "from app.models.team_inbox import" not in report


def test_ncc_resolution_sla_has_one_registered_setting_and_shared_projection():
    from app.models.domain_settings import SettingDomain
    from app.services import settings_spec

    spec = settings_spec.get_spec(
        SettingDomain("reporting"), "ncc_resolution_sla_rules"
    )
    assert spec is not None and spec.owner_command_only
    filing = service_relationship("compliance.ncc_filing_profiles")
    report = service_relationship("compliance.ncc_complaints_reporting")
    for owner in (filing, report):
        assert owner.contract is not None
        assert "control.settings_spec" in owner.depends_on
        assert any(
            item.name == "NCC report SLA setting"
            and item.owner == "control.settings_spec"
            for item in owner.contract.authoritative_inputs
        )
    assert "ncc_sla_policy.get_configuration(db)" in Path(
        "app/services/ncc_filing.py"
    ).read_text(encoding="utf-8")
    assert "ncc_sla_policy.get_configuration(db)" in Path(
        "app/services/ncc_complaints_report.py"
    ).read_text(encoding="utf-8")
