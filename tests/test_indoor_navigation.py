"""Comprehensive unit tests for primary Indoor Navigation workflow.

Uses an isolated in-memory 5-floor hospital test graph (Ground Floor -> Fourth Floor)
so live Supabase records are never modified.
"""

import unittest
from unittest.mock import patch

from services import route_service
from services.landmark_service import match_manual_sign_text


def _make_five_floor_hospital_graph():
    """Build a realistic 5-floor hospital graph (Level 0..4) with both stairs and elevator."""
    nodes = []
    edges = []
    nid = 1
    eid = 1

    floor_defs = [
        (10, 0, "Ground Floor", "Reception", "department", "Emergency"),
        (11, 1, "First Floor", "Pharmacy", "department", "Laboratory"),
        (12, 2, "Second Floor", "Radiology", "department", "Cardiology"),
        (13, 3, "Third Floor", "Neurology", "department", "Ward 3A"),
        (14, 4, "Fourth Floor", "ICU", "department", "Auditorium"),
    ]

    floor_nodes = {}
    for fid, fnum, flabel, west_name, west_type, east_name in floor_defs:
        w_room = {"id": nid, "label": west_name, "node_type": west_type, "floor_id": fid, "floor_number": fnum, "floor_label": flabel, "svg_x": 120, "svg_y": 300, "accessible": 1}
        nid += 1
        cor_w = {"id": nid, "label": f"{flabel} West Corridor", "node_type": "corridor", "floor_id": fid, "floor_number": fnum, "floor_label": flabel, "svg_x": 300, "svg_y": 300, "accessible": 1}
        nid += 1
        lift = {"id": nid, "label": f"{flabel} Elevator", "node_type": "lift", "floor_id": fid, "floor_number": fnum, "floor_label": flabel, "svg_x": 500, "svg_y": 200, "accessible": 1}
        nid += 1
        stairs = {"id": nid, "label": f"{flabel} Stairs", "node_type": "stairs", "floor_id": fid, "floor_number": fnum, "floor_label": flabel, "svg_x": 500, "svg_y": 400, "accessible": 0}
        nid += 1
        cor_e = {"id": nid, "label": f"{flabel} East Corridor", "node_type": "corridor", "floor_id": fid, "floor_number": fnum, "floor_label": flabel, "svg_x": 700, "svg_y": 300, "accessible": 1}
        nid += 1
        e_room = {"id": nid, "label": east_name, "node_type": "department", "floor_id": fid, "floor_number": fnum, "floor_label": flabel, "svg_x": 880, "svg_y": 300, "accessible": 1}
        nid += 1

        nodes.extend([w_room, cor_w, lift, stairs, cor_e, e_room])
        floor_nodes[fnum] = {
            "west": w_room,
            "cor_w": cor_w,
            "lift": lift,
            "stairs": stairs,
            "cor_e": cor_e,
            "east": e_room,
        }

        def add_edge(a, b, dist, etype="corridor", acc=1, blocked=0):
            nonlocal eid
            edges.append({
                "id": eid,
                "from_node_id": a["id"],
                "to_node_id": b["id"],
                "from_label": a["label"],
                "to_label": b["label"],
                "from_floor_number": a["floor_number"],
                "to_floor_number": b["floor_number"],
                "distance_m": dist,
                "edge_type": etype,
                "is_accessible": acc,
                "is_blocked": blocked,
                "block_reason": "" if not blocked else "Maintenance",
                "bidirectional": 1,
            })
            eid += 1

        add_edge(w_room, cor_w, 12.0, "corridor", 1)
        # Make stairs slightly shorter than elevator so standard route prefers stairs,
        # while accessible route strictly takes the elevator.
        add_edge(cor_w, lift, 14.0, "corridor", 1)
        add_edge(lift, cor_e, 14.0, "corridor", 1)
        add_edge(cor_w, stairs, 9.0, "corridor", 1)
        add_edge(stairs, cor_e, 9.0, "corridor", 1)
        add_edge(cor_e, e_room, 12.0, "corridor", 1)

    # Vertical connections across floors 0 <-> 1 <-> 2 <-> 3 <-> 4
    for fnum in range(4):
        edges.append({
            "id": eid,
            "from_node_id": floor_nodes[fnum]["lift"]["id"],
            "to_node_id": floor_nodes[fnum + 1]["lift"]["id"],
            "from_label": floor_nodes[fnum]["lift"]["label"],
            "to_label": floor_nodes[fnum + 1]["lift"]["label"],
            "from_floor_number": fnum,
            "to_floor_number": fnum + 1,
            "distance_m": 6.0,
            "edge_type": "lift",
            "is_accessible": 1,
            "is_blocked": 0,
            "block_reason": "",
            "bidirectional": 1,
        })
        eid += 1
        edges.append({
            "id": eid,
            "from_node_id": floor_nodes[fnum]["stairs"]["id"],
            "to_node_id": floor_nodes[fnum + 1]["stairs"]["id"],
            "from_label": floor_nodes[fnum]["stairs"]["label"],
            "to_label": floor_nodes[fnum + 1]["stairs"]["label"],
            "from_floor_number": fnum,
            "to_floor_number": fnum + 1,
            "distance_m": 5.0,
            "edge_type": "stairs",
            "is_accessible": 0,
            "is_blocked": 0,
            "block_reason": "",
            "bidirectional": 1,
        })
        eid += 1

    return nodes, edges, floor_nodes


class IndoorNavigationTests(unittest.TestCase):
    def setUp(self):
        self.nodes, self.edges, self.fn = _make_five_floor_hospital_graph()

    def _mock_graph(self, _bid):
        return self.nodes, self.edges

    def test_ground_to_fourth_floor_standard_and_accessible_elevator_routing(self):
        start_id = self.fn[0]["west"]["id"]   # Reception (Ground Floor)
        dest_id = self.fn[4]["east"]["id"]    # Auditorium (Fourth Floor)

        with patch.object(route_service, "get_building_graph", side_effect=self._mock_graph), \
             patch.object(route_service, "get_setting", return_value="1.2"):
            std = route_service.calculate_routes(999, start_id, dest_id, accessible_only=False)
            self.assertTrue(std["ok"])
            pr = std["primary_route"]
            self.assertTrue(pr["multi_floor"])
            self.assertEqual([f["floor_number"] for f in pr["floors_visited"]], [0, 1, 2, 3, 4])
            # Standard shortest prefers stairs and offers a step-free elevator alternative
            self.assertTrue(pr["uses_stairs"])
            self.assertTrue(any(a["uses_lift"] and a["is_accessible"] for a in std["alternatives"]))

            acc = route_service.calculate_routes(999, start_id, dest_id, accessible_only=True)
            self.assertTrue(acc["ok"])
            apr = acc["primary_route"]
            self.assertTrue(apr["is_accessible"])
            self.assertTrue(apr["uses_lift"])
            self.assertFalse(apr["uses_stairs"])
            self.assertEqual([f["floor_number"] for f in apr["floors_visited"]], [0, 1, 2, 3, 4])
            step_texts = " | ".join(s["instruction"] for s in apr["steps"])
            self.assertIn("reach the elevator", step_texts.lower())
            self.assertIn("take the elevator up to first floor", step_texts.lower())
            self.assertIn("take the elevator up to fourth floor", step_texts.lower())
            self.assertIn("reached your destination", step_texts.lower())

    def test_reverse_navigation_fourth_to_ground_floor(self):
        start_id = self.fn[4]["west"]["id"]   # ICU (Fourth Floor)
        dest_id = self.fn[0]["west"]["id"]    # Reception (Ground Floor)

        with patch.object(route_service, "get_building_graph", side_effect=self._mock_graph), \
             patch.object(route_service, "get_setting", return_value="1.0"):
            res = route_service.calculate_routes(999, start_id, dest_id, accessible_only=True)
            self.assertTrue(res["ok"])
            route = res["primary_route"]
            self.assertEqual([f["floor_number"] for f in route["floors_visited"]], [4, 3, 2, 1, 0])
            self.assertTrue(route["uses_lift"])
            self.assertFalse(route["uses_stairs"])
            step_texts = " | ".join(s["instruction"].lower() for s in route["steps"])
            self.assertIn("take the elevator down to third floor", step_texts)
            self.assertIn("take the elevator down to ground floor", step_texts)

    def test_route_recalculation_when_elevator_edge_blocked(self):
        start_id = self.fn[0]["west"]["id"]
        dest_id = self.fn[4]["east"]["id"]
        # Find the elevator edge between Ground Floor and First Floor
        lift_edge = next(
            e for e in self.edges
            if e["edge_type"] == "lift" and e["from_floor_number"] == 0 and e["to_floor_number"] == 1
        )
        with patch.object(route_service, "get_building_graph", side_effect=self._mock_graph), \
             patch.object(route_service, "get_setting", return_value="1.0"):
            # Accessible route must honestly fail when the only lift link is blocked
            acc = route_service.calculate_routes(
                999, start_id, dest_id, accessible_only=True, extra_blocked_edges=[lift_edge["id"]]
            )
            self.assertFalse(acc["ok"])
            self.assertIn("accessible", acc["error"].lower())

            # Non-accessible route dynamically reroutes via stairs
            std = route_service.calculate_routes(
                999, start_id, dest_id, accessible_only=False, extra_blocked_edges=[lift_edge["id"]]
            )
            self.assertTrue(std["ok"])
            self.assertTrue(std["primary_route"]["uses_stairs"])

    def test_floor_switching_metadata_on_every_step(self):
        start_id = self.fn[0]["west"]["id"]
        dest_id = self.fn[2]["east"]["id"]  # Cardiology (Second Floor)
        with patch.object(route_service, "get_building_graph", side_effect=self._mock_graph), \
             patch.object(route_service, "get_setting", return_value="1.0"):
            res = route_service.calculate_routes(999, start_id, dest_id, accessible_only=True)
            self.assertTrue(res["ok"])
            changes = [s for s in res["primary_route"]["steps"] if s["is_floor_change"]]
            self.assertEqual(len(changes), 2)
            self.assertEqual(changes[0]["floor_id"], 10)
            self.assertEqual(changes[0]["next_floor_id"], 11)
            self.assertEqual(changes[1]["floor_id"], 11)
            self.assertEqual(changes[1]["next_floor_id"], 12)

    def test_validate_building_graph_catches_disconnected_floor_clusters(self):
        # Remove ALL edges linking Floor 1 <-> Floor 2 so F0-F1 and F2-F4 are disconnected clusters
        broken_edges = [
            e for e in self.edges
            if not ({e["from_floor_number"], e["to_floor_number"]} == {1, 2})
        ]
        with patch.object(route_service, "get_building_graph", return_value=(self.nodes, broken_edges)):
            val = route_service.validate_building_graph(999)
            self.assertFalse(val["healthy"])
            self.assertEqual(val["component_count"], 2)
            self.assertTrue(any("disconnected" in w.lower() for w in val["warnings"]))

        with patch.object(route_service, "get_building_graph", side_effect=self._mock_graph):
            healthy_val = route_service.validate_building_graph(999)
            self.assertTrue(healthy_val["healthy"])
            self.assertEqual(healthy_val["component_count"], 1)

    def test_qr_exact_payload_lookup(self):
        fake_lm = {
            "id": 7,
            "name": "Library Entrance",
            "sign_text": "LIBRARY",
            "qr_code_value": "COGNITIVEPATH|DEMO|BUILDING_A|GROUND_FLOOR|LIBRARY_ENTRANCE",
            "building_id": 1,
            "building_name": "Academic Block A (Demo)",
            "floor_id": 1,
            "floor_label": "Ground Floor",
            "floor_number": 0,
            "node_id": 4,
            "landmark_type": "qr",
        }
        with patch("services.landmark_service.list_landmarks", return_value=[fake_lm]):
            hit = match_manual_sign_text("LIBRARY", building_id=1)
            self.assertTrue(hit["matched"])
            self.assertEqual(hit["landmark"]["qr_code_value"], fake_lm["qr_code_value"])
            self.assertEqual(hit["landmark"]["node_id"], 4)

    def test_starting_from_third_floor_and_second_floor_same_and_cross_floor(self):
        with patch.object(route_service, "get_building_graph", side_effect=self._mock_graph), \
             patch.object(route_service, "get_setting", return_value="1.0"):
            # Start on Third Floor (Neurology / Room 305 equivalent) -> Fourth Floor (ICU)
            cross = route_service.calculate_routes(
                999, self.fn[3]["west"]["id"], self.fn[4]["west"]["id"], accessible_only=True
            )
            self.assertTrue(cross["ok"])
            pr = cross["primary_route"]
            # Must start strictly at the detected 3rd-floor node — NEVER at Ground Floor Entrance/Reception!
            self.assertEqual(pr["node_ids"][0], self.fn[3]["west"]["id"])
            self.assertEqual([f["floor_number"] for f in pr["floors_visited"]], [3, 4])
            instr_all = " | ".join(s["instruction"].lower() for s in pr["steps"])
            self.assertIn("take the elevator up to fourth floor", instr_all)
            self.assertIn("exit the elevator on fourth floor", instr_all)

            # Same-floor navigation on Second Floor (Radiology -> Cardiology)
            same = route_service.calculate_routes(
                999, self.fn[2]["west"]["id"], self.fn[2]["east"]["id"], accessible_only=True
            )
            self.assertTrue(same["ok"])
            self.assertFalse(same["primary_route"]["multi_floor"])
            self.assertEqual([f["floor_number"] for f in same["primary_route"]["floors_visited"]], [2])
            self.assertEqual(same["primary_route"]["node_ids"][0], self.fn[2]["west"]["id"])

    def test_validate_building_graph_flags_out_of_bounds_node(self):
        bad_nodes = [dict(n) for n in self.nodes]
        bad_nodes[0]["svg_x"] = 1450.0  # Outside default 1000px floor width
        fake_floors = [{"id": fnum + 10, "map_width": 1000.0, "map_height": 620.0} for fnum in range(5)]
        with patch.object(route_service, "get_building_graph", return_value=(bad_nodes, self.edges)), \
             patch("models.building.list_floors", return_value=fake_floors):
            val = route_service.validate_building_graph(999)
            self.assertFalse(val["healthy"])
            self.assertEqual(len(val["out_of_bounds_nodes"]), 1)
            self.assertTrue(any("outside" in w.lower() for w in val["warnings"]))

    def test_indoor_detect_api_gps_and_ble_beacon_matching(self):
        import json as _json
        from app import create_app

        test_app = create_app({"TESTING": True, "WTF_CSRF_ENABLED": False})
        client = test_app.test_client()

        fake_bldg = {"id": 42, "name": "City Care Hospital", "code": "CCH", "is_demo": 0}
        fake_floors = [
            {
                "id": 101,
                "floor_number": 3,
                "label": "Third Floor",
                "calibration_json": _json.dumps({
                    "ble_beacons": [{"beacon_id": "aa:bb:cc:11:22:33", "node_id": 305, "label": "Room 305 Corridor"}]
                }),
            }
        ]
        fake_eval = {
            "matched_building": {"building_id": 42, "name": "City Care Hospital", "distance_m": 12.0, "within_campus_radius": True},
            "nearby_buildings": [],
            "indoor_identified": False,
        }

        fake_nodes = [{"id": 305, "floor_id": 101, "floor_number": 3, "floor_label": "Third Floor", "label": "Room 305 Corridor", "svg_x": 300, "svg_y": 300}]
        with patch("services.indoor_positioning_service.evaluate_outdoor_position", return_value=fake_eval) as mock_eval, \
             patch("services.indoor_positioning_service.get_building", return_value=fake_bldg), \
             patch("services.indoor_positioning_service.list_floors", return_value=fake_floors), \
             patch("services.indoor_positioning_service.list_landmarks", return_value=[]), \
             patch("services.indoor_positioning_service.get_building_graph", return_value=(fake_nodes, [])):
            # GPS-only MUST pass include_demo=False and return indoor_identified=False
            r1 = client.post("/api/locations/indoor-detect", json={"latitude": 9.575, "longitude": 77.681, "accuracy": 18})
            self.assertEqual(r1.status_code, 200)
            mock_eval.assert_called_with(9.575, 77.681, 18.0, include_demo=False)
            self.assertFalse(r1.get_json()["indoor_identified"])
            self.assertEqual(r1.get_json()["building_id"], 42)

            # Matching real BLE beacon MUST return indoor_identified=True with exact node_id=305
            r2 = client.post("/api/locations/indoor-detect", json={
                "building_id": 42,
                "ble_beacons": [{"beacon_id": "AA:BB:CC:11:22:33", "rssi": -58}],
            })
            self.assertEqual(r2.status_code, 200)
            d2 = r2.get_json()
            self.assertTrue(d2["indoor_identified"])
            self.assertEqual(d2["node_id"], 305)
            self.assertEqual(d2["floor_label"], "Third Floor")

            # Unknown BLE beacon MUST stay honestly indoor_identified=False
            r3 = client.post("/api/locations/indoor-detect", json={
                "building_id": 42,
                "ble_beacons": [{"beacon_id": "ff:ff:ff:00:00:00", "rssi": -50}],
            })
            self.assertFalse(r3.get_json()["indoor_identified"])

    def test_public_buildings_api_excludes_demo_by_default(self):
        from app import create_app

        test_app = create_app({"TESTING": True, "WTF_CSRF_ENABLED": False})
        client = test_app.test_client()
        with patch("routes.buildings.list_buildings", return_value=[]) as mock_lb, \
             patch("routes.buildings.list_building_facets", return_value={}):
            r = client.get("/api/buildings")
            self.assertEqual(r.status_code, 200)
            self.assertFalse(mock_lb.call_args.kwargs.get("include_demo"))

    def test_outdoor_destination_search_falls_back_to_nominatim(self):
        from services import geo_service

        class _FakeResp:
            def __init__(self, status, data):
                self.status_code = status
                self.ok = 200 <= status < 300
                self._data = data
            def json(self):
                return self._data

        def fake_get(url, **_kwargs):
            if "photon" in url:
                return _FakeResp(503, {})
            if "nominatim" in url:
                return _FakeResp(200, [{
                    "osm_type": "way",
                    "osm_id": 12345,
                    "name": "Government Hospital",
                    "display_name": "Government Hospital, Srivilliputhur, Tamil Nadu, India",
                    "lat": "9.5123",
                    "lon": "77.6345",
                    "type": "hospital",
                    "address": {"town": "Srivilliputhur", "state": "Tamil Nadu", "country": "India"},
                }])
            return _FakeResp(404, {})

        class _EmptySb:
            def table(self, _name): return self
            def select(self, *_a): return self
            def neq(self, *_a): return self
            def eq(self, *_a): return self
            def execute(self): return type("R", (), {"data": []})()

        with patch.object(geo_service, "get_supabase_admin", return_value=_EmptySb()), \
             patch.object(geo_service, "_get_cached", return_value=(None, None)), \
             patch.object(geo_service, "_set_cached", return_value=None), \
             patch.object(geo_service, "_polite_wait", return_value=None), \
             patch.object(geo_service, "_external_enabled", return_value=True), \
             patch.object(geo_service.google_maps_service, "is_places_configured", return_value=False), \
             patch.object(geo_service, "_search_wikidata_buildings", return_value=([], "ok", "")), \
             patch.object(geo_service.requests, "get", side_effect=fake_get):
            res = geo_service.search_destinations_near("Government Hospital", lat=9.51, lon=77.63)
            self.assertTrue(res["ok"])
            self.assertTrue(any(it["name"] == "Government Hospital" and it["source"] == "OpenStreetMap Nominatim" for it in res["results"]))

    def test_outdoor_route_returns_osrm_alternatives(self):
        from services import geo_service

        fake_osrm = {
            "routes": [
                {
                    "distance": 1200.0,
                    "duration": 240.0,
                    "geometry": {"coordinates": [[77.63, 9.51], [77.64, 9.52]]},
                    "legs": [{"steps": [{"distance": 1200.0, "duration": 240.0, "name": "Main Rd", "maneuver": {"type": "depart", "modifier": "north", "location": [77.63, 9.51]}}]}],
                },
                {
                    "distance": 1450.0,
                    "duration": 290.0,
                    "geometry": {"coordinates": [[77.63, 9.51], [77.635, 9.522], [77.64, 9.52]]},
                    "legs": [{"steps": [{"distance": 1450.0, "duration": 290.0, "name": "Bypass Rd", "maneuver": {"type": "depart", "modifier": "east", "location": [77.63, 9.51]}}]}],
                },
            ]
        }

        class _OkResp:
            ok = True
            status_code = 200
            def json(self):
                return fake_osrm

        with patch.object(geo_service, "_external_enabled", return_value=True), \
             patch.object(geo_service.google_maps_service, "is_routes_configured", return_value=False), \
             patch.object(geo_service.requests, "get", return_value=_OkResp()):
            rt = geo_service.calculate_outdoor_route(9.51, 77.63, 9.52, 77.64, dest_name="Hospital", mode="driving")
            self.assertTrue(rt["ok"])
            self.assertEqual(rt["distance_m"], 1200.0)
            self.assertEqual(len(rt["alternatives"]), 1)
            self.assertEqual(rt["alternatives"][0]["distance_m"], 1450.0)


if __name__ == "__main__":
    unittest.main()
