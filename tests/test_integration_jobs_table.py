"""Integration job list totals and latest runs are independent of page size."""

from datetime import UTC, datetime, timedelta

from app.models.integration import (
    IntegrationJob,
    IntegrationJobType,
    IntegrationRun,
    IntegrationTarget,
)
from app.services.integration import (
    INTEGRATION_JOBS_LIST,
    INTEGRATION_TARGETS_LIST,
    integration_jobs,
    integration_runs,
    integration_targets,
)
from app.services.web_integration_syncs import (
    SYNC_PROFILES_LIST,
    build_syncs_index_data,
)


def test_jobs_list_counts_all_jobs_and_fetches_one_page(db_session):
    target = IntegrationTarget(name="Test target")
    db_session.add(target)
    db_session.flush()
    jobs = [
        IntegrationJob(target_id=target.id, name=f"Job {index:02d}", is_active=False)
        for index in range(26)
    ]
    db_session.add_all(jobs)
    db_session.flush()
    started_at = datetime(2026, 1, 1, tzinfo=UTC)
    runs = (
        IntegrationRun(job_id=jobs[0].id, started_at=started_at),
        IntegrationRun(job_id=jobs[0].id, started_at=started_at + timedelta(days=1)),
    )
    db_session.add_all(runs)
    db_session.flush()

    first = integration_jobs.read_page(
        db_session,
        list_query=INTEGRATION_JOBS_LIST.build_query(search=None, filters={}),
    )
    second = integration_jobs.read_page(
        db_session,
        list_query=INTEGRATION_JOBS_LIST.build_query(search=None, filters={}, page=2),
    )
    assert first.stats.total == 26
    assert first.stats.active == 0
    assert first.page_meta.total_items == 26
    assert len(first.jobs) == 25
    assert [job.name for job in second.jobs] == ["Job 25"]

    latest = integration_runs.latest_for_jobs(
        db_session, job_ids=tuple(job.id for job in first.jobs)
    )
    assert len(latest) == 1
    assert latest[jobs[0].id].id == runs[1].id


def test_targets_list_counts_all_targets_and_batches_job_counts(db_session):
    targets = [IntegrationTarget(name=f"Target {index:02d}") for index in range(26)]
    db_session.add_all(targets)
    db_session.flush()
    db_session.add(
        IntegrationJob(target_id=targets[0].id, name="One job", is_active=False)
    )
    db_session.flush()

    first = integration_targets.read_page(
        db_session,
        list_query=INTEGRATION_TARGETS_LIST.build_query(search=None, filters={}),
    )
    second = integration_targets.read_page(
        db_session,
        list_query=INTEGRATION_TARGETS_LIST.build_query(
            search=None, filters={}, page=2
        ),
    )
    assert first.stats.total == 26
    assert first.stats.active == 26
    assert first.page_meta.total_items == 26
    assert first.page_meta.total_pages == 2
    assert first.job_counts[targets[0].id] == 1
    assert [target.name for target in second.targets] == ["Target 25"]


def test_sync_profiles_page_and_global_kpis(db_session):
    target = IntegrationTarget(name="Sync target")
    db_session.add(target)
    db_session.flush()
    jobs = [
        IntegrationJob(
            target_id=target.id,
            name=f"Sync {index:02d}",
            job_type=IntegrationJobType.sync,
            direction="pull" if index == 0 else "push",
            is_active=index == 0,
        )
        for index in range(26)
    ]
    db_session.add_all(jobs)
    db_session.flush()
    db_session.add(
        IntegrationRun(job_id=jobs[-1].id, started_at=datetime(2026, 1, 1, tzinfo=UTC))
    )
    db_session.flush()

    second = build_syncs_index_data(
        db_session,
        list_query=SYNC_PROFILES_LIST.build_query(search=None, filters={}, page=2),
    )
    assert second.page_meta.total_items == 26
    assert second.page_meta.total_pages == 2
    assert [row["job"].name for row in second.sync_rows] == ["Sync 25"]
    assert second.sync_rows[0]["last_run"].is_present
    assert second.sync_kpis["total"].value.value == 26
    assert second.sync_kpis["active"].value.value == 1
    assert second.sync_kpis["pull"].value.value == 1

    filtered = build_syncs_index_data(
        db_session,
        list_query=SYNC_PROFILES_LIST.build_query(
            search=None, filters={"direction": "pull", "active": "true"}
        ),
    )
    assert filtered.page_meta.total_items == 1
    assert [row["job"].name for row in filtered.sync_rows] == ["Sync 00"]
