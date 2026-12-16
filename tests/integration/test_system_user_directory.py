"""Mixed-source user paging on the actual PostgreSQL migration chain."""

from sqlalchemy.orm import Session

from app.models.subscriber import Subscriber
from tests.test_system_user_directory import assert_directory_page_contract


def test_migrated_mixed_directory_page(
    db_session: Session, subscriber: Subscriber
) -> None:
    assert db_session.get_bind().dialect.name == "postgresql"
    assert subscriber.reseller_id is not None
    assert_directory_page_contract(db=db_session, reseller_id=subscriber.reseller_id)
