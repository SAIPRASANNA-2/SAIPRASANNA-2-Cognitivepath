"""Tests for Dashboard symmetric Starting Location & Destination Browse/Search UI and destination search API."""

import unittest
from unittest.mock import patch

from app import create_app


class DashboardPickerTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app({"TESTING": True, "WTF_CSRF_ENABLED": False})
        self.client = self.app.test_client()

    def test_dashboard_renders_symmetric_start_and_dest_pickers(self):
        with self.client.session_transaction() as sess:
            sess["user_id"] = "u-1"
            sess["user_role"] = "user"
            sess["user_name"] = "Alice Tester"

        with patch("app.get_live_current_user", return_value={
            "id": "u-1", "full_name": "Alice Tester", "role": "user", "preferred_accessible_route": 1,
        }), patch("app.get_setting", return_value="0"), \
             patch("app.get_cv_capabilities", return_value={}):
            resp = self.client.get("/dashboard")
            self.assertEqual(resp.status_code, 200)
            html = resp.get_data(as_text=True)

        for marker in (
            'id="start-browse-btn"',
            'id="start-building"',
            'id="start-block-wrap"',
            'id="start-block"',
            'id="start-floor"',
            'id="start-location"',
            'id="dest-browse-btn"',
            'id="dest-building"',
            'id="dest-block-wrap"',
            'id="dest-block"',
            'id="dest-floor"',
            'id="dest-location"',
            'id="dest-search"',
            'id="dest-location-summary"',
            'id="location-picker-modal"',
            'id="lp-search"',
            'id="lp-buildings"',
            'id="lp-blocks-wrap"',
            'id="lp-blocks"',
            'id="lp-floors"',
            'id="lp-items"',
            'id="dash-accessible"',
            'id="plan-route-btn" class="btn btn-primary" type="button" disabled',
        ):
            self.assertIn(marker, html, f"Missing expected dashboard element: {marker}")

    def test_destinations_search_visibility_and_circulation(self):
        sample_rooms = [
            {"id": 1, "building_id": 10, "building_name": "Campus A", "floor_id": 100, "floor_label": "First Floor", "block_name": "CSE Block", "node_id": 11, "name": "Lab A", "code": "8101", "room_type": "lab", "is_accessible": 1},
            {"id": 2, "building_id": 10, "building_name": "Campus A", "floor_id": 100, "floor_label": "First Floor", "block_name": "CSE Block", "node_id": 12, "name": "Staircase Left", "code": "", "room_type": "stairs", "is_accessible": 0},
            {"id": 3, "building_id": 20, "building_name": "Draft Hall", "floor_id": 200, "floor_label": "Ground Floor", "block_name": "", "node_id": 21, "name": "Secret Room", "code": "D1", "room_type": "room", "is_accessible": 1},
        ]
        sample_landmarks = [
            {"id": 5, "building_id": 10, "building_name": "Campus A", "floor_id": 100, "floor_label": "First Floor", "block_name": "CSE Block", "node_id": 13, "name": "Main Reception Desk", "sign_text": "RECEPTION", "landmark_type": "reception"},
            {"id": 6, "building_id": 20, "building_name": "Draft Hall", "floor_id": 200, "floor_label": "Ground Floor", "block_name": "", "node_id": 22, "name": "Draft Sign", "sign_text": "DRAFT", "landmark_type": "sign"},
        ]

        with patch("routes.buildings.is_current_user_admin", return_value=False), \
             patch("routes.buildings.list_buildings", return_value=[{"id": 10, "status": "active"}]), \
             patch("routes.buildings.get_building", side_effect=lambda bid: {"id": bid, "status": "active" if bid == 10 else "draft"}), \
             patch("routes.buildings.list_rooms", return_value=sample_rooms), \
             patch("routes.buildings.list_landmarks", return_value=sample_landmarks):

            # Non-admin omitted building_id excludes draft building 20 and excludes stairs when include_circulation=0
            r1 = self.client.get("/api/destinations/search")
            self.assertEqual(r1.status_code, 200)
            d1 = r1.get_json()
            self.assertEqual([r["name"] for r in d1["rooms"]], ["Lab A"])
            self.assertEqual([lm["name"] for lm in d1["landmarks"]], ["Main Reception Desk"])

            # Non-admin with include_circulation=1 gets stairs too (still excluding draft building)
            r2 = self.client.get("/api/destinations/search?include_circulation=1")
            self.assertEqual(r2.status_code, 200)
            self.assertEqual(sorted(r["name"] for r in r2.get_json()["rooms"]), ["Lab A", "Staircase Left"])

            # Non-admin requesting draft building directly gets 404
            r3 = self.client.get("/api/destinations/search?building_id=20")
            self.assertEqual(r3.status_code, 404)


if __name__ == "__main__":
    unittest.main()
