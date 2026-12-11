"""Conversation-only Customer links requested by AI intake.

A sender who confirms an account name in chat (or a reseller acting for its own
Customer) may be helped in that conversation, but that is not proof that the
sender's endpoint belongs to the account: no ``InboxContactLink`` is created,
no other conversation changes, and NCC profile cleanup is never asked.
"""

from __future__ import annotations

from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.models.subscriber import Reseller, Subscriber, SubscriberStatus
from app.models.team_inbox import (
    InboxChannelType,
    InboxContactLink,
    InboxConversation,
)
from app.services import ai_conversation_intake, team_inbox_contact_links
from app.services.owner_commands import CommandContext, execute_owner_command
from app.services.team_inbox_contact_links import (
    CONVERSATION_ONLY_LINK_STATUSES,
    ContactLinkError,
    ConversationOnlyLinkProvenance,
    LinkConversationOnlyCommand,
    link_conversation_only,
)
from app.services.team_inbox_support_identity import (
    ClaimedAccountQuery,
    ClaimedAccountStatus,
    ConversationSenderKind,
    CustomerIdentifierKind,
    SupportReadContext,
    classify_conversation_sender,
    find_claimed_account,
)

_CONTEXT = CommandContext.system(
    actor="pytest",
    scope="ai:intake-session",
    reason="focused conversation-only link test",
)


def _reseller(db_session) -> Reseller:
    suffix = uuid4().hex[:8]
    reseller = Reseller(
        name=f"Partner {suffix}", code=f"partner-{suffix}", is_active=True
    )
    db_session.add(reseller)
    db_session.flush()
    return reseller


def _subscriber(
    db_session, *, account_number: str, reseller: Reseller | None = None
) -> Subscriber:
    subscriber = Subscriber(
        first_name="Ada",
        last_name="Obi",
        email=f"ada-{uuid4().hex[:8]}@example.test",
        status=SubscriberStatus.active,
        is_active=True,
        reseller_id=reseller.id if reseller is not None else None,
    )
    subscriber.account_number = account_number
    db_session.add(subscriber)
    db_session.flush()
    return subscriber


def _conversation(db_session, *, resolution: dict[str, object] | None = None):
    contact = f"23480{uuid4().int % 10**8:08d}"
    conversation = InboxConversation(
        channel_type=InboxChannelType.whatsapp.value,
        contact_address=contact,
        external_thread_id=f"whatsapp:{contact}",
        metadata_={"contact_resolution": resolution or {"status": "unmatched"}},
    )
    db_session.add(conversation)
    db_session.flush()
    return conversation


def _link(db_session, **kwargs):
    command = LinkConversationOnlyCommand(
        context=_CONTEXT, ai_session_id=uuid4(), **kwargs
    )
    db_session.commit()
    return execute_owner_command(
        db_session,
        definition=ai_conversation_intake._AI_SESSION_COMMAND,
        context=_CONTEXT,
        operation=lambda: link_conversation_only(db_session, command),
    )


def _read_context(conversation) -> SupportReadContext:
    return SupportReadContext(
        conversation_id=conversation.id,
        actor_person_id=None,
        can_read_support_context=True,
    )


def test_confirmed_account_links_this_conversation_only(db_session):
    subscriber = _subscriber(db_session, account_number="100245")
    conversation = _conversation(db_session)
    sibling = _conversation(db_session)
    sibling.contact_address = conversation.contact_address

    result = _link(
        db_session,
        conversation_id=conversation.id,
        subscriber_id=subscriber.id,
        provenance=ConversationOnlyLinkProvenance.customer_confirmed_in_chat,
    )

    db_session.refresh(conversation)
    db_session.refresh(sibling)
    assert result.already_linked is False
    assert conversation.subscriber_id == subscriber.id
    resolution = conversation.metadata_["contact_resolution"]
    assert resolution["status"] == "customer_confirmed_in_chat"
    assert resolution["decision_source"] == "ai_intake_identity_confirmation"
    assert sibling.subscriber_id is None
    assert (
        db_session.query(InboxContactLink)
        .filter(InboxContactLink.subscriber_id == subscriber.id)
        .count()
        == 0
    )


def test_conversation_only_link_requires_an_owner_command(db_session):
    subscriber = _subscriber(db_session, account_number="100246")
    conversation = _conversation(db_session)

    with pytest.raises(ContactLinkError) as raised:
        link_conversation_only(
            db_session,
            LinkConversationOnlyCommand(
                context=_CONTEXT,
                conversation_id=conversation.id,
                subscriber_id=subscriber.id,
                provenance=ConversationOnlyLinkProvenance.customer_confirmed_in_chat,
                ai_session_id=uuid4(),
            ),
        )

    assert "owner_command_required" in str(raised.value.code)


def test_conversation_linked_to_another_customer_is_not_relinked(db_session):
    first = _subscriber(db_session, account_number="100247")
    second = _subscriber(db_session, account_number="100248")
    conversation = _conversation(db_session)
    conversation.subscriber_id = first.id
    db_session.flush()

    with pytest.raises(ContactLinkError):
        _link(
            db_session,
            conversation_id=conversation.id,
            subscriber_id=second.id,
            provenance=ConversationOnlyLinkProvenance.customer_confirmed_in_chat,
        )

    db_session.rollback()
    db_session.refresh(conversation)
    assert conversation.subscriber_id == first.id


def test_reseller_link_requires_the_reseller_on_the_trusted_endpoint(db_session):
    owner = _reseller(db_session)
    other = _reseller(db_session)
    subscriber = _subscriber(db_session, account_number="100249", reseller=owner)
    conversation = _conversation(
        db_session,
        resolution={"status": "linked_reseller", "reseller_id": str(other.id)},
    )

    with pytest.raises(ContactLinkError):
        _link(
            db_session,
            conversation_id=conversation.id,
            subscriber_id=subscriber.id,
            provenance=ConversationOnlyLinkProvenance.reseller_represented_customer,
            reseller_id=other.id,
        )
    db_session.rollback()

    allowed = _conversation(
        db_session,
        resolution={"status": "linked_reseller", "reseller_id": str(owner.id)},
    )
    _link(
        db_session,
        conversation_id=allowed.id,
        subscriber_id=subscriber.id,
        provenance=ConversationOnlyLinkProvenance.reseller_represented_customer,
        reseller_id=owner.id,
    )
    db_session.refresh(allowed)
    assert allowed.subscriber_id == subscriber.id
    assert (
        allowed.metadata_["contact_resolution"]["status"]
        == "reseller_represented_customer"
    )


def test_claimed_portal_id_returns_the_account_name_for_confirmation(db_session):
    subscriber = _subscriber(db_session, account_number="PX-7731")
    conversation = _conversation(db_session)

    result = find_claimed_account(
        db_session,
        ClaimedAccountQuery(
            context=_read_context(conversation),
            identifier_kind=CustomerIdentifierKind.account_number,
            identifier_value="px-7731",
        ),
    )

    assert result.status is ClaimedAccountStatus.found
    assert result.account is not None
    assert result.account.subscriber_id == subscriber.id
    assert result.account.account_name == "Ada Obi"
    assert result.account.account_number == "PX-7731"


def test_claimed_account_outside_the_resellers_book_is_refused(db_session):
    owner = _reseller(db_session)
    other = _reseller(db_session)
    _subscriber(db_session, account_number="PX-7732", reseller=owner)
    conversation = _conversation(db_session)

    result = find_claimed_account(
        db_session,
        ClaimedAccountQuery(
            context=_read_context(conversation),
            identifier_kind=CustomerIdentifierKind.account_number,
            identifier_value="PX-7732",
            reseller_id=other.id,
        ),
    )

    assert result.status is ClaimedAccountStatus.not_reseller_customer
    assert result.account is None


def test_inactive_account_is_not_claimable(db_session):
    subscriber = _subscriber(db_session, account_number="PX-7733")
    subscriber.is_active = False
    conversation = _conversation(db_session)
    db_session.flush()

    result = find_claimed_account(
        db_session,
        ClaimedAccountQuery(
            context=_read_context(conversation),
            identifier_kind=CustomerIdentifierKind.account_number,
            identifier_value="PX-7733",
        ),
    )

    assert result.status is ClaimedAccountStatus.not_found


def test_sender_kind_comes_from_the_trusted_channel_resolution(db_session):
    reseller = _reseller(db_session)
    cases = (
        (
            {"status": "linked_reseller", "reseller_id": str(reseller.id)},
            ConversationSenderKind.reseller,
        ),
        ({"status": "ambiguous"}, ConversationSenderKind.shared_number),
        ({"status": "unmatched"}, ConversationSenderKind.unknown),
    )
    for resolution, expected in cases:
        conversation = _conversation(db_session, resolution=resolution)
        sender = classify_conversation_sender(db_session, _read_context(conversation))
        assert sender.kind is expected
    assert (
        classify_conversation_sender(
            db_session,
            _read_context(
                _conversation(
                    db_session,
                    resolution={
                        "status": "linked_reseller",
                        "reseller_id": str(reseller.id),
                    },
                )
            ),
        ).reseller_id
        == reseller.id
    )


@pytest.mark.parametrize("status", sorted(CONVERSATION_ONLY_LINK_STATUSES))
def test_profile_cleanup_is_never_asked_on_a_conversation_only_link(
    monkeypatch, status
):
    def _unexpected(*_args, **_kwargs):
        raise AssertionError("cleanup eligibility must not be evaluated")

    from app.services import subscriber_profile_cleanup

    monkeypatch.setattr(
        subscriber_profile_cleanup,
        "resolve_profile_cleanup_eligibility",
        _unexpected,
    )
    conversation = InboxConversation(
        id=uuid4(),
        subscriber_id=uuid4(),
        channel_type=InboxChannelType.whatsapp.value,
        metadata_={"contact_resolution": {"status": status}},
    )

    asked = ai_conversation_intake._process_data_cleanup_turn(
        None,
        session=SimpleNamespace(metadata_={}),
        version=SimpleNamespace(
            data_cleanup_policy={"production_collection_enabled": True}
        ),
        conversation=conversation,
        inbound=SimpleNamespace(id=uuid4(), body="hello"),
    )

    assert asked is False


def test_conversation_only_statuses_are_the_link_provenances():
    assert CONVERSATION_ONLY_LINK_STATUSES == {
        "customer_confirmed_in_chat",
        "reseller_represented_customer",
    }
    assert team_inbox_contact_links.ConversationOnlyLinkProvenance(
        "customer_confirmed_in_chat"
    )
