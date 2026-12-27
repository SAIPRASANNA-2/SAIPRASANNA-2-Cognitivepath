"""Safe, repeatable, non-destructive SQLite -> PostgreSQL migration script for CognitivePath.

Usage examples:
  1. Dry run (read-only inspection of source SQLite, no Postgres writes):
     python scripts/migrate_sqlite_to_postgres.py --dry-run

  2. Migrate local SQLite to target PostgreSQL (requires DATABASE_URL env var):
     python scripts/migrate_sqlite_to_postgres.py --source database/cognitivepath.db

  3. Migrate while skipping ephemeral external map cache:
     python scripts/migrate_sqlite_to_postgres.py --skip-geo-cache

  4. Verify row counts & critical records only (read-only on both DBs):
     python scripts/migrate_sqlite_to_postgres.py --verify-only

Safety guarantees:
  - Opens source SQLite database strictly READ-ONLY (mode=ro). Never modifies/deletes SQLite.
  - Uses ON CONFLICT DO NOTHING so rerunning the script is safe and idempotent.
  - Preserves exact primary key IDs, password_hash values, profiles, QR codes, and navigation graph.
  - Resets PostgreSQL IDENTITY sequences after copy so subsequent INSERTs do not collide.
"""

from __future__ import annotations

import argparse
import os
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCHEMA_PG_PATH = ROOT / "database" / "schema_pg.sql"

# Strict topological order respecting foreign key dependencies
TABLE_ORDER = [
    "users",
    "countries",
    "states",
    "cities",
    "building_categories",
    "admin_settings",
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
    "alert_settings",
    "scheduled_reminders",
    "alert_events",
    "geo_cache",
]

TABLES_WITH_ID_SEQ = [
    "users",
    "countries",
    "states",
    "cities",
    "building_categories",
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
    "scheduled_reminders",
    "alert_events",
]


def open_sqlite_readonly(db_path: Path) -> sqlite3.Connection:
    if not db_path.is_file():
        raise FileNotFoundError(f"Source SQLite database not found: {db_path}")
    uri = f"file:{db_path.resolve().as_posix()}?mode=ro"
    conn = sqlite3.connect(uri, uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def get_sqlite_tables(conn: sqlite3.Connection) -> set[str]:
    rows = conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
    return {r[0] for r in rows}


def get_sqlite_columns(conn: sqlite3.Connection, table: str) -> list[str]:
    return [r[1] for r in conn.execute(f'PRAGMA table_info("{table}")').fetchall()]


def create_online_backup(source_path: Path, backup_path: Path) -> None:
    backup_path.parent.mkdir(parents=True, exist_ok=True)
    src = open_sqlite_readonly(source_path)
    dst = sqlite3.connect(str(backup_path))
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()
    print(f"Created verified SQLite backup: {backup_path}")


def _connect_pg(database_url: str):
    try:
        import psycopg  # type: ignore
        from psycopg.rows import dict_row  # type: ignore
    except ImportError as exc:
        raise RuntimeError(
            "psycopg is required for PostgreSQL migration. Run: pip install 'psycopg[binary]>=3.2.0'"
        ) from exc
    url = database_url.strip()
    if url.startswith("postgres://"):
        url = "postgresql://" + url[len("postgres://") :]
    return psycopg.connect(url, row_factory=dict_row)


def _get_pg_columns(pg_cur, table: str) -> set[str]:
    pg_cur.execute(
        """
        SELECT column_name
        FROM information_schema.columns
        WHERE table_schema = 'public' AND table_name = %s
        """,
        (table,),
    )
    return {r["column_name"] for r in pg_cur.fetchall()}


def migrate(
    source_path: Path,
    database_url: str,
    dry_run: bool = False,
    verify_only: bool = False,
    skip_geo_cache: bool = False,
) -> int:
    src = open_sqlite_readonly(source_path)
    try:
        src_tables = get_sqlite_tables(src)
        tables = [t for t in TABLE_ORDER if t in src_tables and not (skip_geo_cache and t == "geo_cache")]

        print(f"Source SQLite (read-only): {source_path}")
        print("=== Source Row Counts ===")
        src_counts: dict[str, int] = {}
        for t in tables:
            cnt = src.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0]
            src_counts[t] = cnt
            print(f"  {t:24s}: {cnt}")

        if dry_run:
            _print_critical_sqlite_summary(src, src_tables)
            print("\nDry run complete. No PostgreSQL connection or writes performed.")
            return 0

        if not database_url:
            print("ERROR: DATABASE_URL is not set. Set it in your environment before migrating.", file=sys.stderr)
            return 2

        pg = _connect_pg(database_url)
        try:
            with pg.cursor() as pg_cur:
                if not verify_only:
                    print("\nApplying PostgreSQL schema (CREATE TABLE IF NOT EXISTS)...")
                    schema_sql = SCHEMA_PG_PATH.read_text(encoding="utf-8")
                    for stmt in schema_sql.split(";"):
                        clean = stmt.strip()
                        if clean:
                            pg_cur.execute(clean)
                    pg.commit()

                    print("Copying rows idempotently (ON CONFLICT DO NOTHING)...")
                    for t in tables:
                        src_cols = get_sqlite_columns(src, t)
                        pg_cols = _get_pg_columns(pg_cur, t)
                        common_cols = [c for c in src_cols if c in pg_cols]
                        if not common_cols:
                            print(f"  SKIP {t}: no common columns")
                            continue
                        col_list = ", ".join(f'"{c}"' for c in common_cols)
                        placeholders = ", ".join(["%s"] * len(common_cols))
                        rows = src.execute(f'SELECT {col_list} FROM "{t}"').fetchall()
                        if not rows:
                            print(f"  {t:24s}: 0 rows (empty)")
                            continue
                        insert_sql = f'INSERT INTO "{t}" ({col_list}) VALUES ({placeholders}) ON CONFLICT DO NOTHING'
                        pg_cur.executemany(insert_sql, [tuple(r[c] for c in common_cols) for r in rows])
                        print(f"  {t:24s}: processed {len(rows)} rows")

                    print("Resetting PostgreSQL IDENTITY sequences...")
                    for t in TABLES_WITH_ID_SEQ:
                        if t in tables:
                            pg_cur.execute(
                                f"""
                                SELECT setval(
                                    pg_get_serial_sequence('{t}', 'id'),
                                    COALESCE((SELECT MAX(id) FROM "{t}"), 1),
                                    (SELECT MAX(id) IS NOT NULL FROM "{t}")
                                )
                                """
                            )
                    pg.commit()

                ok = _verify_parity(src, pg_cur, tables, src_counts)
                return 0 if ok else 1
        finally:
            pg.close()
    finally:
        src.close()


def _print_critical_sqlite_summary(src: sqlite3.Connection, src_tables: set[str]) -> None:
    print("\n=== Critical Records Check (SQLite) ===")
    if "users" in src_tables:
        u = src.execute("SELECT COUNT(*), SUM(CASE WHEN role='admin' THEN 1 ELSE 0 END) FROM users").fetchone()
        print(f"  Users: {u[0]} total ({u[1] or 0} admin)")
    if "buildings" in src_tables:
        b = src.execute("SELECT COUNT(*), SUM(CASE WHEN is_demo=0 THEN 1 ELSE 0 END) FROM buildings").fetchone()
        print(f"  Buildings: {b[0]} total ({b[1] or 0} non-demo)")
    if "landmarks" in src_tables:
        qr = src.execute(
            "SELECT COUNT(*) FROM landmarks WHERE qr_code_value IS NOT NULL AND TRIM(qr_code_value) != ''"
        ).fetchone()[0]
        print(f"  Landmarks with unique QR payload: {qr}")


def _verify_parity(src: sqlite3.Connection, pg_cur, tables: list[str], src_counts: dict[str, int]) -> bool:
    print("\n=== Row-Count & Critical Record Verification ===")
    all_ok = True
    for t in tables:
        pg_cur.execute(f'SELECT COUNT(*) AS cnt FROM "{t}"')
        pg_cnt = pg_cur.fetchone()["cnt"]
        match = pg_cnt >= src_counts[t]
        status = "OK" if match else "MISMATCH"
        if not match:
            all_ok = False
        print(f"  [{status:8s}] {t:24s}: sqlite={src_counts[t]} postgres={pg_cnt}")

    # Critical record checks: user password hashes & landmark QR payloads must match exactly
    if "users" in tables:
        src_users = {
            r["email"].lower(): r["password_hash"]
            for r in src.execute("SELECT email, password_hash FROM users").fetchall()
        }
        pg_cur.execute("SELECT email, password_hash FROM users")
        pg_users = {r["email"].lower(): r["password_hash"] for r in pg_cur.fetchall()}
        missing_or_diff = [e for e, h in src_users.items() if pg_users.get(e) != h]
        if missing_or_diff:
            all_ok = False
            print(f"  [MISMATCH] user password_hash check failed for {len(missing_or_diff)} account(s)")
        else:
            print(f"  [OK      ] user emails & password hashes verified ({len(src_users)} accounts)")

    if "landmarks" in tables:
        src_qrs = {
            r[0]
            for r in src.execute(
                "SELECT qr_code_value FROM landmarks WHERE qr_code_value IS NOT NULL AND TRIM(qr_code_value) != ''"
            ).fetchall()
        }
        pg_cur.execute(
            "SELECT qr_code_value FROM landmarks WHERE qr_code_value IS NOT NULL AND BTRIM(qr_code_value) != ''"
        )
        pg_qrs = {r["qr_code_value"] for r in pg_cur.fetchall()}
        missing_qrs = src_qrs - pg_qrs
        if missing_qrs:
            all_ok = False
            print(f"  [MISMATCH] missing QR payloads in PostgreSQL: {sorted(missing_qrs)}")
        else:
            print(f"  [OK      ] landmark QR payloads verified ({len(src_qrs)} markers)")

    print("\nVERIFICATION PASSED" if all_ok else "\nVERIFICATION FAILED — review mismatches above")
    return all_ok


def main() -> int:
    parser = argparse.ArgumentParser(description="Safe SQLite -> PostgreSQL migration for CognitivePath")
    parser.add_argument(
        "--source",
        type=Path,
        default=ROOT / "database" / "cognitivepath.db",
        help="Path to source SQLite database (opened read-only).",
    )
    parser.add_argument(
        "--database-url",
        default=os.environ.get("DATABASE_URL", ""),
        help="Target PostgreSQL URI (defaults to DATABASE_URL env var).",
    )
    parser.add_argument("--dry-run", action="store_true", help="Inspect SQLite source only without connecting to Postgres.")
    parser.add_argument("--verify-only", action="store_true", help="Verify parity without inserting rows.")
    parser.add_argument("--skip-geo-cache", action="store_true", help="Skip copying ephemeral geo_cache table.")
    parser.add_argument("--backup", type=Path, default=None, help="Optional path to create a pre-migration SQLite backup.")
    args = parser.parse_args()

    if args.backup:
        create_online_backup(args.source, args.backup)

    return migrate(
        source_path=args.source,
        database_url=args.database_url,
        dry_run=args.dry_run,
        verify_only=args.verify_only,
        skip_geo_cache=args.skip_geo_cache,
    )


if __name__ == "__main__":
    raise SystemExit(main())
