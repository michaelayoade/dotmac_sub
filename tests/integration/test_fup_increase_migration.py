"""Exercise the FUP increase expansion on the real PostgreSQL predecessor."""

from pathlib import Path

import psycopg
from alembic.config import Config
from sqlalchemy.engine import URL

from alembic import command

ROOT = Path(__file__).resolve().parents[2]


def test_fup_increase_migration_preserves_actions_and_restoration_links(
    fresh_migration_database: URL,
) -> None:
    dsn = fresh_migration_database.set(drivername="postgresql").render_as_string(
        hide_password=False
    )
    config = Config(str(ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(ROOT / "alembic"))
    command.upgrade(config, "716_fup_increase_speed")
    _assert_schema(dsn)

    # The fresh chain starts from current metadata. Remove the expansion
    # before repeating the upgrade from an existing pre-increase schema.
    command.downgrade(config, "715_bulk_history_query_indexes")
    with psycopg.connect(dsn) as db:
        assert (
            db.execute(
                """SELECT column_name FROM information_schema.columns
               WHERE table_schema='public' AND
               ((table_name='fup_rules' AND column_name='speed_increase_percent')
               OR (table_name='fup_states' AND column_name LIKE 'boost_%'))"""
            ).fetchall()
            == []
        )
    command.upgrade(config, "716_fup_increase_speed")
    _assert_schema(dsn)


def _assert_schema(dsn: str) -> None:
    with psycopg.connect(dsn) as db:
        assert db.execute(
            "SELECT unnest(enum_range(NULL::fupaction))::text"
        ).fetchall() == [
            ("reduce_speed",),
            ("block",),
            ("notify",),
            ("increase_speed",),
        ]
        assert set(
            db.execute(
                """
                SELECT table_name, column_name, udt_name
                FROM information_schema.columns
                WHERE table_schema='public' AND is_nullable='YES'
                  AND ((table_name='fup_rules' AND column_name='speed_increase_percent')
                    OR (table_name='fup_states' AND column_name LIKE 'boost_%'))
                """
            ).fetchall()
        ) == {
            ("fup_rules", "speed_increase_percent", "float8"),
            ("fup_states", "boost_rule_id", "uuid"),
            ("fup_states", "boost_percent", "float8"),
            ("fup_states", "boost_direction", "fupdirection"),
            ("fup_states", "boost_until", "timestamptz"),
        }
        assert db.execute(
            """
            SELECT a.attname FROM pg_constraint c
            JOIN pg_attribute a ON a.attrelid=c.conrelid AND a.attnum=ANY(c.conkey)
            WHERE c.conrelid='fup_states'::regclass AND c.confrelid='fup_rules'::regclass
              AND c.confdeltype='n' AND c.convalidated
            ORDER BY a.attname
            """
        ).fetchall() == [("active_rule_id",), ("boost_rule_id",)]
