"""Customer 360 Communications: a customer-scoped read of the inbox.

`communications.team_inbox` stays the owner. The customer record projects its
conversations read-only; acting on one still means opening the workspace.

See docs/designs/TEAM_INBOX_ADMIN_UI_PORT.md §5, slice 3.
"""

from __future__ import annotations

import uuid
from pathlib import Path

import pytest

from app.models.communication_log import CommunicationChannel, CommunicationLog
from app.models.notification import (
    Notification,
    NotificationChannel,
    NotificationStatus,
)
from app.models.subscriber import Subscriber
from app.models.system_job import SystemJob
from app.models.system_user import SystemUser
from app.models.team_inbox import (
    InboxConversation,
    InboxConversationStatus,
    InboxMessage,
)
from app.services import team_inbox_read, web_customer_details


def _subscriber(db_session) -> uuid.UUID:
    """inbox_conversations.subscriber_id is a real FK — bare UUIDs will not do."""
    from app.services.subscriber import _default_reseller_id

    row = Subscriber(
        first_name="Inbox",
        last_name="Customer",
        email=f"inbox-{uuid.uuid4().hex}@example.com",
        reseller_id=_default_reseller_id(db_session),
    )
    db_session.add(row)
    db_session.commit()
    db_session.refresh(row)
    return row.id


@pytest.fixture()
def subscriber_a(db_session):
    return _subscriber(db_session)


@pytest.fixture()
def subscriber_b(db_session):
    return _subscriber(db_session)


def _conversation(db_session, *, subscriber_id, subject: str, channel="whatsapp"):
    conversation = InboxConversation(
        channel_type=channel,
        subject=subject,
        contact_address="+2348000000000",
        status=InboxConversationStatus.open.value,
        subscriber_id=subscriber_id,
    )
    db_session.add(conversation)
    db_session.flush()
    db_session.commit()
    return conversation.id


def test_list_conversations_scopes_to_subscriber(
    db_session, subscriber_a, subscriber_b
):
    kept = _conversation(db_session, subscriber_id=subscriber_a, subject="Mine")
    _conversation(db_session, subscriber_id=subscriber_b, subject="Theirs")

    result = team_inbox_read.list_conversations(db_session, subscriber_id=subscriber_a)

    assert [row.id for row in result.items] == [str(kept)]
    assert result.count == 1


def test_unscoped_read_is_unchanged(db_session, subscriber_a, subscriber_b):
    """The filter is additive — omitting it must not narrow the queue."""
    _conversation(db_session, subscriber_id=subscriber_a, subject="A")
    _conversation(db_session, subscriber_id=subscriber_b, subject="B")

    assert team_inbox_read.list_conversations(db_session).count == 2


def test_subscriber_filter_ignores_unlinked_conversations(db_session, subscriber_a):
    """An unresolved conversation has no subscriber and must not leak."""
    _conversation(db_session, subscriber_id=None, subject="Unresolved")
    _conversation(db_session, subscriber_id=subscriber_a, subject="Mine")

    result = team_inbox_read.list_conversations(db_session, subscriber_id=subscriber_a)
    assert result.count == 1
    assert result.items[0].subject == "Mine"


def test_customer_detail_renders_communications_behind_permission():
    detail = Path("templates/admin/customers/detail.html").read_text(encoding="utf-8")
    assert "can_view_conversations" in detail
    assert detail.count(">Communications</h3>") == 1
    assert "communications_page.conversations" in detail
    assert "communications_page.notifications" in detail
    assert "communications_page.page_count" in detail
    assert "communications_view=inbox" in detail
    assert "communications_view=notifications" in detail

    # Cross-domain assembly belongs in the web_* context builder, not the route,
    # matching how linked work orders are assembled for ticket detail.
    routes = Path("app/web/admin/customers.py").read_text(encoding="utf-8")
    assert "team_inbox_read" not in routes, "route must stay a thin adapter"
    assert "include_conversations=show_conversations" in routes

    builder = Path("app/services/web_customer_details.py").read_text(encoding="utf-8")
    assert "team_inbox_read.list_conversations" in builder
    assert "subscriber_id=customer_id" in builder
    assert "open_only=False" in builder


def test_customer_communications_include_resolved_and_paginate(
    db_session, subscriber_a, subscriber_b
):
    kept = [
        _conversation(db_session, subscriber_id=subscriber_a, subject=f"Mine {i}")
        for i in range(3)
    ]
    resolved = db_session.get(InboxConversation, kept[0])
    resolved.status = InboxConversationStatus.resolved.value
    db_session.commit()
    _conversation(db_session, subscriber_id=subscriber_b, subject="Theirs")

    first = web_customer_details.list_customer_communications(
        db_session,
        customer_id=subscriber_a,
        can_view_inbox=True,
        query=web_customer_details.CustomerCommunicationsQuery(page_size=2),
    )
    second = web_customer_details.list_customer_communications(
        db_session,
        customer_id=subscriber_a,
        can_view_inbox=True,
        query=web_customer_details.CustomerCommunicationsQuery(page=2, page_size=2),
    )
    assert first.total == second.total == 3
    assert first.page_count == 2
    assert {row.id for row in (*first.conversations, *second.conversations)} == {
        str(item) for item in kept
    }
    assert {row.status for row in (*first.conversations, *second.conversations)} == {
        "open",
        "resolved",
    }


def test_customer_communications_without_inbox_permission_shows_notifications(
    db_session, subscriber_a
):
    page = web_customer_details.list_customer_communications(
        db_session,
        customer_id=subscriber_a,
        can_view_inbox=False,
        query=web_customer_details.CustomerCommunicationsQuery(),
    )
    assert page.view is web_customer_details.CustomerCommunicationView.notifications
    assert page.conversations == ()


def test_customer_notifications_are_scoped_and_paginated(
    db_session, subscriber_a, subscriber_b
):
    for subscriber_id in (subscriber_a, subscriber_a, subscriber_a, subscriber_b):
        db_session.add(
            CommunicationLog(
                subscriber_id=subscriber_id,
                channel=CommunicationChannel.email,
                recipient="customer@example.com",
            )
        )
    db_session.commit()
    query = web_customer_details.CustomerCommunicationsQuery(
        view=web_customer_details.CustomerCommunicationView.notifications,
        page=2,
        page_size=2,
    )
    page = web_customer_details.list_customer_communications(
        db_session,
        customer_id=subscriber_a,
        can_view_inbox=False,
        query=query,
    )
    assert page.total == 3
    assert page.page_count == 2
    assert len(page.notifications) == 1
    assert page.notifications[0].source == "historical"


def test_recent_notification_emails_join_historical_communications(
    db_session, subscriber_a, subscriber_b
):
    customer = db_session.get(Subscriber, subscriber_a)
    db_session.add_all(
        [
            Notification(
                subscriber_id=subscriber_a,
                channel=NotificationChannel.email,
                recipient=customer.email,
                subject="Linked email",
                status=NotificationStatus.delivered,
            ),
            Notification(
                channel=NotificationChannel.email,
                recipient=customer.email,
                subject="Direct email",
                status=NotificationStatus.delivered,
            ),
            Notification(
                subscriber_id=subscriber_b,
                channel=NotificationChannel.email,
                recipient=customer.email,
                subject="Other customer",
                status=NotificationStatus.delivered,
            ),
            CommunicationLog(
                subscriber_id=subscriber_a,
                channel=CommunicationChannel.email,
                recipient=customer.email,
                subject="Imported email",
            ),
        ]
    )
    db_session.commit()
    first = web_customer_details.list_customer_communications(
        db_session,
        customer_id=subscriber_a,
        can_view_inbox=False,
        query=web_customer_details.CustomerCommunicationsQuery(
            view=web_customer_details.CustomerCommunicationView.notifications,
            page_size=2,
        ),
    )
    second = web_customer_details.list_customer_communications(
        db_session,
        customer_id=subscriber_a,
        can_view_inbox=False,
        query=web_customer_details.CustomerCommunicationsQuery(
            view=web_customer_details.CustomerCommunicationView.notifications,
            page=2,
            page_size=2,
        ),
    )
    assert first.total == second.total == 3
    assert first.page_count == second.page_count == 2
    assert {row.subject for row in (*first.notifications, *second.notifications)} == {
        "Linked email",
        "Direct email",
        "Imported email",
    }


def test_direct_email_with_shared_address_is_not_attributed_to_one_customer(
    db_session, subscriber_a, subscriber_b
):
    customer = db_session.get(Subscriber, subscriber_a)
    other = db_session.get(Subscriber, subscriber_b)
    other.email = customer.email
    db_session.add(
        Notification(
            channel=NotificationChannel.email,
            recipient=customer.email,
            subject="Ambiguous direct email",
            status=NotificationStatus.delivered,
        )
    )
    db_session.commit()
    page = web_customer_details.list_customer_communications(
        db_session,
        customer_id=subscriber_a,
        can_view_inbox=False,
        query=web_customer_details.CustomerCommunicationsQuery(
            view=web_customer_details.CustomerCommunicationView.notifications
        ),
    )
    assert page.total == 0


def test_outbound_email_and_whatsapp_show_canonical_staff_name(
    db_session, subscriber_a
):
    staff = SystemUser(
        first_name="Ada",
        last_name="Anyanwu",
        display_name="Ada A.",
        email=f"ada-{uuid.uuid4().hex}@example.com",
    )
    customer = db_session.get(Subscriber, subscriber_a)
    email = Notification(
        subscriber_id=subscriber_a,
        channel=NotificationChannel.email,
        recipient=customer.email,
        subject="Staff email",
        status=NotificationStatus.delivered,
    )
    whatsapp = Notification(
        subscriber_id=subscriber_a,
        channel=NotificationChannel.whatsapp,
        recipient="+2348000000000",
        subject="Staff WhatsApp",
        status=NotificationStatus.delivered,
    )
    db_session.add_all((staff, email, whatsapp))
    db_session.flush()
    conversation_id = _conversation(
        db_session, subscriber_id=subscriber_a, subject="WhatsApp thread"
    )
    db_session.add_all(
        (
            SystemJob(
                job_type="customer_bulk_message",
                job_id=str(uuid.uuid4()),
                owner_actor_id=str(staff.id),
                payload_json={
                    "actor_id": str(staff.id),
                    "counts": {"notification_ids": [str(email.id)]},
                },
            ),
            InboxMessage(
                conversation_id=conversation_id,
                notification_id=whatsapp.id,
                channel_type="whatsapp",
                direction="outbound",
                metadata_={"sent_by_person_id": str(staff.id)},
            ),
        )
    )
    db_session.commit()
    notifications = web_customer_details.list_customer_communications(
        db_session,
        customer_id=subscriber_a,
        can_view_inbox=True,
        query=web_customer_details.CustomerCommunicationsQuery(
            view=web_customer_details.CustomerCommunicationView.notifications
        ),
    )
    assert {row.staff_name for row in notifications.notifications} == {"Ada A."}
    conversations = web_customer_details.list_customer_communications(
        db_session,
        customer_id=subscriber_a,
        can_view_inbox=True,
        query=web_customer_details.CustomerCommunicationsQuery(),
    )
    assert conversations.conversations[0].latest_outbound_staff_name == "Ada A."


def test_bulk_sender_is_not_shown_without_matching_receipt_actor(
    db_session, subscriber_a
):
    customer = db_session.get(Subscriber, subscriber_a)
    notification = Notification(
        subscriber_id=subscriber_a,
        channel=NotificationChannel.email,
        recipient=customer.email,
        status=NotificationStatus.delivered,
    )
    db_session.add(notification)
    db_session.flush()
    db_session.add(
        SystemJob(
            job_type="customer_bulk_message",
            job_id=str(uuid.uuid4()),
            owner_actor_id=str(uuid.uuid4()),
            payload_json={
                "actor_id": str(uuid.uuid4()),
                "counts": {"notification_ids": [str(notification.id)]},
            },
        )
    )
    db_session.commit()
    page = web_customer_details.list_customer_communications(
        db_session,
        customer_id=subscriber_a,
        can_view_inbox=False,
        query=web_customer_details.CustomerCommunicationsQuery(),
    )
    assert page.notifications[0].staff_name is None


def test_ticket_detail_shows_customer_conversation_history():
    """An agent replying on a ticket should see what the customer already said
    on other channels."""
    detail = Path("templates/admin/support/tickets/detail.html").read_text(
        encoding="utf-8"
    )
    assert "ticket_conversations" in detail
    assert "Customer conversations" in detail

    routes = Path("app/web/admin/support_tickets.py").read_text(encoding="utf-8")
    assert "team_inbox_read" not in routes, "route must stay a thin adapter"

    builder = Path("app/services/web_support_tickets.py").read_text(encoding="utf-8")
    assert "team_inbox_read.list_conversations" in builder
    # Scoped by subscriber until a conversation->ticket link exists.
    assert "subscriber_id=ticket.subscriber_id" in builder
