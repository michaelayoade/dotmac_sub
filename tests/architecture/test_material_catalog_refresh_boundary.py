"""Keep manual refresh on the ERP facts -> material catalogue owner boundary."""

from contextlib import nullcontext
from dataclasses import fields
from types import SimpleNamespace

import pytest

from app.services.field import material_catalog, material_catalog_sync
from app.services.owner_commands import CommandContext


def test_item_only_refresh_uses_owner_without_stock_or_warehouse_writes(monkeypatch):
    calls = []

    class Client:
        def list_inventory(self, *, include_zero_stock, limit, offset):
            assert include_zero_stock is True
            assert (limit, offset) == (500, 0)
            return {
                "items": [
                    {
                        "item_id": "erp-new",
                        "item_code": "NEW",
                        "item_name": "New cable",
                        "available_qty": 999,
                    }
                ],
                "has_more": False,
            }

        def list_inventory_warehouses(self):
            pytest.fail("Item-only refresh must not read warehouses")

    client = Client()
    monkeypatch.setattr(
        material_catalog_sync, "capability_client", lambda db: nullcontext(client)
    )
    monkeypatch.setattr(
        material_catalog_sync,
        "db_session_adapter",
        SimpleNamespace(
            read_session=lambda: nullcontext(object()),
            owner_command_session=lambda: nullcontext(object()),
        ),
    )
    expected = material_catalog.MaterialCatalogProjectionOutcome(1, 0, 0, 0, 0, 0, 1)

    def project(db, command):
        calls.append(command)
        return expected

    monkeypatch.setattr(
        material_catalog_sync, "apply_material_catalog_projection", project
    )
    context = CommandContext.system(
        actor="test:refresh",
        scope="operations:material_request:write",
        reason="Refresh items",
    )
    outcome = material_catalog_sync.refresh_erp_material_catalog(
        material_catalog_sync.RefreshMaterialCatalog(context=context, items_only=True)
    )
    assert outcome == expected
    assert len(calls) == 1
    command = calls[0]
    assert command.context == context
    assert command.refresh_warehouses is False
    assert command.warehouses == ()
    assert command.items[0].source_item_id == "erp-new"
    assert not {"available_qty", "quantity", "stock_count"}.intersection(
        field.name for field in fields(command.items[0])
    )


def test_failed_erp_refresh_never_projects_partial_catalogue(monkeypatch):
    class Client:
        def list_inventory(self, **kwargs):
            raise ValueError("ERP unavailable")

    monkeypatch.setattr(
        material_catalog_sync, "capability_client", lambda db: nullcontext(Client())
    )
    monkeypatch.setattr(
        material_catalog_sync,
        "db_session_adapter",
        SimpleNamespace(read_session=lambda: nullcontext(object())),
    )
    monkeypatch.setattr(
        material_catalog_sync,
        "apply_material_catalog_projection",
        lambda *args: pytest.fail(
            "Failed reads must not mutate the last good catalogue"
        ),
    )
    context = CommandContext.system(
        actor="test:refresh",
        scope="operations:material_request:write",
        reason="Refresh items",
    )
    with pytest.raises(ValueError, match="ERP unavailable"):
        material_catalog_sync.refresh_erp_material_catalog(
            material_catalog_sync.RefreshMaterialCatalog(
                context=context, items_only=True
            )
        )
