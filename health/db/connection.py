"""SQLite bootstrap: connection pragmas, schema migration, transactions.

Health data: durability beats throughput. WAL + synchronous=FULL means a
committed dose is on disk before the UI can say "saved".
"""
from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path

SCHEMA_PATH = Path(__file__).with_name("schema.sql")
MIGRATIONS_DIR = Path(__file__).with_name("migrations")
BASE_VERSION = 1
TARGET_VERSION = 5


def connect(db_path: str | Path) -> sqlite3.Connection:
    memory = str(db_path) == ":memory:"
    if not memory:
        Path(db_path).expanduser().parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(db_path), isolation_level=None)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    con.execute("PRAGMA busy_timeout = 5000")
    if not memory:
        con.execute("PRAGMA journal_mode = WAL")
        con.execute("PRAGMA synchronous = FULL")
    return con


def current_version(con) -> int:
    return con.execute("PRAGMA user_version").fetchone()[0]


def migration_files() -> list[tuple[int, Path]]:
    """Numbered .sql files, applied in order. The number IS the target version."""
    out = []
    if MIGRATIONS_DIR.is_dir():
        for path in sorted(MIGRATIONS_DIR.glob("*.sql")):
            head = path.name.split("_", 1)[0]
            if head.isdigit():
                out.append((int(head), path))
    return out


def _db_path(con) -> Path | None:
    for row in con.execute("pragma database_list"):
        if row[1] == "main" and row[2]:
            return Path(row[2])
    return None


def _safety_copy(con, version: int) -> Path | None:
    """A pre-migration snapshot: a migration that goes wrong must not be the
    only copy of the user's records."""
    src = _db_path(con)
    if src is None or not src.exists():
        return None
    dest = src.with_suffix(f".pre-v{version}.bak")
    target = sqlite3.connect(str(dest))
    try:
        con.backup(target)
    finally:
        target.close()
    return dest


def _apply(con, path: Path, version: int) -> None:
    """Run one migration atomically. FKs are off while a table is rebuilt;
    the version bump is inside the same transaction as the change."""
    con.execute("PRAGMA foreign_keys = OFF")
    script = ("BEGIN IMMEDIATE;\n" + path.read_text(encoding="utf-8")
              + f"\nPRAGMA user_version = {version};\nCOMMIT;")
    try:
        con.executescript(script)
    except BaseException:
        if con.in_transaction:
            con.execute("ROLLBACK")
        raise
    finally:
        con.execute("PRAGMA foreign_keys = ON")
        violations = con.execute("PRAGMA foreign_key_check").fetchall()
        if violations:
            raise RuntimeError(f"migration {path.name} left "
                               f"{len(violations)} foreign-key violation(s)")


def migrate(con) -> int:
    v = current_version(con)
    if v > TARGET_VERSION:
        raise RuntimeError(f"database version {v} is newer than this build ({TARGET_VERSION})")
    if v == 0:
        con.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))
        con.execute(f"PRAGMA user_version = {BASE_VERSION}")
        v = BASE_VERSION
    pending = [(n, p) for n, p in migration_files() if n > v]
    if pending:
        _safety_copy(con, v)
    for number, path in pending:
        _apply(con, path, number)
        v = number
    return v


def open_db(db_path: str | Path) -> sqlite3.Connection:
    con = connect(db_path)
    migrate(con)
    return con


@contextmanager
def tx(con):
    """BEGIN IMMEDIATE ... COMMIT. Nested calls join the outer transaction."""
    if con.in_transaction:
        yield con
        return
    con.execute("BEGIN IMMEDIATE")
    try:
        yield con
    except BaseException:
        con.execute("ROLLBACK")
        raise
    con.execute("COMMIT")
