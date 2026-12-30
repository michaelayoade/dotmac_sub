"""Enforcement helpers for sessions, throttling, and blocking."""

from __future__ import annotations

import logging
import re
import threading
import time
from collections.abc import Set as AbstractSet
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from ipaddress import IPv4Address
from typing import Any
from uuid import UUID

from fastapi import HTTPException
from pyrad.client import Client, Timeout
from pyrad.dictionary import Dictionary
from pyrad.packet import CoARequest, DisconnectACK, DisconnectNAK, DisconnectRequest
from sqlalchemy import Engine, Table, or_
from sqlalchemy.orm import Session

from app.logging import sanitize_exception
from app.models.catalog import (
    AccessCredential,
    NasDevice,
    NasVendor,
    RadiusProfile,
    Subscription,
    SubscriptionStatus,
)
from app.models.domain_settings import SettingDomain
from app.models.enforcement_application import (
    EnforcementEffect,
    EnforcementFailureClass,
    EnforcementOutcomeValue,
    EnforcementPath,
)
from app.models.radius import RadiusClient
from app.models.usage import AccountingStatus, RadiusAccountingSession
from app.services import access_rate_profile, control_registry, settings_spec
from app.services.common import coerce_uuid
from app.services.credential_crypto import decrypt_credential, non_reference_or_none
from app.services.domain_errors import DomainError
from app.services.enforcement_evidence import (
    EnforcementOutcome,
)
from app.services.enforcement_evidence import (
    record_enforcement_application as _record_enforcement_application,
)
from app.services.nas import DeviceProvisioner
from app.services.outbound_effects import Effect, require
from app.services.radius_address_lists import suspended_address_list
from app.services.router_health import coa_evidence as _coa_evidence
from app.services.router_health.contracts import CoaKind

logger = logging.getLogger(__name__)


_SSH_NOT_CONFIGURED_DETAILS = frozenset(
    {"Device has no SSH credentials", "Device has no management IP"}
)


def _is_ssh_not_configured(exc: BaseException) -> bool:
    """True when ``DeviceProvisioner.ssh_session`` refused for missing config.

    Matches the exact pre-connection refusals raised in
    ``app/services/nas/provisioner.py`` (``HTTPException(400, ...)``), so a
    real SSH transport failure is never mistaken for "not configured".
    """
    return (
        isinstance(exc, HTTPException)
        and exc.status_code == 400
        and exc.detail in _SSH_NOT_CONFIGURED_DETAILS
    )


_TERMINAL_SESSION_SETTLE_TIMEOUT_SECONDS = 15.0
_TERMINAL_SESSION_POLL_INTERVAL_SECONDS = 0.5

# Characters that could break RouterOS CLI quoting or inject commands
_ROUTEROS_UNSAFE_RE = re.compile(r'[";\\{}\n\r]')


class CoADisconnectDisposition(StrEnum):
    """Transport-neutral evidence from one RADIUS Disconnect request."""

    disconnected = "disconnected"
    session_not_found = "session_not_found"
    disabled = "disabled"
    temporarily_suppressed = "temporarily_suppressed"
    missing_nas_host = "missing_nas_host"
    missing_dictionary = "missing_dictionary"
    invalid_dictionary = "invalid_dictionary"
    missing_secret = "missing_secret"
    rejected = "rejected"
    timeout = "timeout"
    transport_error = "transport_error"
    unexpected_response = "unexpected_response"


@dataclass(frozen=True)
class CoADisconnectOutcome:
    disposition: CoADisconnectDisposition

    @property
    def disconnected(self) -> bool:
        return self.disposition is CoADisconnectDisposition.disconnected

    @property
    def session_absent(self) -> bool:
        return self.disposition is CoADisconnectDisposition.session_not_found

    @property
    def terminal(self) -> bool:
        return self.disconnected or self.session_absent


class SessionDisconnectReason(StrEnum):
    """Stable reasons accepted by the typed session-enforcement boundary."""

    ip_assignment_served_projection_repaired = (
        "ip_assignment_served_projection_repaired"
    )


@dataclass(frozen=True, slots=True)
class ConfirmedSessionDisconnectCommand:
    """Disconnect only sessions on one reviewed old service address."""

    subscription_id: UUID
    framed_ipv4_address: IPv4Address
    reason: SessionDisconnectReason


@dataclass(frozen=True, slots=True)
class ConfirmedSessionDisconnectOutcome:
    """Terminal result after authoritative radacct convergence."""

    subscription_id: UUID
    framed_ipv4_address: IPv4Address
    disconnect_count: int


class SessionEnforcementError(DomainError):
    """Fail-closed session command or authoritative-observation failure."""


class UnsupportedSessionRouter(SessionEnforcementError):
    """An identified router does not support this rate-only update."""

    def __init__(self) -> None:
        super().__init__(
            code="access.session_enforcement.unsupported_session_router",
            message="Live rate updates require a MikroTik router.",
            retryable=False,
        )


def _disconnect_error_cause(response: object) -> int | None:
    """Return RFC 5176 Error-Cause without exposing response payloads."""
    try:
        values = response["Error-Cause"]  # type: ignore[index]
        raw = values[0] if isinstance(values, (list, tuple)) else values
        if isinstance(raw, bytes):
            raw = raw.decode("ascii", errors="ignore")
        return int(raw)
    except (KeyError, IndexError, TypeError, ValueError):
        return None


def _sanitize_routeros_value(value: str) -> str:
    """Remove characters that could break RouterOS CLI quoting."""
    return _ROUTEROS_UNSAFE_RE.sub("", value)


def _setting_bool(db: Session, domain: SettingDomain, key: str, default: bool) -> bool:
    value = settings_spec.resolve_value(db, domain, key)
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in {"1", "true", "yes", "on"}


def _radius_dictionary_path(db: Session) -> str | None:
    value = settings_spec.resolve_value(db, SettingDomain.radius, "coa_dictionary_path")
    if value is None:
        value = settings_spec.resolve_value(
            db, SettingDomain.radius, "auth_dictionary_path"
        )
    return None if value is None else str(value)


def _radius_timeout_sec(db: Session) -> float:
    timeout = settings_spec.resolve_value(db, SettingDomain.radius, "coa_timeout_sec")
    try:
        return float(str(timeout)) if timeout is not None else 3.0
    except (TypeError, ValueError):
        return 3.0


def _coa_enabled(db: Session) -> bool:
    return control_registry.is_enabled(db, "access.radius_coa")


def _coa_retries(db: Session) -> int:
    retries = settings_spec.resolve_value(db, SettingDomain.radius, "coa_retries")
    try:
        return int(str(retries)) if retries is not None else 1
    except (TypeError, ValueError):
        return 1


# Per-NAS negative cache for CoA support. After a CoA times out we skip
# the attempt for ``_COA_NEG_TTL`` to avoid paying ~6s (timeout * retries)
# per customer on NASes where CoA isn't enabled. Cleared on first
# successful CoA. Reset manually via ``reset_coa_cache()``.
# Fallback default; the live value comes from
# SettingDomain.network/coa_negative_cache_ttl_minutes via _coa_neg_ttl().
_COA_NEG_TTL = timedelta(minutes=15)
_COA_NEG_CACHE: dict[Any, datetime] = {}
_COA_CACHE_LOCK = threading.Lock()


def _coa_neg_ttl() -> timedelta:
    """CoA negative-cache TTL from settings, falling back to the default.
    Best-effort — a settings/DB hiccup must not break enforcement."""
    try:
        from app.db import SessionLocal
        from app.services import settings_spec

        with SessionLocal() as session:
            minutes = settings_spec.resolve_value(
                session, SettingDomain.network, "coa_negative_cache_ttl_minutes"
            )
        if minutes is not None:
            return timedelta(minutes=int(minutes))
    except Exception:
        logger.debug("CoA neg-cache TTL: using default", exc_info=True)
    return _COA_NEG_TTL


def _coa_disabled_for_nas(nas_id: Any) -> bool:
    if nas_id is None:
        return False
    with _COA_CACHE_LOCK:
        expires_at = _COA_NEG_CACHE.get(nas_id)
        if expires_at is None:
            return False
        if expires_at <= datetime.now(UTC):
            _COA_NEG_CACHE.pop(nas_id, None)
            return False
        return True


def _mark_coa_unsupported(nas_id: Any) -> None:
    if nas_id is None:
        return
    with _COA_CACHE_LOCK:
        _COA_NEG_CACHE[nas_id] = datetime.now(UTC) + _coa_neg_ttl()


def _mark_coa_supported(nas_id: Any) -> None:
    if nas_id is None:
        return
    with _COA_CACHE_LOCK:
        _COA_NEG_CACHE.pop(nas_id, None)


def reset_coa_cache(nas_id: Any = None) -> None:
    """Clear the CoA negative cache. Pass a nas_id to clear one entry,
    or call with no args to wipe everything (e.g., after a NAS config
    change re-enables CoA)."""
    with _COA_CACHE_LOCK:
        if nas_id is None:
            _COA_NEG_CACHE.clear()
        else:
            _COA_NEG_CACHE.pop(nas_id, None)


def _mikrotik_kill_enabled(db: Session) -> bool:
    return control_registry.is_enabled(db, "access.mikrotik_session_kill")


def _mikrotik_api_session_kick_enabled(db: Session) -> bool:
    return control_registry.is_enabled(db, "access.mikrotik_api_session_kick")


def _address_list_block_enabled(db: Session) -> bool:
    return control_registry.is_enabled(db, "access.address_list_block")


def _default_address_list(db: Session) -> str | None:
    value = settings_spec.resolve_value(
        db, SettingDomain.network, "default_mikrotik_address_list"
    )
    return None if value is None else str(value)


def _resolve_effective_profile(
    db: Session,
    subscription: Subscription,
    credential: AccessCredential | None = None,
) -> RadiusProfile | None:
    """The profile that shapes this service right now, as the rate owner derives.

    Throttle (FUP or collections, the more restrictive wins), then a staged
    plan change, then the package's profile. Nothing else decides a rate.
    """
    return access_rate_profile.resolve_effective_rate(
        db, subscription, credential
    ).profile


def _resolve_plan_profile(
    db: Session, subscription: Subscription
) -> RadiusProfile | None:
    """The profile for the subscription's PLAN (no throttle, no staged change).

    FUP full speed, the FUP restore target and NAS provisioning want the plan,
    not whatever throttle is currently applied.
    """
    return access_rate_profile.resolve_plan_profile(db, subscription)


def _resolve_nas_device(
    db: Session, session: RadiusAccountingSession
) -> NasDevice | None:
    if session.nas_device_id:
        return db.get(NasDevice, session.nas_device_id)
    if session.radius_client_id:
        client = db.get(RadiusClient, session.radius_client_id)
        if client and client.nas_device_id:
            return db.get(NasDevice, client.nas_device_id)
    return None


def _nas_with_api_creds(db: Session, nas_device: NasDevice) -> NasDevice | None:
    """Return a NAS row with usable RouterOS API creds for this device.

    ``nas_devices`` has duplicate rows per BNG IP and only some carry API
    credentials, so the row resolved from a session may be a credential-less
    duplicate. Prefer the device itself; otherwise a sibling row on the same IP
    that has API creds.
    """
    if nas_device.api_username and nas_device.api_password:
        return nas_device
    ip = nas_device.nas_ip or nas_device.ip_address
    if not ip:
        return None
    return (
        db.query(NasDevice)
        .filter((NasDevice.nas_ip == ip) | (NasDevice.ip_address == ip))
        .filter(NasDevice.api_username.isnot(None))
        .filter(NasDevice.api_password.isnot(None))
        .filter(NasDevice.vendor == NasVendor.mikrotik)
        .first()
    )


# Per-process cache of CoA secrets resolved from the external FreeRADIUS
# ``nas`` table, keyed by NAS device id. Secrets effectively never change
# without a NAS re-sync (which restarts workers on deploy), so no TTL.
_COA_SECRET_CACHE: dict[str, str] = {}
_COA_SECRET_CACHE_LOCK = threading.Lock()


def _resolve_coa_secret(db: Session, nas_device: NasDevice) -> str | None:
    """Resolve the RADIUS shared secret to use for CoA against a NAS.

    Prefers the secret stored on the NAS device record. Falls back to the
    external FreeRADIUS ``nas`` table (matched by the device's RADIUS client
    IP) — that secret is authoritative by construction: FreeRADIUS is
    actively authenticating the NAS with it. Several migrated NAS records
    have no local shared_secret, which used to make CoA structurally
    impossible for their subscribers.
    """
    if nas_device.shared_secret:
        try:
            decrypted = decrypt_credential(nas_device.shared_secret)
            if decrypted:
                resolved = non_reference_or_none(decrypted, label="NAS shared secret")
                if resolved:
                    return resolved
        except Exception as exc:
            # An undecryptable/unresolvable local secret must not abort the
            # enforcement loop — fall through to the external lookup.
            logger.warning(
                "Local CoA secret unusable for NAS %s (%s): %s — trying "
                "external nas table.",
                nas_device.name,
                nas_device.id,
                exc,
            )

    cache_key = str(nas_device.id)
    with _COA_SECRET_CACHE_LOCK:
        cached = _COA_SECRET_CACHE.get(cache_key)
    if cached:
        return cached

    from sqlalchemy import Column, String
    from sqlalchemy import select as sa_select

    from app.services.radius import (
        _active_external_sync_configs,
        _external_radius_table,
        _get_external_engine,
        _radius_client_ip_for_nas,
    )

    client_ip = _radius_client_ip_for_nas(nas_device)
    if not client_ip:
        return None
    for config in _active_external_sync_configs(db):
        try:
            engine = _get_external_engine(config["db_url"])
            nas_table = _external_radius_table(
                config.get("nas_table", "nas"),
                Column("nasname", String),
                Column("secret", String),
            )
            with engine.connect() as conn:
                secret = conn.execute(
                    sa_select(nas_table.c.secret).where(
                        nas_table.c.nasname == client_ip
                    )
                ).scalar()
            if secret:
                with _COA_SECRET_CACHE_LOCK:
                    _COA_SECRET_CACHE[cache_key] = secret
                logger.info(
                    "CoA secret for NAS %s (%s) resolved from external "
                    "RADIUS nas table (no local shared_secret).",
                    nas_device.name,
                    nas_device.id,
                )
                return secret
        except Exception as exc:
            logger.warning(
                "External CoA secret lookup failed for NAS %s (%s): %s",
                nas_device.name,
                nas_device.id,
                exc,
            )
    return None


def _exchange_coa_disconnect(
    *,
    host: str,
    secret: bytes,
    dictionary: Dictionary,
    port: int,
    retries: int,
    timeout: int | float,
    username: str | None,
    framed_ip: str | None,
    session_id: str | None,
    log_ref: object,
) -> CoADisconnectDisposition:
    """Send one RADIUS Disconnect-Request and classify the reply.

    Pure transport: no negative-cache read or write and no database access, and
    nothing secret is logged. ``_send_coa_disconnect`` layers the negative cache
    and evidence recording on top; the router-health canary calls this directly
    so a synthetic probe can never poison real enforcement.
    """
    require(Effect.radius_coa)
    client = Client(
        server=host,
        secret=secret,
        dict=dictionary,
        coaport=port,
    )
    client.retries = retries
    client.timeout = timeout
    req = client.CreateCoAPacket(code=DisconnectRequest)
    if username:
        req["User-Name"] = username
    if framed_ip:
        req["Framed-IP-Address"] = framed_ip
    if session_id:
        req["Acct-Session-Id"] = session_id
    try:
        response = client.SendPacket(req)
    except Timeout:
        return CoADisconnectDisposition.timeout
    except Exception as exc:
        logger.warning("CoA disconnect failed for NAS %s: %s", log_ref, exc)
        return CoADisconnectDisposition.transport_error
    # A reply arrived (whatever it says): the exchange itself worked.
    response_code = getattr(response, "code", None)
    if response_code == DisconnectACK:
        return CoADisconnectDisposition.disconnected
    if response_code == DisconnectNAK:
        error_cause = _disconnect_error_cause(response)
        if error_cause == 503:
            logger.info(
                "Disconnect-NAK session-not-found from NAS %s for session %s.",
                log_ref,
                session_id,
            )
            return CoADisconnectDisposition.session_not_found
        logger.warning(
            "Disconnect-NAK from NAS %s for session %s — disconnect was "
            "not confirmed; falling back to another transport.",
            log_ref,
            session_id,
        )
        return CoADisconnectDisposition.rejected
    logger.warning(
        "Unexpected CoA response from NAS %s for session %s.",
        log_ref,
        session_id,
    )
    return CoADisconnectDisposition.unexpected_response


def send_coa_probe_disconnect(
    db: Session, nas_device: NasDevice, *, username: str
) -> CoADisconnectDisposition:
    """Send ONE User-Name-only Disconnect-Request as a health probe.

    Used by the router-health canary with a synthetic, non-existent username.
    Unlike ``_send_coa_disconnect`` this neither reads nor writes the CoA
    negative cache and records no enforcement evidence (the caller records its
    own ``canary`` outcome), so a probe can never suppress real enforcement.
    Preconditions mirror the real path; one retry only.
    """
    host = nas_device.nas_ip or nas_device.management_ip or nas_device.ip_address
    if not host:
        return CoADisconnectDisposition.missing_nas_host
    dict_path = _radius_dictionary_path(db)
    if not dict_path:
        return CoADisconnectDisposition.missing_dictionary
    try:
        dictionary = Dictionary(dict_path)
    except Exception:
        return CoADisconnectDisposition.invalid_dictionary
    secret = _resolve_coa_secret(db, nas_device)
    if not secret:
        return CoADisconnectDisposition.missing_secret
    return _exchange_coa_disconnect(
        host=host,
        secret=secret.encode("utf-8"),
        dictionary=dictionary,
        port=int(nas_device.coa_port or 3799),
        retries=1,
        timeout=_radius_timeout_sec(db),
        username=username,
        framed_ip=None,
        session_id=None,
        log_ref=nas_device.id,
    )


def _record_coa_evidence(nas_id: Any, kind: CoaKind, disposition: str) -> None:
    """Count a CoA outcome out of band; can never change the caller's result."""
    if disposition == CoADisconnectDisposition.disabled.value:
        return
    try:
        _coa_evidence.record_coa_outcome(nas_id, kind, disposition)
    except Exception as exc:
        if _coa_evidence.is_task_time_limit(exc):
            raise
        logger.warning("CoA outcome evidence call failed: %s", sanitize_exception(exc))


def _attempt_coa_disconnect(
    db: Session,
    nas_device: NasDevice,
    username: str | None,
    framed_ip: str | None,
    session_id: str | None,
) -> CoADisconnectOutcome:
    if not _coa_enabled(db):
        return CoADisconnectOutcome(CoADisconnectDisposition.disabled)
    if _coa_disabled_for_nas(nas_device.id):
        logger.debug(
            "Skipping CoA disconnect for NAS %s (negative-cached).", nas_device.id
        )
        return CoADisconnectOutcome(CoADisconnectDisposition.temporarily_suppressed)
    host = nas_device.nas_ip or nas_device.management_ip or nas_device.ip_address
    if not host:
        logger.warning("Missing NAS host for CoA disconnect.")
        return CoADisconnectOutcome(CoADisconnectDisposition.missing_nas_host)
    dict_path = _radius_dictionary_path(db)
    if not dict_path:
        logger.warning("Missing RADIUS dictionary path for CoA disconnect.")
        return CoADisconnectOutcome(CoADisconnectDisposition.missing_dictionary)
    try:
        dictionary = Dictionary(dict_path)
    except Exception as exc:
        logger.warning("Failed to load RADIUS dictionary: %s", exc)
        return CoADisconnectOutcome(CoADisconnectDisposition.invalid_dictionary)
    decrypted_secret = _resolve_coa_secret(db, nas_device)
    if not decrypted_secret:
        logger.warning(
            "No usable shared secret for CoA disconnect to NAS %s "
            "(nas_devices decrypt failed and no radius.nas row).",
            host,
        )
        return CoADisconnectOutcome(CoADisconnectDisposition.missing_secret)
    disposition = _exchange_coa_disconnect(
        host=host,
        secret=decrypted_secret.encode("utf-8"),
        dictionary=dictionary,
        port=int(nas_device.coa_port or 3799),
        retries=_coa_retries(db),
        timeout=_radius_timeout_sec(db),
        username=username,
        framed_ip=framed_ip,
        session_id=session_id,
        log_ref=nas_device.id,
    )
    if disposition is CoADisconnectDisposition.timeout:
        _mark_coa_unsupported(nas_device.id)
        logger.warning(
            "CoA disconnect timed out for NAS %s — marking unsupported for %s.",
            nas_device.id,
            _COA_NEG_TTL,
        )
    elif disposition is not CoADisconnectDisposition.transport_error:
        _mark_coa_supported(nas_device.id)
    return CoADisconnectOutcome(disposition)


def _send_coa_disconnect(
    db: Session,
    nas_device: NasDevice,
    username: str | None,
    framed_ip: str | None,
    session_id: str | None,
) -> CoADisconnectOutcome:
    outcome = _attempt_coa_disconnect(db, nas_device, username, framed_ip, session_id)
    _record_coa_evidence(nas_device.id, CoaKind.disconnect, outcome.disposition.value)
    return outcome


def _build_mikrotik_rate_limit(profile: RadiusProfile) -> str | None:
    """Build MikroTik-Rate-Limit attribute string from profile speeds.

    The grammar lives with the single rate owner
    (``app.services.access_rate_profile.profile_rate_limit``): rx/tx are
    NAS-perspective, so every pair is upload-first.
    """
    return access_rate_profile.profile_rate_limit(profile)


def _attempt_coa_update(
    db: Session,
    nas_device: NasDevice,
    username: str | None,
    framed_ip: str | None,
    session_id: str | None,
    profile: RadiusProfile | None,
    rate_limit: str | None = None,
    *,
    rate_only: bool = False,
) -> tuple[bool, str]:
    """Send a RADIUS CoA-Update to change session attributes in-place.

    This sends a CoA-Request (code 43) with updated bandwidth/profile
    attributes, allowing mid-session speed changes without disconnecting
    the subscriber.
    """
    require(Effect.radius_coa)
    if not _coa_enabled(db):
        return False, CoADisconnectDisposition.disabled.value
    if _coa_disabled_for_nas(nas_device.id):
        logger.debug("Skipping CoA update for NAS %s (negative-cached).", nas_device.id)
        return False, CoADisconnectDisposition.temporarily_suppressed.value
    host = nas_device.nas_ip or nas_device.management_ip or nas_device.ip_address
    if not host:
        logger.warning("Missing NAS host for CoA update.")
        return False, CoADisconnectDisposition.missing_nas_host.value
    dict_path = _radius_dictionary_path(db)
    if not dict_path:
        logger.warning("Missing RADIUS dictionary path for CoA update.")
        return False, CoADisconnectDisposition.missing_dictionary.value
    try:
        dictionary = Dictionary(dict_path)
    except Exception as exc:
        logger.warning("Failed to load RADIUS dictionary: %s", exc)
        return False, CoADisconnectDisposition.invalid_dictionary.value
    # Same secret resolution as the disconnect path: device record first,
    # external radius nas table second (decrypt-drift devices have no
    # usable local secret — bare decrypt_credential left profile-change
    # CoA broken on those NAS).
    decrypted_secret = _resolve_coa_secret(db, nas_device)
    if decrypted_secret is None:
        logger.warning(
            "No usable shared secret for CoA update (NAS %s / %s).",
            nas_device.name,
            nas_device.id,
        )
        return False, CoADisconnectDisposition.missing_secret.value
    client = Client(
        server=host,
        secret=decrypted_secret.encode("utf-8"),
        dict=dictionary,
        coaport=int(nas_device.coa_port or 3799),
    )
    client.retries = _coa_retries(db)
    client.timeout = _radius_timeout_sec(db)
    req = client.CreateCoAPacket(code=CoARequest)
    if username:
        req["User-Name"] = username
    if framed_ip:
        req["Framed-IP-Address"] = framed_ip
    if session_id:
        req["Acct-Session-Id"] = session_id
    # Apply profile bandwidth attributes. The single rate owner passes the rate
    # it derived; otherwise the profile's own speeds decide.
    if rate_limit is None and profile is not None:
        rate_limit = _build_mikrotik_rate_limit(profile)
    if rate_limit:
        try:
            req["Mikrotik-Rate-Limit"] = rate_limit
        except KeyError:
            if rate_only:
                return False, CoADisconnectDisposition.invalid_dictionary.value
            logger.debug("Mikrotik-Rate-Limit attribute not in dictionary, skipping.")
    if profile is not None and profile.download_speed:
        try:
            req["Filter-Id"] = profile.name or profile.code or ""
        except KeyError:
            pass
    try:
        response = client.SendPacket(req)
        if rate_only and response.code != 44:  # RFC 5176 CoA-ACK
            return False, CoADisconnectDisposition.rejected.value
        _mark_coa_supported(nas_device.id)
        logger.info(
            "CoA update sent for user=%s on NAS %s (profile=%s).",
            username,
            nas_device.id,
            profile.name if profile is not None else None,
        )
        return True, "sent"
    except Timeout:
        _mark_coa_unsupported(nas_device.id)
        logger.warning(
            "CoA update timed out for NAS %s — marking unsupported for %s.",
            nas_device.id,
            _COA_NEG_TTL,
        )
        return False, CoADisconnectDisposition.timeout.value
    except Exception as exc:
        logger.warning("CoA update failed for NAS %s: %s", nas_device.id, exc)
        return False, CoADisconnectDisposition.transport_error.value


def _send_coa_update(
    db: Session,
    nas_device: NasDevice,
    username: str | None,
    framed_ip: str | None,
    session_id: str | None,
    profile: RadiusProfile | None,
    rate_limit: str | None = None,
) -> bool:
    """Send a RADIUS CoA-Update; the bool contract is unchanged."""
    sent, disposition = _attempt_coa_update(
        db, nas_device, username, framed_ip, session_id, profile, rate_limit
    )
    _record_coa_evidence(nas_device.id, CoaKind.update, disposition)
    return sent


def apply_projected_session_rate(
    db: Session, *, username: str, rate_limit: str
) -> bool:
    """Apply only an already projected rate. Never disconnect a failed session."""
    if not username or not rate_limit:
        return False
    for row in _open_radacct_sessions_for_username(db, username, fail_closed=True):
        if not row["session_id"] or not row["nas_ip"]:
            return False
        nas = _nas_device_by_ip(db, row["nas_ip"])
        if (
            nas is None
            or not isinstance(nas.vendor, NasVendor)
            or nas.vendor == NasVendor.other
        ):
            return False
        if nas.vendor != NasVendor.mikrotik:
            raise UnsupportedSessionRouter()
        sent, disposition = _attempt_coa_update(
            db,
            nas,
            username,
            row["framed_ip"],
            row["session_id"],
            None,
            rate_limit,
            rate_only=True,
        )
        _record_coa_evidence(nas.id, CoaKind.update, disposition)
        if not sent:
            return False
    return True


def update_subscription_sessions(
    db: Session, subscription_id: str, reason: str | None = None
) -> int:
    """Send CoA-Update to active sessions to apply new profile in-place.

    Falls back to disconnect+reconnect if CoA-Update is not supported
    or fails. Uses credential-level profile override if available.
    """
    subscription = db.get(Subscription, coerce_uuid(subscription_id))
    if not subscription:
        raise HTTPException(status_code=404, detail="Subscription not found")

    from app.services.test_connection import access_for_subscription

    if access_for_subscription(db, subscription.id) is not None:
        # Reauthentication gets the full test profile and remaining deadline.
        # Never apply a financial/FUP throttle to the live test session.
        return disconnect_subscription_sessions(
            db,
            subscription_id,
            reason="test_profile_refresh",
            refresh_test_access=True,
            require_terminal=True,
        )

    sessions = (
        db.query(RadiusAccountingSession)
        .filter(RadiusAccountingSession.subscription_id == subscription.id)
        .filter(RadiusAccountingSession.session_end.is_(None))
        .filter(RadiusAccountingSession.status_type != AccountingStatus.stop)
        .all()
    )
    if not sessions:
        return 0

    count = 0
    for session in sessions:
        credential = db.get(AccessCredential, session.access_credential_id)
        # One deterministic derivation shared with the radreply sweep, so the
        # live session and the next reauthentication carry the same rate.
        owner_rate = access_rate_profile.resolve_effective_rate(
            db, subscription, credential
        )
        profile = owner_rate.profile
        if profile is None and not owner_rate.rate_limit:
            logger.warning(
                "No rate found for session %s, skipping CoA update.", session.id
            )
            continue

        nas_device = _resolve_nas_device(db, session)
        username = credential.username if credential else None
        framed_ip = subscription.ipv4_address
        session_id = session.session_id
        if nas_device:
            if _send_coa_update(
                db,
                nas_device,
                username,
                framed_ip,
                session_id,
                profile,
                owner_rate.rate_limit,
            ):
                count += 1
            else:
                # Fall back to disconnect — subscriber reconnects with new
                # profile. CoA → RouterOS API (read-back verified) → SSH, the
                # same fallback chain the suspend/cancel disconnect path uses,
                # so API-only NAS (no SSH creds) are still refreshed.
                disconnect = _send_coa_disconnect(
                    db, nas_device, username, framed_ip, session_id
                )
                if disconnect.terminal:
                    count += 1
                else:
                    api_ok, kick_outcome = _api_kick_outcome(db, nas_device, username)
                    if api_ok:
                        count += 1
                    elif _disconnect_mikrotik_session(db, nas_device, username):
                        count += 1
                        kick_outcome = EnforcementOutcome.applied(
                            path=EnforcementPath.ssh
                        )
                    else:
                        kick_outcome = _ssh_kick_outcome(
                            kick_outcome,
                            ssh_possible=_ssh_kick_possible(db, nas_device, username),
                            kicked=0,
                            remaining=1,
                            targeted=1,
                        )
                    _record_enforcement_application(
                        subscription_id=subscription.id,
                        nas_device_id=nas_device.id,
                        effect=EnforcementEffect.session_kick,
                        outcome=kick_outcome,
                    )
    if count:
        logger.info(
            "Updated %s active sessions for subscription %s (%s).",
            count,
            subscription_id,
            reason or "profile_change",
        )
    return count


def _run_ssh(nas_device: NasDevice, command: str, ssh=None) -> str:
    """Run command on the supplied open session, or open a one-shot one."""
    if ssh is not None:
        return ssh.execute(command)
    return DeviceProvisioner._execute_ssh(nas_device, command)


def _disconnect_mikrotik_session(
    db: Session, nas_device: NasDevice, username: str | None, ssh=None
) -> bool:
    if not username:
        return False
    if nas_device.vendor != NasVendor.mikrotik:
        return False
    if not _mikrotik_kill_enabled(db):
        return False
    try:
        safe_user = _sanitize_routeros_value(username)
        _run_ssh(
            nas_device,
            f'/ppp active remove [find where name="{safe_user}"]',
            ssh=ssh,
        )
        return True
    except Exception as exc:
        logger.warning("MikroTik PPP session disconnect failed: %s", exc)
        return False


def _disconnect_mikrotik_hotspot_session(
    db: Session, nas_device: NasDevice, username: str | None, ssh=None
) -> bool:
    """Disconnect an active MikroTik hotspot session."""
    if not username:
        return False
    if nas_device.vendor != NasVendor.mikrotik:
        return False
    if not _mikrotik_kill_enabled(db):
        return False
    try:
        safe_user = _sanitize_routeros_value(username)
        _run_ssh(
            nas_device,
            f'/ip hotspot active remove [find user="{safe_user}"]',
            ssh=ssh,
        )
        return True
    except Exception as exc:
        logger.warning("MikroTik hotspot session disconnect failed: %s", exc)
        return False


def _apply_mikrotik_address_list(
    nas_device: NasDevice, list_name: str, address: str, ssh=None
) -> bool:
    if nas_device.vendor != NasVendor.mikrotik:
        return False
    try:
        safe_list = _sanitize_routeros_value(list_name)
        safe_addr = _sanitize_routeros_value(address)
        # Conditional add — re-blocking the same customer (e.g., duplicate
        # event delivery) is a no-op instead of an error/duplicate entry.
        _run_ssh(
            nas_device,
            (
                f":if ([:len [/ip firewall address-list find "
                f'list="{safe_list}" address="{safe_addr}"]] = 0) '
                f"do={{/ip firewall address-list add "
                f'list="{safe_list}" address="{safe_addr}"}}'
            ),
            ssh=ssh,
        )
        return True
    except Exception as exc:
        logger.warning("MikroTik address-list update failed: %s", exc)
        return False


def _remove_mikrotik_address_list(
    nas_device: NasDevice, list_name: str, address: str, ssh=None
) -> bool:
    if nas_device.vendor != NasVendor.mikrotik:
        return False
    try:
        safe_list = _sanitize_routeros_value(list_name)
        safe_addr = _sanitize_routeros_value(address)
        _run_ssh(
            nas_device,
            f'/ip firewall address-list remove [find list="{safe_list}" address="{safe_addr}"]',
            ssh=ssh,
        )
        return True
    except Exception as exc:
        logger.warning("MikroTik address-list removal failed: %s", exc)
        return False


def _ssh_kick_possible(
    db: Session, nas_device: NasDevice, username: str | None
) -> bool:
    """Whether the SSH kick tier can actually send a command.

    ``_disconnect_mikrotik_session``/``_disconnect_mikrotik_hotspot_session``
    return a bare ``False`` without attempting anything when there is no
    username, the NAS is not MikroTik, or ``access.mikrotik_session_kill`` is
    disabled. Those are configuration absence, never a kick failure.
    """
    return bool(
        username
        and nas_device.vendor == NasVendor.mikrotik
        and nas_device.ssh_username
        and _mikrotik_kill_enabled(db)
    )


def _ssh_kick_outcome(
    prior: EnforcementOutcome | None,
    *,
    ssh_possible: bool,
    kicked: int,
    remaining: int,
    targeted: int,
) -> EnforcementOutcome:
    """Final per-NAS kick outcome after the SSH tier (ADR-0017 section 4).

    Pure so the tier-precedence rules are unit-tested directly:
    - SSH kicked every remaining session: ``applied`` via SSH (a later tier's
      success supersedes an earlier failure);
    - otherwise keep a real earlier (API) failure: it carries the classified
      cause (e.g. ``auth_rejected``), which the SSH tier cannot, because its
      helpers swallow their exceptions;
    - SSH could not run and nothing failed earlier: ``not_applicable``;
    - SSH ran and left sessions: ``failed``/``command_failed`` with the count.
    """
    if ssh_possible and kicked >= remaining:
        return EnforcementOutcome.applied(path=EnforcementPath.ssh)
    if prior is not None and prior.outcome is EnforcementOutcomeValue.failed:
        return prior
    if not ssh_possible:
        return EnforcementOutcome.not_applicable("no_kick_transport")
    return _unconfirmed_kick(
        EnforcementPath.ssh, unconfirmed=remaining - kicked, targeted=targeted
    )


def _api_kick_outcome(
    db: Session, nas_device: NasDevice, username: str | None
) -> tuple[bool, EnforcementOutcome]:
    """Kick one PPPoE session via the RouterOS API and classify the result.

    ``disconnect_mikrotik_pppoe_bulk`` returns only the logins its read-back
    CONFIRMED gone, so a session that is still present is a real failure even
    though nothing raised. ``applied`` is recorded only on confirmation.
    """
    if not username:
        return False, EnforcementOutcome.not_applicable("no_username")
    if nas_device.vendor != NasVendor.mikrotik:
        return False, EnforcementOutcome.not_applicable("nas_vendor_not_mikrotik")
    api_dev = _nas_with_api_creds(db, nas_device)
    if api_dev is None:
        return False, EnforcementOutcome.not_applicable("no_api_credentials")
    try:
        from app.services.nas._mikrotik import disconnect_mikrotik_pppoe_bulk

        confirmed = disconnect_mikrotik_pppoe_bulk(api_dev, {username})
    except Exception as exc:
        logger.warning(
            "API kick (profile refresh) failed on %s: %s",
            getattr(api_dev, "name", "?"),
            sanitize_exception(exc),
        )
        return False, EnforcementOutcome.failed_from(exc, path=EnforcementPath.api)
    if username in confirmed:
        return True, EnforcementOutcome.applied(path=EnforcementPath.api)
    return False, _unconfirmed_kick(EnforcementPath.api, unconfirmed=1, targeted=1)


def _unconfirmed_kick(
    path: EnforcementPath, *, unconfirmed: int, targeted: int
) -> EnforcementOutcome:
    """A kick that raised nothing but left sessions in place: a real failure."""
    return EnforcementOutcome(
        outcome=EnforcementOutcomeValue.failed,
        failure_class=EnforcementFailureClass.command_failed,
        path=path,
        detail=f"session_kick_unconfirmed {unconfirmed}/{targeted}",
    )


def _api_kick_session(
    db: Session,
    nas_device: NasDevice,
    username: str | None,
    *,
    subscription_id: UUID | None = None,
) -> bool:
    """Disconnect one PPPoE session via the RouterOS API (read-back verified).

    The profile-change refresh path historically fell straight from CoA to SSH;
    on API-only MikroTik NAS (no SSH creds — the common case) that left the
    session live on the old profile. This mirrors the API tier of the
    suspend/cancel disconnect path.

    Records the API attempt (ADR-0017) when ``subscription_id`` is supplied.
    Callers that fall back to SSH afterwards record the FINAL per-NAS result
    themselves via ``_api_kick_outcome`` instead.
    """
    ok, outcome = _api_kick_outcome(db, nas_device, username)
    if subscription_id is not None:
        _record_enforcement_application(
            subscription_id=subscription_id,
            nas_device_id=nas_device.id,
            effect=EnforcementEffect.session_kick,
            outcome=outcome,
        )
    return ok


def _enforce_address_list_on_nas(
    db: Session,
    nas_device: NasDevice,
    list_name: str,
    address: str,
    *,
    add: bool,
    subscription_id: UUID | None = None,
) -> bool:
    """Add (``add=True``) or remove an address-list block on one NAS.

    Tries SSH first (unchanged behaviour for SSH-credentialed devices), then
    falls back to the RouterOS API for API-only MikroTik NAS. Both paths are
    idempotent.

    Records the attempt once (ADR-0017) when ``subscription_id`` is supplied;
    the returned bool is unchanged either way — recording is observation
    only. Where SSH fails and the API fallback is not applicable (no API
    credentials), the SSH failure is kept rather than overwritten by
    ``not_applicable``.
    """
    action = "add" if add else "remove"
    effect = (
        EnforcementEffect.address_list_block
        if add
        else EnforcementEffect.address_list_unblock
    )
    ok = False
    ssh_outcome: EnforcementOutcome
    try:
        with DeviceProvisioner.ssh_session(nas_device) as ssh:
            if add:
                ok = _apply_mikrotik_address_list(
                    nas_device, list_name, address, ssh=ssh
                )
            else:
                ok = _remove_mikrotik_address_list(
                    nas_device, list_name, address, ssh=ssh
                )
        if ok:
            ssh_outcome = EnforcementOutcome.applied(path=EnforcementPath.ssh)
        elif nas_device.vendor != NasVendor.mikrotik:
            ssh_outcome = EnforcementOutcome.not_applicable("nas_vendor_not_mikrotik")
        else:
            # `_apply_mikrotik_address_list`/`_remove_mikrotik_address_list`
            # already swallow the underlying exception (unchanged behaviour),
            # so no exception object survives here to classify from.
            ssh_outcome = EnforcementOutcome(
                outcome=EnforcementOutcomeValue.failed,
                failure_class=EnforcementFailureClass.command_failed,
                path=EnforcementPath.ssh,
                detail="mikrotik_address_list_command_failed",
            )
    except Exception as exc:
        ok = False
        logger.warning(
            "Address-list %s: SSH path failed for %s: %s — trying API.",
            action,
            getattr(nas_device, "name", "?"),
            sanitize_exception(exc),
        )
        if _is_ssh_not_configured(exc):
            # `DeviceProvisioner.ssh_session` refuses BEFORE connecting when the
            # device has no SSH credentials or no management IP. That is a
            # configuration absence (most MikroTik NAS are API-only), not a
            # transport failure — recording it as `failed` would flood the
            # evidence with false failures (ADR-0017 invariant).
            ssh_outcome = EnforcementOutcome.not_applicable("no_ssh_credentials")
        elif nas_device.vendor != NasVendor.mikrotik:
            # Address lists are a MikroTik concept; an SSH failure on another
            # vendor is not an address-list enforcement failure.
            ssh_outcome = EnforcementOutcome.not_applicable("nas_vendor_not_mikrotik")
        else:
            ssh_outcome = EnforcementOutcome.failed_from(exc, path=EnforcementPath.ssh)

    # Record OUTSIDE the try: a re-raised task time limit from the writer must
    # propagate, never be caught above as an SSH failure (ADR-0017 section 7).
    if ok:
        if subscription_id is not None:
            _record_enforcement_application(
                subscription_id=subscription_id,
                nas_device_id=nas_device.id,
                effect=effect,
                outcome=ssh_outcome,
            )
        return True

    api_dev = _nas_with_api_creds(db, nas_device)
    if api_dev is None:
        # API fallback not applicable. Keep a real SSH failure rather than
        # overwriting it with not_applicable (ADR-0017 §4).
        final_outcome = (
            ssh_outcome
            if ssh_outcome.outcome == EnforcementOutcomeValue.failed
            else EnforcementOutcome.not_applicable("no_api_credentials")
        )
        if subscription_id is not None:
            _record_enforcement_application(
                subscription_id=subscription_id,
                nas_device_id=nas_device.id,
                effect=effect,
                outcome=final_outcome,
            )
        return False
    try:
        from app.services.nas._mikrotik import (
            apply_mikrotik_address_list_via_api,
            remove_mikrotik_address_list_via_api,
        )

        if add:
            api_ok = apply_mikrotik_address_list_via_api(api_dev, list_name, address)
        else:
            api_ok = remove_mikrotik_address_list_via_api(api_dev, list_name, address)
        if api_ok:
            final_outcome = EnforcementOutcome.applied(path=EnforcementPath.api)
        else:
            # No exception raised, but nothing was applied (e.g. an empty
            # list/address input) — a real failure, never not_applicable.
            final_outcome = EnforcementOutcome(
                outcome=EnforcementOutcomeValue.failed,
                failure_class=EnforcementFailureClass.command_failed,
                path=EnforcementPath.api,
                detail="mikrotik_address_list_api_returned_false",
            )
    except Exception as exc:
        logger.warning(
            "Address-list %s: API fallback failed for %s: %s",
            action,
            getattr(api_dev, "name", "?"),
            sanitize_exception(exc),
        )
        api_ok = False
        final_outcome = EnforcementOutcome.failed_from(exc, path=EnforcementPath.api)
    # Record OUTSIDE the try (see above): a successful apply is never turned
    # into a False return by a time limit raised while recording it.
    if subscription_id is not None:
        _record_enforcement_application(
            subscription_id=subscription_id,
            nas_device_id=nas_device.id,
            effect=effect,
            outcome=final_outcome,
        )
    return bool(api_ok)


@dataclass(frozen=True, slots=True)
class OpenSessionQuery:
    """Limit an accounting observation to the logins just projected."""

    usernames: frozenset[str]

    def __post_init__(self) -> None:
        if any(not name.strip() for name in self.usernames):
            raise ValueError("Session lookups require nonempty logins")


def _authoritative_radacct(db: Session) -> tuple[Engine, Table]:
    """Use the same configured accounting source for batch and final checks."""
    from sqlalchemy import Column, DateTime, String

    from app.services.external_radius_targets import (
        authoritative_accounting_target,
        external_radius_table,
        get_external_engine,
    )

    target = authoritative_accounting_target(db)
    if not target:
        raise SessionEnforcementError(
            code="access.session_enforcement.accounting_target_unavailable",
            message="Authoritative RADIUS accounting is not configured.",
        )
    return get_external_engine(target["db_url"]), external_radius_table(
        target["radacct_table"],
        Column("username", String),
        Column("acctsessionid", String),
        Column("nasipaddress", String),
        Column("framedipaddress", String),
        Column("acctstoptime", DateTime),
    )


def open_session_logins(db: Session, *, query: OpenSessionQuery) -> frozenset[str]:
    """Find live candidates after projection. Re-read session IDs before CoA."""
    if not query.usernames:
        return frozenset()
    from sqlalchemy import select

    try:
        engine, radacct = _authoritative_radacct(db)
        statement = (
            select(radacct.c.username)
            .distinct()
            .where(
                radacct.c.username.in_(query.usernames),
                radacct.c.acctstoptime.is_(None),
            )
        )
        with engine.connect() as conn:
            return frozenset(conn.scalars(statement))
    except SessionEnforcementError:
        raise
    except Exception as exc:
        raise SessionEnforcementError(
            code="access.session_enforcement.accounting_observation_unavailable",
            message="Authoritative RADIUS session state could not be read.",
        ) from exc


def _open_radacct_sessions_for_username(
    db: Session,
    username: str,
    *,
    fail_closed: bool = False,
) -> list[dict]:
    """Open sessions straight from radacct (the source of truth).

    The imported RadiusAccountingSession rows lag behind radacct and their
    subscription_id linkage is unreliable for multi-subscription
    subscribers, so live sessions were silently missed on suspend/disable
    (incident 2026-06-11).
    """
    if not username:
        return []
    try:
        from sqlalchemy import func, select

        engine, radacct = _authoritative_radacct(db)
        nas_ip = (
            func.host(radacct.c.nasipaddress)
            if engine.dialect.name == "postgresql"
            else radacct.c.nasipaddress
        )
        framed_ip = (
            func.host(radacct.c.framedipaddress)
            if engine.dialect.name == "postgresql"
            else radacct.c.framedipaddress
        )
        with engine.connect() as conn:
            rows = conn.execute(
                select(radacct.c.acctsessionid, nas_ip, framed_ip).where(
                    radacct.c.username == username,
                    radacct.c.acctstoptime.is_(None),
                )
            ).all()
        return [
            {"session_id": r[0], "nas_ip": r[1], "framed_ip": r[2] or None}
            for r in rows
        ]
    except SessionEnforcementError:
        if fail_closed:
            raise
        return []
    except Exception as exc:  # noqa: BLE001
        logger.warning("radacct open-session lookup failed for %s: %s", username, exc)
        if fail_closed:
            raise SessionEnforcementError(
                code="access.session_enforcement.accounting_observation_unavailable",
                message="Authoritative RADIUS session state could not be read.",
            ) from exc
        return []


def _nas_device_by_ip(db: Session, nas_ip: str) -> NasDevice | None:
    if not nas_ip:
        return None
    from sqlalchemy import or_

    return (
        db.query(NasDevice)
        .filter(
            or_(
                NasDevice.nas_ip == nas_ip,
                NasDevice.management_ip == nas_ip,
                NasDevice.ip_address == nas_ip,
            )
        )
        .filter(NasDevice.is_active.is_(True))
        .first()
    )


def disconnect_subscription_sessions(
    db: Session,
    subscription_id: str,
    reason: str | None = None,
    *,
    framed_ip_address: str | None = None,
    require_terminal: bool = False,
    authoritative_only: bool = False,
    refresh_test_access: bool = False,
    login: str | None = None,
) -> int:
    subscription = db.get(Subscription, coerce_uuid(subscription_id))
    if not subscription:
        raise HTTPException(status_code=404, detail="Subscription not found")

    from app.services.test_connection import access_for_subscription

    if (
        not refresh_test_access
        and access_for_subscription(db, subscription.id) is not None
    ):
        return 0

    # An explicit ``login`` targets sessions of that exact username (for example
    # the name a credential edit just retired) and never the app-side rows.
    explicit_login = (login or "").strip()
    login = explicit_login or (subscription.login or "").strip()
    expected_framed_ip = str(framed_ip_address or "").strip()

    # Primary source: open radacct sessions by login. Keyed by session_id
    # to dedupe against the legacy app-side rows added below.
    targets: dict[str, tuple[Any, str | None, str, str | None]] = {}
    found = 0
    for sess in _open_radacct_sessions_for_username(
        db,
        login,
        fail_closed=require_terminal,
    ):
        observed_framed_ip = str(sess["framed_ip"] or "").strip()
        if expected_framed_ip and observed_framed_ip != expected_framed_ip:
            continue
        found += 1
        nas_device = _nas_device_by_ip(db, sess["nas_ip"])
        if not nas_device:
            logger.warning(
                "No active NasDevice matches NAS IP %s (session %s, user %s)",
                sess["nas_ip"],
                sess["session_id"],
                login,
            )
            continue
        targets[sess["session_id"]] = (
            nas_device,
            login,
            sess["session_id"],
            sess["framed_ip"],
        )

    # Secondary source: app-side imported sessions (covers sessions whose
    # login changed after they started).
    legacy_sessions = (
        []
        if authoritative_only or explicit_login
        else (
            db.query(RadiusAccountingSession)
            .filter(RadiusAccountingSession.subscription_id == subscription.id)
            .filter(RadiusAccountingSession.session_end.is_(None))
            .filter(RadiusAccountingSession.status_type != AccountingStatus.stop)
            .all()
        )
    )
    for session in legacy_sessions:
        if session.session_id in targets:
            continue
        observed_framed_ip = str(session.framed_ip_address or "").strip()
        if expected_framed_ip and observed_framed_ip != expected_framed_ip:
            continue
        found += 1
        nas_device = _resolve_nas_device(db, session)
        if not nas_device:
            logger.warning(
                "Open session %s for subscription %s has no NAS device — "
                "cannot target a disconnect.",
                session.session_id,
                subscription_id,
            )
            continue
        credential = db.get(AccessCredential, session.access_credential_id)
        username = (credential.username if credential else None) or login or None
        targets[session.session_id] = (
            nas_device,
            username,
            session.session_id,
            session.framed_ip_address,
        )

    if not targets:
        if found:
            logger.warning(
                "Failed to disconnect any of %s open sessions for "
                "subscription %s — no NAS device resolvable.",
                found,
                subscription_id,
            )
            if require_terminal:
                raise RuntimeError(
                    "Targeted RADIUS sessions have no resolvable NAS device."
                )
        return 0

    # Group sessions by NAS so we open at most one SSH connection per device
    # for the SSH-kick fallback, instead of one per session.
    by_nas: dict[Any, list[tuple[Any, str | None, str, str | None]]] = {}
    for entry in targets.values():
        by_nas.setdefault(entry[0].id, []).append(entry)

    count = 0
    for entries in by_nas.values():
        nas_device = entries[0][0]
        # Try CoA for every session first (UDP, no connection cost worth sharing).
        coa_ok: set[int] = set()
        needs_ssh_kick = False
        for idx, (_, username, session_id, framed_ip) in enumerate(entries):
            disconnect = _send_coa_disconnect(
                db, nas_device, username, framed_ip, session_id
            )
            if disconnect.terminal:
                coa_ok.add(idx)
                count += 1
            else:
                needs_ssh_kick = True

        if not needs_ssh_kick:
            continue

        # CoA could not confirm these — disconnect via the RouterOS API. The API
        # is reachable and credentialed fleet-wide (SSH creds are absent on
        # nearly all NAS), and its read-back VERIFIES the drop, which CoA cannot
        # (a lost CoA reply is indistinguishable from a real failure).
        fallback = {
            username
            for idx, (_, username, _sid, _fip) in enumerate(entries)
            if idx not in coa_ok and username
        }
        api_confirmed: set[str] = set()
        # One FINAL session_kick outcome per NAS across the API and SSH tiers
        # (ADR-0017 section 4): a later tier's success supersedes an earlier
        # failure, and "raised nothing but left sessions" is a real failure.
        kick_outcome: EnforcementOutcome | None = None
        api_dev = (
            _nas_with_api_creds(db, nas_device)
            if _mikrotik_api_session_kick_enabled(db)
            else None
        )
        if api_dev is not None and fallback:
            try:
                from app.services.nas._mikrotik import (
                    disconnect_mikrotik_pppoe_bulk,
                )

                api_confirmed = disconnect_mikrotik_pppoe_bulk(api_dev, fallback)
                count += len(api_confirmed)
                logger.info(
                    "API-kicked %s/%s sessions on %s (verified via read-back).",
                    len(api_confirmed),
                    len(fallback),
                    getattr(api_dev, "name", "?"),
                )
                if fallback <= api_confirmed:
                    kick_outcome = EnforcementOutcome.applied(path=EnforcementPath.api)
                else:
                    kick_outcome = _unconfirmed_kick(
                        EnforcementPath.api,
                        unconfirmed=len(fallback - api_confirmed),
                        targeted=len(fallback),
                    )
            except Exception as exc:
                logger.warning(
                    "API kick failed on %s: %s — trying SSH.",
                    getattr(nas_device, "name", "?"),
                    sanitize_exception(exc),
                )
                kick_outcome = EnforcementOutcome.failed_from(
                    exc, path=EnforcementPath.api
                )

        # SSH last resort, only for sessions the API did not confirm gone.
        remaining = fallback - api_confirmed
        if not remaining:
            if kick_outcome is not None:
                _record_enforcement_application(
                    subscription_id=subscription.id,
                    nas_device_id=nas_device.id,
                    effect=EnforcementEffect.session_kick,
                    outcome=kick_outcome,
                )
            continue
        ssh_kicked = 0
        try:
            with DeviceProvisioner.ssh_session(nas_device) as ssh:
                for idx, (_, username, _session_id, _framed_ip) in enumerate(entries):
                    if idx in coa_ok or username not in remaining:
                        continue
                    if _disconnect_mikrotik_session(db, nas_device, username, ssh=ssh):
                        count += 1
                        ssh_kicked += 1
                    elif _disconnect_mikrotik_hotspot_session(
                        db, nas_device, username, ssh=ssh
                    ):
                        count += 1
                        ssh_kicked += 1
            kick_outcome = _ssh_kick_outcome(
                kick_outcome,
                ssh_possible=nas_device.vendor == NasVendor.mikrotik
                and _mikrotik_kill_enabled(db),
                kicked=ssh_kicked,
                remaining=len(remaining),
                targeted=len(fallback),
            )
        except Exception as exc:
            logger.warning(
                "Failed to open SSH session for kick on %s: %s",
                getattr(nas_device, "name", "?"),
                sanitize_exception(exc),
            )
            ssh_ruled_out = (
                _is_ssh_not_configured(exc)
                or nas_device.vendor != NasVendor.mikrotik
                or not _mikrotik_kill_enabled(db)
            )
            if (
                kick_outcome is not None
                and kick_outcome.outcome is EnforcementOutcomeValue.failed
            ):
                # Keep the earlier classified cause (e.g. API auth_rejected);
                # same precedence as _ssh_kick_outcome (ADR-0017 section 4).
                pass
            elif ssh_ruled_out:
                kick_outcome = EnforcementOutcome.not_applicable("no_kick_transport")
            else:
                kick_outcome = EnforcementOutcome.failed_from(
                    exc, path=EnforcementPath.ssh
                )
        if kick_outcome is not None:
            _record_enforcement_application(
                subscription_id=subscription.id,
                nas_device_id=nas_device.id,
                effect=EnforcementEffect.session_kick,
                outcome=kick_outcome,
            )

    if count:
        logger.info(
            "Disconnected %s active sessions for subscription %s (%s).",
            count,
            subscription_id,
            reason or "no_reason",
        )
    else:
        logger.warning(
            "Failed to disconnect any of %s open sessions for subscription %s.",
            found,
            subscription_id,
        )
    if require_terminal:
        deadline = time.monotonic() + _TERMINAL_SESSION_SETTLE_TIMEOUT_SECONDS
        while True:
            remaining_sessions = [
                session
                for session in _open_radacct_sessions_for_username(
                    db,
                    login,
                    fail_closed=True,
                )
                if not expected_framed_ip
                or str(session["framed_ip"] or "").strip() == expected_framed_ip
            ]
            if not remaining_sessions:
                break
            remaining_seconds = deadline - time.monotonic()
            if remaining_seconds <= 0:
                raise SessionEnforcementError(
                    code="access.session_enforcement.terminal_session_timeout",
                    message=(
                        "One or more targeted RADIUS sessions remained active "
                        "after the disconnect settle window."
                    ),
                    details={"remaining_session_count": len(remaining_sessions)},
                )
            time.sleep(min(_TERMINAL_SESSION_POLL_INTERVAL_SECONDS, remaining_seconds))
    return count


def disconnect_subscription_sessions_confirmed(
    db: Session,
    command: ConfirmedSessionDisconnectCommand,
) -> ConfirmedSessionDisconnectOutcome:
    """Issue one exact-old-IP disconnect and wait for terminal radacct evidence.

    The bounded poll only observes. It never sends a second disconnect, so a
    normal NAS accounting-write delay cannot turn one consequence into a
    failed durable event and a second customer interruption on retry.
    """

    try:
        count = disconnect_subscription_sessions(
            db,
            str(command.subscription_id),
            reason=command.reason.value,
            framed_ip_address=str(command.framed_ipv4_address),
            require_terminal=True,
            authoritative_only=True,
        )
    except HTTPException as exc:
        raise SessionEnforcementError(
            code="access.session_enforcement.subscription_not_found",
            message="The subscription selected for session enforcement was not found.",
        ) from exc
    return ConfirmedSessionDisconnectOutcome(
        subscription_id=command.subscription_id,
        framed_ipv4_address=command.framed_ipv4_address,
        disconnect_count=count,
    )


def _signature_profile_id(db: Session, subscription: Subscription) -> str:
    """The profile id the BNG would be served, as the rate owner derives it.

    Derived, so a plan change that no longer rewrites a stored field is still
    seen as an effective change.
    """
    profile_id = access_rate_profile.resolve_effective_rate(db, subscription).profile_id
    return str(profile_id or "")


def network_identity_signature(db: Session, subscription: Subscription) -> tuple:
    """The RADIUS-effective network identity of a subscription: login, served
    IPv4, served IPv6 prefix, RADIUS profile, and the sorted set of active routed
    blocks. Used to decide whether an edit actually changed something the BNG must
    re-learn — so a non-effective edit doesn't trigger a needless session kick.
    """
    from app.models.network import SubscriberAdditionalRoute

    routes: tuple[str, ...] = ()
    if subscription.subscriber_id is not None:
        routes = tuple(
            sorted(
                str(cidr)
                for (cidr,) in db.query(SubscriberAdditionalRoute.cidr)
                .filter(
                    SubscriberAdditionalRoute.subscriber_id
                    == subscription.subscriber_id
                )
                .filter(SubscriberAdditionalRoute.is_active.is_(True))
                .all()
            )
        )
    return (
        (subscription.login or "").strip(),
        (subscription.ipv4_address or "").strip(),
        (subscription.ipv6_address or "").strip(),
        _signature_profile_id(db, subscription),
        routes,
    )


def reauth_subscription_on_identity_change(
    db: Session,
    subscription_id: str,
    *,
    before: tuple,
    reason: str = "network_identity_change",
) -> dict:
    """Reconcile RADIUS then kick live sessions when an ACTIVE subscription's
    network identity changed.

    Call AFTER the edit is committed (never mid-transaction). Compares the current
    signature to ``before``; if unchanged — or the subscription is not active —
    it's a no-op (avoids needless kicks). Otherwise it reconciles this
    subscriber's RADIUS state *first* (so a re-auth lands on the new
    Framed-IP/routes/profile) and *then* disconnects open sessions so the BNG
    re-learns them.
    """
    subscription = db.get(Subscription, coerce_uuid(subscription_id))
    if not subscription or subscription.status != SubscriptionStatus.active:
        return {"changed": False, "reason": "not_active"}
    after = network_identity_signature(db, subscription)
    if after == before:
        return {"changed": False, "reason": "no_effective_change"}

    # RADIUS first (synchronous, per-subscriber), then kick.
    try:
        from app.services.radius import reconcile_subscription_connectivity

        reconcile_subscription_connectivity(db, subscription_id).require_projected()
    except Exception as exc:  # pragma: no cover - operational guard
        logger.warning(
            "reauth: RADIUS reconcile failed for sub=%s: %s; session CoA deferred",
            subscription_id,
            exc,
        )
        return {
            "changed": True,
            "disconnected": 0,
            "reason": "projection_incomplete",
        }

    disconnected = 0
    try:
        disconnected = disconnect_subscription_sessions(
            db, subscription_id, reason=reason
        )
    except Exception as exc:  # pragma: no cover - kick is best-effort
        logger.warning(
            "reauth: session disconnect failed for sub=%s: %s", subscription_id, exc
        )
    logger.info(
        "reauth on identity change sub=%s reason=%s disconnected=%d",
        subscription_id,
        reason,
        disconnected,
    )
    return {"changed": True, "disconnected": disconnected}


def disconnect_account_sessions(
    db: Session, account_id: str, reason: str | None = None
) -> int:
    subscriptions = (
        db.query(Subscription)
        .filter(Subscription.subscriber_id == coerce_uuid(account_id))
        .all()
    )
    count = 0
    for sub in subscriptions:
        count += disconnect_subscription_sessions(db, str(sub.id), reason=reason)
    return count


def subscription_credentials(
    db: Session, subscription: Subscription
) -> list[AccessCredential]:
    """The active credentials that serve THIS subscription, and only this one.

    Scoping a per-service consequence by ``subscriber_id`` reaches every service
    the customer buys. That defect was already found and fixed once on the
    suspension path below (see the comment in
    ``cleanup_subscription_on_suspend``), where it took sibling *paid* services
    offline; this is the same rule, named once so the next per-subscription
    consequence inherits it instead of rediscovering it.

    Legacy credentials predate the subscription link and carry a NULL
    ``subscription_id``. Those are included only when this is the subscriber's
    ONLY serving subscription, so an unlinked credential can never be
    attributed to a sibling service that is still meant to be running.
    """
    other_serving_subscription = (
        db.query(Subscription.id)
        .filter(Subscription.subscriber_id == subscription.subscriber_id)
        .filter(Subscription.id != subscription.id)
        .filter(
            Subscription.status.in_(
                (SubscriptionStatus.active, SubscriptionStatus.pending)
            )
        )
        .first()
    )
    credential_scope = [AccessCredential.subscription_id == subscription.id]
    if other_serving_subscription is None:
        credential_scope.append(AccessCredential.subscription_id.is_(None))

    return (
        db.query(AccessCredential)
        .filter(AccessCredential.subscriber_id == subscription.subscriber_id)
        .filter(or_(*credential_scope))
        .filter(AccessCredential.is_active.is_(True))
        .all()
    )


class SubscriptionCredentialScopeError(DomainError):
    """This subscription's credentials cannot be resolved unambiguously.

    Raised rather than returning "nothing to do", because a consequence that
    was already decided and then silently applied to nothing is the failure
    mode this whole scoping rule exists to remove: the sweep counts the
    enforcement as done while the subscriber stays at full speed.
    """


@dataclass(frozen=True, slots=True)
class SubscriptionCredentialScope:
    """The credentials one subscription's enforcement acts on.

    FUP no longer writes a rate into a credential: the ``fup_states`` row is the
    throttle and the rate owner derives the rate from it. This scope only names
    which logins to project, and refuses when they cannot be told apart.
    """

    matched: int
    usernames: frozenset[str]


def subscription_credential_scope(
    db: Session, subscription_id: str
) -> SubscriptionCredentialScope:
    """Resolve one subscription's credentials without changing any of them."""
    subscription = db.get(Subscription, coerce_uuid(subscription_id))
    if subscription is None:
        raise HTTPException(status_code=404, detail="Subscription not found")
    credentials = subscription_credentials(db, subscription)
    if not credentials:
        # Distinguish "this service has no credential" from "it has one, but it
        # cannot be told apart from a sibling's". The second is the legacy
        # NULL-subscription_id case, and it is repairable — linking the
        # credential to its subscription resolves it — so name it separately.
        unlinked = (
            db.query(AccessCredential.id)
            .filter(AccessCredential.subscriber_id == subscription.subscriber_id)
            .filter(AccessCredential.subscription_id.is_(None))
            .filter(AccessCredential.is_active.is_(True))
            .first()
        )
        if unlinked is not None:
            raise SubscriptionCredentialScopeError(
                code="access.session_enforcement.credentials_ambiguous",
                message=(
                    "This subscription has no credential of its own, and the "
                    "subscriber's unlinked credentials cannot be attributed to "
                    "it while another service is still serving. Link the "
                    "credential to its subscription to resolve this."
                ),
                details={"subscription_id": str(subscription.id)},
            )
        raise SubscriptionCredentialScopeError(
            code="access.session_enforcement.no_subscription_credentials",
            message="This subscription has no active access credential to act on.",
            details={"subscription_id": str(subscription.id)},
        )
    return SubscriptionCredentialScope(
        matched=len(credentials),
        usernames=frozenset(credential.username for credential in credentials),
    )


def project_credentials_to_radius(db: Session, usernames: AbstractSet[str]) -> None:
    """Push credential rows to external RADIUS after their state is recorded.

    Idempotent and rebuildable from ``source_db``, so a failure here is drift a
    later reconcile repairs — unlike a durable throttle with no state row.
    """
    if not usernames:
        return
    from app.services.radius_population import reconcile_usernames

    reconcile_usernames(set(usernames), dry_run=False, source_db=db)


def apply_subscription_address_list_block(db: Session, subscription_id: str) -> int:
    """Apply the address-list block backup to every NAS the subscription's
    live or last-known session names.

    This is the ONLY enforcement path a non-RADIUS subscription (``login IS
    NULL``) can reach: RADIUS reject/CoA (``radius_access_state.py``,
    ``disconnect_subscription_sessions``) requires a login and therefore never
    touches it. A subscription with neither an open ``RadiusAccountingSession``
    nor a ``provisioning_nas_device_id`` has NO enforceable NAS identity at
    all, so this returns 0 with no NAS command issued — that is a real,
    unenforced block, not a benign no-op, and is logged loudly rather than
    silently so it surfaces instead of hiding a revenue-leak/compliance gap.
    See docs/FINANCIAL_ACCESS_ENFORCEMENT.md and the "non-RADIUS connectivity
    enforcement" note there for the known population and its owner.
    """
    if not _address_list_block_enabled(db):
        return 0
    subscription = db.get(Subscription, coerce_uuid(subscription_id))
    if not subscription:
        return 0
    from app.services.test_connection import access_for_subscription

    if access_for_subscription(db, subscription.id) is not None:
        return 0
    list_name = suspended_address_list(db)
    if not subscription.ipv4_address:
        logger.warning(
            "address_list_block_unenforceable",
            extra={
                "event": "address_list_block_unenforceable",
                "subscription_id": str(subscription.id),
                "reason": "no_ipv4_address",
            },
        )
        return 0
    sessions = (
        db.query(RadiusAccountingSession)
        .filter(RadiusAccountingSession.subscription_id == subscription.id)
        .filter(RadiusAccountingSession.session_end.is_(None))
        .filter(RadiusAccountingSession.status_type != AccountingStatus.stop)
        .all()
    )
    count = 0
    targets: dict[Any, NasDevice] = {}
    for session in sessions:
        nas_device = _resolve_nas_device(db, session)
        if nas_device:
            targets.setdefault(nas_device.id, nas_device)
    if not targets and subscription.provisioning_nas_device_id:
        nas_device = db.get(NasDevice, subscription.provisioning_nas_device_id)
        if nas_device:
            targets[nas_device.id] = nas_device
    if not targets:
        logger.warning(
            "address_list_block_unenforceable",
            extra={
                "event": "address_list_block_unenforceable",
                "subscription_id": str(subscription.id),
                "reason": "no_open_session_and_no_provisioning_nas_device",
                "login": subscription.login,
                "ipv4_address": subscription.ipv4_address,
            },
        )
        return 0
    for nas_device in targets.values():
        if _enforce_address_list_on_nas(
            db,
            nas_device,
            list_name,
            subscription.ipv4_address,
            add=True,
            subscription_id=subscription.id,
        ):
            count += 1
    return count


def remove_subscription_address_list_block(
    db: Session, subscription_id: str, *, require_confirmed: bool = False
) -> int:
    if not _address_list_block_enabled(db):
        return 0
    subscription = db.get(Subscription, coerce_uuid(subscription_id))
    if not subscription:
        return 0
    list_name = suspended_address_list(db)
    if not subscription.ipv4_address:
        return 0
    sessions = (
        db.query(RadiusAccountingSession)
        .filter(RadiusAccountingSession.subscription_id == subscription.id)
        .filter(RadiusAccountingSession.session_end.is_(None))
        .filter(RadiusAccountingSession.status_type != AccountingStatus.stop)
        .all()
    )
    count = 0
    targets: dict[Any, NasDevice] = {}
    for session in sessions:
        nas_device = _resolve_nas_device(db, session)
        if nas_device:
            targets.setdefault(nas_device.id, nas_device)
    if not targets and subscription.provisioning_nas_device_id:
        nas_device = db.get(NasDevice, subscription.provisioning_nas_device_id)
        if nas_device:
            targets[nas_device.id] = nas_device
    if not targets:
        # Symmetric with apply_subscription_address_list_block's warning: a
        # subscription with no enforceable NAS identity was never blocked by
        # this mechanism either, so there is nothing to remove — but say so
        # loudly rather than returning 0 unremarked, since a caller expecting
        # a lifted block otherwise has no signal that none was ever applied.
        logger.warning(
            "address_list_unblock_unenforceable",
            extra={
                "event": "address_list_unblock_unenforceable",
                "subscription_id": str(subscription.id),
                "reason": "no_open_session_and_no_provisioning_nas_device",
            },
        )
        if require_confirmed:
            raise SessionEnforcementError(
                code="access.session_enforcement.address_list_target_unknown",
                message="The service has no known NAS on which to confirm removal of its access block.",
            )
        return 0
    for nas_device in targets.values():
        if _enforce_address_list_on_nas(
            db,
            nas_device,
            list_name,
            subscription.ipv4_address,
            add=False,
            subscription_id=subscription.id,
        ):
            count += 1
        elif require_confirmed:
            raise SessionEnforcementError(
                code="access.session_enforcement.address_list_unblock_failed",
                message="The NAS did not confirm removal of the subscription address-list block.",
            )
    return count


def lift_fup_enforcement(
    db: Session,
    subscription_id: str,
    *,
    evaluated_at: datetime,
) -> dict[str, Any]:
    """Undo whatever FUP enforcement is active, then clear the FUP state row.

    Called at the quota period boundary (and on a qualifying top-up). The old
    reset path only nulled the ``FupState`` row, leaving the throttle profile /
    address-list block / suspension in place on the wire — so a subscriber
    stayed throttled or blocked indefinitely. This reverses the action recorded
    in the state *before* clearing it:

    - ``throttled`` → re-apply the captured original (or offer-effective)
      RADIUS profile and re-sync to RADIUS.
    - ``blocked``   → remove the address-list block AND resume any FUP
      suspension (both idempotent; ``blocked`` covers both apply paths).
    """
    from app.models.fup_state import FupActionStatus
    from app.services.fup_state import ClearFupRuntimeState, fup_state

    state = fup_state.get(db, subscription_id)
    if not state:
        return {"lifted": False, "reason": "no_state", "actions": []}

    prior = state.action_status
    actions: list[str] = []
    to_project: frozenset[str] = frozenset()
    subscription = db.get(Subscription, coerce_uuid(subscription_id))

    if prior == FupActionStatus.throttled:
        if subscription is not None:
            try:
                # The throttle is the ``fup_states`` row, cleared below; the rate
                # owner derives the plan rate again once it is gone. The only
                # credential write is the owner's clear of a throttle profile an
                # older version left in the slot -- an active collections
                # throttle is never touched.
                scope = subscription_credential_scope(db, str(subscription.id))
                access_rate_profile.clear_legacy_fup_slot(
                    db,
                    subscription_credentials(db, subscription),
                    state.throttle_profile_id,
                )
                to_project = scope.usernames
            except SubscriptionCredentialScopeError as exc:
                # A lift that cannot find the credential it throttled leaves the
                # subscriber slow with the state cleared below — name it.
                logger.error(
                    "FUP lift: cannot resolve credentials for %s (%s): %s",
                    subscription_id,
                    exc.code,
                    exc.message,
                )
            except Exception as exc:
                logger.warning(
                    "FUP lift: profile restore failed for %s: %s",
                    subscription_id,
                    exc,
                )
    elif prior == FupActionStatus.blocked:
        try:
            remove_subscription_address_list_block(db, subscription_id)
            actions.append("remove_block")
        except Exception as exc:
            logger.warning(
                "FUP lift: address-list unblock failed for %s: %s",
                subscription_id,
                exc,
            )
        # Resume only if a FUP suspension actually flipped the status.
        from app.services.account_lifecycle import SUSPENDED_EQUIVALENT

        if subscription is not None and subscription.status in SUSPENDED_EQUIVALENT:
            try:
                from app.models.enforcement_lock import EnforcementReason
                from app.services.account_lifecycle import restore_subscription

                restored = restore_subscription(
                    db,
                    subscription_id,
                    trigger="cap_reset",
                    resolved_by="fup_cap_reset",
                    reason=EnforcementReason.fup,
                )
                if restored:
                    actions.append("resume")
            except Exception as exc:
                logger.warning(
                    "FUP lift: resume failed for %s: %s", subscription_id, exc
                )

    fup_state.clear(
        db,
        ClearFupRuntimeState(
            subscription_id=UUID(subscription_id),
            evaluated_at=evaluated_at,
        ),
    )
    db.flush()
    if to_project:
        # The throttle is gone from the authoritative state; only now does the
        # projection derive the plan rate again.
        try:
            project_credentials_to_radius(db, to_project)
            actions.append("restore_profile")
        except Exception as exc:
            logger.warning(
                "FUP lift: profile restore failed for %s: %s", subscription_id, exc
            )
    return {"lifted": True, "prior": prior.value, "actions": actions}


# ---------------------------------------------------------------------------
# Subscription cancellation cleanup
# ---------------------------------------------------------------------------


def cleanup_subscription_on_cancel(db: Session, subscription_id: str) -> dict[str, int]:
    """Full cleanup when a subscription is canceled.

    1. Disconnect all active RADIUS sessions
    2. Deactivate RADIUS credentials
    3. Remove credentials from external RADIUS DB
    4. Release IP assignments
    5. Remove NAS user entries
    6. Clean up address list entries

    Returns:
        Dict with counts of each cleanup action
    """
    from app.models.radius import RadiusUser

    subscription = db.get(Subscription, coerce_uuid(subscription_id))
    if not subscription:
        return {"error": 1}

    stats: dict[str, int] = {
        "sessions_disconnected": 0,
        "credentials_deactivated": 0,
        "radius_users_removed": 0,
        "ip_assignments_released": 0,
        "nas_commands_sent": 0,
    }

    # Pre-change backup BEFORE the destructive cancel mutations (credential
    # deactivation + the IP null at the bottom, the R2 "only copy" risk).
    # Best-effort: capture never raises into the cancel path.
    from app.services.connectivity_backup import capture_connectivity_state

    capture_connectivity_state(db, subscription.subscriber_id, reason="cancel")

    # 1. Deactivate source credentials and project before any CoA consequence.
    credentials = (
        db.query(AccessCredential)
        .filter(AccessCredential.subscriber_id == subscription.subscriber_id)
        .filter(AccessCredential.is_active.is_(True))
        .all()
    )
    # Only deactivate if no other active subscriptions for this subscriber
    other_active = (
        db.query(Subscription)
        .filter(Subscription.subscriber_id == subscription.subscriber_id)
        .filter(Subscription.id != subscription.id)
        .filter(Subscription.status.in_(["active", "pending"]))
        .first()
    )
    if not other_active:
        for cred in credentials:
            cred.is_active = False
            cred.deactivation_reason = "service_ended"
            stats["credentials_deactivated"] += 1
        # 3. Remove from external RADIUS DB
        _remove_credentials_from_external_radius(db, credentials)
        # Remove internal RadiusUser records
        for cred in credentials:
            radius_users = (
                db.query(RadiusUser)
                .filter(RadiusUser.access_credential_id == cred.id)
                .all()
            )
            for ru in radius_users:
                ru.is_active = False
                stats["radius_users_removed"] += 1

    # 2. Disconnect only after every configured projection target committed.
    try:
        stats["sessions_disconnected"] = disconnect_subscription_sessions(
            db,
            subscription_id,
            reason="canceled",
        )
    except Exception as exc:
        logger.warning("Session disconnect on cancel failed: %s", exc)

    # 4. Clear IP from subscription (IP assignments are now subscriber-level)
    # IP assignments are managed independently of subscriptions
    subscription.ipv4_address = None
    subscription.ipv6_address = None

    # 5. Remove NAS user entries
    if subscription.provisioning_nas_device_id:
        nas_device = db.get(NasDevice, subscription.provisioning_nas_device_id)
        if nas_device:
            try:
                from app.services.connection_type_provisioning import (
                    build_nas_provisioning_commands,
                )

                profile = _resolve_plan_profile(db, subscription)
                commands = build_nas_provisioning_commands(
                    db,
                    subscription,
                    nas_device,
                    profile=profile,
                    action="delete",
                )
                # A PPPoE cancellation yields no commands by design: the NAS
                # holds no per-customer record, so there is nothing to clean up
                # and no reason to open an SSH session to every NAS on every
                # cancel. Pre-existing shadowing secrets are retired per NAS
                # through network.nas_local_secret_boundary's reviewed cleanup,
                # not implicitly here.
                if commands:
                    with DeviceProvisioner.ssh_session(nas_device) as ssh:
                        for cmd in commands:
                            try:
                                ssh.execute(cmd)
                                stats["nas_commands_sent"] += 1
                            except Exception as cmd_exc:
                                logger.warning(
                                    "NAS cleanup command failed: %s", cmd_exc
                                )
            except Exception as exc:
                logger.warning(
                    "NAS cleanup failed for subscription %s: %s", subscription_id, exc
                )

    # 6. Remove address list entries
    try:
        remove_subscription_address_list_block(db, subscription_id)
    except Exception as exc:
        logger.warning("Address list cleanup failed: %s", exc)

    db.flush()
    logger.info(
        "Subscription %s cancellation cleanup: %s",
        subscription_id,
        stats,
    )
    return stats


def cleanup_subscription_on_suspend(
    db: Session, subscription_id: str
) -> dict[str, int]:
    """Cleanup when a subscription is suspended.

    NOT called by the live suspend path. `subscription_suspended` is instead
    handled by `events.handlers.enforcement._enforce_subscription_block`
    (RADIUS reject-state + `reconcile_subscription_connectivity`) followed by
    the async `enforcement_scheduled.cleanup_subscription_block_sessions` task
    (session disconnect + `apply_subscription_address_list_block`). This
    function is exercised directly by tests
    (`tests/test_access_enforcement_strays.py`) for its sibling-credential
    scoping logic (S2: suspending one subscription must not remove RADIUS rows
    for the customer's OTHER paid subscriptions) but is not wired into either
    path above. Whether it should replace, feed, or be retired in favor of the
    live path is an open architectural question — deliberately left alone
    here rather than merged speculatively, since doing so would change live
    suspend/restore behavior for the whole subscriber base, not just the
    non-RADIUS cohort this change targets.

    Unlike cancellation, suspension is reversible so we:
    1. Disconnect all active RADIUS sessions
    2. Deactivate RadiusUser records (prevents new auth)
    3. Remove credentials from external RADIUS DB
    4. Optionally add to blocked address list

    Credentials themselves remain active for when the subscription
    is restored.

    Returns:
        Dict with counts of each cleanup action
    """
    from app.models.radius import RadiusUser

    subscription = db.get(Subscription, coerce_uuid(subscription_id))
    if not subscription:
        return {"error": 1}

    stats: dict[str, int] = {
        "sessions_disconnected": 0,
        "radius_users_deactivated": 0,
        "external_radius_removed": 0,
        "address_list_blocked": 0,
    }

    # Pre-change backup BEFORE the suspend mutations (RadiusUser deactivation +
    # external RADIUS removal). Best-effort: never raises into the suspend path.
    from app.services.connectivity_backup import capture_connectivity_state

    capture_connectivity_state(db, subscription.subscriber_id, reason="suspend")

    # 1. Deactivate RadiusUser source state for this subscription.
    # This prevents new authentication attempts while suspended
    radius_users = (
        db.query(RadiusUser)
        .filter(RadiusUser.subscription_id == subscription.id)
        .filter(RadiusUser.is_active.is_(True))
        .all()
    )
    for ru in radius_users:
        ru.is_active = False
        stats["radius_users_deactivated"] += 1

    # 3. Remove THIS SUBSCRIPTION's credentials from the external RADIUS DB.
    #
    # This used to query by subscriber_id and hard-DELETE radcheck/radreply/
    # radusergroup for every credential the subscriber owned — so suspending one
    # service (for any reason, including a correct prepaid suspension) took the
    # customer's OTHER PAID SERVICES offline too, until the next populate() sweep
    # rebuilt them. Step 2 above already scopes to subscription.id; step 3 did not.
    #
    # Legacy credentials predate the subscription link and carry a NULL
    # subscription_id. Those still have to be removed, or suspension would stop
    # working for the customers who have them — but only when this is the
    # subscriber's ONLY live subscription, so an unlinked credential can never be
    # attributed to a sibling service that is still paid for.
    # A sibling that should still be ON. A suspended sibling needs no protection —
    # its own credentials are meant to be gone.
    credentials = subscription_credentials(db, subscription)
    projection_ready = True
    if credentials:
        try:
            _remove_credentials_from_external_radius(db, credentials)
            stats["external_radius_removed"] = len(credentials)
        except Exception as exc:
            projection_ready = False
            logger.warning("External RADIUS removal on suspend failed: %s", exc)

    # 2. CoA only follows a complete multi-target projection.
    if projection_ready:
        try:
            stats["sessions_disconnected"] = disconnect_subscription_sessions(
                db,
                subscription_id,
                reason="suspended",
            )
        except Exception as exc:
            logger.warning("Session disconnect on suspend failed: %s", exc)
    else:
        logger.error(
            "Session disconnect deferred for subscription %s: external RADIUS "
            "projection is incomplete",
            subscription_id,
        )

    # 4. Apply address list block if configured
    try:
        stats["address_list_blocked"] = apply_subscription_address_list_block(
            db, subscription_id
        )
    except Exception as exc:
        logger.warning("Address list block on suspend failed: %s", exc)

    db.flush()
    logger.info(
        "Subscription %s suspension cleanup: %s",
        subscription_id,
        stats,
    )
    return stats


def restore_subscription_connectivity(
    db: Session, subscription_id: str
) -> dict[str, int]:
    """Restore RADIUS connectivity when a subscription is resumed.

    Reverses the suspension cleanup:
    1. Reactivate RadiusUser records
    2. Sync credentials back to external RADIUS DB
    3. Remove address list blocks

    Returns:
        Dict with counts of each restore action
    """
    from app.models.radius import RadiusUser
    from app.services.radius import reconcile_subscription_connectivity

    subscription = db.get(Subscription, coerce_uuid(subscription_id))
    if not subscription:
        return {"error": 1}

    stats: dict[str, int] = {
        "radius_users_reactivated": 0,
        "external_radius_synced": 0,
        "address_list_unblocked": 0,
    }

    # Pre-change backup BEFORE the restore mutations (RadiusUser reactivation +
    # external re-sync). Best-effort: never raises into the restore path.
    from app.services.connectivity_backup import capture_connectivity_state

    capture_connectivity_state(db, subscription.subscriber_id, reason="restore")

    # 1. Reactivate RadiusUser records
    radius_users = (
        db.query(RadiusUser)
        .filter(RadiusUser.subscription_id == subscription.id)
        .filter(RadiusUser.is_active.is_(False))
        .all()
    )
    for ru in radius_users:
        ru.is_active = True
        stats["radius_users_reactivated"] += 1

    # 2. Sync credentials back to external RADIUS
    result = reconcile_subscription_connectivity(db, subscription_id)
    result.require_projected()
    stats["external_radius_synced"] = result.external_credentials_synced

    # 3. Remove address list blocks
    stats["address_list_unblocked"] = remove_subscription_address_list_block(
        db, subscription_id
    )

    db.flush()
    logger.info(
        "Subscription %s restore cleanup: %s",
        subscription_id,
        stats,
    )
    return stats


def _remove_credentials_from_external_radius(
    db: Session, credentials: list[AccessCredential]
) -> None:
    """Request convergence from the sole external RADIUS projection owner."""
    if not credentials:
        return
    from app.services.radius_population import reconcile_usernames

    reconcile_usernames(
        {credential.username for credential in credentials if credential.username},
        dry_run=False,
        source_db=db,
    )
