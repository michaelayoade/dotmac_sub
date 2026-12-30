"""One owner per scheduling concern."""

from app.services.sot_registry.registry import service_relationship


def test_schedule_commands_have_distinct_registered_owners() -> None:
    for name, concern in (
        ("catalog.speed_schedule", "offer speed schedule"),
        ("access.speed_schedule_worker", "scheduled rate reconciliation"),
    ):
        service = service_relationship(name)
        assert service.contract
        assert [
            item.canonical_writer
            for item in service.contract.concerns
            if item.name == concern
        ] == [name]
