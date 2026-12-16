# CI/CD pipeline

The `CI` workflow is the deployment-quality owner for pull requests targeting
`main` or a batch branch, merge groups, and pushes to the `main` release trunk.
There is no `dev` branch: releases are selected from `main` by SHA and reach
each environment by immutable digest. See
`docs/runbooks/STAGING_PROMOTION.md`.

`main` is the machine-owned integration and release branch: the repository
default branch and the only protected one, carrying 19 required status
contexts with `strict` and `enforce_admins` enabled, and refusing force pushes
and deletion. Batch branches (`integration/**`, `consolidate/**`) are
short-lived assembly branches that run the same required gates; they are not a
second trunk and nothing is promoted from one branch to another. The single
trunk is enforced against the workflow triggers and the tracked normative
documents together by
`tests/architecture/test_single_trunk_contract.py`, which fails if either side
revives the retired `feature -> dev -> main` hop.

## Required gates

Application changes retain all release gates:

- lint, formatting, typing, import-boundary, pre-commit, and blocking security
  checks;
- the complete non-integration suite, split deterministically across four
  runners, plus the architecture suite split across two four-worker runners;
- Alembic and integration tests against PostgreSQL before merge and again on
  the resulting `main` push whenever the change can affect backend or
  deployed-schema behavior; and
- one production Docker build followed by migration and health checks.

Pull requests receive the Docker migration and health gate. Branch pushes do
not repeat that build in CI. Application images are published only by the
explicit `Build release candidate once` workflow, which is dispatched against a
chosen `main` SHA; `ghcr.yml` publishes only the pinned GenieACS runtime. A
candidate receives only its immutable digest; `latest` is attached solely by
`Promote staged digest for production`, after staging acceptance. The BuildKit
cache scope `dotmac-sub-application` is shared by pre-merge validation and
publication so unchanged layers are reused without unrelated builds
overwriting the cache history. Docker validation starts after change
classification and runs alongside the test gates. It is independent evidence,
so it may be green while another required context is red; branch protection
still requires the complete set before merge.

CI pulls its PostGIS 16/3.4 and Redis 7 services and BuildKit bootstrap image
through Google's public Docker Hub cache at `mirror.gcr.io`. BuildKit also uses
that mirror for Docker Hub base images, including the existing Python image.
The RADIUS runtime integration test pulls its Ubuntu 24.04 container from the
same cache; containers launched inside tests do not inherit BuildKit's mirror.
Service containers start before workflow steps, so a later Docker login cannot
repair their image-download failures. This covers both service startup and
builder startup when Docker Hub rejects anonymous pulls. These are the same
upstream images; the Linux amd64 manifests were checked for digest parity when
the mirror was introduced. Recheck parity when changing an image reference.
If image downloads fail, distinguish registry authentication/rate limits from
application, migration, or test failures before retrying the failed jobs. A
mirror failure remains a failed check; no validation gate is bypassed.

Browser E2E remains nightly and manually dispatchable in `e2e.yml` and is not
a per-change merge gate. Its current image reference is `sha-<short-commit>`,
but no active publisher creates that tag: release candidates publish
`candidate-<full-commit>` and `ghcr.yml` publishes only GenieACS. E2E image
resolution therefore remains a known follow-up until the consumer and
publisher contracts are aligned.

## Dependency reuse

`python-environment` is the only CI job that installs Poetry or resolves
dependencies. Poetry 2.4.1 is pinned and cached by exact runner Python version.
Its installation and the exact project environment are packed into a one-day
workflow artifact and restored by the local `setup-ci-python` composite action.
The project environment cache is keyed by operating system, exact Python
version, Poetry version, `poetry.lock`, and `pyproject.toml`. Parallel jobs
therefore do not reinstall Poetry or the dependency set. Both setup paths first
remove the repository's workstation-only `.venv` symlink from the runner
checkout so the CI environment is always created inside the writable workspace.

The production image installs only Poetry's `main` dependency group. Test,
lint, type-check, browser, and pre-commit tools belong only to
`dependency-groups.dev`; do not duplicate them under
`project.optional-dependencies`, because Poetry then records those packages in
the main lock group and includes them in `poetry install --only main`.

## Change classification

A change is documentation-only only when every changed path is under `docs/`
or is a Markdown file. Required check names still report, but application
tests, PostgreSQL services, Docker builds, and security scans do no heavy work.
Backend application, dependency, workflow, migration, integration-fixture, and
integration-test changes receive the PostgreSQL pipeline. Documentation,
template, static-asset, mobile-only, and non-integration-test-only changes keep
the stable required PostgreSQL check names but avoid provisioning PostgreSQL.
The classifier fails closed for empty, unknown, or mixed change sets. Manual
runs always execute the full pipeline.

## PostgreSQL integration sharding

When PostgreSQL evidence is required, four isolated runners each migrate a
disposable PostGIS database through the real Alembic chain and execute one
deterministic file-level integration shard. The required `PostgreSQL Gate`
reports success only when every shard succeeds. Sharding changes wall-clock
latency, not the accepted test set or deployed-schema authority; every file
under `tests/integration/` is selected exactly once.

## Unit-test sharding

`scripts/ci/select_test_shard.py` assigns every non-integration,
non-architecture test file to exactly one of four shards. The first run uses
source size as a deterministic fallback. Every completed run records aggregate
execution time per test file, combines the four records, and stores the small
duration index in the GitHub Actions cache. Later runs greedily balance by those
measured durations, while new files retain the source-size fallback. Each shard
still uses exactly four pytest-xdist workers. A worker crash fails the shard
without a silent restart, and `pytest-timeout` terminates any individual test
that exceeds 180 seconds while emitting thread stacks for diagnosis. The
worker count and timeout can be overridden locally through
`CI_UNIT_TEST_WORKERS` and `CI_TEST_TIMEOUT_SECONDS`; CI retains the checked-in
defaults. Coverage data from all shards is combined before the XML report is
published.

Architecture guards remain a separate required group. Every architecture test
module is assigned to exactly one of two runners by a deterministic source-size
partition. Each runner uses four pytest workers. The stable `Architecture Tests`
check passes only when both runners pass, including on a rerun. This keeps the
full architecture suite in the merge gate while bounding each runner's work.
Both runners invoke `make test-architecture` with their shard selection; running
that Make target locally without a shard still executes the complete suite.
High-volume static guards share a worker-local index of file listings, source
text, and parsed ASTs, and each runner reports its 50 slowest checks.

GitHub-hosted CI owns every full pytest suite. Deployment hosts are runtime
acceptance environments, not test runners: production refuses every pytest
invocation, while staging permits only a serial selection of at most ten
explicit Python test files for focused diagnosis. Full-suite Make targets and
direct pytest collection both evaluate the non-secret `APP_ENV` and
`SERVER_NAME` host markers before heavy setup begins. This preserves the same
required checks without allowing validation load to starve the deployed app,
workers, or database.

The deployment owner independently verifies the exact immutable image revision
before mutating a host. `scripts/deploy.sh` requires successful `CI` and
`Mobile CI` push workflow runs for that full SHA on `main`, in staging and in
production alike — both environments release from the one trunk and are kept
apart by digest and host contract, not by branch. It performs this GitHub API check before the database backup,
migrations, or service replacement. The on-host schema, integration-readiness,
web-health, and worker-health gates are runtime acceptance checks, not pytest.

The staging runner uses the dedicated persistent worktree
`/home/dotmac/deploy-worktrees/dotmac-sub-staging`. Interactive development,
agents, and diagnostic edits must use other worktrees. Sharing a checkout lets
development writes race deployment verification, so the workflow pins the
dedicated path and refuses tracked changes rather than discarding them. After
verifying the fetched `origin/main` commit, it checks out the exact candidate at
detached `HEAD`; it never moves a local branch pointer. Local branch history is
therefore preserved but cannot become deployment authority or block an
otherwise valid immutable candidate.

Each unit-test shard and architecture shard also has a 30-minute job timeout.
The per-test watchdog catches a blocked unit test first; the job timeout remains
the outer guard for collection, environment, plugin, and architecture-suite
failures that occur outside an individual unit test.
