"""Tests for Universal India-Wide Starting Location & Destination Search on Dashboard."""

import unittest
from unittest.mock import patch

from app import create_app


class DashboardPickerTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app({"TESTING": True, "WTF_CSRF_ENABLED": False})
        self.client = self.app.test_client()

    def test_dashboard_renders_universal_search_for_start_and_dest(self):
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
            'id="dash-mode-outdoor"',
            'id="dash-mode-indoor"',
            'id="start-outdoor-pane"',
            'id="start-indoor-pane"',
            'id="start-universal-search"',
            'id="start-use-gps-btn"',
            'id="indoor-auto-detect-btn"',
            'id="indoor-qr-verify-btn"',
            'id="start-in-building"',
            'id="start-block"',
            'id="start-floor"',
            'id="start-location"',
            'id="dest-outdoor-pane"',
            'id="dest-indoor-pane"',
            'id="dest-universal-search"',
            'id="dest-browse-btn"',
            'id="dest-in-building"',
            'id="dest-block"',
            'id="dest-floor"',
            'id="dest-location"',
            'id="location-picker-modal"',
            'id="dash-accessible"',
            'id="plan-route-btn" class="btn btn-primary" type="button" disabled',
            'Explore Buildings Map →',
            'Explore Outdoor Navigation →',
            'href="/navigation?mode=outdoor"',
        ):
            self.assertIn(marker, html, f"Missing expected dashboard element: {marker}")

    def test_outdoor_nav_and_buildings_links_for_user_and_admin(self):
        for role in ("user", "admin"):
            with self.client.session_transaction() as sess:
                sess["user_id"] = f"u-{role}"
                sess["user_role"] = role
                sess["user_name"] = f"Test {role.title()}"

            with patch("app.get_live_current_user", return_value={
                "id": f"u-{role}", "full_name": f"Test {role.title()}", "role": role,
                "preferred_accessible_route": 0, "voice_enabled": 1, "high_contrast": 0,
            }), patch("app.get_setting", return_value="0"), \
                 patch("app.get_cv_capabilities", return_value={}):
                dash = self.client.get("/dashboard")
                self.assertEqual(dash.status_code, 200)
                html = dash.get_data(as_text=True)
                self.assertIn('href="/buildings"', html)
                self.assertIn("Explore Buildings Map →", html)
                self.assertIn('href="/navigation?mode=outdoor"', html)
                self.assertIn("Explore Outdoor Navigation →", html)
                # Verify both Outdoor and Indoor panes include the matching links
                self.assertEqual(html.count("Explore Buildings Map →"), 2)
                self.assertEqual(html.count("Explore Outdoor Navigation →"), 2)

                nav_out = self.client.get("/navigation?mode=outdoor")
                self.assertEqual(nav_out.status_code, 200)
                bldg_pg = self.client.get("/buildings")
                self.assertEqual(bldg_pg.status_code, 200)

    def test_geo_destination_search_case_a_vs_case_c_honesty(self):
        fake_buildings = [
            {
                "id": 10, "name": "Ready Hospital", "code": "RH", "category": "Hospital",
                "address": "Main Rd", "city": "Chennai", "state": "Tamil Nadu", "country": "India",
                "latitude": 13.08, "longitude": 80.27, "status": "active", "is_ready_for_navigation": True,
            },
            {
                "id": 11, "name": "Pending Hospital", "code": "PH", "category": "Hospital",
                "address": "2nd Rd", "city": "Chennai", "state": "Tamil Nadu", "country": "India",
                "latitude": 13.09, "longitude": 80.28, "status": "active", "is_ready_for_navigation": False,
            },
        ]
        with patch("models.building.list_buildings", return_value=fake_buildings), \
             patch("services.geo_service._external_enabled", return_value=False):
            resp = self.client.get("/api/geo/destination-search?q=Hospital&country=in")
            self.assertEqual(resp.status_code, 200)
            results = {r["name"]: r for r in resp.get_json()["results"]}
            self.assertTrue(results["Ready Hospital"]["indoor_navigation_available"])
            self.assertFalse(results["Pending Hospital"]["indoor_navigation_available"])
            self.assertIn("pending", results["Pending Hospital"]["badge_status"].lower())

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
            r1 = self.client.get("/api/destinations/search")
            self.assertEqual(r1.status_code, 200)
            self.assertEqual([r["name"] for r in r1.get_json()["rooms"]], ["Lab A"])
            r2 = self.client.get("/api/destinations/search?include_circulation=1")
            self.assertEqual(sorted(r["name"] for r in r2.get_json()["rooms"]), ["Lab A", "Staircase Left"])
            self.assertEqual(self.client.get("/api/destinations/search?building_id=20").status_code, 404)


if __name__ == "__main__":
    unittest.main()
