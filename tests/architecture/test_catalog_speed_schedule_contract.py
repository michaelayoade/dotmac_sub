"""One owner per scheduling concern."""

import ast
import re
from pathlib import Path

import pytest

from app.services.sot_registry.registry import all_services, service_relationship
from tests.architecture.source_index import python_files, source_text

ROOT = Path(__file__).resolve().parents[2]
CATALOG = "app/services/catalog_speed_schedule.py"
WORKER = "app/services/speed_schedule_worker.py"


def test_schedule_commands_have_distinct_registered_owners() -> None:
    for name, concern, path in (
        ("catalog.speed_schedule", "offer speed schedule", CATALOG),
        ("access.speed_schedule_worker", "scheduled rate reconciliation", WORKER),
    ):
        assert [
            (service.name, service.module, item.canonical_writer)
            for service in all_services()
            if service.contract
            for item in service.contract.concerns
            if item.name == concern and item.canonical_writer
        ] == [(name, path.removesuffix(".py").replace("/", "."), name)]


def test_schedule_rate_comes_from_the_rate_resolver() -> None:
    worker = service_relationship("access.speed_schedule_worker")
    resolver = service_relationship("access.rate_profile")
    assert resolver.module == "app.services.access_rate_profile"
    assert resolver.name in worker.depends_on
    assert worker.contract
    assert [
        item.owner
        for item in worker.contract.authoritative_inputs
        if item.name == "effective access limit"
    ] == [resolver.name]


def _name(node: ast.AST) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return ""


def _writes(source: str) -> set[tuple[str, int]]:
    """Classify writes by the required owner, including ORM and literal SQL."""
    tree = ast.parse(source)
    models = {"SpeedScheduleState"}
    models.update(
        node.asname
        for node in ast.walk(tree)
        if isinstance(node, ast.alias) and node.name in models and node.asname
    )

    def touches_state(expr: ast.AST) -> bool:
        return any(_name(part) in models for part in ast.walk(expr))

    # Track rows loaded before edits or deletes, not just constructors.
    rows = {
        node.targets[0].id
        for node in ast.walk(tree)
        if isinstance(node, ast.Assign)
        and isinstance(node.targets[0], ast.Name)
        and touches_state(node.value)
    }
    rows.update(
        node.arg
        for node in ast.walk(tree)
        if isinstance(node, ast.arg)
        and node.annotation
        and touches_state(node.annotation)
    )
    hits: set[tuple[str, int]] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Attribute, ast.Subscript)) and isinstance(
            node.ctx, (ast.Store, ast.Del)
        ):
            if any(_name(part) == "speed_schedule" for part in ast.walk(node)):
                hits.add((CATALOG, node.lineno))
            if _name(node.value) in rows or touches_state(node.value):
                hits.add((WORKER, node.lineno))
        if isinstance(node, ast.Call):
            name = _name(node.func)
            if name in models or (
                name
                in {
                    "insert",
                    "pg_insert",
                    "update",
                    "delete",
                    "merge",
                    "add",
                    "add_all",
                    "bulk_insert_mappings",
                    "bulk_update_mappings",
                    "setattr",
                }
                and (
                    touches_state(node) or any(_name(arg) in rows for arg in node.args)
                )
            ):
                hits.add((WORKER, node.lineno))
            if name in {
                "values",
                "update",
                "setattr",
                "delattr",
                "CatalogOffer",
                "bulk_update_mappings",
                "bulk_insert_mappings",
            } and any(
                (isinstance(part, ast.keyword) and part.arg == "speed_schedule")
                or (isinstance(part, ast.Constant) and part.value == "speed_schedule")
                or _name(part) == "speed_schedule"
                for part in ast.walk(node)
            ):
                hits.add((CATALOG, node.lineno))
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            sql = " ".join(node.value.lower().replace('"', "").split())
            if re.search(
                r"\b(update|insert into|delete from|truncate)\s+(?:\w+\.)?speed_schedule_states\b",
                sql,
            ):
                hits.add((WORKER, node.lineno))
            if re.search(
                r"\b(update|insert into)\s+(?:\w+\.)?catalog_offers\b[^;]*\bspeed_schedule\b",
                sql,
            ):
                hits.add((CATALOG, node.lineno))
    return hits


def test_only_registered_owners_write_schedule_data() -> None:
    writers: set[str] = set()
    violations: list[str] = []
    for root in ("app", "scripts"):
        for path in python_files(ROOT / root):
            source = source_text(path).removeprefix("\ufeff")
            if (
                "speed_schedule" not in source.lower()
                and "SpeedScheduleState" not in source
            ):
                continue
            rel = path.relative_to(ROOT).as_posix()
            for owner, line in sorted(_writes(source)):
                writers.add(rel)
                if rel != owner:
                    violations.append(f"{rel}:{line} must delegate to {owner}")
    assert not violations, violations
    assert writers == {CATALOG, WORKER}


@pytest.mark.parametrize(
    ("source", "owner"),
    [
        ("offer.speed_schedule = policy", CATALOG),
        ("offer.speed_schedule['enabled'] = False", CATALOG),
        ("setattr(offer, 'speed_schedule', policy)", CATALOG),
        ("update(CatalogOffer).values(speed_schedule=None)", CATALOG),
        ("db.execute('UPDATE catalog_offers SET speed_schedule = NULL')", CATALOG),
        ("from app.models.catalog import SpeedScheduleState as S\ndb.add(S())", WORKER),
        ("row = db.get(SpeedScheduleState, key)\nrow.error = None", WORKER),
        ("def edit(row: SpeedScheduleState): row.fingerprint = digest", WORKER),
        ("row = db.get(SpeedScheduleState, key)\ndb.delete(row)", WORKER),
        ("update(SpeedScheduleState).values(error=None)", WORKER),
        ("db.execute('DELETE FROM speed_schedule_states')", WORKER),
    ],
)
def test_recognizes_competing_writers(source: str, owner: str) -> None:
    assert {path for path, _ in _writes(source)} == {owner}


def test_allows_schedule_reads() -> None:
    assert not _writes(
        "policy = offer.speed_schedule\nrow = db.get(SpeedScheduleState, key)\nprint(row.error)"
    )
