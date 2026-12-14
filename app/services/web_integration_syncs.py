"""Web helpers for generic integration sync profiles."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlencode

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.integration import (
    IntegrationJob,
    IntegrationJobType,
    IntegrationRecord,
    IntegrationRun,
    IntegrationScheduleType,
)
from app.schemas.status_presentation import StatusTone
from app.services import integration as integration_service
from app.services.common import coerce_uuid
from app.services.list_query import (
    ListDefinition,
    ListFieldDefinition,
    ListQuery,
    PageMeta,
)
from app.services.ui_contracts import Action, Kpi, StateValue
from app.services.web_integrations import _parse_json

# A sync profile whose newest run is older than this multiple of its scheduled
# interval is reported stale — the freshness signal an integration owner needs
# to spot a wedged puller before the failure count climbs.
_STALE_INTERVAL_MULTIPLE = 2

SYNC_PROFILES_LIST = ListDefinition(
    key="integration-sync-profiles",
    fields=(
        ListFieldDefinition("name", "Profile", searchable=True, sortable=True),
        ListFieldDefinition("created_at", "Created", sortable=True),
        ListFieldDefinition("direction", "Direction", filterable=True),
        ListFieldDefinition("active", "State", filterable=True),
    ),
    default_sort="name",
    default_sort_dir="asc",
)


@dataclass(frozen=True, slots=True)
class SyncsListPage:
    sync_rows: tuple[dict[str, Any], ...]
    sync_kpis: dict[str, Kpi]
    daily_counts: list[dict[str, Any]]
    failed_records: list[IntegrationRecord]
    list_query: ListQuery
    page_meta: PageMeta

    def to_context(self) -> dict[str, object]:
        return {
            "sync_rows": self.sync_rows,
            "sync_kpis": self.sync_kpis,
            "daily_counts": self.daily_counts,
            "failed_records": self.failed_records,
            "list_query": self.list_query,
            "page_meta": self.page_meta,
        }


def _enum_value(value: Any) -> str:
    return value.value if hasattr(value, "value") else str(value or "")


def _daily_counts(db: Session, days: int = 14) -> list[dict[str, Any]]:
    since = datetime.now(UTC) - timedelta(days=days)
    rows = (
        db.query(
            func.date(IntegrationRun.started_at).label("day"),
            IntegrationJob.direction,
            IntegrationRun.status,
            func.count(IntegrationRun.id),
        )
        .join(IntegrationJob, IntegrationJob.id == IntegrationRun.job_id)
        .filter(IntegrationRun.started_at >= since)
        .group_by("day", IntegrationJob.direction, IntegrationRun.status)
        .order_by("day")
        .all()
    )
    return [
        {
            "day": str(day),
            "direction": direction or "sync",
            "status": _enum_value(status),
            "count": count,
        }
        for day, direction, status, count in rows
    ]


def _syncs_cohort_url(
    *, direction: str | None = None, active: bool | None = None
) -> str:
    """Drill-down to the sync list filtered to exactly the cohort a KPI counts.

    ``direction`` and ``active`` are the same filters the index route honours, so
    a headline count and the profiles it summarises never diverge (KPI-parity).
    """
    params = {
        "direction": direction,
        "active": "true" if active else None,
    }
    query = urlencode({key: value for key, value in params.items() if value})
    return "/admin/integrations/syncs" + (f"?{query}" if query else "")


def _last_run_state(job: IntegrationJob, runs: list[IntegrationRun]) -> StateValue:
    """Freshness of a sync profile's newest run as a State contract value.

    Never-run profiles resolve to ``unknown`` (no run instant exists yet) so the
    template shows an explicit absence rather than a zero/date stand-in; an
    interval profile whose newest run is past its staleness window resolves to
    ``stale`` so a wedged puller is visible before failures accrue.
    """
    latest = runs[0] if runs else None
    started = getattr(latest, "started_at", None) if latest else None
    if started is None:
        return StateValue.unknown()
    if started.tzinfo is None:
        started = started.replace(tzinfo=UTC)
    interval = (
        job.interval_minutes
        if job.schedule_type == IntegrationScheduleType.interval
        else None
    )
    if interval and datetime.now(UTC) - started > timedelta(
        minutes=interval * _STALE_INTERVAL_MULTIPLE
    ):
        return StateValue.stale(started, as_of=started)
    return StateValue.present(started, as_of=started)


def _run_action(job: IntegrationJob) -> Action:
    """Manual-run eligibility owned here, mirroring the route's disabled guard
    (``sync_run`` refuses inactive jobs) so the button is never offered on a
    profile the backend would reject."""
    retired = integration_service.is_retired_capability_job(job)
    active = bool(job.is_active) and not retired
    return Action(
        key="run",
        label="Run",
        allowed=active,
        reason=(
            None
            if active
            else "Capability retired"
            if retired
            else "Profile is disabled"
        ),
        permission="system:settings:write",
        tone=StatusTone.info if active else StatusTone.neutral,
    )


def _sync_row(job: IntegrationJob, runs: list[IntegrationRun]) -> dict[str, Any]:
    latest = runs[0] if runs else None
    return {
        "job": job,
        "last_run": _last_run_state(job, runs),
        "status_val": (latest.status.value if latest and latest.status else "never"),
        "run_action": _run_action(job),
    }


def build_syncs_index_data(
    db: Session,
    *,
    list_query: ListQuery,
) -> SyncsListPage:
    """Page sync profiles before fetching their latest run and KPI summaries."""
    if list_query.definition != SYNC_PROFILES_LIST:
        raise ValueError("Sync profiles list definition is required")
    conditions = [IntegrationJob.job_type == IntegrationJobType.sync]
    if list_query.search:
        escaped = (
            list_query.search.replace("\\", "\\\\")
            .replace("%", "\\%")
            .replace("_", "\\_")
        )
        conditions.append(IntegrationJob.name.ilike(f"%{escaped}%", escape="\\"))
    if direction := list_query.filter_value("direction"):
        if direction not in {"pull", "push", "sync"}:
            raise ValueError("Unsupported sync direction")
        conditions.append(IntegrationJob.direction == direction)
    if active := list_query.filter_value("active"):
        if active not in {"true", "false"}:
            raise ValueError("active must be true or false")
        conditions.append(IntegrationJob.is_active.is_(active == "true"))

    total = (
        db.scalar(select(func.count()).select_from(IntegrationJob).where(*conditions))
        or 0
    )
    page_meta = PageMeta.from_query(list_query, total)
    effective_query = list_query.with_page(page_meta.page)
    sort_column = {
        "name": IntegrationJob.name,
        "created_at": IntegrationJob.created_at,
    }[effective_query.sort_by]
    order = (
        sort_column.asc() if effective_query.sort_dir == "asc" else sort_column.desc()
    )
    sync_jobs = tuple(
        db.scalars(
            select(IntegrationJob)
            .where(*conditions)
            .order_by(order, IntegrationJob.id.desc())
            .limit(effective_query.per_page)
            .offset(effective_query.offset)
        ).all()
    )
    latest_runs = integration_service.integration_runs.latest_for_jobs(
        db, job_ids=tuple(job.id for job in sync_jobs)
    )
    failed_records = (
        db.query(IntegrationRecord)
        .filter(IntegrationRecord.status == "failed")
        .order_by(IntegrationRecord.created_at.desc())
        .limit(10)
        .all()
    )
    global_total, active_count, pull_count, push_count = db.execute(
        select(
            func.count(IntegrationJob.id),
            func.count(IntegrationJob.id).filter(IntegrationJob.is_active.is_(True)),
            func.count(IntegrationJob.id).filter(IntegrationJob.direction == "pull"),
            func.count(IntegrationJob.id).filter(IntegrationJob.direction == "push"),
        ).where(IntegrationJob.job_type == IntegrationJobType.sync)
    ).one()
    sync_rows = tuple(
        _sync_row(job, [latest_runs[job.id]] if job.id in latest_runs else [])
        for job in sync_jobs
    )
    sync_kpis = {
        "total": Kpi(
            label="Profiles",
            value=StateValue.present(int(global_total)),
            cohort_url=_syncs_cohort_url(),
        ),
        "active": Kpi(
            label="Active",
            value=StateValue.present(int(active_count)),
            cohort_url=_syncs_cohort_url(active=True),
            tone=StatusTone.positive,
        ),
        "pull": Kpi(
            label="Pull",
            value=StateValue.present(int(pull_count)),
            cohort_url=_syncs_cohort_url(direction="pull"),
            tone=StatusTone.info,
        ),
        "push": Kpi(
            label="Push",
            value=StateValue.present(int(push_count)),
            cohort_url=_syncs_cohort_url(direction="push"),
            tone=StatusTone.warning,
        ),
    }
    return SyncsListPage(
        sync_rows=sync_rows,
        sync_kpis=sync_kpis,
        daily_counts=_daily_counts(db),
        failed_records=failed_records,
        list_query=effective_query,
        page_meta=page_meta,
    )


def build_sync_detail_data(db: Session, job_id: str) -> dict[str, Any]:
    job = db.get(IntegrationJob, coerce_uuid(job_id))
    if job is None:
        raise ValueError("Sync profile not found")
    runs = (
        db.query(IntegrationRun)
        .filter(IntegrationRun.job_id == job.id)
        .order_by(IntegrationRun.started_at.desc())
        .limit(50)
        .all()
    )
    run_ids = [run.id for run in runs[:5]]
    records = []
    if run_ids:
        records = (
            db.query(IntegrationRecord)
            .filter(IntegrationRecord.run_id.in_(run_ids))
            .order_by(IntegrationRecord.created_at.desc())
            .limit(100)
            .all()
        )
    return {
        "job": job,
        "runs": runs,
        "records": records,
        "retired_capability": integration_service.is_retired_capability_job(job),
    }


def update_sync_profile(
    db: Session,
    job_id: str,
    *,
    schedule_type: str,
    interval_minutes: str | None,
    trigger_mode: str | None,
    mapping_config: str | None,
    filter_config: str | None,
    page_size: str | None = None,
    max_pages: str | None = None,
    sync_comments: bool | None = None,
    mapping_primary: str | None = None,
    mapping_fallback: str | None = None,
    mapping_ambiguous: str | None = None,
    conflict_policy: str | None,
    is_active: bool,
) -> IntegrationJob:
    job = db.get(IntegrationJob, coerce_uuid(job_id))
    if job is None:
        raise ValueError("Sync profile not found")
    if integration_service.is_retired_capability_job(job):
        raise ValueError("Capability retired")
    interval_value = int(interval_minutes) if interval_minutes else None
    if schedule_type == "interval" and not interval_value:
        raise ValueError("interval_minutes is required for interval schedules")
    job.schedule_type = IntegrationScheduleType(schedule_type)
    job.interval_minutes = interval_value
    job.trigger_mode = (trigger_mode or "").strip() or None
    job.mapping_config = _parse_json(mapping_config, "mapping_config")
    job.filter_config = _parse_json(filter_config, "filter_config")
    job.conflict_policy = (conflict_policy or "").strip() or None
    job.is_active = is_active
    db.commit()
    db.refresh(job)
    return job


def trigger_sync_job(job_id: str) -> None:
    from app.tasks.integrations import run_integration_job

    run_integration_job.delay(job_id, "manual")
