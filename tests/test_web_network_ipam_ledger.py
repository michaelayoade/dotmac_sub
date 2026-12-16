"""IPAM ledger page-data projection tests."""

from uuid import uuid4

import pytest

from app.models.network import IpBlock, IpPool, IPVersion
from app.services import web_network_ipam_ledger as ipam_ledger


@pytest.mark.parametrize("facet", ["pools", "blocks", "ipv6_prefixes"])
def test_ipam_ledger_data_shape_per_facet(db_session, facet):
    data = ipam_ledger.ipam_ledger_data(db_session, facet)
    assert data["facet"] == facet
    assert data["facet_label"]
    assert [f["key"] for f in data["facets"]] == ["pools", "blocks", "ipv6_prefixes"]
    assert isinstance(data["columns"], list) and data["columns"]
    assert data["rows"] == []
    assert data["row_count"] == 0


def test_ipam_ledger_data_defaults_unknown_facet_to_pools(db_session):
    assert ipam_ledger.ipam_ledger_data(db_session, "bogus")["facet"] == "pools"


def test_ipam_ledger_data_default_facet_is_pools(db_session):
    assert ipam_ledger.ipam_ledger_data(db_session)["facet"] == "pools"


def test_ipam_ledger_blocks_search_and_page_without_500_row_cutoff(db_session):
    marker = uuid4().hex[:8]
    pool = IpPool(
        name=f"Page pool {marker}", ip_version=IPVersion.ipv4, cidr="198.51.100.0/24"
    )
    db_session.add(pool)
    db_session.flush()
    db_session.add_all(
        IpBlock(pool_id=pool.id, cidr=f"198.51.{index + 100}.0/24")
        for index in range(27)
    )
    db_session.add(IpBlock(pool_id=pool.id, cidr="198.51.200.0/24", is_active=False))
    db_session.commit()

    query = ipam_ledger.IPAM_LEDGER_LIST.build_query(
        search=marker,
        filters={"facet": "blocks", "status": "active"},
        page=2,
        per_page=25,
    )
    data = ipam_ledger.ipam_ledger_data(db_session, list_query=query)

    assert data["row_count"] == 27
    assert data["page_meta"].page == 2
    assert [row["cidr"] for row in data["rows"]] == [
        "198.51.125.0/24",
        "198.51.126.0/24",
    ]
