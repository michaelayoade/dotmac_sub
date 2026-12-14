"""Webhook endpoint filtering and counts are independent of page size."""

from uuid import uuid4

from app.models.integration_platform import IntegrationInstallation
from app.services.web_integrations_webhooks import (
    WEBHOOK_ENDPOINTS_LIST,
    build_webhooks_list_data,
)


def test_webhook_endpoints_page_and_literal_search(db_session):
    endpoints = [
        IntegrationInstallation(
            id=uuid4(),
            connector_key="webhook.http",
            connector_version="1.0.0",
            manifest_digest="1" * 64,
            name=f"Endpoint {index:02d}",
            environment="production",
            state="enabled" if index == 0 else "disabled",
        )
        for index in range(26)
    ]
    endpoints.extend(
        [
            IntegrationInstallation(
                id=uuid4(),
                connector_key="webhook.http",
                connector_version="1.0.0",
                manifest_digest="1" * 64,
                name="Literal % endpoint",
                environment="production",
                state="draft",
            ),
            IntegrationInstallation(
                id=uuid4(),
                connector_key="webhook.http",
                connector_version="1.0.0",
                manifest_digest="1" * 64,
                name="Retired endpoint",
                environment="production",
                state="retired",
            ),
            IntegrationInstallation(
                id=uuid4(),
                connector_key="other.connector",
                connector_version="1.0.0",
                manifest_digest="1" * 64,
                name="Unrelated endpoint",
                environment="production",
                state="enabled",
            ),
        ]
    )
    db_session.add_all(endpoints)
    db_session.flush()

    second = build_webhooks_list_data(
        db_session,
        list_query=WEBHOOK_ENDPOINTS_LIST.build_query(search=None, filters={}, page=2),
    )
    assert second.stats.total == 27
    assert second.stats.active == 1
    assert second.page_meta.total_items == 27
    assert second.page_meta.total_pages == 2
    assert [endpoint.name for endpoint in second.endpoints] == [
        "Endpoint 25",
        "Literal % endpoint",
    ]
    assert all(stats.subscriptions == 0 for stats in second.endpoint_stats.values())

    literal = build_webhooks_list_data(
        db_session,
        list_query=WEBHOOK_ENDPOINTS_LIST.build_query(search="%", filters={}),
    )
    assert [endpoint.name for endpoint in literal.endpoints] == ["Literal % endpoint"]

    enabled = build_webhooks_list_data(
        db_session,
        list_query=WEBHOOK_ENDPOINTS_LIST.build_query(
            search=None, filters={"state": "enabled"}
        ),
    )
    assert [endpoint.name for endpoint in enabled.endpoints] == ["Endpoint 00"]
    assert enabled.page_meta.total_items == 1
