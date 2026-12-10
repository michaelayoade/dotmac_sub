import uuid
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy.orm import Session

from app.models.catalog import (
    AccessType,
    BillingCycle,
    BillingMode,
    CatalogOffer,
    NasDevice,
    NasDeviceStatus,
    OfferPrice,
    OfferStatus,
    PriceBasis,
    PriceType,
    ServiceType,
    Subscription,
    SubscriptionStatus,
)
from app.models.customer_region import CustomerRegion
from app.models.network import (
    CPEDevice,
    DeviceStatus,
    IPAssignment,
    IPv4Address,
    IPVersion,
    MgmtIpMode,
    OLTDevice,
    OntAssignment,
    OntUnit,
    OnuMode,
    PonPort,
)
from app.models.network_monitoring import DeviceType, NetworkDevice, PopSite
from app.models.radius_active_session import RadiusActiveSession
from app.models.subscriber import Subscriber, SubscriberStatus, UserType
from app.models.subscription_billing_treatment import (
    BillingTreatmentReason,
    BillingTreatmentStatus,
    SubscriptionBillingArrangement,
    SubscriptionBillingTreatment,
)
from app.services import web_customer_lists as web_customer_lists_service
from app.services.network.radius_sessions import (
    SubscriptionSessionBinding,
    SubscriptionSessionSnapshot,
    SubscriptionSessionState,
)
from app.services.web_customer_lists import (
    CUSTOMER_LIST_DEFINITION,
    build_customer_list_query,
    build_customer_list_shell,
    build_customers_index_context,
    customer_name_presentation,
    search_customer_infrastructure_options,
)


def test_customer_shell_defers_the_expensive_list_projection(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    query = build_customer_list_query(
        search=None,
        status="suspended",
        customer_type=None,
        nas_id=None,
        pop_site_id=None,
        region_id="unassigned",
    )

    def reject_list_read(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("The initial shell must not count or project customers")

    monkeypatch.setattr(
        web_customer_lists_service, "build_customer_list_page", reject_list_read
    )

    shell = build_customer_list_shell(db_session, list_query=query)

    assert shell.list_query.filter_value("region_id") == "unassigned"
    assert shell.active_filter_count == 2


def test_customer_name_presentation_keeps_four_words_unchanged():
    presentation = customer_name_presentation("One Two Three Four")

    assert presentation.full_text == "One Two Three Four"
    assert presentation.display_text == "One Two Three Four"
    assert presentation.is_truncated is False


def test_customer_name_presentation_limits_long_names_to_four_words():
    presentation = customer_name_presentation(
        "  Alpha   Beta Gamma Delta Epsilon Holdings  "
    )

    assert presentation.full_text == "Alpha Beta Gamma Delta Epsilon Holdings"
    assert presentation.display_text == "Alpha Beta Gamma Delta..."
    assert presentation.is_truncated is True


def test_customer_connectivity_aggregation_prioritizes_connected_then_stale() -> None:
    subscriber_id = uuid.uuid4()
    active = [
        Subscription(
            id=uuid.uuid4(),
            subscriber_id=subscriber_id,
            offer_id=uuid.uuid4(),
            status=SubscriptionStatus.active,
        )
        for _ in range(2)
    ]

    def snapshot(
        subscription: Subscription, state: SubscriptionSessionState
    ) -> SubscriptionSessionSnapshot:
        return SubscriptionSessionSnapshot(
            subscription_id=subscription.id,
            state=state,
            binding=SubscriptionSessionBinding.none,
            observed_at=None,
            framed_ip_address=None,
            nas_device_id=None,
            acct_session_id=None,
        )

    states = {
        active[0].id: snapshot(active[0], SubscriptionSessionState.offline),
        active[1].id: snapshot(active[1], SubscriptionSessionState.stale),
    }
    indicator = web_customer_lists_service._customer_connectivity_indicator(
        active, states
    )
    assert indicator.state is SubscriptionSessionState.stale
    assert indicator.presentation.label == "Away"

    states[active[0].id] = snapshot(active[0], SubscriptionSessionState.connected)
    assert (
        web_customer_lists_service._customer_connectivity_indicator(
            active, states
        ).state
        is SubscriptionSessionState.connected
    )
    assert (
        web_customer_lists_service._customer_connectivity_indicator([], {}).state
        is SubscriptionSessionState.inactive
    )


def test_customer_list_connectivity_uses_one_page_batch_and_active_services(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    now = datetime.now(UTC)
    online = _make_customer(db_session, "list-online@example.com")
    away = _make_customer(db_session, "list-away@example.com")
    offline = _make_customer(db_session, "list-offline@example.com")
    inactive = _make_customer(db_session, "list-inactive@example.com")
    online_sub = _make_subscription(
        db_session, online, status=SubscriptionStatus.active
    )
    _make_subscription(db_session, online, status=SubscriptionStatus.active)
    away_sub = _make_subscription(db_session, away, status=SubscriptionStatus.active)
    _make_subscription(db_session, offline, status=SubscriptionStatus.active)
    _make_subscription(db_session, inactive, status=SubscriptionStatus.suspended)
    db_session.add_all(
        [
            RadiusActiveSession(
                subscriber_id=online.id,
                subscription_id=online_sub.id,
                username="list-online",
                acct_session_id="list-online",
                session_start=now - timedelta(hours=1),
                last_update=now,
            ),
            RadiusActiveSession(
                subscriber_id=away.id,
                subscription_id=away_sub.id,
                username="list-away",
                acct_session_id="list-away",
                session_start=now - timedelta(hours=1),
                last_update=now - timedelta(minutes=20),
            ),
        ]
    )
    db_session.commit()

    calls: list[int] = []
    original = web_customer_lists_service.subscription_session_snapshots

    def capture_batch(
        db: Session, subscriptions: Sequence[Subscription]
    ) -> dict[object, SubscriptionSessionSnapshot]:
        calls.append(len(subscriptions))
        return original(db, subscriptions)

    monkeypatch.setattr(
        web_customer_lists_service, "subscription_session_snapshots", capture_batch
    )
    context = _build_context(
        db_session,
        search="list-",
        status=None,
        customer_type=None,
        nas_id=None,
        pop_site_id=None,
    )
    by_email = {row["email"]: row["connectivity"] for row in context["customers"]}

    assert calls == [4]
    assert by_email[online.email].state is SubscriptionSessionState.connected
    assert by_email[away.email].state is SubscriptionSessionState.stale
    assert by_email[offline.email].state is SubscriptionSessionState.offline
    assert by_email[inactive.email].state is SubscriptionSessionState.inactive
    assert {item.presentation.label for item in by_email.values()} == {
        "Online",
        "Away",
        "Offline",
        "No active service",
    }


def _build_context(db_session, **params):
    return build_customers_index_context(
        db_session,
        list_query=build_customer_list_query(**params),
    )


def _make_offer(
    db_session,
    *,
    name: str | None = None,
    recurring_amount: Decimal | None = None,
):
    offer = CatalogOffer(
        name=name or f"Customer List Offer {uuid.uuid4().hex[:8]}",
        service_type=ServiceType.residential,
        access_type=AccessType.fiber,
        price_basis=PriceBasis.flat,
        status=OfferStatus.active,
        is_active=True,
    )
    db_session.add(offer)
    db_session.flush()
    if recurring_amount is not None:
        db_session.add(
            OfferPrice(
                offer_id=offer.id,
                price_type=PriceType.recurring,
                amount=recurring_amount,
                currency="NGN",
                is_active=True,
            )
        )
        db_session.flush()
    return offer


def _make_customer(db_session, email: str) -> Subscriber:
    customer = Subscriber(
        first_name="Customer",
        last_name=email.split("@", 1)[0],
        email=email,
        user_type=UserType.customer,
        is_active=True,
    )
    db_session.add(customer)
    db_session.flush()
    return customer


def _make_pop_site(db_session, name: str) -> PopSite:
    pop_site = PopSite(name=f"{name} {uuid.uuid4().hex[:8]}", is_active=True)
    db_session.add(pop_site)
    db_session.flush()
    return pop_site


def _make_nas(db_session, name: str, pop_site: PopSite | None = None) -> NasDevice:
    nas = NasDevice(
        name=f"{name} {uuid.uuid4().hex[:8]}",
        status=NasDeviceStatus.active,
        is_active=True,
        pop_site_id=pop_site.id if pop_site else None,
    )
    db_session.add(nas)
    db_session.flush()
    return nas


def _make_subscription(
    db_session,
    customer: Subscriber,
    *,
    status: SubscriptionStatus,
    ipv4_address: str | None = None,
    nas_device: NasDevice | None = None,
    login: str | None = None,
    billing_mode: BillingMode = BillingMode.postpaid,
    offer: CatalogOffer | None = None,
) -> Subscription:
    subscription = Subscription(
        subscriber_id=customer.id,
        offer_id=(offer or _make_offer(db_session)).id,
        status=status,
        billing_mode=billing_mode,
        ipv4_address=ipv4_address,
        provisioning_nas_device_id=nas_device.id if nas_device else None,
        login=login,
    )
    db_session.add(subscription)
    db_session.flush()
    return subscription


def _make_ipam_assignment(
    db_session,
    customer: Subscriber,
    subscription: Subscription,
    ip_address: str,
) -> IPAssignment:
    address = IPv4Address(address=ip_address)
    db_session.add(address)
    db_session.flush()
    assignment = IPAssignment(
        subscriber_id=customer.id,
        subscription_id=subscription.id,
        ip_version=IPVersion.ipv4,
        ipv4_address_id=address.id,
        is_active=True,
    )
    db_session.add(assignment)
    db_session.flush()
    return assignment


def _make_effective_complimentary_treatment(
    db_session,
    subscription: Subscription,
) -> SubscriptionBillingArrangement:
    now = datetime.now(UTC)
    arrangement = SubscriptionBillingArrangement(
        subscription_id=subscription.id,
        account_id=subscription.subscriber_id,
        authorized_offer_id=subscription.offer_id,
        treatment=SubscriptionBillingTreatment.complimentary,
        reason_code=BillingTreatmentReason.staff_benefit,
        reason="Approved staff service",
        starts_at=now - timedelta(days=1),
        ends_at=now + timedelta(days=30),
        approval_policy_max_days=31,
        maximum_recurring_amount=Decimal("10000.00"),
        billing_cycle=subscription.billing_cycle or BillingCycle.monthly,
        currency="NGN",
        status=BillingTreatmentStatus.active,
        approved_by="pytest",
        approved_at=now - timedelta(days=1),
        command_id=uuid.uuid4(),
        correlation_id=uuid.uuid4(),
        idempotency_key_sha256=uuid.uuid4().hex * 2,
        command_fingerprint=uuid.uuid4().hex * 2,
    )
    db_session.add(arrangement)
    db_session.flush()
    return arrangement


def test_customer_list_excludes_reseller_users(db_session):
    customer = Subscriber(
        first_name="Customer",
        last_name="User",
        email="customer-list@example.com",
        user_type=UserType.customer,
        is_active=True,
    )
    reseller = Subscriber(
        first_name="Reseller",
        last_name="User",
        email="reseller-list@example.com",
        user_type=UserType.reseller,
        is_active=True,
    )
    db_session.add_all([customer, reseller])
    db_session.commit()

    context = _build_context(
        db_session,
        search=None,
        status=None,
        customer_type=None,
        nas_id=None,
        pop_site_id=None,
        page=1,
        per_page=25,
    )

    emails = {item["email"] for item in context["customers"]}
    assert customer.email in emails
    assert reseller.email not in emails


def test_customer_search_loads_bridge_mode_ont_assignment(db_session):
    customer = _make_customer(
        db_session, f"bridge-ont-{uuid.uuid4().hex[:8]}@example.com"
    )
    ont = OntUnit(serial_number=f"ONT-{uuid.uuid4().hex}")
    db_session.add(ont)
    db_session.flush()
    db_session.add(
        OntAssignment(
            ont_unit_id=ont.id,
            subscriber_id=customer.id,
            active=True,
            wan_mode="bridge",
            ip_mode="bridge",
        )
    )
    db_session.commit()

    context = _build_context(
        db_session,
        search=customer.email,
        status=None,
        customer_type=None,
        nas_id=None,
        pop_site_id=None,
        page=1,
        per_page=25,
    )

    assert [item["email"] for item in context["customers"]] == [customer.email]
    assignment = context["customers"][0]["raw"].ont_assignments[0]
    assert assignment.wan_mode is OnuMode.bridging
    assert assignment.ip_mode is MgmtIpMode.dhcp


def test_ont_assignment_rejects_unknown_mode_values():
    with pytest.raises(ValueError, match="Invalid ONT assignment WAN mode"):
        OntAssignment(ont_unit_id=uuid.uuid4(), wan_mode="pppoe")

    with pytest.raises(ValueError, match="Invalid ONT assignment IP mode"):
        OntAssignment(ont_unit_id=uuid.uuid4(), ip_mode="bridge_mode")


def test_customer_billing_filter_uses_profiles_and_non_billable_authority(db_session):
    prepaid = _make_customer(db_session, "prepaid-filter@example.com")
    _make_subscription(
        db_session,
        prepaid,
        status=SubscriptionStatus.active,
        billing_mode=BillingMode.prepaid,
        offer=_make_offer(db_session, recurring_amount=Decimal("5000.00")),
    )

    postpaid = _make_customer(db_session, "postpaid-filter@example.com")
    _make_subscription(
        db_session,
        postpaid,
        status=SubscriptionStatus.active,
        billing_mode=BillingMode.postpaid,
        offer=_make_offer(db_session, recurring_amount=Decimal("7500.00")),
    )

    free_plan = _make_customer(db_session, "free-plan-filter@example.com")
    _make_subscription(
        db_session,
        free_plan,
        status=SubscriptionStatus.active,
        billing_mode=BillingMode.prepaid,
        offer=_make_offer(
            db_session,
            name=f"Unlimited 1.5 - Non Billing {uuid.uuid4().hex[:8]}",
            recurring_amount=Decimal("0.00"),
        ),
    )

    complimentary = _make_customer(db_session, "complimentary-filter@example.com")
    complimentary_subscription = _make_subscription(
        db_session,
        complimentary,
        status=SubscriptionStatus.active,
        billing_mode=BillingMode.postpaid,
        offer=_make_offer(db_session, recurring_amount=Decimal("10000.00")),
    )
    _make_effective_complimentary_treatment(db_session, complimentary_subscription)
    db_session.commit()

    expected = {
        "prepaid": {prepaid.email},
        "postpaid": {postpaid.email},
        "non_billable": {free_plan.email, complimentary.email},
    }
    for billing_mode, expected_emails in expected.items():
        context = _build_context(
            db_session,
            search="filter@example.com",
            status=None,
            customer_type=None,
            nas_id=None,
            pop_site_id=None,
            billing_mode=billing_mode,
            page=1,
            per_page=25,
        )

        assert {item["email"] for item in context["customers"]} == expected_emails
        assert context["billing_mode"] == billing_mode
        assert context["active_filter_count"] == 2


def test_customer_non_billable_filter_requires_every_collectible_service_to_be_free(
    db_session,
):
    mixed = _make_customer(db_session, "mixed-free-paid@example.com")
    _make_subscription(
        db_session,
        mixed,
        status=SubscriptionStatus.active,
        billing_mode=BillingMode.postpaid,
        offer=_make_offer(db_session, recurring_amount=Decimal("0.00")),
    )
    _make_subscription(
        db_session,
        mixed,
        status=SubscriptionStatus.active,
        billing_mode=BillingMode.postpaid,
        offer=_make_offer(db_session, recurring_amount=Decimal("9000.00")),
    )
    db_session.commit()

    non_billable = _build_context(
        db_session,
        search="mixed-free-paid",
        status=None,
        customer_type=None,
        nas_id=None,
        pop_site_id=None,
        billing_mode="non_billable",
        page=1,
        per_page=25,
    )
    postpaid = _build_context(
        db_session,
        search="mixed-free-paid",
        status=None,
        customer_type=None,
        nas_id=None,
        pop_site_id=None,
        billing_mode="postpaid",
        page=1,
        per_page=25,
    )

    assert non_billable["customers"] == []
    assert {item["email"] for item in postpaid["customers"]} == {mixed.email}


def test_customer_non_billable_section_includes_missing_catalog_price_for_review(
    db_session,
):
    customer = _make_customer(db_session, "missing-price-review@example.com")
    _make_subscription(
        db_session,
        customer,
        status=SubscriptionStatus.active,
        billing_mode=BillingMode.prepaid,
        offer=_make_offer(db_session, recurring_amount=None),
    )
    db_session.commit()

    context = _build_context(
        db_session,
        search="missing-price-review",
        status=None,
        customer_type=None,
        nas_id=None,
        pop_site_id=None,
        billing_mode="non_billable",
        page=1,
        per_page=25,
    )

    assert {item["email"] for item in context["customers"]} == {customer.email}
    row = context["customers"][0]
    assert row["chargeability_label"] == "Review required"
    assert "missing catalog price" in row["chargeability_detail"]


def test_customer_non_billable_section_includes_disabled_free_service(db_session):
    customer = _make_customer(db_session, "disabled-free-review@example.com")
    customer.status = SubscriberStatus.delinquent
    _make_subscription(
        db_session,
        customer,
        status=SubscriptionStatus.disabled,
        billing_mode=BillingMode.prepaid,
        offer=_make_offer(db_session, recurring_amount=Decimal("0.00")),
    )
    db_session.commit()

    context = _build_context(
        db_session,
        search="disabled-free-review",
        status=None,
        customer_type=None,
        nas_id=None,
        pop_site_id=None,
        billing_mode="non_billable",
        page=1,
        per_page=25,
    )

    assert {item["email"] for item in context["customers"]} == {customer.email}
    assert context["customers"][0]["chargeability_label"] == ("Confirmed non-billable")
    assert context["customers"][0]["status"] == SubscriberStatus.delinquent.value


def test_customer_non_billable_section_marks_paid_and_unknown_mix_for_review(
    db_session,
):
    customer = _make_customer(db_session, "mixed-paid-unknown-review@example.com")
    _make_subscription(
        db_session,
        customer,
        status=SubscriptionStatus.active,
        billing_mode=BillingMode.postpaid,
        offer=_make_offer(db_session, recurring_amount=Decimal("9000.00")),
    )
    _make_subscription(
        db_session,
        customer,
        status=SubscriptionStatus.active,
        billing_mode=BillingMode.postpaid,
        offer=_make_offer(db_session, recurring_amount=None),
    )
    db_session.commit()

    context = _build_context(
        db_session,
        search="mixed-paid-unknown-review",
        status=None,
        customer_type=None,
        nas_id=None,
        pop_site_id=None,
        billing_mode="non_billable",
        page=1,
        per_page=25,
    )

    assert {item["email"] for item in context["customers"]} == {customer.email}
    assert context["customers"][0]["chargeability_label"] == "Review required"


def test_customer_billing_filter_rejects_unsupported_value():
    try:
        build_customer_list_query(
            search=None,
            status=None,
            customer_type=None,
            nas_id=None,
            pop_site_id=None,
            billing_mode="invoice-later",
        )
    except ValueError as exc:
        assert str(exc) == "Unsupported billing_mode filter: invoice_later"
    else:
        raise AssertionError("Unsupported billing filter should fail closed")


def test_customer_list_keeps_explicitly_retained_canceled_imports(db_session):
    retained = Subscriber(
        first_name="Retained",
        last_name="Canceled",
        email="retained-canceled-list@example.com",
        status=SubscriberStatus.canceled,
        is_active=False,
        user_type=UserType.customer,
        splynx_customer_id=7301,
        metadata_={"splynx_deleted": False, "splynx_status": "blocked"},
    )
    legacy_deleted = Subscriber(
        first_name="Legacy",
        last_name="Deleted",
        email="legacy-deleted-list@example.com",
        status=SubscriberStatus.canceled,
        is_active=False,
        user_type=UserType.customer,
        splynx_customer_id=7302,
        metadata_={"splynx_status": "blocked"},
    )
    db_session.add_all([retained, legacy_deleted])
    db_session.commit()

    context = _build_context(
        db_session,
        search="canceled-list",
        status=None,
        customer_type=None,
        nas_id=None,
        pop_site_id=None,
        page=1,
        per_page=25,
    )

    emails = {item["email"] for item in context["customers"]}
    assert retained.email in emails
    assert legacy_deleted.email not in emails


def test_customer_list_projects_service_counts_without_action_ids(db_session):
    customer = _make_customer(db_session, "service-counts@example.com")
    _make_subscription(
        db_session,
        customer,
        status=SubscriptionStatus.active,
    )
    _make_subscription(
        db_session,
        customer,
        status=SubscriptionStatus.suspended,
    )
    db_session.commit()

    context = _build_context(
        db_session,
        search="service-counts",
        status=None,
        customer_type=None,
        nas_id=None,
        pop_site_id=None,
        page=1,
        per_page=25,
    )

    projected = context["customers"][0]
    assert projected["active_subscription_count"] == 1
    assert projected["suspended_subscription_count"] == 1
    assert "active_subscription_ids" not in projected
    assert "suspended_subscription_ids" not in projected


def test_customer_list_ip_search_matches_exact_current_ipv4_only(db_session):
    current = _make_customer(db_session, "current-ip@example.com")
    current_sub = _make_subscription(
        db_session,
        current,
        status=SubscriptionStatus.active,
        ipv4_address="160.119.126.18",
    )
    _make_ipam_assignment(db_session, current, current_sub, "160.119.126.18")

    suffix = _make_customer(db_session, "suffix-ip@example.com")
    _make_subscription(
        db_session,
        suffix,
        status=SubscriptionStatus.active,
        ipv4_address="160.119.126.180",
    )

    historical = _make_customer(db_session, "historical-ip@example.com")
    _make_subscription(
        db_session,
        historical,
        status=SubscriptionStatus.canceled,
        ipv4_address="160.119.126.18",
    )
    db_session.commit()

    context = _build_context(
        db_session,
        search="160.119.126.18",
        status=None,
        customer_type=None,
        nas_id=None,
        pop_site_id=None,
        page=1,
        per_page=25,
    )

    emails = {item["email"] for item in context["customers"]}
    assert emails == {"current-ip@example.com"}


def test_customer_list_display_prefers_active_ipam_then_active_subscription(
    db_session,
):
    customer = _make_customer(db_session, "display-ip@example.com")
    active_sub = _make_subscription(
        db_session,
        customer,
        status=SubscriptionStatus.active,
        ipv4_address="10.0.0.5",
    )
    _make_subscription(
        db_session,
        customer,
        status=SubscriptionStatus.canceled,
        ipv4_address="10.0.0.9",
    )
    _make_ipam_assignment(db_session, customer, active_sub, "10.0.0.7")
    db_session.commit()

    context = _build_context(
        db_session,
        search="display-ip",
        status=None,
        customer_type=None,
        nas_id=None,
        pop_site_id=None,
        page=1,
        per_page=25,
    )

    row = next(item for item in context["customers"] if item["email"] == customer.email)
    assert row["ipv4"] == "10.0.0.7"
    assert row["ipv4_label"] == "Current IPAM IPv4"


def test_customer_list_trims_search_before_text_matching(db_session):
    suffix = uuid.uuid4().hex[:8]
    customer = _make_customer(db_session, f"trim-search-{suffix}@example.com")
    customer.first_name = f"TrimName{suffix}"
    customer.phone = f"080{suffix[:8]}"
    customer.account_number = f"ACC-TRIM-{suffix}"
    pppoe_login = f"pppoe-trim-{suffix}"
    _make_subscription(
        db_session,
        customer,
        status=SubscriptionStatus.active,
        login=pppoe_login,
    )
    db_session.commit()

    search_terms = [
        customer.first_name,
        customer.email,
        customer.phone,
        customer.account_number,
        pppoe_login,
    ]
    for term in search_terms:
        context = _build_context(
            db_session,
            search=f"  {term}  ",
            status=None,
            customer_type=None,
            nas_id=None,
            pop_site_id=None,
            page=1,
            per_page=25,
        )

        emails = {item["email"] for item in context["customers"]}
        assert customer.email in emails
        assert context["search"] == term


def test_customer_list_does_not_display_placeholder_ipv4(db_session):
    customer = _make_customer(db_session, "placeholder-ip@example.com")
    _make_subscription(
        db_session,
        customer,
        status=SubscriptionStatus.active,
        ipv4_address="0.0.0.0",
    )
    db_session.commit()

    context = _build_context(
        db_session,
        search="placeholder-ip",
        status=None,
        customer_type=None,
        nas_id=None,
        pop_site_id=None,
        page=1,
        per_page=25,
    )

    row = next(item for item in context["customers"] if item["email"] == customer.email)
    assert row["ipv4"] is None
    assert row["ipv4_label"] is None


def test_customer_location_filter_uses_customer_pop_site_not_nas_pop_site(db_session):
    karu_bts = _make_pop_site(db_session, "Karu BTS")
    afr_pop = _make_pop_site(db_session, "AFR")
    afr_nas = _make_nas(db_session, "AFR Access", afr_pop)

    karu_customer = _make_customer(db_session, "karu-location@example.com")
    karu_customer.pop_site_id = karu_bts.id
    _make_subscription(
        db_session,
        karu_customer,
        status=SubscriptionStatus.active,
        nas_device=afr_nas,
    )

    afr_customer = _make_customer(db_session, "afr-location@example.com")
    afr_customer.pop_site_id = afr_pop.id
    _make_subscription(
        db_session,
        afr_customer,
        status=SubscriptionStatus.active,
        nas_device=afr_nas,
    )
    db_session.commit()

    context = _build_context(
        db_session,
        search=None,
        status=None,
        customer_type=None,
        nas_id=None,
        pop_site_id=str(karu_bts.id),
        page=1,
        per_page=25,
    )

    emails = {item["email"] for item in context["customers"]}
    assert karu_customer.email in emails
    assert afr_customer.email not in emails


def test_customer_nas_filter_still_uses_subscription_nas(db_session):
    karu_bts = _make_pop_site(db_session, "Karu BTS")
    afr_pop = _make_pop_site(db_session, "AFR")
    afr_nas = _make_nas(db_session, "AFR Access", afr_pop)

    karu_customer = _make_customer(db_session, "karu-nas@example.com")
    karu_customer.pop_site_id = karu_bts.id
    _make_subscription(
        db_session,
        karu_customer,
        status=SubscriptionStatus.active,
        nas_device=afr_nas,
    )
    db_session.commit()

    context = _build_context(
        db_session,
        search=None,
        status=None,
        customer_type=None,
        nas_id=str(afr_nas.id),
        pop_site_id=None,
        page=1,
        per_page=25,
    )

    emails = {item["email"] for item in context["customers"]}
    assert karu_customer.email in emails
    assert "nas_options" not in context
    assert "pop_site_options" not in context


def test_customer_is_visible_in_each_subscription_nas_region(db_session):
    north_nas = _make_nas(db_session, "North access")
    south_nas = _make_nas(db_session, "South access")
    north = CustomerRegion(
        name=f"North {uuid.uuid4().hex[:8]}", nas_devices=[north_nas]
    )
    south = CustomerRegion(
        name=f"South {uuid.uuid4().hex[:8]}", nas_devices=[south_nas]
    )
    customer = _make_customer(
        db_session, f"multi-region-{uuid.uuid4().hex[:8]}@example.com"
    )
    _make_subscription(
        db_session, customer, status=SubscriptionStatus.active, nas_device=north_nas
    )
    _make_subscription(
        db_session, customer, status=SubscriptionStatus.active, nas_device=south_nas
    )
    db_session.add_all([north, south])
    db_session.commit()

    common = dict(
        search=None,
        status=None,
        customer_type=None,
        nas_id=None,
        pop_site_id=None,
        page=1,
        per_page=25,
    )
    for region in (north, south):
        context = _build_context(db_session, **common, region_id=str(region.id))
        matching = next(
            item for item in context["customers"] if item["email"] == customer.email
        )
        assert {item["id"] for item in matching["regions"]} == {
            str(north.id),
            str(south.id),
        }

    unassigned = _build_context(db_session, **common, region_id="unassigned")
    assert customer.email not in {item["email"] for item in unassigned["customers"]}


def test_infrastructure_typeahead_is_bounded_and_requires_two_characters(db_session):
    for index in range(25):
        db_session.add(
            NetworkDevice(
                name=f"Karu AP {index:02d}",
                device_type=DeviceType.access_point,
                is_active=True,
            )
        )
    db_session.commit()

    assert (
        search_customer_infrastructure_options(
            db_session,
            infrastructure_type="access_point",
            query="K",
        )
        == ()
    )
    options = search_customer_infrastructure_options(
        db_session,
        infrastructure_type="access_point",
        query="Karu",
        limit=20,
    )

    assert len(options) == 20
    assert all(option.label.startswith("Karu AP") for option in options)


def test_customer_infrastructure_filter_resolves_access_point_audience(db_session):
    selected_ap = NetworkDevice(
        name="Selected AP",
        device_type=DeviceType.access_point,
        is_active=True,
    )
    other_ap = NetworkDevice(
        name="Other AP",
        device_type=DeviceType.access_point,
        is_active=True,
    )
    db_session.add_all([selected_ap, other_ap])
    db_session.flush()
    selected_customer = _make_customer(db_session, "selected-ap@example.com")
    selected_subscription = _make_subscription(
        db_session, selected_customer, status=SubscriptionStatus.active
    )
    other_customer = _make_customer(db_session, "other-ap@example.com")
    other_subscription = _make_subscription(
        db_session, other_customer, status=SubscriptionStatus.active
    )
    db_session.add_all(
        [
            CPEDevice(
                subscriber_id=selected_customer.id,
                subscription_id=selected_subscription.id,
                parent_network_device_id=selected_ap.id,
                status=DeviceStatus.active,
            ),
            CPEDevice(
                subscriber_id=other_customer.id,
                subscription_id=other_subscription.id,
                parent_network_device_id=other_ap.id,
                status=DeviceStatus.active,
            ),
        ]
    )
    db_session.commit()

    context = _build_context(
        db_session,
        search=None,
        status=None,
        customer_type=None,
        nas_id=None,
        pop_site_id=None,
        infrastructure_type="access_point",
        infrastructure_id=str(selected_ap.id),
        page=1,
        per_page=25,
    )

    assert {item["email"] for item in context["customers"]} == {
        "selected-ap@example.com"
    }
    assert context["selected_infrastructure"]["label"] == "Selected AP"


def test_customer_infrastructure_filter_resolves_olt_and_pon_port(db_session):
    olt = OLTDevice(name="Karu GPON", is_active=True)
    db_session.add(olt)
    db_session.flush()
    selected_port = PonPort(olt_id=olt.id, name="0/1/2", is_active=True)
    other_port = PonPort(olt_id=olt.id, name="0/1/3", is_active=True)
    db_session.add_all([selected_port, other_port])
    db_session.flush()

    selected_customer = _make_customer(db_session, "selected-pon@example.com")
    selected_subscription = _make_subscription(
        db_session, selected_customer, status=SubscriptionStatus.active
    )
    other_customer = _make_customer(db_session, "other-pon@example.com")
    other_subscription = _make_subscription(
        db_session, other_customer, status=SubscriptionStatus.active
    )
    selected_ont = OntUnit(
        serial_number=f"ONT-{uuid.uuid4().hex}", olt_device_id=olt.id
    )
    other_ont = OntUnit(serial_number=f"ONT-{uuid.uuid4().hex}", olt_device_id=olt.id)
    db_session.add_all([selected_ont, other_ont])
    db_session.flush()
    db_session.add_all(
        [
            OntAssignment(
                ont_unit_id=selected_ont.id,
                pon_port_id=selected_port.id,
                subscriber_id=selected_customer.id,
                subscription_id=selected_subscription.id,
                active=True,
            ),
            OntAssignment(
                ont_unit_id=other_ont.id,
                pon_port_id=other_port.id,
                subscriber_id=other_customer.id,
                subscription_id=other_subscription.id,
                active=True,
            ),
        ]
    )
    db_session.commit()

    olt_context = _build_context(
        db_session,
        search=None,
        status=None,
        customer_type=None,
        nas_id=None,
        pop_site_id=None,
        infrastructure_type="olt",
        infrastructure_id=str(olt.id),
        page=1,
        per_page=25,
    )
    port_context = _build_context(
        db_session,
        search=None,
        status=None,
        customer_type=None,
        nas_id=None,
        pop_site_id=None,
        infrastructure_type="pon_port",
        infrastructure_id=str(selected_port.id),
        page=1,
        per_page=25,
    )

    assert {item["email"] for item in olt_context["customers"]} == {
        "selected-pon@example.com",
        "other-pon@example.com",
    }
    assert {item["email"] for item in port_context["customers"]} == {
        "selected-pon@example.com"
    }


def test_customer_list_declares_search_filter_and_sort_capabilities():
    assert CUSTOMER_LIST_DEFINITION.searchable_keys == (
        "name",
        "email",
        "phone",
        "account_number",
        "pppoe_login",
        "ipv4",
    )
    assert CUSTOMER_LIST_DEFINITION.filterable_keys == (
        "customer_type",
        "billing_mode",
        "status",
        "nas_id",
        "pop_site_id",
        "infrastructure_type",
        "infrastructure_id",
        "region_id",
    )
    assert CUSTOMER_LIST_DEFINITION.sortable_keys == (
        "name",
        "status",
        "created_at",
    )


def test_customer_list_filters_before_building_page_metadata(db_session):
    token = f"PageFilter{uuid.uuid4().hex[:8]}"
    for index in range(11):
        customer = _make_customer(db_session, f"active-{index}-{token}@example.com")
        customer.first_name = token
        customer.status = SubscriberStatus.active
    for index in range(11):
        customer = _make_customer(db_session, f"suspended-{index}-{token}@example.com")
        customer.first_name = token
        customer.status = SubscriberStatus.suspended
    db_session.commit()

    context = _build_context(
        db_session,
        search=token,
        status="active",
        customer_type=None,
        nas_id=None,
        pop_site_id=None,
        sort_by="created_at",
        sort_dir="asc",
        page=2,
        per_page=10,
    )

    assert context["page_meta"].total_items == 11
    assert context["page_meta"].total_pages == 2
    assert context["page_meta"].start_item == 11
    assert len(context["customers"]) == 1
    assert context["customers"][0]["raw"].status.value == "active"
    assert context["customers"][0]["status_presentation"].model_dump(mode="json") == {
        "value": "active",
        "label": "Active",
        "tone": "positive",
        "icon": "check",
    }


def test_customer_list_uses_id_tie_breaker_across_pages(db_session):
    token = f"StableSort{uuid.uuid4().hex[:8]}"
    created_ids = []
    for index in range(12):
        customer = _make_customer(db_session, f"stable-{index}-{token}@example.com")
        customer.first_name = token
        customer.last_name = "Same"
        created_ids.append(str(customer.id))
    db_session.commit()

    common = {
        "search": token,
        "status": None,
        "customer_type": None,
        "nas_id": None,
        "pop_site_id": None,
        "sort_by": "name",
        "sort_dir": "asc",
        "per_page": 10,
    }
    first = _build_context(db_session, page=1, **common)
    second = _build_context(db_session, page=2, **common)

    projected_ids = [
        str(customer["id"]) for customer in [*first["customers"], *second["customers"]]
    ]
    assert projected_ids == sorted(created_ids)
    assert set(projected_ids[:10]).isdisjoint(projected_ids[10:])
