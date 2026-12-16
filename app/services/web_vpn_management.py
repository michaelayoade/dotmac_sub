"""Unified VPN management helpers for WireGuard + OpenVPN admin workflows."""

from __future__ import annotations

import json
import logging
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any, cast

from sqlalchemy.orm import Session

from app.models.subscription_engine import SettingValueType
from app.models.wireguard import WireGuardPeerStatus, WireGuardServer
from app.schemas.settings import DomainSettingUpdate
from app.schemas.wireguard import WireGuardPeerCreate
from app.services import domain_settings as domain_settings_service
from app.services import job_log_store
from app.services import openvpn_clients as openvpn_owner
from app.services import wireguard as wg_service
from app.services.audit_helpers import log_audit_event
from app.services.db_session_adapter import db_session_adapter
from app.services.domain_errors import DomainError
from app.services.openvpn_contracts import (
    OPENVPN_CLIENTS_LIST,
    CreateOpenVPNClient,
    OpenVPNClientsQuery,
)
from app.services.openvpn_key_material import (  # noqa: F401 - compatibility for existing crypto tests
    _build_openvpn_client_config,
    _generate_openvpn_key_material,
)
from app.services.wireguard_system import WireGuardSystemService

logger = logging.getLogger(__name__)

OPENVPN_SERVER_CONFIG_KEY = "openvpn_server_config"
VPN_CONTROL_JOBS_KEY = "vpn_control_jobs_log"
VPN_HEALTH_ALERTS_KEY = "vpn_tunnel_alerts_log"
VPN_HEALTH_SCAN_KEY = "vpn_last_health_scan_at"


def _now() -> datetime:
    return datetime.now(UTC)


def _now_iso() -> str:
    return _now().isoformat()


def _network_setting_json(db: Session, key: str, default: Any) -> Any:
    try:
        setting = domain_settings_service.network_settings.get_by_key(db, key)
    except Exception:
        return default
    if isinstance(setting.value_json, (dict, list)):
        return setting.value_json
    if isinstance(setting.value_text, str) and setting.value_text.strip():
        try:
            return json.loads(setting.value_text)
        except json.JSONDecodeError:
            return default
    return default


def _upsert_network_json(
    db: Session, key: str, value: dict[str, Any] | list[dict[str, Any]]
) -> None:
    domain_settings_service.network_settings.upsert_by_key(
        db,
        key,
        DomainSettingUpdate(
            value_type=SettingValueType.json,
            value_json=value,
            value_text=None,
            is_secret=False,
            is_active=True,
        ),
    )


def get_openvpn_server_config(db: Session) -> dict[str, Any]:
    config = _network_setting_json(db, OPENVPN_SERVER_CONFIG_KEY, {})
    if not isinstance(config, dict):
        config = {}
    return {
        "remote_host": config.get("remote_host") or "vpn.example.com",
        "remote_port": int(config.get("remote_port") or 1194),
        "proto": config.get("proto") or "udp",
        "server_subnet": config.get("server_subnet") or "10.8.0.0/24",
        "server_config": config.get("server_config")
        or "port 1194\nproto udp\ndev tun\nserver 10.8.0.0 255.255.255.0\nkeepalive 10 120\npersist-key\npersist-tun",
        "updated_at": config.get("updated_at"),
    }


def build_unified_dashboard_data(
    db: Session,
    server_id: str | None = None,
    *,
    protocol: str = "wireguard",
    peer_search: str | None = None,
    peer_status: str | None = None,
    peer_sort: str | None = None,
    peer_dir: str | None = None,
    peer_page: int = 1,
    peer_per_page: int = 25,
) -> dict[str, Any]:
    from app.services import web_vpn_servers as web_vpn_servers_service

    wg_data = web_vpn_servers_service.build_dashboard_data(
        db,
        server_id=server_id,
        protocol=protocol,
        search=peer_search if protocol == "wireguard" else None,
        status=peer_status if protocol == "wireguard" else None,
        sort_by=peer_sort if protocol == "wireguard" else None,
        sort_dir=peer_dir if protocol == "wireguard" else None,
        page=peer_page if protocol == "wireguard" else 1,
        per_page=peer_per_page if protocol == "wireguard" else 25,
    )
    selected_server = cast(WireGuardServer | None, wg_data["server"])
    openvpn_query = OPENVPN_CLIENTS_LIST.build_query(
        search=peer_search if protocol == "openvpn" else None,
        filters={
            "status": peer_status if protocol == "openvpn" else None,
            "server_id": str(selected_server.id)
            if selected_server is not None
            else None,
            "protocol": protocol,
        },
        sort_by=peer_sort if protocol == "openvpn" else None,
        sort_dir=peer_dir if protocol == "openvpn" else None,
        page=peer_page if protocol == "openvpn" else 1,
        per_page=peer_per_page if protocol == "openvpn" else 25,
    )
    openvpn_page = openvpn_owner.page(
        db=db, query=OpenVPNClientsQuery(list_query=openvpn_query)
    )
    openvpn_active = openvpn_page.totals.connected
    active_count = int(wg_data["peer_connected"]) + openvpn_active
    connection_total = int(wg_data["peer_total"]) + openvpn_page.totals.total
    alerts = list_vpn_alerts(db, limit=20)

    return {
        "wireguard": wg_data,
        "openvpn_clients": openvpn_page.rows,
        "openvpn_list_query": openvpn_page.list_query,
        "openvpn_page_meta": openvpn_page.page_meta,
        "openvpn_config": get_openvpn_server_config(db),
        "summary": {
            "total": connection_total,
            "active": active_count,
            "down": max(0, connection_total - active_count),
            "wireguard": wg_data["peer_total"],
            "openvpn": openvpn_page.totals.total,
        },
        "alerts": alerts,
    }


def normalize_protocol(protocol: str | None) -> str:
    protocol_name = (protocol or "wireguard").strip().lower()
    return protocol_name if protocol_name in {"wireguard", "openvpn"} else "wireguard"


def build_dashboard_context(
    db: Session,
    *,
    server_id: str | None,
    protocol: str | None,
    control_job_id: str | None,
    success_message: str | None,
    peer_search: str | None = None,
    peer_status: str | None = None,
    peer_sort: str | None = None,
    peer_dir: str | None = None,
    peer_page: int = 1,
    peer_per_page: int = 25,
) -> dict[str, Any]:
    data = build_unified_dashboard_data(
        db,
        server_id=server_id,
        protocol=normalize_protocol(protocol),
        peer_search=peer_search,
        peer_status=peer_status,
        peer_sort=peer_sort,
        peer_dir=peer_dir,
        peer_page=peer_page,
        peer_per_page=peer_per_page,
    )
    return {
        "protocol": normalize_protocol(protocol),
        "server": data["wireguard"]["server"],
        "servers": data["wireguard"]["servers_with_counts"],
        "needs_setup": data["wireguard"]["needs_setup"],
        "peers": data["wireguard"]["peers_read"],
        "peer_list_query": data["wireguard"]["peer_list_query"],
        "peer_page_meta": data["wireguard"]["peer_page_meta"],
        "peer_status": peer_status or "",
        "interface_status": data["wireguard"]["interface_status"],
        "openvpn_clients": data["openvpn_clients"],
        "openvpn_list_query": data["openvpn_list_query"],
        "openvpn_page_meta": data["openvpn_page_meta"],
        "openvpn_config": data["openvpn_config"],
        "vpn_summary": data["summary"],
        "vpn_alerts": data["alerts"],
        "control_job_id": control_job_id,
        "success_message": success_message,
    }


def build_client_wizard_context(
    db: Session,
    *,
    protocol: str | None,
    server_id: str | None,
    errors: list[str] | None = None,
    result: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "protocol": normalize_protocol(protocol),
        "servers": wg_service.wg_servers.list(db, limit=100),
        "command_id": str(uuid.uuid4()),
        "selected_server_id": server_id or "",
        "errors": errors or [],
        "result": result,
        "openvpn_config": get_openvpn_server_config(db),
    }


def submit_client_wizard_context(
    db: Session,
    *,
    protocol: str | None,
    name: str,
    server_id: str | None,
    peer_address: str | None,
    remote_host: str | None,
    remote_port: int | None,
    actor_id: str | None,
    request,
    openvpn_command: CreateOpenVPNClient | None = None,
) -> dict[str, Any]:
    selected_protocol = normalize_protocol(protocol)
    errors: list[str] = []
    result = None
    try:
        if selected_protocol == "openvpn":
            if openvpn_command is None:
                raise ValueError(
                    "An authenticated OpenVPN admission command is required"
                )
            with db_session_adapter.owner_command_session() as command_db:
                admitted = openvpn_owner.create(db=command_db, command=openvpn_command)
            result = {
                "protocol": "openvpn",
                "client_id": str(admitted.client_id),
                "name": admitted.name,
                "filename": admitted.filename,
                "config_content": admitted.config_content,
            }
        else:
            result = create_vpn_client(
                db,
                protocol=selected_protocol,
                name=name.strip(),
                server_id=server_id,
                peer_address=(peer_address or "").strip() or None,
                remote_host=(remote_host or "").strip() or None,
                remote_port=remote_port,
                actor_id=actor_id,
                request=request,
            )
    except DomainError as exc:
        errors.append(exc.message)
    except Exception as exc:
        if selected_protocol == "openvpn":
            logger.warning(
                "openvpn_admission_failed", extra={"error_type": type(exc).__name__}
            )
            errors.append(
                "Unable to create the OpenVPN client. Review the request and retry."
            )
        else:
            errors.append(str(exc))

    return build_client_wizard_context(
        db,
        protocol=selected_protocol,
        server_id=server_id,
        errors=errors,
        result=result,
    )


def _job_entries(db: Session) -> list[dict[str, Any]]:
    return job_log_store.read_json_list(
        db, domain_settings_service.network_settings, VPN_CONTROL_JOBS_KEY
    )


def _save_jobs(db: Session, entries: list[dict[str, Any]]) -> None:
    job_log_store.save_json_list(
        db,
        domain_settings_service.network_settings,
        VPN_CONTROL_JOBS_KEY,
        entries,
        limit=100,
        is_secret=False,
        is_active=True,
    )


def upsert_control_job(db: Session, payload: dict[str, Any]) -> dict[str, Any]:
    entries, merged = job_log_store.upsert_job(_job_entries(db), payload)
    _save_jobs(db, entries)
    return merged


def get_control_job(db: Session, job_id: str) -> dict[str, Any] | None:
    return job_log_store.get_job(_job_entries(db), job_id)


def queue_control_job(
    db: Session,
    *,
    protocol: str,
    action: str,
    server_id: str | None,
    actor_id: str | None,
) -> dict[str, Any]:
    protocol_name = (protocol or "").strip().lower()
    action_name = (action or "").strip().lower()
    if protocol_name not in {"wireguard", "openvpn"}:
        raise ValueError("Unsupported VPN protocol")
    if action_name not in {"restart", "status", "config"}:
        raise ValueError("Unsupported VPN action")

    job_id = str(uuid.uuid4())
    return upsert_control_job(
        db,
        {
            "job_id": job_id,
            "protocol": protocol_name,
            "action": action_name,
            "server_id": server_id,
            "status": "queued",
            "queued_at": _now_iso(),
            "started_at": None,
            "completed_at": None,
            "result": None,
            "error": None,
            "actor_id": actor_id,
        },
    )


def execute_control_job(db: Session, *, job_id: str) -> dict[str, Any]:
    job = get_control_job(db, job_id)
    if not job:
        raise ValueError("VPN control job not found")

    job = upsert_control_job(
        db, {**job, "status": "running", "started_at": _now_iso(), "error": None}
    )
    protocol = str(job.get("protocol") or "")
    action = str(job.get("action") or "")

    try:
        result: dict[str, Any]
        if protocol == "wireguard":
            server_id = str(job.get("server_id") or "").strip()
            if not server_id:
                servers = wg_service.wg_servers.list(db, limit=1)
                if not servers:
                    raise ValueError("No WireGuard server configured")
                server_id = str(servers[0].id)
            server = wg_service.wg_servers.get(db, server_id)

            if action == "restart":
                down_ok, down_msg = WireGuardSystemService.undeploy_server(
                    db, server.id
                )
                up_ok, up_msg = WireGuardSystemService.deploy_server(db, server.id)
                result = {
                    "server": server.name,
                    "down_ok": down_ok,
                    "down_message": down_msg,
                    "up_ok": up_ok,
                    "up_message": up_msg,
                }
            elif action == "status":
                result = WireGuardSystemService.get_interface_status(
                    server.interface_name
                )
            elif action == "config":
                result = {
                    "server": server.name,
                    "interface": server.interface_name,
                    "config": WireGuardSystemService.generate_config(db, server.id),
                }
            else:
                raise ValueError("Unsupported WireGuard action")
        else:
            openvpn_config = get_openvpn_server_config(db)
            if action == "restart":
                openvpn_config["updated_at"] = _now_iso()
                _upsert_network_json(db, OPENVPN_SERVER_CONFIG_KEY, openvpn_config)
                result = {
                    "message": "OpenVPN service restart requested",
                    "updated_at": openvpn_config["updated_at"],
                }
            elif action == "status":
                summary = openvpn_owner.totals(db=db)
                result = {
                    "clients_total": summary.total,
                    "clients_connected": summary.connected,
                    "remote_host": openvpn_config["remote_host"],
                    "remote_port": openvpn_config["remote_port"],
                }
            elif action == "config":
                result = {
                    "remote_host": openvpn_config["remote_host"],
                    "remote_port": openvpn_config["remote_port"],
                    "proto": openvpn_config["proto"],
                    "config": openvpn_config["server_config"],
                }
            else:
                raise ValueError("Unsupported OpenVPN action")

        return upsert_control_job(
            db,
            {
                **job,
                "status": "completed",
                "completed_at": _now_iso(),
                "result": result,
                "error": None,
            },
        )
    except Exception as exc:
        return upsert_control_job(
            db,
            {
                **job,
                "status": "failed",
                "completed_at": _now_iso(),
                "result": None,
                "error": str(exc),
            },
        )


def create_vpn_client(
    db: Session,
    *,
    protocol: str,
    name: str,
    server_id: str | None,
    peer_address: str | None,
    remote_host: str | None,
    remote_port: int | None,
    actor_id: str | None,
    request,
) -> dict[str, Any]:
    protocol_name = (protocol or "wireguard").strip().lower()
    if protocol_name == "wireguard":
        if not server_id:
            raise ValueError("WireGuard server is required")
        created = wg_service.wg_peers.create(
            db,
            payload=WireGuardPeerCreate(
                server_id=uuid.UUID(str(server_id)),
                name=name,
                description="Created from VPN client wizard",
                peer_address=peer_address or None,
                use_preshared_key=True,
                metadata_={"source": "vpn_client_wizard"},
            ),
        )
        config = wg_service.wg_peers.generate_peer_config(db, created.id)
        result = {
            "protocol": "wireguard",
            "client_id": str(created.id),
            "name": created.name,
            "filename": config.filename,
            "config_content": config.config_content,
        }
    else:
        raise ValueError("Unsupported VPN protocol")

    log_audit_event(
        db=db,
        request=request,
        action="create",
        entity_type="vpn_client",
        entity_id=result["client_id"],
        actor_id=actor_id,
        metadata={"protocol": result["protocol"], "name": result["name"]},
    )
    return result


def list_vpn_alerts(db: Session, *, limit: int = 50) -> list[dict[str, Any]]:
    alerts = _network_setting_json(db, VPN_HEALTH_ALERTS_KEY, [])
    if not isinstance(alerts, list):
        return []
    return [item for item in alerts if isinstance(item, dict)][: max(1, limit)]


def run_health_scan(db: Session) -> dict[str, Any]:
    now = _now()
    threshold = now - timedelta(minutes=15)
    alerts = list_vpn_alerts(db, limit=200)

    active_wg_peers = wg_service.wg_peers.list(
        db, status=WireGuardPeerStatus.active, limit=2000
    )
    new_alerts: list[dict[str, Any]] = []

    for peer in active_wg_peers:
        if not peer.last_handshake_at or peer.last_handshake_at < threshold:
            new_alerts.append(
                {
                    "id": str(uuid.uuid4()),
                    "protocol": "wireguard",
                    "tunnel": peer.name,
                    "severity": "warning",
                    "message": f"WireGuard tunnel '{peer.name}' has no recent handshake",
                    "created_at": _now_iso(),
                }
            )

    for client in openvpn_owner.disconnected(db=db, before=threshold):
        new_alerts.append(
            {
                "id": str(uuid.uuid4()),
                "protocol": "openvpn",
                "tunnel": client.name or "OpenVPN Client",
                "severity": "warning",
                "message": f"OpenVPN tunnel '{client.name or 'Client'}' is down",
                "created_at": _now_iso(),
            }
        )

    if new_alerts:
        merged = new_alerts + alerts
        _upsert_network_json(db, VPN_HEALTH_ALERTS_KEY, merged[:200])

    domain_settings_service.network_settings.upsert_by_key(
        db,
        VPN_HEALTH_SCAN_KEY,
        DomainSettingUpdate(
            value_type=SettingValueType.string,
            value_text=_now_iso(),
            value_json=None,
            is_secret=False,
            is_active=True,
        ),
    )

    return {
        "scanned": len(active_wg_peers) + openvpn_owner.totals(db=db).total,
        "alerts_added": len(new_alerts),
    }


def should_schedule_health_scan(db: Session, *, every_minutes: int = 5) -> bool:
    try:
        setting = domain_settings_service.network_settings.get_by_key(
            db, VPN_HEALTH_SCAN_KEY
        )
    except Exception:
        return True
    if not setting.value_text:
        return True
    try:
        last = datetime.fromisoformat(setting.value_text)
    except ValueError:
        return True
    return (_now() - last) >= timedelta(minutes=max(1, every_minutes))
