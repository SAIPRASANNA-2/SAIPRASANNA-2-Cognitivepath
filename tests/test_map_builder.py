"""Unit tests for AI-Assisted Indoor Map Builder."""

import unittest
from unittest.mock import patch

import cv2
import numpy as np

from app import create_app
from services.map_builder_service import (
    analyze_floor_plan_image,
    renumber_room_for_level,
)


class MapBuilderTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app({"TESTING": True, "WTF_CSRF_ENABLED": False})
        self.client = self.app.test_client()

    def _make_sample_floor_png(self) -> bytes:
        canvas = np.full((620, 1000, 3), 255, dtype=np.uint8)
        # Outer building wall
        cv2.rectangle(canvas, (40, 40), (960, 580), (0, 0, 0), 4)
        # Three distinct rectangular rooms
        cv2.rectangle(canvas, (80, 80), (300, 260), (0, 0, 0), 3)
        cv2.rectangle(canvas, (350, 80), (620, 260), (0, 0, 0), 3)
        cv2.rectangle(canvas, (680, 80), (920, 260), (0, 0, 0), 3)
        # Wide corridor band
        cv2.rectangle(canvas, (80, 310), (920, 390), (0, 0, 0), 2)
        ok, buf = cv2.imencode(".png", canvas)
        assert ok
        return buf.tobytes()

    def test_analyze_png_extracts_unverified_candidates(self):
        png = self._make_sample_floor_png()
        res = analyze_floor_plan_image(png, filename="floor1.png")
        self.assertTrue(res["ok"])
        self.assertGreaterEqual(len(res["candidates"]), 3)
        for c in res["candidates"]:
            self.assertFalse(c["verified"])
            self.assertGreaterEqual(c["width"], 40.0)
            self.assertGreaterEqual(c["height"], 40.0)
            if not c["ocr_detected"]:
                self.assertEqual(c["suggested_name"], "")
                self.assertTrue(c["needs_label"])
                self.assertEqual(c["source"], "opencv_contour_only")
            self.assertNotIn("Room Candidate", c.get("suggested_name", ""))
        for cor in res["corridors"]:
            self.assertFalse(cor["verified"])
            self.assertEqual(cor["suggested_name"], "")
            self.assertFalse(cor["ocr_detected"])

    def test_approve_requires_verified_and_blocks_generic_and_duplicate_codes(self):
        from unittest.mock import MagicMock

        fake_sb = MagicMock()
        def _table(name):
            t = MagicMock()
            if name == "floors":
                t.select.return_value.eq.return_value.eq.return_value.limit.return_value.execute.return_value.data = [
                    {"id": 8, "building_id": 3, "block_id": 1}
                ]
            elif name == "rooms":
                t.select.return_value.eq.return_value.eq.return_value.execute.return_value.data = [
                    {"name": "Classroom 8102", "code": "8102", "block_id": 1}
                ]
                t.insert.return_value.execute.return_value.data = [{"id": 99}]
            elif name == "navigation_nodes":
                t.insert.return_value.execute.return_value.data = [{"id": 501}]
            return t
        fake_sb.table.side_effect = _table

        with self.client.session_transaction() as sess:
            sess["user_id"] = "admin-uuid-test"
            sess["user_role"] = "admin"

        with patch("routes.helpers.get_live_current_user", return_value={"id": "admin-uuid-test", "role": "admin"}), \
             patch("routes.admin.get_supabase_admin", return_value=fake_sb):
            # 1. Missing verified=True must fail
            r1 = self.client.post("/api/admin/map-builder/approve-candidates", json={
                "building_id": 3, "floor_id": 8,
                "candidates": [{"code": "8101", "name": "Classroom 8101", "room_type": "room", "svg_x": 10, "svg_y": 10, "width": 100, "height": 80}],
            })
            self.assertEqual(r1.status_code, 400)
            self.assertIn("visual confirmation", r1.get_json()["error"].lower())

            # 2. Generic contour label must fail
            r2 = self.client.post("/api/admin/map-builder/approve-candidates", json={
                "building_id": 3, "floor_id": 8, "verified": True,
                "candidates": [{"code": "", "name": "Room Candidate 1", "room_type": "room", "svg_x": 10, "svg_y": 10, "width": 100, "height": 80}],
            })
            self.assertEqual(r2.status_code, 400)
            self.assertIn("generic label", r2.get_json()["error"].lower())

            # 3. Duplicate room number (code) must fail
            r3 = self.client.post("/api/admin/map-builder/approve-candidates", json={
                "building_id": 3, "floor_id": 8, "verified": True,
                "candidates": [{"code": "8102", "name": "Different Name", "room_type": "room", "svg_x": 10, "svg_y": 10, "width": 100, "height": 80}],
            })
            self.assertEqual(r3.status_code, 400)
            self.assertIn("duplicate room number", r3.get_json()["error"].lower())

            # 4. Duplicate room number inside same batch must fail
            r4 = self.client.post("/api/admin/map-builder/approve-candidates", json={
                "building_id": 3, "floor_id": 8, "verified": True,
                "candidates": [
                    {"code": "8101", "name": "Classroom 8101", "room_type": "room", "svg_x": 10, "svg_y": 10, "width": 100, "height": 80},
                    {"code": "8101", "name": "Lab X", "room_type": "lab", "svg_x": 150, "svg_y": 10, "width": 100, "height": 80},
                ],
            })
            self.assertEqual(r4.status_code, 400)
            self.assertIn("duplicate room number", r4.get_json()["error"].lower())

            # 5. Clean verified batch saves all requested room types
            r5 = self.client.post("/api/admin/map-builder/approve-candidates", json={
                "building_id": 3, "floor_id": 8, "verified": True,
                "candidates": [
                    {"code": "8101", "name": "Classroom 8101", "room_type": "room", "svg_x": 10, "svg_y": 10, "width": 100, "height": 80},
                    {"code": "LAB-A", "name": "Lab A", "room_type": "lab", "svg_x": 130, "svg_y": 10, "width": 120, "height": 80},
                    {"code": "", "name": "Central Corridor", "room_type": "facility", "is_corridor": True, "svg_x": 10, "svg_y": 120, "width": 300, "height": 50},
                ],
            })
            self.assertEqual(r5.status_code, 201, msg=str(r5.get_json()))
            self.assertEqual(r5.get_json()["created_rooms"], 3)
            self.assertEqual(r5.get_json()["created_nodes"], 3)

    def test_analyze_pdf_returns_honest_export_guidance(self):
        res = analyze_floor_plan_image(b"%PDF-1.4 fake", filename="plan.pdf")
        self.assertFalse(res["ok"])
        self.assertTrue(res.get("requires_png_export"))

    def test_renumber_room_for_level(self):
        self.assertEqual(renumber_room_for_level("Classroom 8102", 1, 2), "Classroom 8202")
        self.assertEqual(renumber_room_for_level("8110", 1, 3), "8310")
        self.assertEqual(renumber_room_for_level("Lab A", 1, 4), "Lab A")

    def test_map_builder_endpoints_require_admin(self):
        self.assertIn(self.client.post("/api/admin/map-builder/analyze").status_code, (401, 403))
        self.assertIn(self.client.post("/api/admin/map-builder/approve-candidates", json={}).status_code, (401, 403))
        self.assertIn(self.client.post("/api/admin/map-builder/template-preview", json={}).status_code, (401, 403))
        self.assertIn(self.client.post("/api/admin/map-builder/template-apply", json={}).status_code, (401, 403))
        self.assertIn(self.client.get("/api/admin/map-builder/progress/3").status_code, (401, 403))
        self.assertIn(self.client.get("/api/admin/audit/3").status_code, (401, 403))

    def test_upload_map_requires_confirm_before_replacing(self):
        from unittest.mock import MagicMock

        fake_sb = MagicMock()
        fake_sb.table.return_value.select.return_value.eq.return_value.limit.return_value.execute.return_value.data = [
            {"id": 7, "building_id": 3, "label": "Ground Floor", "map_image_path": "https://cdn/old.svg", "scale_meters_per_unit": 0.08, "map_width": 1000, "map_height": 620}
        ]
        with self.client.session_transaction() as sess:
            sess["user_id"] = "admin-uuid-test"
            sess["user_role"] = "admin"
        with patch("routes.helpers.get_live_current_user", return_value={"id": "admin-uuid-test", "role": "admin"}), \
             patch("routes.admin.get_supabase_admin", return_value=fake_sb):
            r = self.client.post("/api/admin/floors/7/upload-map", data={})
            self.assertEqual(r.status_code, 409)
            body = r.get_json()
            self.assertTrue(body.get("requires_confirm"))
            self.assertEqual(body.get("current_map_path"), "https://cdn/old.svg")

    def test_edit_building_preserves_coords_and_handles_indexing_errors(self):
        from unittest.mock import MagicMock

        row = {
            "id": 3, "name": "KARE", "code": "KALASALINGAM-A", "organization": "KARE",
            "address": "Krishnankoil", "city": "Krishnankoil", "district": "", "state": "Tamil Nadu",
            "country": "India", "postal_code": "", "category": "Colleges and Universities",
            "description": "Draft", "accessibility_notes": "", "latitude": 9.5743, "longitude": 77.6761,
            "outdoor_radius_m": 250.0, "is_demo": 0, "status": "draft",
        }
        fake_sb = MagicMock()
        def _table(name):
            t = MagicMock()
            t.select.return_value.eq.return_value.limit.return_value.execute.return_value.data = [row]
            t.update.return_value.eq.return_value.execute.return_value.data = [{**row, "accessibility_notes": "Ramp pending"}]
            return t
        fake_sb.table.side_effect = _table

        with self.client.session_transaction() as sess:
            sess["user_id"] = "admin-uuid-test"
            sess["user_role"] = "admin"
        with patch("routes.helpers.get_live_current_user", return_value={"id": "admin-uuid-test", "role": "admin"}), \
             patch("routes.admin.get_supabase_admin", return_value=fake_sb), \
             patch("routes.admin.validate_building_graph", return_value={"healthy": False, "warnings": []}), \
             patch("routes.admin.ensure_location_and_category_registered", side_effect=RuntimeError("transient")):
            # Blank name -> 400
            r_bad = self.client.put("/api/admin/buildings/3", json={"name": "  ", "code": "KALASALINGAM-A"})
            self.assertEqual(r_bad.status_code, 400)
            # Valid save with blank lat/lon & indexing failure -> still 200 and returns saved building!
            r_ok = self.client.put("/api/admin/buildings/3", json={
                "name": "KARE", "code": "KALASALINGAM-A", "latitude": "", "longitude": "",
                "accessibility_notes": "Ramp pending", "status": "draft",
            })
            self.assertEqual(r_ok.status_code, 200)
            body = r_ok.get_json()
            self.assertTrue(body["ok"])
            self.assertEqual(body["building"]["latitude"], 9.5743)
            self.assertEqual(body["building"]["longitude"], 77.6761)

    def test_quality_audit_flags_unverified_staircase_and_missing_map(self):
        from services.map_builder_service import build_building_quality_audit

        fake_floors = [
            {"id": 6, "floor_number": 0, "label": "Ground floor", "block_id": 2, "block_name": "CSE101", "map_image_path": None, "calibration_json": "{}"},
            {"id": 7, "floor_number": 0, "label": "Ground Floor", "block_id": 1, "block_name": "CSE Block", "map_image_path": "https://cdn/l0.svg", "calibration_json": '{"geometry_verified": false}'},
            {"id": 8, "floor_number": 1, "label": "First Floor", "block_id": 1, "block_name": "CSE Block", "map_image_path": "https://cdn/l1.svg", "calibration_json": '{"geometry_verified": false}'},
        ]
        fake_rooms = [
            {"id": 34, "floor_id": 7, "block_id": 1, "node_id": 63, "name": "Seminar Hall", "code": "SEM-0", "description": "Draft schematic placement"},
            {"id": 40, "floor_id": 8, "block_id": 1, "node_id": 72, "name": "Lab A", "code": "LAB-A1", "description": "Verified room"},
        ]
        fake_nodes = [
            {"id": 63, "floor_id": 7, "label": "Seminar", "node_type": "room"},
            {"id": 72, "floor_id": 8, "label": "Lab A", "node_type": "room"},
            {"id": 99, "floor_id": 8, "label": "Orphan", "node_type": "corridor"},
        ]
        fake_edges = [
            {"id": 128, "from_node_id": 63, "to_node_id": 72, "edge_type": "stairs", "is_accessible": 0, "is_blocked": 0, "distance_m": 5.0},
        ]
        with patch("services.map_builder_service.get_building", return_value={"id": 3, "name": "KARE", "status": "draft"}), \
             patch("services.map_builder_service.list_floors", return_value=fake_floors), \
             patch("services.map_builder_service.list_rooms", return_value=fake_rooms), \
             patch("services.map_builder_service.get_building_graph", return_value=(fake_nodes, fake_edges)), \
             patch("services.map_builder_service.list_landmarks", return_value=[]):
            res = build_building_quality_audit(3)
            self.assertTrue(res["ok"])
            s = res["summary"]
            self.assertEqual(s["verified_rooms"], 1)
            self.assertEqual(s["unverified_rooms"], 1)
            self.assertEqual(s["disconnected_nodes"], 1)
            self.assertEqual(s["maps_uploaded"], 2)
            self.assertEqual(s["missing_maps_count"], 1)
            self.assertEqual(s["staircase_edges"], 1)
            self.assertEqual(s["step_free_cross_edges"], 0)
            self.assertFalse(s["step_free_route_available"])
            self.assertFalse(s["ready_to_publish"])
            self.assertEqual(res["issues"]["missing_maps"][0]["id"], 6)


if __name__ == "__main__":
    unittest.main()
