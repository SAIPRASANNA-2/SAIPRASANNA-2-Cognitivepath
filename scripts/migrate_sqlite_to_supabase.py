"""Safe, repeatable, non-destructive SQLite -> Supabase (supabase-py) migration script.

Migrates:
  - ALL existing user accounts (including demo & admin accounts) into Supabase Auth + `profiles`
    using the recommended password-reset flow (never stores or migrates plaintext passwords).
  - Both demo buildings (ACAD-DEMO and MED-DEMO) and all floors, rooms, nodes, edges & QR landmarks.
  - All reference tables (countries, states, cities, building_categories, admin_settings).
  - User favorites, saved routes, navigation sessions, building requests, and Family Support alerts.

Usage:
  1. Dry run (read-only inspection of local SQLite, zero network/Supabase writes):
     python scripts/migrate_sqlite_to_supabase.py --dry-run

  2. Migrate to Supabase (requires SUPABASE_URL, SUPABASE_KEY, SUPABASE_SERVICE_ROLE_KEY):
     python scripts/migrate_sqlite_to_supabase.py --backup backups/pre_supabase_backup.db --skip-geo-cache

  3. Optional: trigger password-reset emails for migrated users:
     python scripts/migrate_sqlite_to_supabase.py --send-password-resets

  4. Verify parity only (read-only check):
     python scripts/migrate_sqlite_to_supabase.py --verify-only
"""

from __future__ import annotations

import argparse
import os
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import config  # noqa: F401, E402  (loads .env into os.environ)
from services.supabase_client import get_supabase_admin, get_supabase_client

INT_PK_TABLES = [
    ("countries", "id"),
    ("states", "id"),
    ("cities", "id"),
    ("building_categories", "id"),
    ("admin_settings", "key"),
    ("buildings", "id"),
    ("floors", "id"),
    ("navigation_nodes", "id"),
    ("rooms", "id"),
    ("landmarks", "id"),
    ("navigation_edges", "id"),
]

USER_OWNED_TABLES = [
    ("navigation_sessions", "id", "user_id"),
    ("user_favorites", "id", "user_id"),
    ("saved_routes", "id", "user_id"),
    ("building_requests", "id", "requested_by_user_id"),
    ("alert_settings", "user_id", "user_id"),
    ("scheduled_reminders", "id", "user_id"),
    ("alert_events", "id", "user_id"),
]


def open_sqlite_readonly(db_path: Path) -> sqlite3.Connection:
    if not db_path.is_file():
        raise FileNotFoundError(f"Source SQLite database not found: {db_path}")
    uri = f"file:{db_path.resolve().as_posix()}?mode=ro"
    conn = sqlite3.connect(uri, uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def create_online_backup(source_path: Path, backup_path: Path) -> None:
    backup_path.parent.mkdir(parents=True, exist_ok=True)
    src = open_sqlite_readonly(source_path)
    dst = sqlite3.connect(str(backup_path))
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()
    print(f"Created SQLite online backup: {backup_path}")


def _list_tables(src: sqlite3.Connection) -> set[str]:
    return {r[0] for r in src.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}


def _rows_as_dicts(src: sqlite3.Connection, table: str) -> list[dict]:
    return [dict(r) for r in src.execute(f'SELECT * FROM "{table}"').fetchall()]


def _upsert_batches(sb, table: str, rows: list[dict], on_conflict: str, batch_size: int = 200) -> int:
    if not rows:
        return 0
    total = 0
    for i in range(0, len(rows), batch_size):
        chunk = rows[i : i + batch_size]
        sb.table(table).upsert(chunk, on_conflict=on_conflict).execute()
        total += len(chunk)
    return total


def _migrate_users(src: sqlite3.Connection, sb_admin, send_resets: bool = False) -> dict[int, str]:
    """Provision all SQLite users into Supabase Auth + `profiles` (no plaintext passwords stored)."""
    users = _rows_as_dicts(src, "users")
    # Build lookup of existing Auth users by email for idempotency
    existing_by_email: dict[str, str] = {}
    page = 1
    while True:
        res = sb_admin.auth.admin.list_users(page=page, per_page=200)
        batch = res if isinstance(res, list) else getattr(res, "users", []) or []
        if not batch:
            break
        for u in batch:
            email = (getattr(u, "email", None) or "").lower()
            uid = getattr(u, "id", None)
            if email and uid:
                existing_by_email[email] = str(uid)
        if len(batch) < 200:
            break
        page += 1

    id_map: dict[int, str] = {}
    for row in users:
        old_id = int(row["id"])
        email = row["email"].strip().lower()
        full_name = row["full_name"].strip()
        role = row["role"] if row["role"] in ("user", "admin") else "user"

        auth_uid = existing_by_email.get(email)
        if not auth_uid:
            created = sb_admin.auth.admin.create_user(
                {
                    "email": email,
                    "email_confirm": True,
                    "user_metadata": {"full_name": full_name, "legacy_sqlite_id": old_id},
                }
            )
            auth_user = getattr(created, "user", created)
            auth_uid = str(auth_user.id)
            existing_by_email[email] = auth_uid
            print(f"  Created Auth user for legacy id={old_id} role={role}")
        else:
            print(f"  Reusing existing Auth user for legacy id={old_id} role={role}")

        profile_row = {
            "id": auth_uid,
            "legacy_sqlite_id": old_id,
            "full_name": full_name,
            "email": email,
            "role": role,
            "preferred_accessible_route": int(row.get("preferred_accessible_route") or 0),
            "voice_enabled": int(row.get("voice_enabled") if row.get("voice_enabled") is not None else 1),
            "high_contrast": int(row.get("high_contrast") or 0),
            "created_at": row.get("created_at") or "",
            "updated_at": row.get("updated_at") or "",
        }
        sb_admin.table("profiles").upsert(profile_row, on_conflict="id").execute()
        id_map[old_id] = auth_uid

        if send_resets:
            try:
                sb_anon = get_supabase_client()
                sb_anon.auth.reset_password_for_email(email)
                print(f"    Sent password-reset email for legacy id={old_id}")
            except Exception as exc:
                print(f"    WARN: failed to send reset email for legacy id={old_id}: {exc}")

    return id_map


def _build_existing_id_map(sb_admin) -> dict[int, str]:
    res = sb_admin.table("profiles").select("id, legacy_sqlite_id").execute()
    mapping: dict[int, str] = {}
    for row in res.data or []:
        if row.get("legacy_sqlite_id") is not None:
            mapping[int(row["legacy_sqlite_id"])] = str(row["id"])
    return mapping


def _verify_parity(src: sqlite3.Connection, sb_admin, tables_present: set[str], skip_geo_cache: bool) -> bool:
    print("\n=== Supabase Row-Count & Critical Record Verification ===")
    all_ok = True
    check_list = [
        ("users", "profiles"),
        ("countries", "countries"),
        ("states", "states"),
        ("cities", "cities"),
        ("building_categories", "building_categories"),
        ("admin_settings", "admin_settings"),
        ("buildings", "buildings"),
        ("floors", "floors"),
        ("navigation_nodes", "navigation_nodes"),
        ("rooms", "rooms"),
        ("landmarks", "landmarks"),
        ("navigation_edges", "navigation_edges"),
        ("navigation_sessions", "navigation_sessions"),
        ("user_favorites", "user_favorites"),
        ("saved_routes", "saved_routes"),
        ("building_requests", "building_requests"),
        ("alert_settings", "alert_settings"),
        ("scheduled_reminders", "scheduled_reminders"),
        ("alert_events", "alert_events"),
    ]
    if not skip_geo_cache:
        check_list.append(("geo_cache", "geo_cache"))

    for sq_tbl, sb_tbl in check_list:
        if sq_tbl not in tables_present:
            continue
        sq_cnt = src.execute(f'SELECT COUNT(*) FROM "{sq_tbl}"').fetchone()[0]
        sb_res = sb_admin.table(sb_tbl).select("*", count="exact").limit(1).execute()
        sb_cnt = sb_res.count if sb_res.count is not None else len(sb_res.data or [])
        ok = sb_cnt >= sq_cnt
        if not ok:
            all_ok = False
        print(f"  [{'OK' if ok else 'MISMATCH':8s}] {sq_tbl:22s} -> {sb_tbl:22s} sqlite={sq_cnt} supabase={sb_cnt}")

    # Verify both demo building codes
    b_res = sb_admin.table("buildings").select("code").execute()
    sb_codes = {(r["code"] or "").upper() for r in (b_res.data or [])}
    src_codes = {(r[0] or "").upper() for r in src.execute("SELECT code FROM buildings").fetchall()}
    missing_codes = src_codes - sb_codes
    if missing_codes:
        all_ok = False
        print(f"  [MISMATCH] Missing building codes: {sorted(missing_codes)}")
    else:
        print(f"  [OK      ] Buildings verified ({sorted(src_codes)})")

    # Verify all QR payloads
    src_qrs = {
        r[0]
        for r in src.execute(
            "SELECT qr_code_value FROM landmarks WHERE qr_code_value IS NOT NULL AND TRIM(qr_code_value) != ''"
        ).fetchall()
    }
    sb_qrs = {
        r["qr_code_value"]
        for r in (sb_admin.table("landmarks").select("qr_code_value").execute().data or [])
        if r.get("qr_code_value")
    }
    missing_qrs = src_qrs - sb_qrs
    if missing_qrs:
        all_ok = False
        print(f"  [MISMATCH] Missing QR payloads: {sorted(missing_qrs)}")
    else:
        print(f"  [OK      ] Landmark QR payloads verified ({len(src_qrs)} markers)")

    print("\nVERIFICATION PASSED" if all_ok else "\nVERIFICATION FAILED — review mismatches above")
    return all_ok


def run_migration(
    source_path: Path,
    dry_run: bool = False,
    verify_only: bool = False,
    skip_geo_cache: bool = False,
    send_password_resets: bool = False,
) -> int:
    src = open_sqlite_readonly(source_path)
    try:
        tables_present = _list_tables(src)
        print(f"Source SQLite (read-only): {source_path}")
        print("=== Source Inventory ===")
        for sq_tbl in (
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
        ):
            if sq_tbl in tables_present:
                cnt = src.execute(f'SELECT COUNT(*) FROM "{sq_tbl}"').fetchone()[0]
                print(f"  {sq_tbl:24s}: {cnt}")

        b_codes = [r[0] for r in src.execute("SELECT code FROM buildings ORDER BY id").fetchall()]
        qr_cnt = src.execute(
            "SELECT COUNT(*) FROM landmarks WHERE qr_code_value IS NOT NULL AND TRIM(qr_code_value) != ''"
        ).fetchone()[0]
        print(f"  Building codes          : {b_codes}")
        print(f"  QR landmarks            : {qr_cnt}")

        if dry_run:
            print("\nDry run complete. No Supabase connection or writes performed.")
            return 0

        sb_admin = get_supabase_admin()
        if not verify_only:
            print("\n1. Migrating users into Supabase Auth + profiles...")
            user_id_map = _migrate_users(src, sb_admin, send_resets=send_password_resets)

            print("\n2. Migrating reference tables, buildings, indoor maps, and QR landmarks...")
            for tbl, pk in INT_PK_TABLES:
                if tbl not in tables_present:
                    continue
                rows = _rows_as_dicts(src, tbl)
                n = _upsert_batches(sb_admin, tbl, rows, on_conflict=pk)
                print(f"  {tbl:24s}: upserted {n} rows")

            print("\n3. Migrating user-owned records (mapped to Supabase Auth UUIDs)...")
            for tbl, pk, fk_col in USER_OWNED_TABLES:
                if tbl not in tables_present:
                    continue
                raw_rows = _rows_as_dicts(src, tbl)
                mapped = []
                for r in raw_rows:
                    old_uid = r.get(fk_col)
                    if old_uid is not None:
                        new_uid = user_id_map.get(int(old_uid))
                        if not new_uid:
                            print(f"  WARN: skipping {tbl} row (unmapped {fk_col}={old_uid})")
                            continue
                        r[fk_col] = new_uid
                    mapped.append(r)
                n = _upsert_batches(sb_admin, tbl, mapped, on_conflict=pk)
                print(f"  {tbl:24s}: upserted {n} rows")

            if not skip_geo_cache and "geo_cache" in tables_present:
                print("\n4. Migrating geo_cache...")
                rows = _rows_as_dicts(src, "geo_cache")
                n = _upsert_batches(sb_admin, "geo_cache", rows, on_conflict="cache_key")
                print(f"  geo_cache               : upserted {n} rows")

            print("\n5. Synchronizing PostgreSQL IDENTITY sequences via RPC...")
            sb_admin.rpc("sync_cognitivepath_sequences", {}).execute()
            print("  Sequences synchronized.")
        else:
            _ = _build_existing_id_map(sb_admin)

        ok = _verify_parity(src, sb_admin, tables_present, skip_geo_cache)
        return 0 if ok else 1
    finally:
        src.close()


def main() -> int:
    parser = argparse.ArgumentParser(description="Safe SQLite -> Supabase (supabase-py) migration")
    parser.add_argument(
        "--source",
        type=Path,
        default=ROOT / "database" / "cognitivepath.db",
        help="Path to source SQLite database (opened strictly read-only).",
    )
    parser.add_argument("--dry-run", action="store_true", help="Inspect SQLite source only (no writes).")
    parser.add_argument("--verify-only", action="store_true", help="Verify Supabase parity only.")
    parser.add_argument("--skip-geo-cache", action="store_true", help="Skip migrating ephemeral geo_cache.")
    parser.add_argument(
        "--send-password-resets",
        action="store_true",
        help="Send Supabase password-reset emails to migrated users.",
    )
    parser.add_argument(
        "--backup",
        type=Path,
        default=None,
        help="Optional backup path for a verified online SQLite backup before migrating.",
    )
    args = parser.parse_args()

    if args.backup:
        create_online_backup(args.source, args.backup)

    return run_migration(
        source_path=args.source,
        dry_run=args.dry_run,
        verify_only=args.verify_only,
        skip_geo_cache=args.skip_geo_cache,
        send_password_resets=args.send_password_resets,
    )


if __name__ == "__main__":
    raise SystemExit(main())
