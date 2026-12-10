from sqlalchemy import inspect, text


def test_migrated_ncc_weekly_run_schema_and_marker_retirement(db_session):
    inspector = inspect(db_session.get_bind())

    assert "ncc_weekly_report_runs" in inspector.get_table_names()
    constraints = {
        item["name"]
        for item in inspector.get_unique_constraints("ncc_weekly_report_runs")
    }
    checks = {
        item["name"]
        for item in inspector.get_check_constraints("ncc_weekly_report_runs")
    }
    assert "uq_ncc_weekly_report_runs_occurrence" in constraints
    assert "ck_ncc_weekly_runs_state_evidence" in checks
    marker_count = db_session.execute(
        text(
            "SELECT count(*) FROM domain_settings "
            "WHERE domain = 'notification' "
            "AND key = 'ncc_report_email_last_sent_local_date'"
        )
    ).scalar_one()
    assert marker_count == 0


def test_migrated_filing_profile_preserves_versions_and_protects_configuration(
    db_session,
):
    inspector = inspect(db_session.get_bind())
    tables = set(inspector.get_table_names())
    assert {"ncc_filing_profile_versions", "ncc_filing_ticket_reviews"} <= tables
    assert any(
        entry["column_names"] == ["tenant_id", "effective_week"]
        for entry in inspector.get_unique_constraints("ncc_filing_profile_versions")
    )
    assert any(
        entry["constrained_columns"] == ["filing_profile_id"]
        and entry["referred_table"] == "ncc_filing_profile_versions"
        for entry in inspector.get_foreign_keys("ncc_weekly_report_runs")
    )
    for table in ("ncc_filing_profile_versions", "ncc_filing_ticket_reviews"):
        assert any(
            entry["constrained_columns"] == ["tenant_id"]
            and entry["referred_table"] == "tenants"
            for entry in inspector.get_foreign_keys(table)
        )
        assert db_session.execute(
            text(
                "SELECT relrowsecurity, relforcerowsecurity FROM pg_class WHERE oid = to_regclass(:table)"
            ),
            {"table": f"public.{table}"},
        ).one() == (True, True)
        assert (
            db_session.scalar(
                text(
                    "SELECT count(*) FROM pg_policies WHERE schemaname = 'public' AND tablename = :table AND qual LIKE '%app_current_tenant_id%' AND with_check LIKE '%app_current_tenant_id%'"
                ),
                {"table": table},
            )
            == 1
        )
    assert inspector.get_pk_constraint("ncc_filing_ticket_reviews")[
        "constrained_columns"
    ] == ["tenant_id", "ticket_id"]
    assert (
        db_session.scalar(
            text("SELECT is_ui_assignable FROM permissions WHERE key = :key"),
            {"key": "reports:ncc:mapping:write"},
        )
        is True
    )
