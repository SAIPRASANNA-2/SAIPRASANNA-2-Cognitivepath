"""Unit tests for automatic real building discovery/import and simplified indoor setup wizard."""

import unittest
from unittest.mock import patch

from app import create_app


class _FakeTable:
    def __init__(self, store, name):
        self.store = store
        self.name = name
        self._filters = []
        self._insert_row = None
        self._limit = None

    def select(self, *_a, **_kw):
        return self

    def ilike(self, col, val):
        self._filters.append(("ilike", col, str(val).lower()))
        return self

    def eq(self, col, val):
        self._filters.append(("eq", col, val))
        return self

    def limit(self, n):
        self._limit = n
        return self

    def insert(self, row):
        self._insert_row = dict(row)
        return self

    def execute(self):
        rows = self.store.setdefault(self.name, [])
        if self._insert_row is not None:
            new_id = max((r.get("id", 0) for r in rows), default=0) + 1
            saved = {"id": new_id, **self._insert_row}
            rows.append(saved)
            return type("R", (), {"data": [saved], "count": 1})()
        out = rows
        for op, col, val in self._filters:
            if op == "ilike":
                out = [r for r in out if str(r.get(col, "")).lower() == val]
            elif op == "eq":
                out = [r for r in out if r.get(col) == val]
        if self._limit is not None:
            out = out[: self._limit]
        return type("R", (), {"data": list(out), "count": len(out)})()


class _FakeSupabase:
    def __init__(self, initial=None):
        self.store = {k: [dict(x) for x in v] for k, v in (initial or {}).items()}

    def table(self, name):
        return _FakeTable(self.store, name)


class AutoImportWizardTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app({"TESTING": True, "WTF_CSRF_ENABLED": False})
        self.client = self.app.test_client()

    def _login_admin(self):
        with self.client.session_transaction() as sess:
            sess["user_id"] = "admin-uuid-1"
            sess["user_role"] = "admin"

    def test_requires_admin_auth(self):
        r = self.client.get("/api/admin/buildings/discover?q=Hospital")
        self.assertIn(r.status_code, (401, 403))
        r2 = self.client.post("/api/admin/buildings/import", json={"name": "X", "lat": 9.5, "lon": 77.6})
        self.assertIn(r2.status_code, (401, 403))

    def test_discover_marks_already_imported_building(self):
        self._login_admin()
        existing = [
            {"id": 10, "name": "Apollo Hospital", "latitude": 12.8963, "longitude": 77.5983, "description": "[ext_ref:photon:w:44091445]"}
        ]
        fake_dest = {
            "ok": True,
            "external_status": "ok",
            "results": [
                {"id": "photon:W:44091445", "name": "Apollo Hospital", "category": "Hospitals and Clinics", "lat": 12.896298, "lon": 77.598285, "source": "OpenStreetMap Photon", "is_registered": False},
                {"id": "photon:N:999", "name": "City Clinic", "category": "Hospitals and Clinics", "lat": 12.95, "lon": 77.62, "source": "OpenStreetMap Photon", "is_registered": False},
            ],
        }
        with patch("routes.admin.list_buildings", return_value=existing), \
             patch("services.geo_service.search_destinations_near", return_value=fake_dest):
            r = self.client.get("/api/admin/buildings/discover?q=Hospital")
            self.assertEqual(r.status_code, 200)
            res = r.get_json()["results"]
            self.assertTrue(res[0]["already_imported"])
            self.assertEqual(res[0]["existing_building_id"], 10)
            self.assertFalse(res[1]["already_imported"])

    def test_import_building_creates_draft_and_blocks_duplicate(self):
        self._login_admin()
        sb = _FakeSupabase({"buildings": []})
        with patch("routes.admin.get_supabase_admin", return_value=sb), \
             patch("routes.admin.list_buildings", side_effect=lambda **_kw: sb.store.get("buildings", [])), \
             patch("routes.admin.ensure_location_and_category_registered", return_value=None):
            r1 = self.client.post("/api/admin/buildings/import", json={
                "external_id": "photon:W:123",
                "name": "Kalasalingam Academy of Research and Education",
                "category": "Colleges and Universities",
                "address": "Krishnankoil, Tamil Nadu",
                "city": "Krishnankoil",
                "state": "Tamil Nadu",
                "country": "India",
                "lat": 9.5747,
                "lon": 77.6798,
                "source": "OpenStreetMap Photon",
            })
            self.assertEqual(r1.status_code, 201)
            d1 = r1.get_json()
            self.assertEqual(d1["status"], "draft")
            saved = sb.store["buildings"][0]
            self.assertEqual(saved["is_demo"], 0)
            self.assertEqual(saved["outdoor_radius_m"], 250.0)

            # Duplicate import must return 409
            r2 = self.client.post("/api/admin/buildings/import", json={
                "external_id": "photon:W:123",
                "name": "Kalasalingam Academy of Research and Education",
                "lat": 9.5747,
                "lon": 77.6798,
            })
            self.assertEqual(r2.status_code, 409)
            self.assertEqual(r2.get_json()["existing_building_id"], saved["id"])

    def test_auto_connect_floor_and_lifts_across_floors(self):
        self._login_admin()
        floor_row = {"id": 1, "building_id": 5, "label": "Ground Floor", "scale_meters_per_unit": 0.1}
        nodes = [
            {"id": 1, "floor_id": 1, "floor_number": 0, "floor_label": "Ground Floor", "label": "West Corridor", "node_type": "corridor", "svg_x": 200, "svg_y": 300},
            {"id": 2, "floor_id": 1, "floor_number": 0, "floor_label": "Ground Floor", "label": "East Corridor", "node_type": "corridor", "svg_x": 600, "svg_y": 300},
            {"id": 3, "floor_id": 1, "floor_number": 0, "floor_label": "Ground Floor", "label": "Reception", "node_type": "room", "svg_x": 200, "svg_y": 200},
            {"id": 4, "floor_id": 1, "floor_number": 0, "floor_label": "Ground Floor", "label": "Ground Lift", "node_type": "lift", "svg_x": 580, "svg_y": 250},
            {"id": 5, "floor_id": 2, "floor_number": 1, "floor_label": "First Floor", "label": "First Lift", "node_type": "lift", "svg_x": 580, "svg_y": 250},
        ]
        sb = _FakeSupabase({"floors": [floor_row], "navigation_edges": []})
        with patch("routes.admin.get_supabase_admin", return_value=sb), \
             patch("routes.admin.get_building_graph", side_effect=lambda _bid: (nodes, sb.store["navigation_edges"])), \
             patch("routes.admin.validate_building_graph", return_value={"healthy": True, "warnings": []}):
            r_fl = self.client.post("/api/admin/floors/1/auto-connect", json={})
            self.assertEqual(r_fl.status_code, 200)
            self.assertEqual(r_fl.get_json()["created_edges"], 3)
            # Corridor distance = (600 - 200) * 0.1 = 40.0 m
            cor_edge = next(e for e in sb.store["navigation_edges"] if {e["from_node_id"], e["to_node_id"]} == {1, 2})
            self.assertEqual(cor_edge["distance_m"], 40.0)

            r_lift = self.client.post("/api/admin/buildings/5/auto-connect-lifts", json={})
            self.assertEqual(r_lift.status_code, 200)
            self.assertEqual(r_lift.get_json()["created_edges"], 1)
            lift_edge = sb.store["navigation_edges"][-1]
            self.assertEqual(lift_edge["edge_type"], "lift")
            self.assertEqual(lift_edge["is_accessible"], 1)


if __name__ == "__main__":
    unittest.main()
