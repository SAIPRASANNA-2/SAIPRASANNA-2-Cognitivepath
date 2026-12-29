"""Unit tests for CognitivePath Universal AI Navigation Engine."""

import unittest
from unittest.mock import patch

from app import create_app
from services.universal_nav_service import (
    parse_voice_intent,
    plan_combined_journey,
    resolve_universal_destination,
)


class UniversalNavEngineTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app({"TESTING": True, "WTF_CSRF_ENABLED": False})
        self.client = self.app.test_client()

    def test_parse_voice_intent_english_and_multilingual(self):
        i1 = parse_voice_intent("Take me to classroom 8302", lang="en-IN")
        self.assertEqual(i1["intent_type"], "indoor_room")
        self.assertEqual(i1["room_token"], "8302")

        i2 = parse_voice_intent("Find the nearest hospital avoiding stairs", lang="en")
        self.assertEqual(i2["intent_type"], "nearby_category")
        self.assertEqual(i2["category"], "Hospitals and Clinics")
        self.assertTrue(i2["preferences"]["avoid_stairs"])
        self.assertTrue(i2["preferences"]["accessible_only"])

        i3 = parse_voice_intent("సమీపంలోని ఆసుపత్రి", lang="te-IN")
        self.assertEqual(i3["category"], "Hospitals and Clinics")
        self.assertTrue(i3["is_nearby_request"])

        i4 = parse_voice_intent("नज़दीकी अस्पताल", lang="hi-IN")
        self.assertEqual(i4["category"], "Hospitals and Clinics")
        self.assertTrue(i4["is_nearby_request"])

        i5 = parse_voice_intent("அருகிலுள்ள மருத்துவமனை", lang="ta-IN")
        self.assertEqual(i5["category"], "Hospitals and Clinics")
        self.assertTrue(i5["is_nearby_request"])

    def test_parse_voice_intent_direct_coordinates(self):
        ic = parse_voice_intent("9.5743, 77.6761")
        self.assertEqual(ic["intent_type"], "coordinates")
        self.assertEqual(ic["coordinates"], {"lat": 9.5743, "lon": 77.6761})

        res = resolve_universal_destination("9.5743, 77.6761", lat=9.5750, lon=77.6761)
        self.assertTrue(res["ok"])
        self.assertEqual(res["results"][0]["kind"], "coordinates")
        self.assertIsNotNone(res["results"][0]["distance_m"])

    def test_indoor_priority_and_draft_isolation(self):
        pub_bldg = {
            "id": 10, "name": "City Campus", "code": "CC", "status": "active",
            "latitude": 12.9, "longitude": 77.6, "is_ready_for_navigation": True,
        }
        pub_room = {
            "id": 99, "building_id": 10, "block_id": 2, "block_name": "North Wing",
            "floor_id": 5, "floor_label": "Third Floor", "node_id": 42,
            "name": "Classroom 8302", "code": "8302", "is_accessible": 1,
        }
        fake_geo = {"results": [{"name": "Road 8302", "lat": 12.91, "lon": 77.61, "is_registered": False}]}
        with patch("services.universal_nav_service.list_buildings", return_value=[pub_bldg]) as mock_lb, \
             patch("services.universal_nav_service.list_rooms", return_value=[pub_room]), \
             patch("services.universal_nav_service.list_landmarks", return_value=[]), \
             patch("services.universal_nav_service.search_destinations_near", return_value=fake_geo):
            res = resolve_universal_destination("Take me to classroom 8302", include_draft=False)
            self.assertFalse(mock_lb.call_args.kwargs["include_draft"])
            self.assertEqual(res["results"][0]["kind"], "indoor_room")
            self.assertEqual(res["results"][0]["node_id"], 42)
            self.assertEqual(res["results"][1]["kind"], "outdoor_place")

    def test_combined_journey_honest_staircase_only_accessibility(self):
        bldg = {"id": 3, "name": "University Block", "status": "draft", "latitude": 9.5743, "longitude": 77.6761}
        val_stair_only = {
            "healthy": True, "floor_count": 7, "cross_floor_edges": 18,
            "accessible_cross_floor_edges": 0, "warnings": [],
        }
        fake_out = {"ok": True, "routes": [{"distance_m": 240.0}]}
        with patch("models.building.get_building", return_value=bldg), \
             patch("services.universal_nav_service.list_floors", return_value=[{"id": i} for i in range(7)]), \
             patch("services.universal_nav_service.validate_building_graph", return_value=val_stair_only), \
             patch("services.universal_nav_service.calculate_outdoor_route", return_value=fake_out):
            # Non-admin must NOT enter draft indoor map
            res_user = plan_combined_journey(building_id=3, user_lat=9.57, user_lon=77.67, is_admin=False)
            self.assertEqual(res_user["transition_state"], "outdoor_only_indoor_unavailable")
            self.assertFalse(res_user["indoor_plan"]["available"])

            # Admin gets combined journey BUT NEVER falsely marked step-free accessible
            res_adm = plan_combined_journey(building_id=3, user_lat=9.57, user_lon=77.67, accessible_only=True, is_admin=True)
            self.assertEqual(res_adm["transition_state"], "outdoor_and_indoor_ready")
            self.assertFalse(res_adm["accessibility_verified"])
            self.assertIn("Staircase-only", res_adm["accessibility_note"])

    def test_universal_api_endpoints(self):
        r1 = self.client.post("/api/universal/parse-intent", json={"query": "nearest pharmacy"})
        self.assertEqual(r1.status_code, 200)
        self.assertEqual(r1.get_json()["intent"]["category"], "Pharmacies")

        r2 = self.client.post("/api/universal/resolve", json={"query": "9.5743, 77.6761"})
        self.assertEqual(r2.status_code, 200)
        self.assertEqual(r2.get_json()["results"][0]["kind"], "coordinates")

        r3 = self.client.post("/api/universal/plan-journey", json={"dest_lat": 9.5743, "dest_lon": 77.6761})
        self.assertEqual(r3.status_code, 200)
        self.assertIn("transition_state", r3.get_json())


if __name__ == "__main__":
    unittest.main()
