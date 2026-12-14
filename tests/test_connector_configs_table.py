"""Connector configuration totals and search cover the whole registry."""

from app.models.connector import ConnectorConfig
from app.services.web_integrations import (
    CONNECTOR_CONFIGS_LIST,
    build_connectors_list_data,
)


def test_connector_config_page_and_literal_search(db_session):
    db_session.add_all(
        [ConnectorConfig(name=f"Connector {index:02d}") for index in range(26)]
        + [ConnectorConfig(name="Literal % connector")]
    )
    db_session.flush()

    second = build_connectors_list_data(
        db_session,
        list_query=CONNECTOR_CONFIGS_LIST.build_query(search=None, filters={}, page=2),
    )
    assert second["page_meta"].total_items == 27
    assert second["page_meta"].total_pages == 2
    assert [connector.name for connector in second["connectors"]] == [
        "Connector 25",
        "Literal % connector",
    ]
    assert second["stats"]["total"] == 27

    literal = build_connectors_list_data(
        db_session,
        list_query=CONNECTOR_CONFIGS_LIST.build_query(search="%", filters={}),
    )
    assert [connector.name for connector in literal["connectors"]] == [
        "Literal % connector"
    ]
