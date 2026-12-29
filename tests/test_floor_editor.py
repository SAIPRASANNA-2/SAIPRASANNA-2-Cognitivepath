"""Unit tests for Interactive Visual Floor Plan Editor validation, wall-crossing guard, and auth."""

import unittest

import cv2
import numpy as np

from app import create_app
from services.map_builder_service import (
    analyze_floor_plan_image,
    segment_intersects_rect_interior,
    validate_floor_editor_state,
)


class FloorEditorTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app({"TESTING": True, "WTF_CSRF_ENABLED": False})
        self.client = self.app.test_client()

    def test_segment_wall_crossing_geometry(self):
        # Cuts straight through room (200, 100, 200x150)
        self.assertTrue(segment_intersects_rect_interior(100, 175, 500, 175, 200, 100, 200, 150))
        # Parallel corridor cleanly below the room
        self.assertFalse(segment_intersects_rect_interior(100, 300, 500, 300, 200, 100, 200, 150))
        # Glides along the outer wall edge (allowed due to inset margin)
        self.assertFalse(segment_intersects_rect_interior(100, 100, 500, 100, 200, 100, 200, 150))

    def test_valid_floor_state_passes(self):
        nodes = [
            {"id": "tmp-n1", "floor_id": 8, "label": "Corridor West", "node_type": "corridor", "svg_x": 150, "svg_y": 320},
            {"id": "tmp-n2", "floor_id": 8, "label": "Corridor East", "node_type": "corridor", "svg_x": 550, "svg_y": 320},
            {"id": "tmp-n3", "floor_id": 8, "label": "Classroom 8102 Door", "node_type": "room", "svg_x": 300, "svg_y": 240},
        ]
        rooms = [
            {"id": "tmp-r1", "name": "Classroom 8102", "room_type": "room", "svg_x": 200, "svg_y": 100, "width": 200, "height": 150, "node_id": "tmp-n3"},
        ]
        edges = [
            {"id": "tmp-e1", "from_node_id": "tmp-n1", "to_node_id": "tmp-n2", "distance_m": 32.0, "edge_type": "corridor"},
            {"id": "tmp-e2", "from_node_id": "tmp-n3", "to_node_id": "tmp-n1", "distance_m": 13.6, "edge_type": "corridor"},
        ]
        landmarks = [
            {"id": "tmp-l1", "name": "L1 West QR", "landmark_type": "qr", "qr_code_value": "COGNITIVEPATH|KARE|F1|WEST", "svg_x": 150, "svg_y": 320, "node_id": "tmp-n1"},
        ]
        res = validate_floor_editor_state(8, 3, rooms, nodes, edges, landmarks, map_width=1000, map_height=620)
        self.assertTrue(res["valid"], msg=str(res["errors"]))
        self.assertEqual(res["errors"], [])
        self.assertEqual(res["warnings"], [])

    def test_corridor_edge_through_unrelated_room_blocked(self):
        nodes = [
            {"id": "1", "floor_id": 8, "label": "West", "node_type": "corridor", "svg_x": 100, "svg_y": 180},
            {"id": "2", "floor_id": 8, "label": "East", "node_type": "corridor", "svg_x": 600, "svg_y": 180},
        ]
        rooms = [
            {"id": "10", "name": "Lab A", "room_type": "lab", "svg_x": 250, "svg_y": 100, "width": 200, "height": 160, "node_id": ""},
        ]
        edges = [
            {"id": "100", "from_node_id": "1", "to_node_id": "2", "distance_m": 40.0, "edge_type": "corridor"},
        ]
        res = validate_floor_editor_state(8, 3, rooms, nodes, edges, [], map_width=1000, map_height=620)
        self.assertFalse(res["valid"])
        self.assertEqual(len(res["wall_crossing_edges"]), 1)
        self.assertIn("Lab A", res["wall_crossing_edges"][0]["room_name"])

    def test_corridor_facility_zone_allows_walkway(self):
        nodes = [
            {"id": "1", "floor_id": 8, "label": "West", "node_type": "corridor", "svg_x": 100, "svg_y": 320},
            {"id": "2", "floor_id": 8, "label": "East", "node_type": "corridor", "svg_x": 800, "svg_y": 320},
        ]
        rooms = [
            {"id": "10", "name": "Central Corridor", "room_type": "facility", "keywords": "corridor walkway", "svg_x": 150, "svg_y": 280, "width": 600, "height": 80, "node_id": ""},
        ]
        edges = [
            {"id": "100", "from_node_id": "1", "to_node_id": "2", "distance_m": 56.0, "edge_type": "corridor"},
        ]
        res = validate_floor_editor_state(8, 3, rooms, nodes, edges, [], map_width=1000, map_height=620)
        self.assertTrue(res["valid"], msg=str(res["errors"]))

    def test_duplicates_disconnected_and_cross_floor_rules(self):
        nodes = [
            {"id": "1", "floor_id": 8, "label": "Stairs L1", "node_type": "stairs", "svg_x": 100, "svg_y": 300},
            {"id": "2", "floor_id": 8, "label": "Isolated Node", "node_type": "corridor", "svg_x": 500, "svg_y": 300},
        ]
        ext_nodes = {
            "99": {"id": 99, "floor_id": 9, "label": "Stairs L2", "node_type": "stairs", "svg_x": 100, "svg_y": 300},
        }
        rooms = [
            {"id": "1", "name": "Lab A", "code": "8101", "room_type": "lab", "svg_x": 50, "svg_y": 50, "width": 120, "height": 90, "node_id": "1"},
            {"id": "2", "name": "lab a", "code": "8101", "room_type": "lab", "svg_x": 200, "svg_y": 50, "width": 120, "height": 90, "node_id": "1"},
            {"id": "3", "name": "OutOfBounds", "room_type": "room", "svg_x": 950, "svg_y": 50, "width": 120, "height": 90, "node_id": "1"},
        ]
        edges = [
            {"id": "e1", "from_node_id": "1", "to_node_id": "99", "distance_m": 4.5, "edge_type": "corridor"},
        ]
        lms = [
            {"id": "l1", "name": "QR Dup", "landmark_type": "qr", "qr_code_value": "DUP-QR-1", "svg_x": 100, "svg_y": 300, "node_id": "1"},
        ]
        res = validate_floor_editor_state(
            8, 3, rooms, nodes, edges, lms,
            map_width=1000, map_height=620,
            external_nodes=ext_nodes,
            external_qr_values={"dup-qr-1": (77, "Existing QR")},
        )
        self.assertFalse(res["valid"])
        joined = " | ".join(res["errors"])
        self.assertIn("Duplicate room name", joined)
        self.assertIn("Duplicate room number", joined)
        self.assertIn("outside floor bounds", joined)
        self.assertIn("must use type 'stairs' or 'lift'", joined)
        self.assertIn("already used by landmark", joined)
        self.assertIn("2", res["disconnected_node_ids"])

    def test_valid_cross_floor_stairs_and_lift_links(self):
        nodes = [
            {"id": "1", "floor_id": 8, "label": "Left Stair", "node_type": "stairs", "svg_x": 100, "svg_y": 300},
            {"id": "2", "floor_id": 8, "label": "Main Lift", "node_type": "lift", "svg_x": 300, "svg_y": 300},
        ]
        ext_nodes = {
            "21": {"id": 21, "floor_id": 9, "label": "Left Stair L2", "node_type": "stairs", "svg_x": 100, "svg_y": 300},
            "22": {"id": 22, "floor_id": 9, "label": "Main Lift L2", "node_type": "lift", "svg_x": 300, "svg_y": 300},
        }
        edges = [
            {"id": "e1", "from_node_id": "1", "to_node_id": "21", "distance_m": 4.5, "edge_type": "stairs"},
            {"id": "e2", "from_node_id": "2", "to_node_id": "22", "distance_m": 4.5, "edge_type": "lift"},
        ]
        res = validate_floor_editor_state(8, 3, [], nodes, edges, [], external_nodes=ext_nodes)
        self.assertTrue(res["valid"], msg=str(res["errors"]))
        self.assertEqual(res["disconnected_node_ids"], [])

    def test_real_png_jpg_webp_floor_plan_decoding(self):
        canvas = np.full((720, 1280, 3), 255, dtype=np.uint8)
        cv2.rectangle(canvas, (60, 60), (1220, 660), (0, 0, 0), 4)
        cv2.rectangle(canvas, (100, 100), (420, 300), (0, 0, 0), 3)
        cv2.rectangle(canvas, (460, 100), (800, 300), (0, 0, 0), 3)
        cv2.rectangle(canvas, (840, 100), (1180, 300), (0, 0, 0), 3)
        for ext in (".png", ".jpg", ".webp"):
            ok, buf = cv2.imencode(ext, canvas)
            self.assertTrue(ok, msg=f"Failed encoding {ext}")
            res = analyze_floor_plan_image(buf.tobytes(), filename=f"real_plan{ext}", map_width=1200, map_height=675)
            self.assertTrue(res["ok"], msg=f"Failed decoding {ext}: {res}")
            self.assertEqual(res["image_size"], {"width": 1280, "height": 720})
            self.assertEqual(res["target_canvas"], {"width": 1200, "height": 675})

    def test_floor_editor_endpoints_require_admin(self):
        self.assertIn(self.client.post("/api/admin/floor-editor/validate", json={}).status_code, (401, 403))
        self.assertIn(self.client.post("/api/admin/floor-editor/save", json={}).status_code, (401, 403))


if __name__ == "__main__":
    unittest.main()
