"""Expand and backfill OpenVPN clients, preserving the JSON source as frozen evidence."""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "721_openvpn_client_store"
down_revision = "720_tr069_cpe_server_link_serial_page_index"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("SET LOCAL statement_timeout = '60s'")
    # Serialize the old collection during backfill and freeze it before releasing
    # the migration transaction. Ambiguous scoped copies are never guessed at.
    op.execute("LOCK TABLE domain_settings IN SHARE ROW EXCLUSIVE MODE")
    op.create_table(
        "openvpn_clients",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("name", sa.Text()),
        sa.Column("client_ip", sa.Text()),
        sa.Column(
            "is_connected", sa.Boolean(), nullable=False, server_default=sa.false()
        ),
        sa.Column("connected_since", sa.Text()),
        sa.Column("last_seen_at", sa.Text()),
        sa.Column("created_at", sa.Text()),
        sa.Column("rx_bytes", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("tx_bytes", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("latency_ms", sa.Float()),
        sa.Column("config_content", sa.Text()),
        sa.Column("creator_principal_id", postgresql.UUID(as_uuid=True)),
        sa.Column("request_fingerprint", sa.String(64)),
        sa.Column("legacy_source_id", postgresql.UUID(as_uuid=True)),
        sa.Column("legacy_ordinal", sa.Integer()),
        sa.Column("legacy_payload", sa.JSON()),
        sa.Column("backfill_fingerprint", sa.String(32)),
        sa.UniqueConstraint(
            "legacy_source_id", "legacy_ordinal", name="uq_openvpn_legacy_position"
        ),
    )
    op.create_table(
        "openvpn_allocation_lock",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("migrated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.execute(
        "INSERT INTO openvpn_allocation_lock (id, migrated_at) VALUES (1, now())"
    )
    op.execute("""
    DO $$
    DECLARE source record; payload jsonb;
    BEGIN
      IF (SELECT count(*) FROM domain_settings WHERE domain='network' AND key='openvpn_clients') > 1 THEN
        RAISE EXCEPTION 'Ambiguous OpenVPN source settings; reconcile before migration';
      END IF;
      FOR source IN SELECT id,value_json,value_text FROM domain_settings
          WHERE domain='network' AND key='openvpn_clients' LOOP
        payload := COALESCE(source.value_json::jsonb, NULLIF(source.value_text,'')::jsonb);
        IF payload IS NULL OR jsonb_typeof(payload) <> 'array' THEN
          RAISE EXCEPTION 'OpenVPN source must be a JSON array';
        END IF;
        IF EXISTS (SELECT 1 FROM jsonb_array_elements(payload) j WHERE jsonb_typeof(j) <> 'object') THEN
          RAISE EXCEPTION 'OpenVPN source contains a non-object client';
        END IF;
        INSERT INTO openvpn_clients
          (id,name,client_ip,is_connected,connected_since,last_seen_at,created_at,
           rx_bytes,tx_bytes,latency_ms,config_content,legacy_source_id,legacy_ordinal,legacy_payload)
        SELECT COALESCE(NULLIF(j->>'id','')::uuid, md5(source.id::text || ':' || position::text)::uuid),
          j->>'name', j->>'client_ip',
          COALESCE(j->'is_connected' NOT IN ('null'::jsonb,'false'::jsonb,'0'::jsonb,
                                           '\"\"'::jsonb,'[]'::jsonb,'{}'::jsonb),false),
          j->>'connected_since',j->>'last_seen_at',j->>'created_at',
          COALESCE((j->>'rx_bytes')::bigint,0),COALESCE((j->>'tx_bytes')::bigint,0),
          (j->>'latency_ms')::double precision,j->>'config_content',source.id,position,j::json
        FROM jsonb_array_elements(payload) WITH ORDINALITY AS entries(j,position);
        IF (SELECT count(*) FROM openvpn_clients WHERE legacy_source_id=source.id) <> jsonb_array_length(payload) THEN
          RAISE EXCEPTION 'OpenVPN backfill count mismatch';
        END IF;
      END LOOP;
    END $$;
    """)
    op.execute(
        "UPDATE openvpn_clients c SET backfill_fingerprint=md5((to_jsonb(c)-'backfill_fingerprint')::text)"
    )
    op.create_index(
        "ix_openvpn_clients_created_id", "openvpn_clients", ["created_at", "id"]
    )
    op.create_index(
        "ix_openvpn_clients_status_created_id",
        "openvpn_clients",
        ["is_connected", "created_at", "id"],
    )
    op.create_index("ix_openvpn_clients_ip", "openvpn_clients", ["client_ip"])
    # The retained JSON is audit/recovery evidence, not a fallback or a writer.
    op.execute("""
    CREATE FUNCTION refuse_legacy_openvpn_clients() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
      IF (TG_OP <> 'INSERT' AND OLD.domain='network' AND OLD.key='openvpn_clients')
         OR (TG_OP <> 'DELETE' AND NEW.domain='network' AND NEW.key='openvpn_clients') THEN
        RAISE EXCEPTION 'OpenVPN clients are owned by vpn.openvpn_clients; legacy JSON is frozen';
      END IF;
      IF TG_OP='DELETE' THEN RETURN OLD; END IF;
      RETURN NEW;
    END $$;
    CREATE TRIGGER freeze_legacy_openvpn_clients BEFORE INSERT OR UPDATE OR DELETE ON domain_settings
    FOR EACH ROW EXECUTE FUNCTION refuse_legacy_openvpn_clients();
    """)


def downgrade() -> None:
    op.execute("LOCK TABLE openvpn_clients IN ACCESS EXCLUSIVE MODE")
    changed = op.get_bind().scalar(
        sa.text("""
        SELECT EXISTS (SELECT 1 FROM openvpn_clients c
          WHERE legacy_source_id IS NULL OR backfill_fingerprint IS NULL
             OR backfill_fingerprint <> md5((to_jsonb(c)-'backfill_fingerprint')::text))
    """)
    )
    if changed:
        raise RuntimeError(
            "OpenVPN clients changed after cutover; use forward recovery in OPENVPN_CLIENT_STORAGE.md"
        )
    # No admitted/changed client can be lost: the original source remains intact.
    op.execute("DROP TRIGGER freeze_legacy_openvpn_clients ON domain_settings")
    op.execute("DROP FUNCTION refuse_legacy_openvpn_clients()")
    op.drop_table("openvpn_allocation_lock")
    op.drop_table("openvpn_clients")
