"""Keep customer communications staff labels tied to durable principals."""

from pathlib import Path


def test_customer_card_uses_owner_evidence_and_canonical_staff_identity() -> None:
    projection = Path("app/services/web_customer_details.py").read_text(
        encoding="utf-8"
    )
    history_owner = Path("app/services/customer_communications_read.py").read_text(
        encoding="utf-8"
    )
    bulk_owner = Path("app/services/customer_bulk_messages.py").read_text(
        encoding="utf-8"
    )
    inbox_owner = Path("app/services/team_inbox_read.py").read_text(encoding="utf-8")
    card = Path("templates/admin/customers/detail.html").read_text(encoding="utf-8")

    assert "list_customer_notification_history" in projection
    assert "customer_bulk_messages.actor_ids_for_notifications" in history_owner
    assert "team_inbox_read.latest_outbound_staff_names" in projection
    assert "staff_provisioning.resolve_staff_display_identities" in history_owner
    assert (
        "db.query("
        not in projection[
            projection.index("class CustomerCommunicationView") : projection.index(
                "def build_customer_detail_snapshot"
            )
        ]
    )
    assert "receipt_actor_id" in bulk_owner
    assert "sent_by_person_id" in inbox_owner
    assert "log.staff_name" in card
    assert "conversation.latest_outbound_staff_name" in card
