"""The collection-account table counts and pages its owner query."""

from uuid import uuid4

from app.models.billing import CollectionAccount, CollectionAccountType
from app.services import web_billing_collection_accounts


def test_collection_account_page_and_inactive_scope(db_session):
    marker = uuid4().hex[:8]
    db_session.add_all(
        CollectionAccount(
            name=f"{marker} bank {index:02d}",
            account_type=CollectionAccountType.bank,
            currency="NGN",
            is_active=True,
        )
        for index in range(26)
    )
    db_session.add(
        CollectionAccount(
            name=f"{marker} bank inactive",
            account_type=CollectionAccountType.bank,
            currency="NGN",
            is_active=False,
        )
    )
    db_session.flush()

    active_query = web_billing_collection_accounts.COLLECTION_ACCOUNTS_LIST.build_query(
        search=marker,
        filters={"account_type": "bank"},
        page=2,
    )
    active = web_billing_collection_accounts.list_data(
        db_session, show_inactive=False, list_query=active_query
    )
    assert active["page_meta"].total_items == 26
    assert len(active["accounts"]) == 1

    all_query = web_billing_collection_accounts.COLLECTION_ACCOUNTS_LIST.build_query(
        search=marker,
        filters={"account_type": "bank", "show_inactive": "true"},
        page=2,
    )
    all_accounts = web_billing_collection_accounts.list_data(
        db_session, show_inactive=True, list_query=all_query
    )
    assert all_accounts["page_meta"].total_items == 27
    assert len(all_accounts["accounts"]) == 2
