"""Unit tests for automatic indoor positioning (BLE, Wi-Fi WKNN, Wi-Fi RTT, confidence & live updates).

All tests use isolated in-memory graphs/mocks; live Supabase records are never modified.
"""

import json
import unittest
from unittest.mock import patch

from app import create_app
from services import indoor_positioning_service as ips


def _sample_multifloor_fixture():
    building = {"id": 99, "name": "Metro General Hospital", "code": "MGH", "is_demo": 0}
    floors = [
        {
            "id": 10,
            "building_id": 99,
            "floor_number": 0,
            "label": "Ground Floor",
            "scale_meters_per_unit": 0.08,
            "calibration_json": json.dumps({
                "ble_beacons": [
                    {"beacon_id": "ble-g-1", "label": "Main Lobby Beacon", "node_id": 101, "svg_x": 200, "svg_y": 300, "tx_power": -59},
                ],
                "wifi_fingerprints": [
                    {"fp_id": "fp-g1", "label": "Lobby", "node_id": 101, "svg_x": 200, "svg_y": 300, "aps": {"ap:1": -55, "ap:2": -72, "ap:3": -84}},
                ],
            }),
        },
        {
            "id": 13,
            "building_id": 99,
            "floor_number": 3,
            "label": "Third Floor",
            "scale_meters_per_unit": 0.08,
            "calibration_json": json.dumps({
                "ble_beacons": [
                    {"beacon_id": "ble-3-a", "label": "Room 305 West", "node_id": 305, "svg_x": 300, "svg_y": 300, "tx_power": -59},
                    {"beacon_id": "ble-3-b", "label": "3F Elevator Lobby", "node_id": 310, "svg_x": 500, "svg_y": 300, "tx_power": -59},
                ],
                "wifi_fingerprints": [
                    {"fp_id": "fp-3a", "label": "Room 305", "node_id": 305, "svg_x": 300, "svg_y": 300, "aps": {"ap:31": -52, "ap:32": -60, "ap:33": -68}},
                ],
                "wifi_rtt_aps": [
                    {"bssid": "rtt:3a", "label": "3F West AP", "svg_x": 280, "svg_y": 300},
                    {"bssid": "rtt:3b", "label": "3F Mid AP", "svg_x": 420, "svg_y": 300},
                    {"bssid": "rtt:3c", "label": "3F East AP", "svg_x": 560, "svg_y": 300},
                ],
            }),
        },
        {
            "id": 14,
            "building_id": 99,
            "floor_number": 4,
            "label": "Fourth Floor",
            "scale_meters_per_unit": 0.08,
            "calibration_json": json.dumps({
                "ble_beacons": [
                    {"beacon_id": "ble-4-a", "label": "Cardiology Wing", "node_id": 401, "svg_x": 400, "svg_y": 300, "tx_power": -59},
                    {"beacon_id": "ble-4-b", "label": "4F Elevator Lobby", "node_id": 410, "svg_x": 550, "svg_y": 300, "tx_power": -59},
                ],
            }),
        },
    ]
    nodes = [
        {"id": 101, "floor_id": 10, "floor_number": 0, "floor_label": "Ground Floor", "label": "Main Lobby", "svg_x": 200, "svg_y": 300},
        {"id": 305, "floor_id": 13, "floor_number": 3, "floor_label": "Third Floor", "label": "Room 305", "svg_x": 300, "svg_y": 300},
        {"id": 310, "floor_id": 13, "floor_number": 3, "floor_label": "Third Floor", "label": "3F Elevator", "svg_x": 500, "svg_y": 300},
        {"id": 401, "floor_id": 14, "floor_number": 4, "floor_label": "Fourth Floor", "label": "Cardiology", "svg_x": 400, "svg_y": 300},
        {"id": 410, "floor_id": 14, "floor_number": 4, "floor_label": "Fourth Floor", "label": "4F Elevator", "svg_x": 550, "svg_y": 300},
    ]
    return building, floors, nodes


class IndoorPositioningTests(unittest.TestCase):
    def setUp(self):
        self.building, self.floors, self.nodes = _sample_multifloor_fixture()

    def _run_resolve(self, **kwargs):
        gps_eval = {
            "matched_building": {"building_id": 99, "name": "Metro General Hospital", "distance_m": 15.0, "within_campus_radius": True},
            "nearby_buildings": [],
            "indoor_identified": False,
        }
        with patch.object(ips, "evaluate_outdoor_position", return_value=gps_eval), \
             patch.object(ips, "get_building", return_value=self.building), \
             patch.object(ips, "list_floors", return_value=self.floors), \
             patch.object(ips, "list_landmarks", return_value=[]), \
             patch.object(ips, "get_building_graph", return_value=(self.nodes, [])):
            return ips.resolve_indoor_position(**kwargs)

    def test_automatic_building_detection_never_fakes_floor(self):
        res = self._run_resolve(latitude=9.575, longitude=77.681, accuracy_m=20)
        self.assertTrue(res["ok"])
        self.assertFalse(res["indoor_identified"])
        self.assertFalse(res["auto_selected"])
        self.assertEqual(res["position_confidence"], "unavailable")
        self.assertEqual(res["building_id"], 99)
        self.assertTrue(res["has_ble_beacons_configured"])
        self.assertTrue(res["hardware_requirements"])

    def test_automatic_floor_and_centroid_estimation_via_ble(self):
        # Strong signals from Third Floor beacons + weak bleed-through from Ground Floor
        res = self._run_resolve(
            building_id=99,
            ble_beacons_obs=[
                {"beacon_id": "ble-3-a", "rssi": -58},
                {"beacon_id": "ble-3-b", "rssi": -68},
                {"beacon_id": "ble-g-1", "rssi": -92},
            ],
        )
        self.assertTrue(res["indoor_identified"])
        self.assertTrue(res["auto_selected"])
        self.assertEqual(res["floor_number"], 3)
        self.assertEqual(res["position_confidence"], "accurate")
        self.assertEqual(res["node_id"], 305)
        # Weighted centroid lies strictly between x=300 and x=500, closer to stronger beacon (300)
        self.assertGreater(res["estimated_x"], 300.0)
        self.assertLess(res["estimated_x"], 400.0)

    def test_weak_ble_signal_rejected_by_confidence_threshold(self):
        res = self._run_resolve(
            building_id=99,
            ble_beacons_obs=[{"beacon_id": "ble-g-1", "rssi": -95}],
        )
        self.assertFalse(res["indoor_identified"])
        self.assertFalse(res["auto_selected"])
        self.assertEqual(res["position_confidence"], "unavailable")
        self.assertIn("too low", res["message"].lower())

    def test_wifi_fingerprinting_wknn_selects_correct_floor(self):
        res = self._run_resolve(
            building_id=99,
            wifi_aps_obs=[
                {"bssid": "ap:31", "rssi": -53},
                {"bssid": "ap:32", "rssi": -61},
                {"bssid": "ap:33", "rssi": -67},
            ],
        )
        self.assertTrue(res["indoor_identified"])
        self.assertEqual(res["method"], "Wi-Fi Fingerprinting (WKNN)")
        self.assertEqual(res["floor_number"], 3)
        self.assertEqual(res["node_id"], 305)
        self.assertEqual(res["position_confidence"], "accurate")

    def test_wifi_rtt_range_triangulation(self):
        res = self._run_resolve(
            building_id=99,
            wifi_rtt_obs=[
                {"bssid": "rtt:3a", "distance_m": 2.0},
                {"bssid": "rtt:3b", "distance_m": 9.0},
                {"bssid": "rtt:3c", "distance_m": 18.0},
            ],
        )
        self.assertTrue(res["indoor_identified"])
        self.assertEqual(res["method"], "Wi-Fi RTT (802.11mc)")
        self.assertEqual(res["floor_number"], 3)
        self.assertEqual(res["position_confidence"], "accurate")
        self.assertEqual(res["node_id"], 305)

    def test_continuous_update_detects_floor_change_and_deviation(self):
        app = create_app({"TESTING": True, "WTF_CSRF_ENABLED": False})
        client = app.test_client()
        gps_eval = {"matched_building": None, "nearby_buildings": [], "indoor_identified": False}

        with patch.object(ips, "evaluate_outdoor_position", return_value=gps_eval), \
             patch.object(ips, "get_building", return_value=self.building), \
             patch.object(ips, "list_floors", return_value=self.floors), \
             patch.object(ips, "list_landmarks", return_value=[]), \
             patch.object(ips, "get_building_graph", return_value=(self.nodes, [])):
            # User moved from 3rd Floor (id=13) to 4th Floor Cardiology (id=14, node=401)
            # Active route only expected [305, 310, 410] -> node 401 is off-route AND floor changed!
            resp = client.post("/api/locations/indoor-position/update", json={
                "building_id": 99,
                "previous_floor_id": 13,
                "active_route_node_ids": [305, 310, 410],
                "ble_beacons": [
                    {"beacon_id": "ble-4-a", "rssi": -57},
                    {"beacon_id": "ble-4-b", "rssi": -69},
                ],
            })
            self.assertEqual(resp.status_code, 200)
            d = resp.get_json()
            self.assertTrue(d["indoor_identified"])
            self.assertTrue(d["floor_changed"])
            self.assertTrue(d["off_route"])
            self.assertEqual(d["floor_number"], 4)
            self.assertEqual(d["node_id"], 401)

    def test_rssi_to_distance_monotonic(self):
        d_near = ips.rssi_to_distance_m(-52, -59)
        d_mid = ips.rssi_to_distance_m(-68, -59)
        d_far = ips.rssi_to_distance_m(-86, -59)
        self.assertLess(d_near, d_mid)
        self.assertLess(d_mid, d_far)

    def test_failure_reason_no_buildings_registered(self):
        gps_eval = {"matched_building": None, "nearby_buildings": [], "indoor_identified": False}
        with patch.object(ips, "evaluate_outdoor_position", return_value=gps_eval), \
             patch("models.building.list_buildings", return_value=[]), \
             patch("services.geo_service.reverse_geocode", return_value={"ok": True, "village": "Krishnankoil", "district": "Virudhunagar", "state": "Tamil Nadu"}):
            res = ips.resolve_indoor_position(latitude=9.575, longitude=77.681, accuracy_m=18)
            self.assertFalse(res["indoor_identified"])
            self.assertEqual(res["failure_reason"], "no_buildings_registered")
            self.assertEqual(res["registered_building_count"], 0)
            self.assertIn("Krishnankoil", res["place_label"])
            self.assertIn("0 live buildings", res["message"])

    def test_failure_reason_outside_radius_reports_nearest_building(self):
        nearest = {"building_id": 5, "name": "City Hospital", "distance_m": 1240.0, "radius_m": 200.0}
        gps_eval = {"matched_building": None, "nearby_buildings": [nearest], "indoor_identified": False}
        with patch.object(ips, "evaluate_outdoor_position", return_value=gps_eval), \
             patch("models.building.list_buildings", return_value=[{"id": 5}]), \
             patch("services.geo_service.reverse_geocode", return_value={"ok": False}):
            res = ips.resolve_indoor_position(latitude=9.575, longitude=77.681, accuracy_m=20)
            self.assertFalse(res["indoor_identified"])
            self.assertEqual(res["failure_reason"], "outside_building_radius")
            self.assertEqual(len(res["nearby_buildings"]), 1)
            self.assertIn("1.24 km", res["message"])

    def test_failure_reason_gps_unavailable(self):
        with patch("models.building.list_buildings", return_value=[]):
            res = ips.resolve_indoor_position()
            self.assertFalse(res["indoor_identified"])
            self.assertEqual(res["failure_reason"], "gps_unavailable")
            self.assertEqual(res["gps_status"], "unavailable")


if __name__ == "__main__":
    unittest.main()
