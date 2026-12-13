"""Tests for POP site detail data enrichment (hardware + customer services)."""

import uuid
from collections.abc import Sequence
from pathlib import Path
from uuid import UUID

import pytest
from starlette.datastructures import FormData
from starlette.requests import Request

from app.models.catalog import NasDevice, NasVendor, SubscriptionStatus
from app.models.network import NetworkZone
from app.models.network_monitoring import PopSite
from app.models.stored_file import StoredFile
from app.models.subscriber import Address, Reseller, Subscriber, SubscriberCategory
from app.models.system_user import SystemUser
from app.schemas.catalog import NasDeviceCreate, SubscriptionCreate
from app.services import catalog as catalog_service
from app.services import nas as nas_service
from app.services import pop_site_nas_links
from app.services import web_network_pop_sites as pop_sites_service
from app.services.domain_errors import DomainError
from app.services.owner_commands import CommandContext
from app.web.admin import network_pop_sites as pop_site_routes
from app.web.admin import router as admin_router


def _nas_link_command(
    staff_id: UUID,
    site_id: UUID,
    nas_ids: Sequence[UUID],
    expected_ids: Sequence[UUID] = (),
) -> pop_site_nas_links.SavePopSiteNasLinksCommand:
    command_id = uuid.uuid4()
    return pop_site_nas_links.SavePopSiteNasLinksCommand(
        context=CommandContext(
            command_id=command_id,
            correlation_id=command_id,
            actor=f"user:{staff_id}",
            scope=pop_site_nas_links.WRITE_SCOPE,
            reason="Network staff updated site NAS links",
        ),
        site_id=site_id,
        nas_ids=tuple(nas_ids),
        expected_nas_ids=tuple(expected_ids),
        actor_id=staff_id,
    )


def test_site_nas_links_drive_paged_information_and_customer_services(
    db_session, pop_site, subscriber, catalog_offer
):
    staff = SystemUser(
        first_name="Site", last_name="Operator", email="site-operator@example.test"
    )
    devices = [NasDevice(name=f"Site NAS {index:02d}") for index in range(6)]
    db_session.add_all([staff, *devices])
    db_session.commit()
    staff_id = staff.id
    site_id = pop_site.id
    nas_ids = [device.id for device in devices]
    subscription = catalog_service.subscriptions.create(
        db_session,
        SubscriptionCreate(
            account_id=subscriber.id,
            offer_id=catalog_offer.id,
            provisioning_nas_device_id=nas_ids[-1],
            status=SubscriptionStatus.active,
        ),
    )
    subscription_id = subscription.id
    db_session.rollback()

    outcome = pop_site_nas_links.save_pop_site_nas_links(
        db_session,
        _nas_link_command(staff_id, site_id, nas_ids),
    )
    assert len(outcome.added_ids) == 6
    first = pop_sites_service.detail_page_data(db_session, str(site_id))
    assert first is not None
    assert first["nas_pagination"].total == 6
    assert len(first["nas_devices"]) == 5
    assert first["service_impact_count"] == 1
    assert first["customer_services"] == []
    services = pop_sites_service.detail_page_data(
        db_session, str(site_id), tab="customer-services"
    )
    assert services is not None
    assert any(
        service["subscription_id"] == str(subscription_id)
        for service in services["customer_services"]
    )
    second = pop_sites_service.detail_page_data(
        db_session, str(site_id), nas_page=2, nas_per_page=5
    )
    assert second is not None
    assert [device.id for device in second["nas_devices"]] == [nas_ids[-1]]
    for size in (10, 50, 100):
        larger = pop_site_nas_links.page_linked_nas_devices(
            db_session,
            query=pop_site_nas_links.PopSiteNasListQuery(
                site_id=site_id, per_page=size
            ),
        )
        assert larger.total == 6
        assert len(larger.devices) == 6
        assert larger.total_pages == 1
    matching = pop_sites_service.detail_page_data(
        db_session, str(site_id), nas_search="Site NAS 05"
    )
    assert matching is not None
    assert matching["nas_pagination"].total == 1
    assert matching["nas_pagination"].search == "Site NAS 05"
    assert [device.id for device in matching["nas_devices"]] == [nas_ids[-1]]
    missing = pop_sites_service.detail_page_data(
        db_session, str(site_id), nas_search="No matching NAS"
    )
    assert missing is not None
    assert missing["nas_pagination"].total == 0
    assert missing["nas_devices"] == ()
    db_session.rollback()

    pop_site_nas_links.save_pop_site_nas_links(
        db_session,
        _nas_link_command(
            staff_id,
            site_id,
            nas_ids[:-1],
            nas_ids,
        ),
    )
    after = pop_sites_service.detail_page_data(db_session, str(site_id))
    assert after is not None
    assert after["nas_pagination"].total == 5
    assert after["service_impact_count"] == 0


def test_site_nas_links_refuse_stale_and_foreign_assignments(db_session, pop_site):
    staff = SystemUser(
        first_name="Site", last_name="Reviewer", email="site-reviewer@example.test"
    )
    other_site = PopSite(name="Another BTS")
    linked = NasDevice(name="Already linked", pop_site=other_site)
    db_session.add_all([staff, other_site, linked])
    db_session.commit()
    staff_id = staff.id
    site_id = pop_site.id
    linked_id = linked.id
    db_session.rollback()

    with pytest.raises(DomainError, match="another site"):
        pop_site_nas_links.save_pop_site_nas_links(
            db_session,
            _nas_link_command(staff_id, site_id, [linked_id]),
        )
    with pytest.raises(DomainError, match="changed"):
        pop_site_nas_links.save_pop_site_nas_links(
            db_session,
            _nas_link_command(staff_id, site_id, (), [linked_id]),
        )


def test_pop_site_nas_post_route_is_mounted_and_uses_link_owner(
    db_session, monkeypatch
):
    site_id, nas_id, actor_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    captured: list[pop_site_nas_links.SavePopSiteNasLinksCommand] = []
    monkeypatch.setattr(
        pop_site_routes,
        "parse_form_data_sync",
        lambda _request: FormData(
            [("nas_device_ids", str(nas_id)), ("expected_nas_ids", str(nas_id))]
        ),
    )
    monkeypatch.setattr(
        pop_site_routes.db_session_adapter.db_session_adapter,
        "release_read_transaction",
        lambda _db: None,
    )
    monkeypatch.setattr(
        pop_site_routes.pop_site_nas_links,
        "save_pop_site_nas_links",
        lambda _db, command: captured.append(command),
    )
    request = Request({"type": "http", "method": "POST", "path": "/", "headers": []})

    response = pop_site_routes.pop_site_save_nas_devices(
        request,
        str(site_id),
        db=db_session,
        auth={"principal_id": str(actor_id)},
    )

    assert response.status_code == 303
    assert response.headers["location"] == (
        f"/admin/network/pop-sites/{site_id}?tab=information"
    )
    assert captured[0].site_id == site_id
    assert captured[0].nas_ids == (nas_id,)
    assert captured[0].expected_nas_ids == (nas_id,)
    assert captured[0].actor_id == actor_id
    assert any(
        route.path == "/admin/network/pop-sites/{pop_site_id}/nas-devices"
        and "POST" in route.methods
        for route in admin_router.routes
    )


def test_pop_site_nas_list_has_search_and_preserves_it_during_pagination():
    form_template = Path(
        "templates/admin/network/pop-sites/_nas_devices.html"
    ).read_text(encoding="utf-8")
    template = Path(
        "templates/admin/network/pop-sites/_nas_devices_results.html"
    ).read_text(encoding="utf-8")
    assert 'name="nas_search"' in form_template
    assert 'id="nas-search"' not in template
    assert "nas_pagination.search|urlencode" in template
    assert "No linked NAS devices match this search." in template
    assert 'hx-trigger="input changed delay:300ms' in form_template
    assert 'hx-target="#pop-site-nas-results"' in template


def test_linked_nas_fragment_queries_only_the_bounded_nas_list(
    db_session, pop_site, monkeypatch
):
    nas = NasDevice(name="Fragment NAS", pop_site_id=pop_site.id)
    db_session.add(nas)
    db_session.commit()
    monkeypatch.setattr(
        pop_site_routes.web_network_pop_sites_service,
        "detail_page_data",
        lambda *_args, **_kwargs: pytest.fail("fragment rebuilt the full site page"),
    )
    monkeypatch.setattr(
        pop_site_routes.templates,
        "TemplateResponse",
        lambda template, context: (template, context),
    )
    request = Request({"type": "http", "method": "GET", "path": "/", "headers": []})

    template, context = pop_site_routes.pop_site_linked_nas_fragment(
        request,
        str(pop_site.id),
        nas_page=1,
        nas_per_page=5,
        nas_search="Fragment",
        db=db_session,
    )

    assert template == "admin/network/pop-sites/_nas_devices_results.html"
    assert [device.id for device in context["nas_devices"]] == [nas.id]
    assert context["nas_pagination"].search == "Fragment"
    assert any(
        route.path == "/admin/network/pop-sites/{pop_site_id}/nas-devices"
        and "GET" in route.methods
        for route in admin_router.routes
    )


def test_pop_site_detail_includes_hardware_and_customer_services(
    db_session,
    pop_site,
    network_device,
    subscriber,
    catalog_offer,
):
    nas = nas_service.NasDevices.create(
        db_session,
        NasDeviceCreate(
            name="POP NAS",
            vendor=NasVendor.mikrotik,
            ip_address="10.10.10.1",
            management_ip="10.10.10.1",
            pop_site_id=pop_site.id,
        ),
    )

    catalog_service.subscriptions.create(
        db_session,
        SubscriptionCreate(
            account_id=subscriber.id,
            offer_id=catalog_offer.id,
            provisioning_nas_device_id=nas.id,
            status=SubscriptionStatus.active,
            service_description="Business Fiber",
            login="cust-login-1",
            ipv4_address="100.64.1.10",
        ),
    )

    payload = pop_sites_service.detail_page_data(
        db_session, str(pop_site.id), tab="hardware"
    )
    assert payload is not None
    assert payload["service_impact_count"] == 1
    assert any(
        device["device_type"] == "Core Device" for device in payload["hardware_devices"]
    )
    assert any(
        device["device_type"] == "NAS Router" for device in payload["hardware_devices"]
    )
    assert (
        next(
            device["ping_status"]
            for device in payload["hardware_devices"]
            if device["device_type"] == "NAS Router"
        )
        == "Not checked"
    )
    services = pop_sites_service.detail_page_data(
        db_session, str(pop_site.id), tab="customer-services"
    )
    assert services is not None
    assert len(services["customer_services"]) == 1


def test_pop_site_detail_includes_map_markers_from_service_addresses(
    db_session,
    pop_site,
    subscriber,
    catalog_offer,
):
    nas = nas_service.NasDevices.create(
        db_session,
        NasDeviceCreate(
            name="POP NAS 2",
            vendor=NasVendor.mikrotik,
            ip_address="10.20.20.1",
            management_ip="10.20.20.1",
            pop_site_id=pop_site.id,
        ),
    )
    address = Address(
        subscriber_id=subscriber.id,
        address_line1="123 Fiber Street",
        city="Abuja",
        latitude=9.082,
        longitude=8.6753,
    )
    db_session.add(address)
    db_session.commit()
    db_session.refresh(address)

    catalog_service.subscriptions.create(
        db_session,
        SubscriptionCreate(
            account_id=subscriber.id,
            offer_id=catalog_offer.id,
            provisioning_nas_device_id=nas.id,
            service_address_id=address.id,
            status=SubscriptionStatus.active,
            service_description="Residential Fiber",
        ),
    )

    payload = pop_sites_service.detail_page_data(
        db_session, str(pop_site.id), tab="map"
    )
    assert payload is not None
    markers = payload["map_markers"]
    assert any(marker["type"] == "service" for marker in markers)


def test_pop_site_detail_includes_gallery_and_documents(db_session, pop_site):
    photo = StoredFile(
        entity_type="pop_site_photo",
        entity_id=str(pop_site.id),
        original_filename="tower.jpg",
        storage_key_or_relative_path="branding/public/pop_site_photo/x/tower.jpg",
        file_size=1234,
        content_type="image/jpeg",
        storage_provider="s3",
    )
    doc = StoredFile(
        entity_type="pop_site_document_survey",
        entity_id=str(pop_site.id),
        original_filename="survey.pdf",
        storage_key_or_relative_path="attachments/public/pop_site_document_survey/x/survey.pdf",
        file_size=4321,
        content_type="application/pdf",
        storage_provider="s3",
    )
    db_session.add_all([photo, doc])
    db_session.commit()

    payload = pop_sites_service.detail_page_data(db_session, str(pop_site.id))
    assert payload is not None
    assert len(payload["photo_files"]) == 1
    assert len(payload["documents"]) == 1
    assert payload["documents"][0]["category"] == "survey"
    assert payload["documents"][0]["category_label"] == "Site Survey"


def test_pop_site_contact_lifecycle_helpers(db_session, pop_site):
    contact = pop_sites_service.create_contact(
        db_session,
        pop_site_id=str(pop_site.id),
        name="John Ops",
        role="Site Manager",
        phone="+2340000000",
        email="ops@example.com",
        notes="Escalation",
        is_primary=True,
    )
    payload = pop_sites_service.detail_page_data(db_session, str(pop_site.id))
    assert payload is not None
    assert len(payload["contacts"]) == 1
    assert payload["contacts"][0].name == "John Ops"
    assert payload["contacts"][0].is_primary is True

    deleted = pop_sites_service.delete_contact(
        db_session,
        pop_site_id=str(pop_site.id),
        contact_id=str(contact.id),
    )
    assert deleted is True
    payload = pop_sites_service.detail_page_data(db_session, str(pop_site.id))
    assert payload is not None
    assert len(payload["contacts"]) == 0


def test_resolve_site_relationships_assigns_zone_business_account_and_partner(
    db_session,
):
    zone = NetworkZone(name="Abuja Core", is_active=True)
    business = Subscriber(
        first_name="Acme",
        last_name="Ops",
        email="ops@acme.test",
        company_name="Acme Fiber",
    )
    business.category = SubscriberCategory.business
    reseller = Reseller(name="Metro Partner", is_active=True)
    db_session.add_all([zone, business, reseller])
    db_session.commit()

    values = {
        "name": "POP Main",
        "zone_id_raw": str(zone.id),
        "owner_subscriber_id_raw": str(business.id),
        "reseller_id_raw": str(reseller.id),
    }

    normalized, error = pop_sites_service.resolve_site_relationships(db_session, values)
    assert error is None
    assert normalized is not None
    assert normalized["zone_id"] == zone.id
    assert normalized["owner_subscriber_id"] == business.id
    assert normalized["reseller_id"] == reseller.id


def test_resolve_site_relationships_rejects_unknown_ids(db_session):
    values = {
        "name": "POP Main",
        "zone_id_raw": str(uuid.uuid4()),
        "owner_subscriber_id_raw": "",
        "reseller_id_raw": "",
    }
    normalized, error = pop_sites_service.resolve_site_relationships(db_session, values)
    assert normalized is None
    assert error == "Selected location reference was not found."


def test_resolve_site_relationships_rejects_non_business_account(db_session):
    subscriber = Subscriber(
        first_name="Jane",
        last_name="Doe",
        email="jane@example.test",
    )
    db_session.add(subscriber)
    db_session.commit()

    values = {
        "name": "POP Main",
        "zone_id_raw": "",
        "owner_subscriber_id_raw": str(subscriber.id),
        "reseller_id_raw": "",
    }

    normalized, error = pop_sites_service.resolve_site_relationships(db_session, values)
    assert normalized is None
    assert error == "Selected business account was not found."


def test_parse_mast_form_supports_add_mast_toggle():
    form = FormData(
        {
            "add_mast": "true",
            "mast_name": "Mast 1",
            "mast_latitude": "",
            "mast_longitude": "",
            "mast_is_active": "true",
        }
    )
    enabled, payload, error, defaults = pop_sites_service.parse_mast_form(
        form, 9.08, 8.67
    )
    assert enabled is True
    assert error is None
    assert payload is not None
    assert payload["latitude"] == 9.08
    assert payload["longitude"] == 8.67
    assert payload["is_active"] is True
    assert defaults["name"] == "Mast 1"
