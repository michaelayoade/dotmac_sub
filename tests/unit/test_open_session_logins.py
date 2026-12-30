"""Fast unit coverage of authoritative accounting selection and live rechecks."""

from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import Mock, patch
from uuid import uuid4

import pytest
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from app.models.catalog import NasVendor
from app.services import enforcement, external_radius_targets


def test_one_read_per_page_then_recheck_live_session_before_update(
    db_session: Session,
) -> None:
    db = db_session
    conn = db.connection()
    # Use the fixture transaction for both reads. PostgreSQL's host() expects inet.
    engine = Mock(spec=Engine, dialect=conn.dialect)
    engine.connect.return_value = nullcontext(conn)
    address = "INET" if conn.dialect.name == "postgresql" else "TEXT"
    conn.exec_driver_sql(
        "CREATE TEMPORARY TABLE configured_acct (username TEXT, acctsessionid TEXT, "
        f"nasipaddress {address}, framedipaddress {address}, acctstoptime TIMESTAMP)"
    )
    conn.exec_driver_sql(
        "INSERT INTO configured_acct VALUES "
        "('line0', 'old1', '192.0.2.5', NULL, NULL), "
        "('line0', 'old2', '192.0.2.5', NULL, NULL), "
        "('line1', 'ended', '192.0.2.5', NULL, '2026-07-01'), "
        "('unrelated', 'other', '192.0.2.5', NULL, NULL)"
    )
    query = enforcement.OpenSessionQuery(
        usernames=frozenset(f"line{i}" for i in range(250))
    )
    target = {"db_url": "sqlite://", "radacct_table": "configured_acct"}
    nas = SimpleNamespace(id=uuid4(), vendor=NasVendor.mikrotik)
    with (
        patch.object(conn, "scalars", wraps=conn.scalars) as statements,
        patch.object(
            external_radius_targets,
            "authoritative_accounting_target",
            return_value=target,
        ),
        patch.object(
            external_radius_targets, "get_external_engine", return_value=engine
        ),
        patch.object(enforcement, "_nas_device_by_ip", return_value=nas),
        patch.object(
            enforcement, "_attempt_coa_update", return_value=(True, "sent")
        ) as send,
        patch.object(enforcement, "_record_coa_evidence"),
        patch.object(enforcement, "_send_coa_disconnect") as disconnect,
    ):
        assert enforcement.open_session_logins(db=db, query=query) == frozenset(
            {"line0"}
        )
        assert statements.call_count == 1
        send.assert_not_called()
        conn.exec_driver_sql("UPDATE configured_acct SET acctstoptime = '2026-07-02'")
        conn.exec_driver_sql(
            "INSERT INTO configured_acct VALUES ('line0','new','192.0.2.5',NULL,NULL)"
        )
        assert enforcement.apply_projected_session_rate(
            db, username="line0", rate_limit="20M/20M"
        )
        send.assert_called_once_with(
            db, nas, "line0", None, "new", None, "20M/20M", rate_only=True
        )
        disconnect.assert_not_called()


def test_empty_page_never_reads_accounting() -> None:
    with patch.object(
        external_radius_targets, "authoritative_accounting_target"
    ) as target:
        assert not enforcement.open_session_logins(
            db=Mock(spec=Session),
            query=enforcement.OpenSessionQuery(usernames=frozenset()),
        )
        target.assert_not_called()
    with pytest.raises(ValueError):
        enforcement.OpenSessionQuery(usernames=frozenset({" "}))


@pytest.mark.parametrize("missing", [True, False])
def test_accounting_failure_cannot_be_mistaken_for_idle(missing: bool) -> None:
    query = enforcement.OpenSessionQuery(usernames=frozenset({"line"}))
    db = Mock(spec=Session)
    with (
        patch.object(
            external_radius_targets,
            "authoritative_accounting_target",
            return_value=None,
            side_effect=None if missing else RuntimeError("unavailable"),
        ),
        pytest.raises(enforcement.SessionEnforcementError) as error,
    ):
        enforcement.open_session_logins(db=db, query=query)
    expected = (
        "accounting_target_unavailable"
        if missing
        else "accounting_observation_unavailable"
    )
    assert error.value.code == f"access.session_enforcement.{expected}"


@pytest.mark.parametrize("vendor", [None, NasVendor.other, NasVendor.huawei])
def test_only_known_unsupported_routers_are_terminal(vendor: NasVendor | None) -> None:
    nas = SimpleNamespace(vendor=vendor) if vendor else None
    session = {"nas_ip": "192.0.2.5", "session_id": "acct", "framed_ip": None}
    db = Mock(spec=Session)
    with (
        patch.object(
            enforcement, "_open_radacct_sessions_for_username", return_value=[session]
        ),
        patch.object(enforcement, "_nas_device_by_ip", return_value=nas),
        patch.object(enforcement, "_attempt_coa_update") as send,
        patch.object(enforcement, "_send_coa_disconnect") as disconnect,
    ):
        if vendor is NasVendor.huawei:
            with pytest.raises(enforcement.UnsupportedSessionRouter) as error:
                enforcement.apply_projected_session_rate(
                    db, username="line", rate_limit="20M/20M"
                )
            assert not error.value.retryable
        else:
            assert not enforcement.apply_projected_session_rate(
                db, username="line", rate_limit="20M/20M"
            )
        send.assert_not_called()
        disconnect.assert_not_called()
