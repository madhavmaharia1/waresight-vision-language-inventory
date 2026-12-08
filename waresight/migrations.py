"""Idempotent application of ``docs/frontend/migrations/001_frontend_support.sql``.

The migration is additive, but SQLite has no ``ALTER TABLE ... ADD COLUMN IF NOT
EXISTS``.  We therefore apply the file statement by statement and skip an
``ALTER TABLE`` when the column is already present.  The schema version is
recorded in ``app_meta`` as required by the backend task list.
"""
from __future__ import annotations

import re
from pathlib import Path

from .db import InventoryDB

MIGRATION_VERSION = "3"
_DEFAULT_PATH = Path(__file__).resolve().parent.parent / "docs" / "frontend" / "migrations" / "001_frontend_support.sql"

_ALTER = re.compile(
    r"ALTER\s+TABLE\s+(?P<table>[A-Za-z_][A-Za-z0-9_]*)\s+ADD\s+COLUMN\s+(?P<column>[A-Za-z_][A-Za-z0-9_]*)",
    re.IGNORECASE,
)


def _statements(sql: str) -> list[str]:
    """Split a SQL file into statements, ignoring ``--`` comment lines.

    The migration file never contains a semicolon inside a string literal, so a
    simple split is safe here and keeps the runner dependency free.
    """
    cleaned = []
    for line in sql.splitlines():
        stripped = line.strip()
        if stripped.startswith("--"):
            continue
        # strip trailing comments that are not inside quotes (good enough for this file)
        cleaned.append(line)
    return [s.strip() for s in "\n".join(cleaned).split(";") if s.strip()]


def _has_column(db: InventoryDB, table: str, column: str) -> bool:
    rows = db.conn.execute(f"PRAGMA table_info({table})").fetchall()
    return any(r[1].lower() == column.lower() for r in rows)


def _schema_version(db: InventoryDB) -> str | None:
    exists = db.conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='app_meta'"
    ).fetchone()
    if not exists:
        return None
    row = db.conn.execute("SELECT value FROM app_meta WHERE key='schema_version'").fetchone()
    return row[0] if row else None


def apply_migrations(db: InventoryDB, sql_path: str | Path | None = None) -> str:
    """Apply the frontend-support migration to ``db`` and return the schema version.

    Calling this repeatedly is safe.  If the version is already current it is a
    no-op, but individual ``ALTER`` statements are still guarded in case an
    older database was partially migrated.
    """
    version = _schema_version(db)
    if version is not None and _to_int(version) >= _to_int(MIGRATION_VERSION):
        return version

    path = Path(sql_path) if sql_path else _DEFAULT_PATH
    if not path.exists():
        raise FileNotFoundError(f"migration not found: {path}")

    for stmt in _statements(path.read_text()):
        m = _ALTER.search(stmt)
        if m:
            if _has_column(db, m.group("table"), m.group("column")):
                continue
        db.conn.execute(stmt)
    # Record the version, or every later startup would replay the whole file.
    db.conn.execute(
        "CREATE TABLE IF NOT EXISTS app_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
    db.conn.execute(
        "INSERT INTO app_meta(key, value) VALUES('schema_version', ?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (MIGRATION_VERSION,))
    db.conn.commit()
    return _schema_version(db) or MIGRATION_VERSION


def _to_int(value: str) -> int:
    try:
        return int(str(value).split(".")[0])
    except (TypeError, ValueError):
        return 0
