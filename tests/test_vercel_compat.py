import io
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from database.db_adapter import (
    CompatRow,
    PgCompatConnection,
    is_postgres_url,
    translate_sqlite_to_pg,
)
from services.storage_service import get_storage_backend, store_uploaded_file


class _FakePgCursor:
    def __init__(self, log, rows=None):
        self.log = log
        self._rows = list(rows or [])
        self.rowcount = len(self._rows)

    def execute(self, sql, params=()):
        self.log.append(("execute", sql, params))
        if "RETURNING id" in sql:
            self._rows = [{"id": 42}]

    def executemany(self, sql, seq):
        self.log.append(("executemany", sql, list(seq)))

    def fetchone(self):
        return self._rows.pop(0) if self._rows else None

    def fetchall(self):
        out = list(self._rows)
        self._rows.clear()
        return out

    def close(self):
        pass


class _FakePgRawConn:
    def __init__(self):
        self.log = []
        self.committed = False
        self.closed = False

    def cursor(self, row_factory=None):
        return _FakePgCursor(self.log)

    def commit(self):
        self.committed = True

    def rollback(self):
        pass

    def close(self):
        self.closed = True


class VercelCompatTestCase(unittest.TestCase):
    def test_postgres_url_detection(self):
        self.assertTrue(is_postgres_url("postgresql://user:pass@host/db"))
        self.assertTrue(is_postgres_url("postgres://user:pass@host/db"))
        self.assertFalse(is_postgres_url(""))
        self.assertFalse(is_postgres_url(None))
        self.assertFalse(is_postgres_url("sqlite:///foo.db"))

    def test_sql_translation_parity(self):
        # Placeholders, LIKE -> ILIKE, datetime('now'), single-quote safety
        pg_sql, wants_id = translate_sqlite_to_pg(
            "SELECT * FROM buildings WHERE name LIKE ? AND notes != 'why? LIKE this' AND updated_at < datetime('now')"
        )
        self.assertFalse(wants_id)
        self.assertIn("ILIKE %s", pg_sql)
        self.assertIn("'why? LIKE this'", pg_sql)
        self.assertIn("to_char(CURRENT_TIMESTAMP AT TIME ZONE 'UTC'", pg_sql)

        # INSERT OR IGNORE -> ON CONFLICT DO NOTHING (no RETURNING id)
        pg_ins, wants_id = translate_sqlite_to_pg("INSERT OR IGNORE INTO countries (name) VALUES (?)")
        self.assertFalse(wants_id)
        self.assertTrue(pg_ins.endswith("ON CONFLICT DO NOTHING"))
        self.assertNotIn("INSERT OR IGNORE", pg_ins.upper())

        # Standard INSERT on id table -> auto RETURNING id
        pg_ins2, wants_id2 = translate_sqlite_to_pg(
            "INSERT INTO users (full_name, email, password_hash, role) VALUES (?, ?, ?, ?)"
        )
        self.assertTrue(wants_id2)
        self.assertTrue(pg_ins2.endswith("RETURNING id"))

        # Upsert on non-id PK table (alert_settings) -> NO RETURNING id
        pg_up, wants_id3 = translate_sqlite_to_pg(
            "INSERT INTO alert_settings (user_id, buzzer_volume) VALUES (?, ?) ON CONFLICT(user_id) DO UPDATE SET buzzer_volume = excluded.buzzer_volume"
        )
        self.assertFalse(wants_id3)
        self.assertNotIn("RETURNING id", pg_up)

    def test_compat_row_dict_and_positional_access(self):
        from datetime import datetime, timezone

        row = CompatRow({"id": 7, "name": "Library", "created_at": datetime(2026, 12, 27, 10, 0, 0, tzinfo=timezone.utc)})
        self.assertEqual(row["id"], 7)
        self.assertEqual(row[0], 7)
        self.assertEqual(row[1], "Library")
        self.assertEqual(row["created_at"], "2026-12-27 10:00:00")

    def test_pg_compat_connection_pragma_and_lastrowid(self):
        raw = _FakePgRawConn()
        conn = PgCompatConnection(raw)
        # PRAGMA ignored cleanly
        conn.execute("PRAGMA foreign_keys = ON;")
        self.assertEqual(raw.log, [])
        # INSERT returns lastrowid via RETURNING id
        cur = conn.execute("INSERT INTO users (full_name, email) VALUES (?, ?)", ("A", "a@b.com"))
        self.assertEqual(cur.lastrowid, 42)
        conn.commit()
        self.assertTrue(raw.committed)
        # Schema script splits into multiple statements
        pg_schema = Path("database/schema_pg.sql").read_text(encoding="utf-8")
        conn.executescript(pg_schema)
        self.assertGreater(len(raw.log), 20)

    def test_storage_service_supabase_and_unconfigured_guard(self):
        from werkzeug.datastructures import FileStorage

        fake_png = FileStorage(stream=io.BytesIO(b"\x89PNG\r\n\x1a\nfake"), filename="floor.png", content_type="image/png")
        with patch.dict(os.environ, {"VERCEL": "1", "SUPABASE_URL": "", "SUPABASE_SERVICE_ROLE_KEY": ""}, clear=False):
            self.assertEqual(get_storage_backend(), "unconfigured_serverless")
            url, err = store_uploaded_file(fake_png, "/nonexistent/readonly", {"png"}, "/static/maps", "maps")
            self.assertIsNone(url)
            self.assertIn("supabase storage", err.lower())

        fake_sb = MagicMock()
        fake_bucket = MagicMock()
        fake_bucket.get_public_url.return_value = "https://example.supabase.co/storage/v1/object/public/cognitivepath-uploads/maps/floor.png"
        fake_sb.storage.from_.return_value = fake_bucket
        with patch.dict(os.environ, {"VERCEL": "1", "SUPABASE_URL": "https://example.supabase.co", "SUPABASE_SERVICE_ROLE_KEY": "svc-test"}, clear=False):
            with patch("services.storage_service.get_supabase_admin", return_value=fake_sb):
                url, err = store_uploaded_file(fake_png, "/nonexistent/readonly", {"png"}, "/static/maps", "maps")
                self.assertIsNone(err)
                self.assertTrue(url.startswith("https://example.supabase.co/storage/v1/object/public/cognitivepath-uploads/maps/"))
                self.assertTrue(fake_bucket.upload.called)

    def test_vercel_storage_local_fallback(self):
        from werkzeug.datastructures import FileStorage

        with tempfile.TemporaryDirectory() as tmp:
            fake_png = FileStorage(stream=io.BytesIO(b"\x89PNG\r\n\x1a\nlocal"), filename="ref.png", content_type="image/png")
            with patch.dict(os.environ, {"VERCEL": "", "VERCEL_ENV": "", "BLOB_READ_WRITE_TOKEN": "", "SUPABASE_URL": ""}, clear=False):
                self.assertEqual(get_storage_backend(), "local")
                url, err = store_uploaded_file(fake_png, tmp, {"png"}, "/static/images/landmarks", "landmarks")
                self.assertIsNone(err)
                self.assertTrue(url.startswith("/static/images/landmarks/"))
                self.assertEqual(len(os.listdir(tmp)), 1)

    def test_migration_script_dry_run_readonly(self):
        live_db = Path("database/cognitivepath.db")
        if not live_db.is_file():
            self.skipTest("No local live DB present")
        res = subprocess.run(
            [sys.executable, "scripts/migrate_sqlite_to_postgres.py", "--dry-run"],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(res.returncode, 0, res.stderr + res.stdout)
        self.assertIn("Source Row Counts", res.stdout)
        self.assertIn("Dry run complete", res.stdout)


if __name__ == "__main__":
    unittest.main()
