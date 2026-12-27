import os
import re
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from services.supabase_client import (
    get_supabase_admin,
    get_supabase_client,
    get_supabase_config,
    get_supabase_public_status,
    is_supabase_admin_configured,
    is_supabase_configured,
    reset_supabase_clients,
)


EXPECTED_TABLES = [
    "profiles",
    "countries",
    "states",
    "cities",
    "building_categories",
    "admin_settings",
    "geo_cache",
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
]


class SupabaseStage1TestCase(unittest.TestCase):
    def tearDown(self):
        reset_supabase_clients()

    def test_supabase_config_and_missing_key_guards(self):
        with patch.dict(os.environ, {"SUPABASE_URL": "", "SUPABASE_KEY": "", "SUPABASE_SERVICE_ROLE_KEY": ""}, clear=False):
            self.assertFalse(is_supabase_configured())
            self.assertFalse(is_supabase_admin_configured())
            with self.assertRaises(RuntimeError):
                get_supabase_client()
            with self.assertRaises(RuntimeError):
                get_supabase_admin()
            status = get_supabase_public_status()
            self.assertEqual(set(status.keys()), {"sdk_installed", "supabase_configured", "supabase_admin_configured"})

    def test_supabase_client_isolation_and_jwt_scoping(self):
        fake_anon = MagicMock(name="anon")
        fake_user = MagicMock(name="user")
        fake_admin = MagicMock(name="admin")
        with patch.dict(
            os.environ,
            {
                "SUPABASE_URL": "https://example.supabase.co/",
                "SUPABASE_KEY": "anon-test-key",
                "SUPABASE_SERVICE_ROLE_KEY": "service-test-key",
            },
            clear=False,
        ):
            cfg = get_supabase_config()
            self.assertEqual(cfg["url"], "https://example.supabase.co")
            with patch("services.supabase_client._build_client", side_effect=[fake_anon, fake_user, fake_admin]) as mock_build:
                c1 = get_supabase_client()
                c2 = get_supabase_client()  # cached singleton
                u1 = get_supabase_client(access_token="jwt-token-1")  # isolated per-request
                adm = get_supabase_admin()
                self.assertIs(c1, fake_anon)
                self.assertIs(c2, fake_anon)
                self.assertIs(u1, fake_user)
                self.assertIs(adm, fake_admin)
                self.assertEqual(mock_build.call_count, 3)

    def test_supabase_schema_completeness_and_rls(self):
        sql = Path("database/supabase_schema.sql").read_text(encoding="utf-8")
        # Never destructively drop tables
        self.assertIsNone(re.search(r"\bDROP\s+TABLE\b", sql, flags=re.IGNORECASE))
        for tbl in EXPECTED_TABLES:
            self.assertIn(f"CREATE TABLE IF NOT EXISTS public.{tbl}", sql)
            self.assertIn(f"ALTER TABLE public.{tbl} ENABLE ROW LEVEL SECURITY;", sql)
        self.assertIn("CREATE OR REPLACE FUNCTION public.is_admin()", sql)
        self.assertIn("CREATE OR REPLACE FUNCTION public.protect_profile_role()", sql)
        self.assertIn("CREATE OR REPLACE FUNCTION public.handle_new_auth_user()", sql)
        self.assertIn("CREATE OR REPLACE FUNCTION public.get_building_graph(", sql)
        self.assertIn("CREATE OR REPLACE FUNCTION public.get_analytics_summary(", sql)
        self.assertIn("CREATE OR REPLACE FUNCTION public.sync_cognitivepath_sequences()", sql)
        self.assertIn("cognitivepath-uploads", sql)

    def test_migration_script_dry_run_includes_demo_buildings_and_all_users(self):
        live_db = Path("database/cognitivepath.db")
        if not live_db.is_file():
            self.skipTest("No local SQLite DB present")
        res = subprocess.run(
            [sys.executable, "scripts/migrate_sqlite_to_supabase.py", "--dry-run"],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(res.returncode, 0, res.stderr + res.stdout)
        self.assertIn("ACAD-DEMO", res.stdout)
        self.assertIn("MED-DEMO", res.stdout)
        self.assertIn("Dry run complete", res.stdout)
        self.assertIn("users                   : 3", res.stdout)
        self.assertIn("QR landmarks            : 16", res.stdout)


if __name__ == "__main__":
    unittest.main()
