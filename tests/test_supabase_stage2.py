"""Comprehensive Stage 2 Supabase SDK backend tests (in-memory fake supabase-py client).

Tests Auth, Storage, Buildings, Maps, QR/Landmarks, Dijkstra routing, Sessions,
Favorites, Saved Routes, History, Analytics RPC, Family Support Alerts, and Admin CRUD
without touching live user data or exposing any secret credentials.
"""

import io
import os
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from werkzeug.datastructures import FileStorage

import app as app_mod
from services.storage_service import get_storage_backend, store_uploaded_file


class _FakeQuery:
    def __init__(self, store: dict[str, list[dict]], table: str):
        self._store = store
        self._table = table
        self._op = "select"
        self._payload = None
        self._filters = []
        self._or_expr = None
        self._orders = []
        self._limit = None
        self._count = None
        self._on_conflict = None

    def select(self, cols="*", count=None):
        self._op = "select"
        self._count = count
        return self

    def insert(self, data):
        self._op = "insert"
        self._payload = data
        return self

    def upsert(self, data, on_conflict=None):
        self._op = "upsert"
        self._payload = data
        self._on_conflict = on_conflict
        return self

    def update(self, data):
        self._op = "update"
        self._payload = data
        return self

    def delete(self):
        self._op = "delete"
        return self

    def eq(self, k, v):
        self._filters.append(("eq", k, v))
        return self

    def neq(self, k, v):
        self._filters.append(("neq", k, v))
        return self

    def gt(self, k, v):
        self._filters.append(("gt", k, v))
        return self

    def ilike(self, k, pattern):
        self._filters.append(("ilike", k, pattern))
        return self

    def in_(self, k, vals):
        self._filters.append(("in", k, set(vals)))
        return self

    def is_(self, k, val):
        self._filters.append(("is", k, val))
        return self

    @property
    def not_(self):
        outer = self

        class _NotProxy:
            def is_(self, k, val):
                outer._filters.append(("not_is", k, val))
                return outer

        return _NotProxy()

    def or_(self, expr):
        self._or_expr = expr
        return self

    def order(self, k, desc=False):
        self._orders.append((k, desc))
        return self

    def limit(self, n):
        self._limit = n
        return self

    def _matches(self, row):
        for op, k, v in self._filters:
            rv = row.get(k)
            if op == "eq" and rv != v:
                return False
            elif op == "neq" and rv == v:
                return False
            elif op == "gt" and not (rv is not None and str(rv) > str(v)):
                return False
            elif op == "ilike":
                pat = str(v).lower().strip("%")
                if str(v).startswith("%") or str(v).endswith("%"):
                    if pat not in str(rv or "").lower():
                        return False
                elif str(rv or "").lower() != pat:
                    return False
            elif op == "in" and rv not in v:
                return False
            elif op == "is" and val_is_null(v) and rv is not None:
                return False
            elif op == "not_is" and val_is_null(v) and rv is None:
                return False
        if self._or_expr:
            # Handle from_node_id.in.(...),to_node_id.in.(...)
            import re

            matched_any = False
            for col, ids_str in re.findall(r"(\w+)\.in\.\(([^)]+)\)", self._or_expr):
                ids = {int(x) for x in ids_str.split(",") if x.strip().isdigit()}
                if row.get(col) in ids:
                    matched_any = True
            if not matched_any:
                return False
        return True

    def _attach_embeds(self, row):
        r = dict(row)
        t = self._table
        if t == "floors":
            b = next((x for x in self._store["buildings"] if x["id"] == r.get("building_id")), None)
            if b:
                r["buildings"] = {"name": b["name"], "code": b["code"], "is_demo": b.get("is_demo", 0)}
        elif t in ("rooms", "landmarks"):
            f = next((x for x in self._store["floors"] if x["id"] == r.get("floor_id")), None)
            b = next((x for x in self._store["buildings"] if x["id"] == r.get("building_id")), None)
            n = next((x for x in self._store["navigation_nodes"] if x["id"] == r.get("node_id")), None)
            if f:
                r["floors"] = {"floor_number": f["floor_number"], "label": f["label"]}
            if b:
                r["buildings"] = {"name": b["name"], "is_demo": b.get("is_demo", 0)}
            if n:
                r["navigation_nodes"] = {"label": n["label"]}
        elif t == "navigation_nodes":
            f = next((x for x in self._store["floors"] if x["id"] == r.get("floor_id")), None)
            if f:
                r["floors"] = {"building_id": f["building_id"]}
        elif t == "user_favorites":
            rm = next((x for x in self._store["rooms"] if x["id"] == r.get("room_id")), None)
            if rm:
                rm_copy = dict(rm)
                f = next((x for x in self._store["floors"] if x["id"] == rm.get("floor_id")), None)
                b = next((x for x in self._store["buildings"] if x["id"] == rm.get("building_id")), None)
                if f:
                    rm_copy["floors"] = {"floor_number": f["floor_number"], "label": f["label"]}
                if b:
                    rm_copy["buildings"] = {"name": b["name"]}
                r["rooms"] = rm_copy
        elif t in ("navigation_sessions", "saved_routes", "scheduled_reminders", "alert_events"):
            bid = r.get("building_id") if "building_id" in r else r.get("target_building_id")
            nid = r.get("node_id") if "node_id" in r else r.get("target_node_id")
            if bid is not None:
                b = next((x for x in self._store["buildings"] if x["id"] == bid), None)
                if b:
                    r["buildings"] = {"name": b["name"], "code": b["code"]}
            if nid is not None:
                n = next((x for x in self._store["navigation_nodes"] if x["id"] == nid), None)
                if n:
                    r["navigation_nodes"] = {"label": n["label"]}
            if r.get("user_id"):
                p = next((x for x in self._store["profiles"] if x["id"] == r["user_id"]), None)
                if p:
                    r["profiles"] = {"full_name": p["full_name"], "email": p["email"]}
        return r

    def _next_id(self):
        rows = self._store.setdefault(self._table, [])
        return (max((r.get("id", 0) for r in rows), default=0) + 1)

    def execute(self):
        rows = self._store.setdefault(self._table, [])
        if self._op == "select":
            matched = [self._attach_embeds(r) for r in rows if self._matches(r)]
            for k, desc in reversed(self._orders):
                matched.sort(key=lambda x: str(x.get(k) or ""), reverse=desc)
            total = len(matched)
            if self._limit is not None:
                matched = matched[: self._limit]
            return SimpleNamespace(data=matched, count=total if self._count == "exact" else None)

        if self._op == "insert":
            items = self._payload if isinstance(self._payload, list) else [self._payload]
            out = []
            for raw in items:
                item = dict(raw)
                if self._table not in ("profiles", "admin_settings", "geo_cache", "alert_settings") and "id" not in item:
                    item["id"] = self._next_id()
                if self._table == "landmarks" and item.get("qr_code_value"):
                    if any(x.get("qr_code_value") == item["qr_code_value"] for x in rows):
                        e = Exception("duplicate key value violates unique constraint")
                        e.code = "23505"
                        raise e
                if self._table == "buildings" and any(x.get("code", "").lower() == item.get("code", "").lower() for x in rows):
                    e = Exception("duplicate key value violates unique constraint")
                    e.code = "23505"
                    raise e
                rows.append(item)
                out.append(dict(item))
            return SimpleNamespace(data=out, count=len(out))

        if self._op == "upsert":
            items = self._payload if isinstance(self._payload, list) else [self._payload]
            key = self._on_conflict or "id"
            out = []
            for raw in items:
                item = dict(raw)
                idx = next((i for i, r in enumerate(rows) if r.get(key) == item.get(key)), None)
                if idx is not None:
                    rows[idx].update(item)
                    out.append(dict(rows[idx]))
                else:
                    rows.append(item)
                    out.append(dict(item))
            return SimpleNamespace(data=out, count=len(out))

        if self._op == "update":
            out = []
            for r in rows:
                if self._matches(r):
                    r.update(self._payload)
                    out.append(dict(r))
            return SimpleNamespace(data=out, count=len(out))

        if self._op == "delete":
            kept, removed = [], []
            for r in rows:
                (removed if self._matches(r) else kept).append(r)
            self._store[self._table] = kept
            return SimpleNamespace(data=removed, count=len(removed))

        return SimpleNamespace(data=[], count=0)


def val_is_null(v):
    return v is None or str(v).lower() == "null"


class _FakeAuth:
    def __init__(self, store):
        self.store = store
        self.passwords = {}

    def sign_up(self, creds):
        email = creds["email"].lower()
        if any(p["email"].lower() == email for p in self.store["profiles"]):
            raise Exception("User already registered")
        uid = f"uuid-{len(self.store['profiles']) + 1}"
        self.passwords[email] = creds["password"]
        return SimpleNamespace(
            user=SimpleNamespace(id=uid, email=email, user_metadata=creds.get("options", {}).get("data", {})),
            session=SimpleNamespace(access_token=f"tok-{uid}", refresh_token=f"ref-{uid}"),
        )

    def sign_in_with_password(self, creds):
        email = creds["email"].lower()
        if self.passwords.get(email) != creds["password"]:
            raise Exception("Invalid login credentials")
        p = next(x for x in self.store["profiles"] if x["email"].lower() == email)
        return SimpleNamespace(
            user=SimpleNamespace(id=p["id"], email=email, user_metadata={"full_name": p["full_name"]}),
            session=SimpleNamespace(access_token=f"tok-{p['id']}", refresh_token=f"ref-{p['id']}"),
        )

    def sign_out(self):
        return None

    def reset_password_for_email(self, email):
        return None


class _FakeSupabase:
    def __init__(self, store):
        self.store = store
        self.auth = _FakeAuth(store)
        self.storage = MagicMock()
        bucket = MagicMock()
        bucket.get_public_url.side_effect = lambda p: f"https://fake.supabase.co/storage/v1/object/public/cognitivepath-uploads/{p}"
        self.storage.from_.return_value = bucket

    def table(self, name):
        return _FakeQuery(self.store, name)

    def rpc(self, fn_name, params=None):
        store = self.store
        params = params or {}

        class _RpcExec:
            def execute(self_inner):
                if fn_name == "get_building_graph":
                    bid = int(params["p_building_id"])
                    fl_ids = {f["id"] for f in store["floors"] if f["building_id"] == bid}
                    fl_map = {f["id"]: f for f in store["floors"]}
                    nodes = [
                        {**n, "floor_number": fl_map[n["floor_id"]]["floor_number"], "floor_label": fl_map[n["floor_id"]]["label"], "building_id": bid}
                        for n in store["navigation_nodes"]
                        if n["floor_id"] in fl_ids
                    ]
                    n_map = {n["id"]: n for n in nodes}
                    edges = [
                        {
                            **e,
                            "from_label": n_map[e["from_node_id"]]["label"],
                            "from_floor_id": n_map[e["from_node_id"]]["floor_id"],
                            "from_floor_number": n_map[e["from_node_id"]]["floor_number"],
                            "to_label": n_map[e["to_node_id"]]["label"],
                            "to_floor_id": n_map[e["to_node_id"]]["floor_id"],
                            "to_floor_number": n_map[e["to_node_id"]]["floor_number"],
                        }
                        for e in store["navigation_edges"]
                        if e["from_node_id"] in n_map and e["to_node_id"] in n_map
                    ]
                    return SimpleNamespace(data={"nodes": nodes, "edges": edges})
                if fn_name == "get_analytics_summary":
                    uid = params.get("p_user_id")
                    sess = [s for s in store["navigation_sessions"] if uid is None or s["user_id"] == uid]
                    return SimpleNamespace(
                        data={
                            "total_sessions": len(sess),
                            "completed_sessions": sum(1 for s in sess if s["status"] == "completed"),
                            "active_sessions": sum(1 for s in sess if s["status"] == "active"),
                            "paused_sessions": 0,
                            "cancelled_sessions": 0,
                            "accessible_sessions": sum(1 for s in sess if s.get("accessible_only")),
                            "total_distance_m": sum(float(s.get("total_distance_m") or 0) for s in sess),
                            "avg_distance_m": 0.0,
                            "total_reroutes": sum(int(s.get("reroute_count") or 0) for s in sess),
                            "completion_rate": 0.0,
                            "top_destinations": [],
                            "source_breakdown": [],
                            "recent_activity": [],
                            "daily_activity": [],
                        }
                    )
                return SimpleNamespace(data={})

        return _RpcExec()


class SupabaseStage2TestCase(unittest.TestCase):
    def setUp(self):
        self.store = {
            "profiles": [
                {"id": "uuid-admin", "legacy_sqlite_id": 1, "full_name": "Admin", "email": "admin@test.local", "role": "admin", "preferred_accessible_route": 0, "voice_enabled": 1, "high_contrast": 0, "created_at": "", "updated_at": ""}
            ],
            "countries": [{"id": 1, "name": "India", "iso_code": "IN"}],
            "states": [{"id": 1, "country_id": 1, "name": "Tamil Nadu", "region_type": "State"}],
            "cities": [],
            "building_categories": [{"id": 1, "name": "College", "is_custom": 0, "description": ""}],
            "admin_settings": [{"key": "demo_mode_banner", "value": "0", "description": "", "updated_at": ""}],
            "geo_cache": [],
            "buildings": [
                {"id": 1, "name": "Block A", "code": "BLK-A", "organization": "", "address": "", "city": "Madurai", "district": "", "state": "Tamil Nadu", "country": "India", "postal_code": "", "category": "College", "description": "", "accessibility_notes": "", "latitude": 9.57, "longitude": 77.68, "outdoor_radius_m": 150.0, "is_demo": 0, "status": "active", "created_at": "", "updated_at": ""}
            ],
            "floors": [{"id": 1, "building_id": 1, "floor_number": 0, "label": "Ground Floor", "map_image_path": None, "map_width": 1000, "map_height": 620, "scale_meters_per_unit": 0.08, "calibration_json": "{}"}],
            "navigation_nodes": [
                {"id": 1, "floor_id": 1, "label": "Entrance", "node_type": "entrance", "svg_x": 100, "svg_y": 200, "accessible": 1},
                {"id": 2, "floor_id": 1, "label": "Library", "node_type": "room", "svg_x": 300, "svg_y": 200, "accessible": 1},
            ],
            "rooms": [{"id": 1, "building_id": 1, "floor_id": 1, "node_id": 2, "name": "Central Library", "code": "LIB", "room_type": "library", "description": "", "svg_x": 280, "svg_y": 180, "width": 120, "height": 80, "is_accessible": 1, "keywords": "books"}],
            "landmarks": [{"id": 1, "building_id": 1, "floor_id": 1, "node_id": 2, "name": "Library Entrance", "sign_text": "LIBRARY", "landmark_type": "qr", "qr_code_value": "COGNITIVEPATH|DEMO|BUILDING_A|GROUND_FLOOR|LIBRARY_ENTRANCE", "reference_image_path": None, "svg_x": 300, "svg_y": 200, "description": "", "confidence_threshold": 0.65}],
            "navigation_edges": [{"id": 1, "from_node_id": 1, "to_node_id": 2, "distance_m": 20.0, "edge_type": "corridor", "is_accessible": 1, "is_blocked": 0, "block_reason": "", "bidirectional": 1}],
            "navigation_sessions": [],
            "user_favorites": [],
            "saved_routes": [],
            "building_requests": [],
            "alert_settings": [],
            "scheduled_reminders": [],
            "alert_events": [],
        }
        self.sb = _FakeSupabase(self.store)
        self.sb.auth.passwords["admin@test.local"] = "AdminPass@123"
        self.patchers = [
            patch("services.supabase_client.get_supabase_admin", return_value=self.sb),
            patch("services.supabase_client.get_supabase_client", return_value=self.sb),
            patch("models.user.get_supabase_admin", return_value=self.sb),
            patch("models.building.get_supabase_admin", return_value=self.sb),
            patch("models.landmark.get_supabase_admin", return_value=self.sb),
            patch("models.navigation.get_supabase_admin", return_value=self.sb),
            patch("models.alerts.get_supabase_admin", return_value=self.sb),
            patch("services.analytics_service.get_supabase_admin", return_value=self.sb),
            patch("services.storage_service.get_supabase_admin", return_value=self.sb),
            patch("routes.auth.get_supabase_client", return_value=self.sb),
            patch("routes.buildings.get_supabase_admin", return_value=self.sb),
            patch("routes.history.get_supabase_admin", return_value=self.sb),
            patch("routes.navigation.get_supabase_admin", return_value=self.sb),
            patch("routes.admin.get_supabase_admin", return_value=self.sb),
            patch("app.get_supabase_admin", return_value=self.sb),
        ]
        for p in self.patchers:
            p.start()
        self.app = app_mod.create_app({"TESTING": True, "SECRET_KEY": "stage2-test-key"})
        self.client = self.app.test_client()

    def tearDown(self):
        for p in reversed(self.patchers):
            p.stop()

    def _csrf(self):
        self.client.get("/login")
        with self.client.session_transaction() as s:
            return s["csrf_token"]

    def test_auth_register_logout_login_reset_and_prefs(self):
        csrf = self._csrf()
        r = self.client.post(
            "/api/auth/register",
            json={"full_name": "Alice Test", "email": "alice@test.local", "password": "Password@123", "confirm_password": "Password@123"},
            headers={"X-CSRF-Token": csrf},
        )
        self.assertEqual(r.status_code, 201, r.get_data(as_text=True))
        csrf2 = r.get_json()["csrf_token"]
        self.assertEqual(self.client.get("/api/auth/me").status_code, 200)
        self.assertEqual(self.client.patch("/api/auth/preferences", json={"high_contrast": 1}, headers={"X-CSRF-Token": csrf2}).get_json()["user"]["high_contrast"], 1)
        self.assertEqual(self.client.post("/api/auth/logout", headers={"X-CSRF-Token": csrf2}).status_code, 200)
        self.assertEqual(self.client.get("/api/auth/me").status_code, 401)

        csrf3 = self._csrf()
        li = self.client.post("/api/auth/login", json={"email": "alice@test.local", "password": "Password@123"}, headers={"X-CSRF-Token": csrf3})
        self.assertEqual(li.status_code, 200)
        self.assertEqual(self.client.post("/api/auth/password-reset", json={"email": "alice@test.local"}, headers={"X-CSRF-Token": li.get_json()["csrf_token"]}).status_code, 200)

    def test_routing_sessions_favorites_saved_routes_and_alerts(self):
        csrf = self._csrf()
        reg = self.client.post(
            "/api/auth/register",
            json={"full_name": "Bob", "email": "bob@test.local", "password": "Password@123", "confirm_password": "Password@123"},
            headers={"X-CSRF-Token": csrf},
        )
        csrf = reg.get_json()["csrf_token"]

        # Floor map + route calculation (Dijkstra)
        fm = self.client.get("/api/floors/1/map")
        self.assertEqual(fm.status_code, 200)
        self.assertEqual(len(fm.get_json()["edges"]), 1)
        rt = self.client.post("/api/navigation/route", json={"building_id": 1, "start_node_id": 1, "end_node_id": 2}, headers={"X-CSRF-Token": csrf})
        self.assertEqual(rt.status_code, 200)
        self.assertEqual(rt.get_json()["primary_route"]["total_distance_m"], 20.0)

        # Navigation session lifecycle + analytics + history
        sres = self.client.post("/api/navigation/sessions", json={"building_id": 1, "start_node_id": 1, "end_node_id": 2}, headers={"X-CSRF-Token": csrf})
        self.assertEqual(sres.status_code, 201)
        sid = sres.get_json()["session_id"]
        self.assertEqual(self.client.patch(f"/api/navigation/sessions/{sid}", json={"status": "completed"}, headers={"X-CSRF-Token": csrf}).status_code, 200)
        self.assertEqual(self.client.get("/api/analytics").get_json()["analytics"]["completed_sessions"], 1)
        self.assertEqual(len(self.client.get("/api/history").get_json()["sessions"]), 1)

        # Favorite + Saved Route
        self.assertTrue(self.client.post("/api/favorites", json={"room_id": 1}, headers={"X-CSRF-Token": csrf}).get_json()["favorited"])
        self.assertEqual(len(self.client.get("/api/favorites").get_json()["favorites"]), 1)
        sr = self.client.post("/api/saved-routes", json={"building_id": 1, "start_node_id": 1, "end_node_id": 2}, headers={"X-CSRF-Token": csrf})
        self.assertEqual(sr.status_code, 201)

        # Family Support alerts CRUD
        self.assertEqual(self.client.put("/api/alerts/settings", json={"buzzer_volume": 0.9, "emergency_contact_name": "Care"}, headers={"X-CSRF-Token": csrf}).get_json()["settings"]["emergency_contact_name"], "Care")
        rem = self.client.post("/api/alerts/reminders", json={"title": "Take walk", "reminder_time": "08:30", "days": [0, 1, 2]}, headers={"X-CSRF-Token": csrf})
        self.assertEqual(rem.status_code, 201)
        rid = rem.get_json()["reminder"]["id"]
        self.assertEqual(self.client.post(f"/api/alerts/reminders/{rid}/snooze", json={"minutes": 5}, headers={"X-CSRF-Token": csrf}).status_code, 200)
        self.assertEqual(self.client.delete(f"/api/alerts/reminders/{rid}", headers={"X-CSRF-Token": csrf}).status_code, 200)

    def test_admin_crud_unique_qr_and_supabase_storage_upload(self):
        csrf = self._csrf()
        li = self.client.post("/api/auth/login", json={"email": "admin@test.local", "password": "AdminPass@123"}, headers={"X-CSRF-Token": csrf})
        csrf = li.get_json()["csrf_token"]

        ov = self.client.get("/api/admin/overview")
        self.assertEqual(ov.status_code, 200)
        self.assertEqual(ov.get_json()["counts"]["buildings"], 1)

        # Duplicate QR rejected (409)
        dup_qr = self.client.post(
            "/api/admin/landmarks",
            json={"building_id": 1, "floor_id": 1, "name": "Dup", "qr_code_value": "COGNITIVEPATH|DEMO|BUILDING_A|GROUND_FLOOR|LIBRARY_ENTRANCE"},
            headers={"X-CSRF-Token": csrf},
        )
        self.assertEqual(dup_qr.status_code, 409)

        # Official Supabase Storage upload path
        fake_png = FileStorage(stream=io.BytesIO(b"\x89PNG\r\n\x1a\npng"), filename="map.png", content_type="image/png")
        with patch("services.storage_service.is_supabase_admin_configured", return_value=True):
            self.assertEqual(get_storage_backend(), "supabase_sdk")
            url, err = store_uploaded_file(fake_png, "/readonly", {"png"}, "/static/maps", "maps")
            self.assertIsNone(err)
            self.assertTrue(url.startswith("https://fake.supabase.co/storage/v1/object/public/cognitivepath-uploads/maps/"))

        # All pages render 200 for authenticated admin
        for page in ("/", "/buildings", "/dashboard", "/navigation", "/caregiver", "/history", "/admin"):
            self.assertEqual(self.client.get(page).status_code, 200, page)


if __name__ == "__main__":
    unittest.main()
