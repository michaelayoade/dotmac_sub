"""SQL renderings of the existing PON snapshot display-matching rules.

These normalize display matches, never the structural identity of a PonPort.
SQLite function implementations belong only to the non-authoritative unit lane.
"""

from sqlalchemy import String
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.sql.compiler import SQLCompiler
from sqlalchemy.sql.functions import GenericFunction


class SnapshotKey(GenericFunction[str]):
    type = String()
    name = "pon_snapshot_key"
    inherit_cache = True


class SnapshotAlias(GenericFunction[str]):
    type = String()
    name = "pon_snapshot_alias"
    inherit_cache = True


class SnapshotNotes(GenericFunction[str]):
    type = String()
    name = "pon_snapshot_notes"
    inherit_cache = True


def _argument(element: GenericFunction[str], compiler: SQLCompiler) -> str:
    return compiler.process(next(iter(element.clauses)))


@compiles(SnapshotKey, "postgresql")
def _key(element: SnapshotKey, compiler: SQLCompiler, **kwargs: object) -> str:
    value = _argument(element, compiler)
    return (
        f"COALESCE(substring({value} from '([0-9]+/[0-9]+/[0-9]+)'), "
        f"regexp_replace(lower(COALESCE({value}, '')), '[^a-z0-9]+', '', 'g'))"
    )


@compiles(SnapshotAlias, "postgresql")
def _alias(element: SnapshotAlias, compiler: SQLCompiler, **kwargs: object) -> str:
    value = _argument(element, compiler)
    # Only SQLAlchemy-compiled column expressions enter this renderer.
    return (
        "(SELECT NULLIF(btrim(substring(btrim(line, E' \\t\\r\\n') "  # noqa: S608  # nosec B608
        "from '^\\[\\[alias:(.*)\\]\\]$'), E' \\t\\r\\n'), '') "
        f"FROM regexp_split_to_table(COALESCE({value}, ''), E'\\n') "
        "WITH ORDINALITY AS metadata(line, ordinal) "
        "WHERE btrim(line, E' \\t\\r\\n') ~ '^\\[\\[alias:.*\\]\\]$' "
        "ORDER BY ordinal DESC LIMIT 1)"
    )


@compiles(SnapshotNotes, "postgresql")
def _notes(element: SnapshotNotes, compiler: SQLCompiler, **kwargs: object) -> str:
    value = _argument(element, compiler)
    # Only SQLAlchemy-compiled column expressions enter this renderer.
    return (
        "(SELECT NULLIF(btrim(string_agg(line, E'\\n' ORDER BY ordinal), "  # noqa: S608  # nosec B608
        "E' \\t\\r\\n'), '') "
        f"FROM regexp_split_to_table(COALESCE({value}, ''), E'\\n') "
        "WITH ORDINALITY AS metadata(line, ordinal) "
        "WHERE btrim(line, E' \\t\\r\\n') !~ '^\\[\\[alias:.*\\]\\]$')"
    )
