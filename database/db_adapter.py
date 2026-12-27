"""Dual-engine SQLite / PostgreSQL compatibility adapter for CognitivePath.

- Local dev & tests use SQLite seamlessly (zero extra setup).
- Vercel / production uses hosted PostgreSQL automatically whenever DATABASE_URL is set
  to a postgres:// or postgresql:// URI.
"""

import re
import sqlite3
from datetime import datetime, timezone
from typing import Any

try:
    import psycopg  # type: ignore
    from psycopg.rows import dict_row  # type: ignore

    PSYCOPG_AVAILABLE = True
    DB_INTEGRITY_ERRORS: tuple[type[BaseException], ...] = (
        sqlite3.IntegrityError,
        psycopg.IntegrityError,
    )
except ImportError:
    psycopg = None
    dict_row = None
    PSYCOPG_AVAILABLE = False
    DB_INTEGRITY_ERRORS = (sqlite3.IntegrityError,)

PG_NOW_EXPR = "to_char(CURRENT_TIMESTAMP AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI:SS')"

# Tables that have an `id` IDENTITY primary key (safe for auto RETURNING id on INSERT)
TABLES_WITH_ID_PK = frozenset(
    {
        "users",
        "buildings",
        "floors",
        "navigation_nodes",
        "rooms",
        "landmarks",
        "navigation_edges",
        "navigation_sessions",
        "user_favorites",
        "saved_routes",
        "building_requests",
        "countries",
        "states",
        "cities",
        "building_categories",
        "scheduled_reminders",
        "alert_events",
    }
)


def is_postgres_url(url: str | None) -> bool:
    if not url:
        return False
    low = str(url).strip().lower()
    return low.startswith("postgres://") or low.startswith("postgresql://")


class CompatRow(dict):
    """Dict-like row that also supports positional integer indexing (matches sqlite3.Row)."""

    __slots__ = ("_keys",)

    def __init__(self, data: dict[str, Any]):
        formatted: dict[str, Any] = {}
        for k, v in data.items():
            if isinstance(v, datetime):
                if v.tzinfo is not None:
                    v = v.astimezone(timezone.utc)
                v = v.strftime("%Y-%m-%d %H:%M:%S")
            formatted[k] = v
        super().__init__(formatted)
        self._keys = tuple(formatted.keys())

    def __getitem__(self, key):
        if isinstance(key, int):
            return super().__getitem__(self._keys[key])
        return super().__getitem__(key)

    def keys(self):
        return self._keys


def _transform_outside_quotes(sql: str, fn) -> str:
    """Apply transform function only outside single-quoted SQL string literals."""
    parts: list[str] = []
    i = 0
    n = len(sql)
    buf: list[str] = []
    while i < n:
        ch = sql[i]
        if ch == "'":
            if buf:
                parts.append(fn("".join(buf)))
                buf = []
            start = i
            i += 1
            while i < n:
                if sql[i] == "'":
                    if i + 1 < n and sql[i + 1] == "'":
                        i += 2
                        continue
                    i += 1
                    break
                i += 1
            parts.append(sql[start:i])
        else:
            buf.append(ch)
            i += 1
    if buf:
        parts.append(fn("".join(buf)))
    return "".join(parts)


def translate_sqlite_to_pg(sql: str) -> tuple[str, bool]:
    """Translate CognitivePath SQLite SQL into PostgreSQL-compatible SQL.

    Returns (pg_sql, wants_returning_id).
    """
    # Normalize SQLite's datetime('now') to UTC 'YYYY-MM-DD HH24:MI:SS' TEXT
    s = re.sub(r"datetime\s*\(\s*'now'\s*\)", PG_NOW_EXPR, sql, flags=re.IGNORECASE)

    # INSERT OR IGNORE INTO ... -> INSERT INTO ... ON CONFLICT DO NOTHING
    is_insert_or_ignore = bool(re.match(r"^\s*INSERT\s+OR\s+IGNORE\s+INTO\s+", s, flags=re.IGNORECASE))
    if is_insert_or_ignore:
        s = re.sub(r"^\s*INSERT\s+OR\s+IGNORE\s+INTO\s+", "INSERT INTO ", s, flags=re.IGNORECASE)

    def _chunk_fn(chunk: str) -> str:
        # Case-insensitive LIKE parity with SQLite
        chunk = re.sub(r"\bLIKE\b", "ILIKE", chunk, flags=re.IGNORECASE)
        # Positional placeholder ? -> %s
        chunk = chunk.replace("?", "%s")
        # Remove SQLite COLLATE NOCASE tokens (Postgres uses LOWER(...) indexes)
        chunk = re.sub(r"\bCOLLATE\s+NOCASE\b", "", chunk, flags=re.IGNORECASE)
        return chunk

    # Avoid double-escaping literal % if query already uses %s? No CognitivePath query uses literal %.
    s = _transform_outside_quotes(s, _chunk_fn)

    stripped = s.strip().rstrip(";")
    wants_returning_id = False

    if is_insert_or_ignore and not re.search(r"\bON\s+CONFLICT\b", stripped, flags=re.IGNORECASE):
        stripped = f"{stripped} ON CONFLICT DO NOTHING"

    m_ins = re.match(r"^\s*INSERT\s+INTO\s+([a-zA-Z_][a-zA-Z0-9_]*)\b", stripped, flags=re.IGNORECASE)
    if m_ins and not is_insert_or_ignore:
        tbl = m_ins.group(1).lower()
        if tbl in TABLES_WITH_ID_PK and not re.search(r"\bRETURNING\b", stripped, flags=re.IGNORECASE):
            stripped = f"{stripped} RETURNING id"
            wants_returning_id = True

    return stripped, wants_returning_id


class PgCompatCursor:
    """Thin wrapper matching sqlite3.Cursor attributes used by CognitivePath."""

    def __init__(self, raw_cursor, lastrowid=None):
        self._cur = raw_cursor
        self.lastrowid = lastrowid

    @property
    def rowcount(self) -> int:
        return self._cur.rowcount

    def fetchone(self):
        row = self._cur.fetchone()
        if row is None:
            return None
        return CompatRow(row) if isinstance(row, dict) else row

    def fetchall(self):
        rows = self._cur.fetchall() or []
        return [CompatRow(r) if isinstance(r, dict) else r for r in rows]

    def __iter__(self):
        for r in self._cur:
            yield CompatRow(r) if isinstance(r, dict) else r

    def close(self):
        self._cur.close()


class PgCompatConnection:
    """Thin sqlite3-compatible wrapper around a psycopg v3 connection."""

    is_postgres = True

    def __init__(self, raw_conn):
        self._conn = raw_conn

    def cursor(self):
        return self

    def execute(self, sql: str, params=()):
        stripped_raw = sql.strip()
        # Ignore SQLite-only PRAGMAs on PostgreSQL
        if re.match(r"^PRAGMA\b", stripped_raw, flags=re.IGNORECASE):
            cur = self._conn.cursor(row_factory=dict_row)
            return PgCompatCursor(cur)

        pg_sql, wants_id = translate_sqlite_to_pg(sql)
        cur = self._conn.cursor(row_factory=dict_row)
        cur.execute(pg_sql, tuple(params) if params is not None else ())
        last_id = None
        if wants_id:
            row = cur.fetchone()
            if row is not None:
                last_id = row["id"] if isinstance(row, dict) else row[0]
        return PgCompatCursor(cur, lastrowid=last_id)

    def executemany(self, sql: str, seq_of_params):
        pg_sql, _ = translate_sqlite_to_pg(sql)
        # Strip auto RETURNING id on bulk inserts
        pg_sql = re.sub(r"\s+RETURNING\s+id\s*$", "", pg_sql, flags=re.IGNORECASE)
        cur = self._conn.cursor(row_factory=dict_row)
        cur.executemany(pg_sql, list(seq_of_params))
        return PgCompatCursor(cur)

    def executescript(self, script_sql: str):
        cur = self._conn.cursor(row_factory=dict_row)
        # Split on top-level semicolons (schema_pg.sql contains no semicolons inside quotes/functions)
        for stmt in script_sql.split(";"):
            clean = stmt.strip()
            if clean:
                cur.execute(clean)
        return PgCompatCursor(cur)

    def commit(self):
        self._conn.commit()

    def rollback(self):
        self._conn.rollback()

    def close(self):
        self._conn.close()


def connect_postgres(database_url: str) -> PgCompatConnection:
    if not PSYCOPG_AVAILABLE:
        raise RuntimeError(
            "PostgreSQL DATABASE_URL is configured, but 'psycopg' is not installed. "
            "Install dependencies from requirements.txt (includes psycopg[binary]>=3.2.0)."
        )
    url = database_url.strip()
    if url.startswith("postgres://"):
        url = "postgresql://" + url[len("postgres://") :]
    raw_conn = psycopg.connect(url, row_factory=dict_row)
    return PgCompatConnection(raw_conn)
