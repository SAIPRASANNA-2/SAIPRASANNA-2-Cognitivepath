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


if __name__ == "__main__":
    unittest.main()
