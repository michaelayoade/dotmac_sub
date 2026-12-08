"""Atomic owner and durable-consequence tests for reseller onboarding."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import event

from app.config import settings
from app.models.audit import AuditEvent
from app.models.auth import AuthProvider, SessionStatus, UserCredential
from app.models.auth import Session as AuthSession
from app.models.event_store import EventStore
from app.models.notification import CommunicationIntentRecord, Notification
from app.models.rbac import Role, SubscriberRole
from app.models.subscriber import (
    Reseller,
    ResellerUser,
    Subscriber,
    SubscriberStatus,
    UserType,
)
from app.models.support import Ticket
from app.schemas.subscriber import ResellerCreate
from app.services import (
    auth_flow,
    credential_recovery,
    reseller_onboarding,
    subscriber_assignments,
    web_admin_resellers,
)
from app.services.ephemeral_communication_actions import (
    EPHEMERAL_ACTION_METADATA_KEY,
    RESELLER_USER_INVITE_ACTION,
    materialize_email,
)
from app.services.owner_commands import CommandContext


def _contexts(
    key: str = "reseller-onboarding-test",
    actor: str = "service:reseller-onboarding-test",
) -> tuple[CommandContext, CommandContext]:
    correlation_id = uuid.uuid4()
    owner = CommandContext(
        command_id=uuid.uuid4(),
        correlation_id=correlation_id,
        actor=actor,
        scope=reseller_onboarding.RESELLER_WRITE_SCOPE,
        reason="verify reseller onboarding semantics",
        idempotency_key=key,
    )
    assignment = CommandContext(
        command_id=uuid.uuid4(),
        correlation_id=correlation_id,
        actor=owner.actor,
        scope=subscriber_assignments.ASSIGNMENT_SCOPE,
        reason="verify correlated reseller role assignment",
        idempotency_key=f"{key}:assignment",
    )
    return owner, assignment


def _user(
    *,
    email: str = "reseller.owner@example.com",
    role_name: str | None = None,
    send_invite: bool = True,
) -> reseller_onboarding.ResellerPortalUserSpec:
    return reseller_onboarding.ResellerPortalUserSpec(
        first_name="Reseller",
        last_name="Owner",
        email=email,
        username=email,
        role_name=role_name,
        send_invite=send_invite,
    )


@pytest.fixture
def legacy_principal_mode():
    previous = settings.reseller_user_principal_enabled
    object.__setattr__(settings, "reseller_user_principal_enabled", False)
    yield
    object.__setattr__(settings, "reseller_user_principal_enabled", previous)


@pytest.fixture
def first_class_principal_mode():
    previous = settings.reseller_user_principal_enabled
    object.__setattr__(settings, "reseller_user_principal_enabled", True)
    yield
    object.__setattr__(settings, "reseller_user_principal_enabled", previous)


def test_create_commits_reseller_principal_grant_audit_events_and_invite_together(
    db_session,
    legacy_principal_mode,
) -> None:
    role = Role(name="reseller-owner", description="Reseller owner", is_active=True)
    db_session.add(role)
    db_session.flush()
    role_id = role.id
    role_name = role.name
    db_session.commit()
    owner, assignment = _contexts()

    result = reseller_onboarding.create_reseller(
        db_session,
        reseller_onboarding.CreateResellerCommand(
            context=owner,
            reseller=ResellerCreate(name="Atomic Reseller", code="ATOMIC-RSL"),
            portal_user=_user(role_name=role_name),
            assignment_context=assignment,
        ),
    )

    assert not db_session.in_transaction()
    assert result.principal_type == "subscriber"
    assert result.subscriber_id == result.principal_id
    reseller = db_session.get(Reseller, result.reseller_id)
    subscriber = db_session.get(Subscriber, result.subscriber_id)
    link = db_session.get(ResellerUser, result.reseller_user_id)
    credential = (
        db_session.query(UserCredential)
        .filter(UserCredential.subscriber_id == result.subscriber_id)
        .one()
    )
    grant = (
        db_session.query(SubscriberRole)
        .filter(SubscriberRole.subscriber_id == result.subscriber_id)
        .one()
    )
    invite = (
        db_session.query(Notification)
        .filter(Notification.event_type == "auth.reseller_user_invite")
        .one()
    )
    action = invite.metadata_[EPHEMERAL_ACTION_METADATA_KEY]

    assert reseller.name == "Atomic Reseller"
    assert subscriber.user_type == UserType.reseller
    assert subscriber.reseller_id == reseller.id
    assert link.subscriber_id == subscriber.id
    assert credential.provider == AuthProvider.local
    assert credential.must_change_password is True
    assert grant.role_id == role_id
    assert result.role_names == (role_name,)
    assert invite.audience_type == "subscriber"
    assert invite.audience_id == subscriber.id
    assert invite.body is None
    assert action["type"] == RESELLER_USER_INVITE_ACTION
    assert "token" not in str(action).lower()
    assert (
        db_session.query(AuditEvent)
        .filter(AuditEvent.action == "auth.reseller_onboarded")
        .count()
        == 1
    )
    event_types = {
        value
        for (value,) in db_session.query(EventStore.event_type)
        .filter(
            EventStore.event_type.in_(
                (
                    "reseller.created",
                    "reseller_user.provisioned",
                    "subscriber.created",
                )
            )
        )
        .all()
    }
    assert event_types == {
        "reseller.created",
        "reseller_user.provisioned",
        "subscriber.created",
    }


def test_late_audit_failure_rolls_back_every_onboarding_write(
    db_session,
    monkeypatch,
    legacy_principal_mode,
) -> None:
    owner, assignment = _contexts("late-failure")

    def fail_audit(*_args, **_kwargs):
        raise RuntimeError("audit unavailable")

    monkeypatch.setattr(reseller_onboarding, "stage_audit_event", fail_audit)
    with pytest.raises(RuntimeError, match="audit unavailable"):
        reseller_onboarding.create_reseller(
            db_session,
            reseller_onboarding.CreateResellerCommand(
                context=owner,
                reseller=ResellerCreate(name="Rollback Reseller", code="ROLLBACK-RSL"),
                portal_user=_user(
                    email="rollback.reseller@example.com",
                    send_invite=True,
                ),
                assignment_context=assignment,
            ),
        )

    assert not db_session.in_transaction()
    assert db_session.query(Reseller).filter_by(code="ROLLBACK-RSL").count() == 0
    assert (
        db_session.query(Subscriber)
        .filter_by(email="rollback.reseller@example.com")
        .count()
        == 0
    )
    assert (
        db_session.query(UserCredential)
        .filter_by(username="rollback.reseller@example.com")
        .count()
        == 0
    )
    assert (
        db_session.query(EventStore)
        .filter(EventStore.event_type == "reseller_user.provisioned")
        .count()
        == 0
    )


def test_first_class_principal_has_no_subscriber_and_uses_internal_invite(
    db_session,
    first_class_principal_mode,
) -> None:
    owner, assignment = _contexts("first-class")
    result = reseller_onboarding.create_reseller(
        db_session,
        reseller_onboarding.CreateResellerCommand(
            context=owner,
            reseller=ResellerCreate(name="First Class Reseller", code="FIRST-RSL"),
            portal_user=_user(email="first.class.reseller@example.com"),
            assignment_context=assignment,
        ),
    )

    assert result.principal_type == "reseller_user"
    assert result.subscriber_id is None
    principal = db_session.get(ResellerUser, result.principal_id)
    credential = (
        db_session.query(UserCredential)
        .filter(UserCredential.reseller_user_id == result.principal_id)
        .one()
    )
    invite = (
        db_session.query(Notification)
        .filter(Notification.event_type == "auth.reseller_user_invite")
        .one()
    )
    assert principal.subscriber_id is None
    assert credential.subscriber_id is None
    assert invite.audience_type == "reseller_user"
    assert invite.audience_id == principal.id
    assert (
        db_session.query(Subscriber)
        .filter(Subscriber.email == "first.class.reseller@example.com")
        .count()
        == 0
    )


def test_invite_materializes_for_exact_reseller_principal(
    db_session,
    monkeypatch,
    first_class_principal_mode,
) -> None:
    owner, assignment = _contexts("materialize")
    result = reseller_onboarding.create_reseller(
        db_session,
        reseller_onboarding.CreateResellerCommand(
            context=owner,
            reseller=ResellerCreate(name="Invite Reseller", code="INVITE-RSL"),
            portal_user=_user(email="invite.reseller@example.com"),
            assignment_context=assignment,
        ),
    )
    notification = (
        db_session.query(Notification)
        .filter(Notification.event_type == "auth.reseller_user_invite")
        .one()
    )
    requested: list[tuple[str, uuid.UUID]] = []

    def exact_reset(_db, *, principal_type, principal_id, ttl_minutes=None):
        requested.append((principal_type, principal_id))
        return credential_recovery.PasswordResetCapability(
            token="in-memory-reseller-capability",
            email="reseller.owner@example.com",
            person_name="Reseller Owner",
            principal_type=principal_type,
            principal_id=principal_id,
            ttl_minutes=60,
        )

    def render_invite(_db, **kwargs):
        assert kwargs["reset_token"] == "in-memory-reseller-capability"
        assert kwargs["token_in_fragment"] is True
        assert kwargs["next_login_path"].startswith("/reseller/auth/login")
        return SimpleNamespace(
            subject="Reseller invite",
            body_html="<p>Invite</p>",
            body_text="Invite",
        )

    from app.services import email as email_service

    monkeypatch.setattr(
        reseller_onboarding.credential_recovery,
        "issue_exact_reset_capability",
        exact_reset,
    )
    monkeypatch.setattr(email_service, "render_user_invite_email", render_invite)

    content = materialize_email(db_session, notification)

    assert requested == [("reseller_user", result.principal_id)]
    assert content.subject == "Reseller invite"
    assert "in-memory-reseller-capability" not in str(notification.metadata_)


def test_shared_subscriber_email_does_not_block_reseller_principal(
    db_session,
    subscriber,
    first_class_principal_mode,
) -> None:
    subscriber.email = "existing.reseller@example.com"
    db_session.commit()
    owner, assignment = _contexts("shared-subscriber-email")

    result = reseller_onboarding.create_reseller(
        db_session,
        reseller_onboarding.CreateResellerCommand(
            context=owner,
            reseller=ResellerCreate(name="Shared Email Reseller", code="SHARED-EMAIL"),
            portal_user=reseller_onboarding.ResellerPortalUserSpec(
                first_name="Reseller",
                last_name="Owner",
                email=" Existing.Reseller@Example.com ",
                username="shared-email-reseller",
            ),
            assignment_context=assignment,
        ),
    )

    assert result.principal_type == "reseller_user"
    assert (
        db_session.query(ResellerUser)
        .filter_by(email="existing.reseller@example.com")
        .count()
        == 1
    )


def test_existing_local_username_blocks_reseller_principal(
    db_session,
    subscriber,
    first_class_principal_mode,
) -> None:
    db_session.add(
        UserCredential(
            subscriber_id=subscriber.id,
            provider=AuthProvider.local,
            username="existing-local-username",
            password_hash="fixture-hash",
            is_active=True,
        )
    )
    db_session.commit()
    owner, assignment = _contexts("username-conflict")

    with pytest.raises(reseller_onboarding.ResellerOnboardingError) as captured:
        reseller_onboarding.create_reseller(
            db_session,
            reseller_onboarding.CreateResellerCommand(
                context=owner,
                reseller=ResellerCreate(name="Conflict Reseller", code="CONFLICT-RSL"),
                portal_user=reseller_onboarding.ResellerPortalUserSpec(
                    first_name="Reseller",
                    last_name="Owner",
                    email="shared-contact@example.com",
                    username="existing-local-username",
                ),
                assignment_context=assignment,
            ),
        )

    assert captured.value.code == "auth.reseller_onboarding.identity_conflict"
    assert db_session.query(Reseller).filter_by(code="CONFLICT-RSL").count() == 0


def test_reseller_detail_projects_first_class_portal_user(db_session) -> None:
    reseller = Reseller(name="Portal Evidence Reseller", code="PORTAL-EVIDENCE")
    db_session.add(reseller)
    db_session.flush()
    portal_user = ResellerUser(
        reseller_id=reseller.id,
        email="portal.owner@example.com",
        full_name="Portal Owner",
        is_active=True,
    )
    db_session.add(portal_user)
    db_session.flush()
    db_session.add(
        UserCredential(
            reseller_user_id=portal_user.id,
            provider=AuthProvider.local,
            username="portal-owner",
            password_hash="fixture-hash",
            must_change_password=True,
            is_active=True,
        )
    )
    db_session.commit()

    context = web_admin_resellers.get_reseller_detail_context(
        db_session, str(reseller.id)
    )

    assert context is not None
    assert context["reseller_portal_users"] == 1
    assert context["reseller_portal_user_views"] == (
        web_admin_resellers.ResellerPortalUserView(
            principal_type="reseller_user",
            principal_id=portal_user.id,
            display_name="Portal Owner",
            email="portal.owner@example.com",
            username="portal-owner",
            is_active=True,
            invite_pending=True,
            can_send_reset=True,
            can_remove=True,
        ),
    )


def test_reseller_detail_scopes_counts_and_ticket_links_in_database(db_session) -> None:
    reseller = Reseller(name="Scoped Reseller", code="SCOPED-RESELLER")
    other_reseller = Reseller(name="Other Reseller", code="OTHER-RESELLER")
    db_session.add_all((reseller, other_reseller))
    db_session.flush()
    linked = [
        Subscriber(
            first_name="Linked",
            last_name=str(index),
            email=f"linked-{index}@example.com",
            user_type=UserType.customer,
            status=SubscriberStatus.active,
            reseller_id=reseller.id,
        )
        for index in range(75)
    ]
    other = Subscriber(
        first_name="Other",
        last_name="Customer",
        email="other@example.com",
        user_type=UserType.customer,
        reseller_id=other_reseller.id,
    )
    db_session.add_all((*linked, other))
    db_session.flush()
    db_session.add_all(
        (
            Ticket(title="Linked by subscriber", subscriber_id=linked[0].id),
            Ticket(title="Linked by account", customer_account_id=linked[0].id),
            Ticket(title="Linked by person", customer_person_id=linked[1].id),
            Ticket(title="Other reseller ticket", subscriber_id=other.id),
        )
    )
    db_session.commit()

    ticket_query_bind_counts: list[int] = []

    def capture_ticket_query(
        _connection: object,
        _cursor: object,
        statement: str,
        parameters: tuple[object, ...] | dict[str, object],
        _context: object,
        _executemany: bool,
    ) -> None:
        if "support_tickets" in statement:
            ticket_query_bind_counts.append(len(parameters))

    event.listen(db_session.bind, "before_cursor_execute", capture_ticket_query)
    try:
        context = web_admin_resellers.get_reseller_detail_context(
            db_session, str(reseller.id), per_page=10
        )
    finally:
        event.remove(db_session.bind, "before_cursor_execute", capture_ticket_query)

    assert context is not None
    assert context["reseller_subscribers_total"] == 75
    assert len(context["reseller_subscribers"]) == 10
    assert context["subscriber_status_counts"] == {"active": 75}
    assert ticket_query_bind_counts and max(ticket_query_bind_counts) <= 16
    assert context["open_tickets"] == 3
    assert {ticket.title for ticket in context["recent_tickets"]} == {
        "Linked by subscriber",
        "Linked by account",
        "Linked by person",
    }


def test_revoke_first_class_reseller_access_preserves_identity_and_ends_sessions(
    db_session,
    monkeypatch,
    first_class_principal_mode,
) -> None:
    owner, assignment = _contexts("revoke-create")
    created = reseller_onboarding.create_reseller(
        db_session,
        reseller_onboarding.CreateResellerCommand(
            context=owner,
            reseller=ResellerCreate(name="Revoke Reseller", code="REVOKE-RSL"),
            portal_user=_user(email="revoke.reseller@example.com", send_invite=False),
            assignment_context=assignment,
        ),
    )
    session = AuthSession(
        reseller_user_id=created.principal_id,
        status=SessionStatus.active,
        token_hash="revoke-reseller-session",
        created_at=datetime.now(UTC),
        expires_at=datetime.now(UTC) + timedelta(hours=1),
    )
    db_session.add(session)
    db_session.commit()
    monkeypatch.setattr(
        reseller_onboarding.auth_cache, "invalidate_principal", lambda *_: 1
    )
    from app.services import reseller_portal

    monkeypatch.setattr(
        reseller_portal,
        "revoke_reseller_sessions_for_principal",
        lambda *_args, **_kwargs: None,
    )
    revoke_context, _ = _contexts("revoke-access")

    outcome = reseller_onboarding.revoke_reseller_portal_access(
        db_session,
        reseller_onboarding.RevokeResellerPortalAccessCommand(
            context=revoke_context,
            reseller_id=created.reseller_id,
            principal_type="reseller_user",
            principal_id=created.principal_id,
        ),
    )

    principal = db_session.get(ResellerUser, created.principal_id)
    credential = (
        db_session.query(UserCredential)
        .filter(UserCredential.reseller_user_id == created.principal_id)
        .one()
    )
    revoked_session = db_session.get(AuthSession, session.id)
    assert outcome.changed is True
    assert outcome.credentials_deactivated == 1
    assert outcome.sessions_revoked == 1
    assert principal is not None
    assert principal.is_active is False
    assert credential.is_active is False
    assert revoked_session.status == SessionStatus.revoked
    assert revoked_session.revoked_at is not None
    assert (
        db_session.query(AuditEvent)
        .filter(AuditEvent.action == "auth.reseller_portal_access_revoked")
        .count()
        == 1
    )
    assert (
        db_session.query(EventStore)
        .filter(EventStore.event_type == "reseller_user.access_revoked")
        .count()
        == 1
    )


def test_exact_reset_supports_first_class_reseller_user(
    db_session,
    monkeypatch,
    first_class_principal_mode,
) -> None:
    monkeypatch.setenv("JWT_SECRET", "reseller-reset-test-secret")
    owner, assignment = _contexts("exact-reset")
    result = reseller_onboarding.create_reseller(
        db_session,
        reseller_onboarding.CreateResellerCommand(
            context=owner,
            reseller=ResellerCreate(name="Reset Reseller", code="RESET-RSL"),
            portal_user=_user(
                email="reset.reseller@example.com",
                send_invite=False,
            ),
            assignment_context=assignment,
        ),
    )

    reset = auth_flow.request_principal_password_reset(
        db_session,
        principal_type="reseller_user",
        principal_id=result.principal_id,
        ttl_minutes=15,
    )
    assert reset is not None
    assert reset["principal_type"] == "reseller_user"
    auth_flow.reset_password(db_session, reset["token"], "ReplacementSecret123!")

    credential = (
        db_session.query(UserCredential)
        .filter(UserCredential.reseller_user_id == result.principal_id)
        .one()
    )
    assert credential.must_change_password is False
    assert auth_flow.verify_user_password(
        "ReplacementSecret123!", credential.password_hash
    )


def test_first_class_role_assignment_fails_closed(
    db_session,
    first_class_principal_mode,
) -> None:
    role = Role(name="unsupported-reseller-role", is_active=True)
    db_session.add(role)
    db_session.flush()
    role_name = role.name
    db_session.commit()
    owner, assignment = _contexts("unsupported-role")

    with pytest.raises(reseller_onboarding.ResellerOnboardingError) as captured:
        reseller_onboarding.create_reseller(
            db_session,
            reseller_onboarding.CreateResellerCommand(
                context=owner,
                reseller=ResellerCreate(name="Role Gate Reseller", code="ROLE-GATE"),
                portal_user=_user(
                    email="role.gate@example.com",
                    role_name=role_name,
                ),
                assignment_context=assignment,
            ),
        )

    assert captured.value.code == "auth.reseller_onboarding.unsupported_role_target"
    assert db_session.query(Reseller).filter_by(code="ROLE-GATE").count() == 0


def test_first_class_invite_policy_disables_subscriber_role_assignment(
    first_class_principal_mode,
) -> None:
    policy = reseller_onboarding.get_reseller_portal_invite_policy()

    assert (
        policy.principal_type
        == reseller_onboarding.ResellerPortalPrincipalType.RESELLER_USER
    )
    assert policy.subscriber_role_assignment_supported is False


def test_legacy_invite_policy_supports_subscriber_role_assignment(
    legacy_principal_mode,
) -> None:
    policy = reseller_onboarding.get_reseller_portal_invite_policy()

    assert (
        policy.principal_type
        == reseller_onboarding.ResellerPortalPrincipalType.SUBSCRIBER
    )
    assert policy.subscriber_role_assignment_supported is True


def test_invite_intent_record_contains_no_capability(
    db_session,
    legacy_principal_mode,
) -> None:
    owner, assignment = _contexts("no-capability")
    reseller_onboarding.create_reseller(
        db_session,
        reseller_onboarding.CreateResellerCommand(
            context=owner,
            reseller=ResellerCreate(name="No Token Reseller", code="NO-TOKEN-RSL"),
            portal_user=_user(email="no.token.reseller@example.com"),
            assignment_context=assignment,
        ),
    )

    intent = (
        db_session.query(CommunicationIntentRecord)
        .filter(CommunicationIntentRecord.event_type == "auth.reseller_user_invite")
        .one()
    )
    assert "token" not in str(intent.metadata_).lower()
    assert intent.body is None


def test_the_owner_mints_a_distinct_secret_per_account_and_accepts_none(
    db_session,
    first_class_principal_mode,
    monkeypatch,
):
    """No caller may choose a reseller's initial password, and no two share one.

    A dead-but-live capability is what produced the incident behind #2825: the
    owner accepted a caller-supplied ``password`` that NO production caller
    ever passed, so the only things that could reach it were an ad-hoc call, a
    REPL or a one-off script — and one of those handed a single chosen value to
    a whole cohort of resellers, which was then emailed to them. The parameter
    is gone; this is what keeps it gone.
    """

    import dataclasses

    assert "password" not in {
        field.name
        for field in dataclasses.fields(reseller_onboarding.ResellerPortalUserSpec)
    }, (
        "ResellerPortalUserSpec accepts a caller-chosen password again. The "
        "owner must mint a per-account secret; a caller that can choose one "
        "can give the same one to everybody."
    )

    monkeypatch.setenv("JWT_SECRET", "reseller-mint-test-secret")
    results = []
    for index in (1, 2):
        owner, assignment = _contexts(f"mint-{index}")
        # An owner command must be entered on a transaction-free session, and
        # the previous iteration's reads opened one.
        db_session.commit()
        results.append(
            reseller_onboarding.create_reseller(
                db_session,
                reseller_onboarding.CreateResellerCommand(
                    context=owner,
                    reseller=ResellerCreate(
                        name=f"Mint Reseller {index}", code=f"MINT-RSL-{index}"
                    ),
                    portal_user=_user(
                        email=f"mint.reseller.{index}@example.com",
                        send_invite=False,
                    ),
                    assignment_context=assignment,
                ),
            )
        )

    hashes = []
    for result in results:
        credential = (
            db_session.query(UserCredential)
            .filter(UserCredential.reseller_user_id == result.principal_id)
            .one()
        )
        assert credential.must_change_password is True
        hashes.append(credential.password_hash)

    assert hashes[0] != hashes[1], (
        "two resellers provisioned through the owner share a password hash — "
        "the per-account mint has been replaced by a shared value"
    )


def test_non_admin_staff_cannot_onboard_reseller_with_role_above_their_own(
    db_session,
    legacy_principal_mode,
) -> None:
    """SUB-1 deploy effect: interactive staff get 403-class refusals here."""
    from app.models.rbac import (
        Permission,
        RolePermission,
        SystemUserPermission,
    )
    from app.models.system_user import SystemUser
    from app.services.assignment_escalation import (
        EXCEEDS,
        AssignmentEscalationError,
    )

    perm = Permission(key=f"sub1:held.{uuid.uuid4().hex[:6]}", is_active=True)
    role = Role(name=f"reseller-owner-{uuid.uuid4().hex[:6]}", is_active=True)
    staff = SystemUser(
        first_name="N", last_name="A", email=f"na-{uuid.uuid4().hex}@example.com"
    )
    db_session.add_all((perm, role, staff))
    db_session.flush()
    db_session.add(RolePermission(role_id=role.id, permission_id=perm.id))
    role_name, staff_id = role.name, staff.id
    db_session.commit()
    owner, assignment = _contexts(actor=f"user:{staff_id}")

    with pytest.raises(AssignmentEscalationError) as refused:
        reseller_onboarding.create_reseller(
            db_session,
            reseller_onboarding.CreateResellerCommand(
                context=owner,
                reseller=ResellerCreate(name="Esc Reseller", code="ESC-RSL"),
                portal_user=_user(role_name=role_name),
                assignment_context=assignment,
            ),
        )
    assert refused.value.code == EXCEEDS
    assert db_session.query(Reseller).filter_by(code="ESC-RSL").count() == 0

    db_session.add(SystemUserPermission(system_user_id=staff_id, permission_id=perm.id))
    db_session.commit()
    owner, assignment = _contexts(actor=f"user:{staff_id}", key="allowed")
    result = reseller_onboarding.create_reseller(
        db_session,
        reseller_onboarding.CreateResellerCommand(
            context=owner,
            reseller=ResellerCreate(name="Ok Reseller", code="OK-RSL"),
            portal_user=_user(role_name=role_name),
            assignment_context=assignment,
        ),
    )
    assert result.reseller_id
