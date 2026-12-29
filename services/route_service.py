import heapq
import math
from collections import defaultdict
from models.navigation import get_building_graph, get_setting


def _build_adjacency(edges: list[dict], accessible_only: bool = False, excluded_edges: set[tuple[int, int]] | None = None, penalty_edges: set[tuple[int, int]] | None = None):
    adj = defaultdict(list)
    excluded = excluded_edges or set()
    penalized = penalty_edges or set()

    for edge in edges:
        if edge["is_blocked"]:
            continue
        if accessible_only and not edge["is_accessible"]:
            continue

        u = edge["from_node_id"]
        v = edge["to_node_id"]
        dist = float(edge["distance_m"])

        pairs = [(u, v)]
        if edge["bidirectional"]:
            pairs.append((v, u))

        for src, dst in pairs:
            if (src, dst) in excluded:
                continue
            weight = dist * (2.6 if (src, dst) in penalized else 1.0)
            adj[src].append((dst, weight, dist, edge))

    return adj


def _run_dijkstra(adj, start_id: int, end_id: int):
    heap = [(0.0, 0.0, start_id, [], [])]  # (weighted_cost, true_distance, node, node_path, edge_path)
    best_cost = {start_id: 0.0}

    while heap:
        cost, true_dist, node, path, edge_path = heapq.heappop(heap)
        if node == end_id:
            return path + [node], edge_path, round(true_dist, 1)
        if cost > best_cost.get(node, float("inf")):
            continue
        for nxt, weight, raw_dist, edge in adj.get(node, []):
            new_cost = cost + weight
            if new_cost < best_cost.get(nxt, float("inf")):
                best_cost[nxt] = new_cost
                heapq.heappush(
                    heap,
                    (new_cost, true_dist + raw_dist, nxt, path + [node], edge_path + [edge]),
                )
    return None, None, 0.0


def _turn_direction(prev_node: dict, curr_node: dict, next_node: dict) -> str:
    """
    Compute turn instruction from SVG coordinates (y increases downward).
    Cross product > 0 in screen coords means clockwise => RIGHT turn.
    """
    vx1 = curr_node["svg_x"] - prev_node["svg_x"]
    vy1 = curr_node["svg_y"] - prev_node["svg_y"]
    vx2 = next_node["svg_x"] - curr_node["svg_x"]
    vy2 = next_node["svg_y"] - curr_node["svg_y"]

    len1 = math.hypot(vx1, vy1)
    len2 = math.hypot(vx2, vy2)
    if len1 < 1e-3 or len2 < 1e-3:
        return "straight"

    dot = max(-1.0, min(1.0, (vx1 * vx2 + vy1 * vy2) / (len1 * len2)))
    angle_deg = math.degrees(math.acos(dot))
    if angle_deg < 28:
        return "straight"

    cross = vx1 * vy2 - vy1 * vx2
    if angle_deg >= 145:
        return "around"
    if cross > 0:
        return "right" if angle_deg >= 55 else "slightly right"
    return "left" if angle_deg >= 55 else "slightly left"


def _load_landmark_hints_by_node(building_id: int) -> dict[int, str]:
    """Return {node_id: human_friendly_landmark_name} from existing Supabase `landmarks` table."""
    try:
        from models.landmark import list_landmarks
        rows = list_landmarks(building_id=building_id)
    except Exception:
        return {}
    hints: dict[int, str] = {}
    for lm in rows or []:
        nid = lm.get("node_id")
        if nid is None:
            continue
        name = (lm.get("name") or "").strip()
        if not name:
            continue
        # Prefer descriptive physical sign/landmark names over generic duplicates
        nid_int = int(nid)
        if nid_int not in hints or lm.get("landmark_type") not in ("qr",):
            hints[nid_int] = name
    return hints


def _landmark_suffix(node: dict, landmark_hints: dict[int, str] | None) -> str:
    if not landmark_hints:
        return ""
    lm = (landmark_hints.get(int(node["id"])) or "").strip()
    if not lm:
        return ""
    label_l = (node.get("label") or "").strip().lower()
    lm_l = lm.lower()
    if lm_l == label_l or lm_l in label_l or label_l in lm_l:
        return ""
    return f" (near {lm})"


def _build_steps(
    node_ids: list[int],
    edge_list: list[dict],
    node_map: dict[int, dict],
    landmark_hints: dict[int, str] | None = None,
) -> list[dict]:
    if not node_ids:
        return []

    steps = []
    total_edges = len(edge_list)

    if total_edges == 0:
        n = node_map[node_ids[0]]
        return [
            {
                "index": 0,
                "action": "arrive",
                "icon": "destination",
                "instruction": f"You are already at {n['label']} on {n['floor_label']}.",
                "simple_instruction": f"You are at {n['label']}.",
                "landmark_name": (landmark_hints or {}).get(int(n["id"]), ""),
                "from_node_id": n["id"],
                "to_node_id": n["id"],
                "floor_id": n["floor_id"],
                "floor_number": n["floor_number"],
                "floor_label": n["floor_label"],
                "distance_m": 0.0,
                "is_floor_change": False,
                "edge_type": "corridor",
            }
        ]

    # Step 0: start orientation
    start_node = node_map[node_ids[0]]
    first_node = node_map[node_ids[1]]
    first_edge = edge_list[0]
    first_dist = round(float(first_edge["distance_m"]), 1)
    first_lm = _landmark_suffix(first_node, landmark_hints)
    if first_edge["edge_type"] in ("stairs", "lift"):
        direction = "up" if first_node["floor_number"] > start_node["floor_number"] else "down"
        verb = (
            f"Take the stairs {direction} to {first_node['floor_label']}"
            if first_edge["edge_type"] == "stairs"
            else f"Take the elevator {direction} to {first_node['floor_label']}"
        )
        intro = f"Starting at {start_node['label']}. {verb} ({first_node['label']})."
        simple = f"{verb}."
        icon = first_edge["edge_type"]
        action = "floor_change"
    elif total_edges > 1 and edge_list[1]["edge_type"] == "lift":
        intro = (
            f"Start at {start_node['label']} on {start_node['floor_label']}. "
            f"Walk straight {first_dist} meters to reach the elevator ({first_node['label']}){first_lm}."
        )
        simple = f"Go straight to the lift{first_lm}."
        icon = "straight"
        action = "start"
    elif total_edges > 1 and edge_list[1]["edge_type"] == "stairs":
        intro = (
            f"Start at {start_node['label']} on {start_node['floor_label']}. "
            f"Walk straight {first_dist} meters to reach the stairs ({first_node['label']}){first_lm}."
        )
        simple = f"Go straight to the stairs{first_lm}."
        icon = "straight"
        action = "start"
    else:
        intro = (
            f"Start at {start_node['label']} on {start_node['floor_label']}. "
            f"Walk straight {first_dist} meters towards {first_node['label']}{first_lm}."
        )
        simple = f"Go straight to {first_node['label']}{first_lm}."
        icon = "straight"
        action = "start"

    steps.append(
        {
            "index": 0,
            "action": action,
            "icon": icon,
            "instruction": intro,
            "simple_instruction": simple,
            "landmark_name": (landmark_hints or {}).get(int(first_node["id"]), ""),
            "from_node_id": start_node["id"],
            "to_node_id": first_node["id"],
            "floor_id": start_node["floor_id"],
            "floor_number": start_node["floor_number"],
            "floor_label": start_node["floor_label"],
            "next_floor_id": first_node["floor_id"],
            "distance_m": first_dist,
            "is_floor_change": start_node["floor_id"] != first_node["floor_id"],
            "edge_type": first_edge["edge_type"],
            "is_accessible": bool(first_edge["is_accessible"]),
        }
    )

    for i in range(1, total_edges):
        prev_n = node_map[node_ids[i - 1]]
        curr_n = node_map[node_ids[i]]
        next_n = node_map[node_ids[i + 1]]
        edge = edge_list[i]
        dist = round(float(edge["distance_m"]), 1)
        curr_lm = _landmark_suffix(curr_n, landmark_hints)
        next_lm = _landmark_suffix(next_n, landmark_hints)
        step_landmark = (landmark_hints or {}).get(int(curr_n["id"]), "") or (landmark_hints or {}).get(int(next_n["id"]), "")

        if curr_n["floor_id"] != next_n["floor_id"] or edge["edge_type"] in ("stairs", "lift"):
            direction = "up" if next_n["floor_number"] > curr_n["floor_number"] else "down"
            if edge["edge_type"] == "lift":
                instr = f"Take the elevator {direction} to {next_n['floor_label']} ({next_n['label']})."
                simple = f"Take the lift {direction} to {next_n['floor_label']}."
                icon = "lift"
            else:
                instr = f"Take the stairs {direction} to {next_n['floor_label']} ({next_n['label']})."
                simple = f"Take the stairs {direction} to {next_n['floor_label']}."
                icon = "stairs"
            steps.append(
                {
                    "index": len(steps),
                    "action": "floor_change",
                    "icon": icon,
                    "instruction": instr,
                    "simple_instruction": simple,
                    "landmark_name": step_landmark,
                    "from_node_id": curr_n["id"],
                    "to_node_id": next_n["id"],
                    "floor_id": curr_n["floor_id"],
                    "floor_number": curr_n["floor_number"],
                    "floor_label": curr_n["floor_label"],
                    "next_floor_id": next_n["floor_id"],
                    "distance_m": dist,
                    "is_floor_change": True,
                    "edge_type": edge["edge_type"],
                    "is_accessible": bool(edge["is_accessible"]),
                }
            )
            continue

        # Detect if the upcoming edge is an elevator or staircase so approach guidance is clear
        next_is_lift = i + 1 < total_edges and edge_list[i + 1]["edge_type"] == "lift"
        next_is_stairs = i + 1 < total_edges and edge_list[i + 1]["edge_type"] == "stairs"
        approach_suffix = (
            " to reach the elevator"
            if next_is_lift
            else (" to reach the stairs" if next_is_stairs else "")
        )
        short_goal = "the lift" if next_is_lift else ("the stairs" if next_is_stairs else next_n["label"])

        # If we just exited stairs/lift onto a new floor
        if prev_n["floor_id"] != curr_n["floor_id"]:
            prev_edge_type = edge_list[i - 1]["edge_type"]
            exit_noun = "elevator" if prev_edge_type == "lift" else ("stairs" if prev_edge_type == "stairs" else "landing")
            instr = (
                f"Exit the {exit_noun} on {curr_n['floor_label']}. Follow the corridor straight "
                f"{dist} meters{approach_suffix} towards {next_n['label']}{next_lm}."
            )
            simple = f"Step out on {curr_n['floor_label']}. Go straight to {short_goal}{next_lm}."
            icon = "straight"
            action = "corridor"
        else:
            turn = _turn_direction(prev_n, curr_n, next_n)
            if turn == "right":
                instr = f"Turn right at {curr_n['label']}{curr_lm} and walk {dist} meters{approach_suffix} towards {next_n['label']}."
                simple = f"Turn right at {curr_n['label']}{curr_lm}."
                icon = "right"
                action = "turn_right"
            elif turn == "slightly right":
                instr = f"Bear slightly right at {curr_n['label']}{curr_lm} for {dist} meters{approach_suffix} towards {next_n['label']}."
                simple = f"Bear right at {curr_n['label']}{curr_lm}."
                icon = "right"
                action = "turn_right"
            elif turn == "left":
                instr = f"Turn left at {curr_n['label']}{curr_lm} and walk {dist} meters{approach_suffix} towards {next_n['label']}."
                simple = f"Turn left at {curr_n['label']}{curr_lm}."
                icon = "left"
                action = "turn_left"
            elif turn == "slightly left":
                instr = f"Bear slightly left at {curr_n['label']}{curr_lm} for {dist} meters{approach_suffix} towards {next_n['label']}."
                simple = f"Bear left at {curr_n['label']}{curr_lm}."
                icon = "left"
                action = "turn_left"
            elif turn == "around":
                instr = f"Turn around at {curr_n['label']}{curr_lm} and walk {dist} meters{approach_suffix} to {next_n['label']}."
                simple = f"Turn around at {curr_n['label']}{curr_lm}."
                icon = "straight"
                action = "u_turn"
            else:
                instr = (
                    f"Follow the corridor straight past {curr_n['label']}{curr_lm} for {dist} meters"
                    f"{approach_suffix} towards {next_n['label']}."
                )
                simple = f"Go straight past {curr_n['label']}{curr_lm} to {short_goal}."
                icon = "straight"
                action = "straight"

        steps.append(
            {
                "index": len(steps),
                "action": action,
                "icon": icon,
                "instruction": instr,
                "simple_instruction": simple,
                "landmark_name": step_landmark,
                "from_node_id": curr_n["id"],
                "to_node_id": next_n["id"],
                "floor_id": curr_n["floor_id"],
                "floor_number": curr_n["floor_number"],
                "floor_label": curr_n["floor_label"],
                "next_floor_id": next_n["floor_id"],
                "distance_m": dist,
                "is_floor_change": False,
                "edge_type": edge["edge_type"],
                "is_accessible": bool(edge["is_accessible"]),
            }
        )

    dest_node = node_map[node_ids[-1]]
    dest_lm = _landmark_suffix(dest_node, landmark_hints)
    steps.append(
        {
            "index": len(steps),
            "action": "arrive",
            "icon": "destination",
            "instruction": (
                f"You have reached your destination, {dest_node['label']}{dest_lm} on {dest_node['floor_label']}. "
                "Please confirm arrival when you see the room sign."
            ),
            "simple_instruction": f"You have arrived at {dest_node['label']}.",
            "landmark_name": (landmark_hints or {}).get(int(dest_node["id"]), ""),
            "from_node_id": dest_node["id"],
            "to_node_id": dest_node["id"],
            "floor_id": dest_node["floor_id"],
            "floor_number": dest_node["floor_number"],
            "floor_label": dest_node["floor_label"],
            "next_floor_id": dest_node["floor_id"],
            "distance_m": 0.0,
            "is_floor_change": False,
            "edge_type": "corridor",
            "is_accessible": True,
        }
    )
    return steps


def _format_route_payload(
    route_id: str,
    label: str,
    node_ids: list[int],
    edge_list: list[dict],
    total_dist: float,
    node_map: dict[int, dict],
    speed_mps: float,
    landmark_hints: dict[int, str] | None = None,
):
    nodes = [
        {
            "id": node_map[nid]["id"],
            "label": node_map[nid]["label"],
            "node_type": node_map[nid]["node_type"],
            "floor_id": node_map[nid]["floor_id"],
            "floor_number": node_map[nid]["floor_number"],
            "floor_label": node_map[nid]["floor_label"],
            "svg_x": node_map[nid]["svg_x"],
            "svg_y": node_map[nid]["svg_y"],
        }
        for nid in node_ids
    ]

    floors_visited = []
    for n in nodes:
        if not floors_visited or floors_visited[-1]["floor_id"] != n["floor_id"]:
            floors_visited.append(
                {
                    "floor_id": n["floor_id"],
                    "floor_number": n["floor_number"],
                    "floor_label": n["floor_label"],
                }
            )

    uses_stairs = any(e["edge_type"] == "stairs" for e in edge_list)
    uses_lift = any(e["edge_type"] == "lift" for e in edge_list)
    is_accessible = all(bool(e["is_accessible"]) for e in edge_list)
    eta_seconds = int(math.ceil(total_dist / max(speed_mps, 0.4))) if total_dist > 0 else 0
    if uses_lift:
        eta_seconds += 20  # Realistic elevator wait allowance

    segments = [
        {
            "edge_id": e["id"],
            "from_node_id": nid_a,
            "to_node_id": nid_b,
            "from_floor_id": node_map[nid_a]["floor_id"],
            "to_floor_id": node_map[nid_b]["floor_id"],
            "x1": node_map[nid_a]["svg_x"],
            "y1": node_map[nid_a]["svg_y"],
            "x2": node_map[nid_b]["svg_x"],
            "y2": node_map[nid_b]["svg_y"],
            "distance_m": round(float(e["distance_m"]), 1),
            "edge_type": e["edge_type"],
            "is_accessible": bool(e["is_accessible"]),
        }
        for nid_a, nid_b, e in zip(node_ids, node_ids[1:], edge_list)
    ]

    return {
        "route_id": route_id,
        "label": label,
        "total_distance_m": total_dist,
        "estimated_time_s": eta_seconds,
        "node_ids": node_ids,
        "nodes": nodes,
        "segments": segments,
        "steps": _build_steps(node_ids, edge_list, node_map, landmark_hints=landmark_hints),
        "floors_visited": floors_visited,
        "multi_floor": len(floors_visited) > 1,
        "uses_stairs": uses_stairs,
        "uses_lift": uses_lift,
        "is_accessible": is_accessible,
    }


def calculate_routes(
    building_id: int,
    start_node_id: int,
    end_node_id: int,
    accessible_only: bool = False,
    extra_blocked_edges: list[int] | None = None,
) -> dict:
    """
    Calculate shortest path and an alternative path using Dijkstra's algorithm
    on the actual SQLite navigation graph.
    """
    nodes, edges = get_building_graph(building_id)
    node_map = {n["id"]: n for n in nodes}

    if start_node_id not in node_map:
        return {"ok": False, "error": "Starting node does not belong to the selected building."}
    if end_node_id not in node_map:
        return {"ok": False, "error": "Destination node does not belong to the selected building."}

    blocked_ids = set(extra_blocked_edges or [])
    effective_edges = []
    for e in edges:
        if e["id"] in blocked_ids:
            ec = dict(e)
            ec["is_blocked"] = 1
            effective_edges.append(ec)
        else:
            effective_edges.append(e)

    normal_speed = float(get_setting("walking_speed_mps", "1.2") or 1.2)
    accessible_speed = float(get_setting("accessible_speed_mps", "0.9") or 0.9)
    speed = accessible_speed if accessible_only else normal_speed

    adj = _build_adjacency(effective_edges, accessible_only=accessible_only)
    path, edge_path, total_dist = _run_dijkstra(adj, start_node_id, end_node_id)

    if path is None:
        if accessible_only:
            return {
                "ok": False,
                "error": "No accessible step-free route is currently available between these locations. Check blocked paths or lift connections in Admin.",
            }
        return {
            "ok": False,
            "error": "No valid route is currently available between the selected locations. A connecting corridor, staircase, or lift may be blocked or unconfigured.",
        }

    landmark_hints = _load_landmark_hints_by_node(building_id)
    primary_label = "Accessible Route" if accessible_only else "Shortest Route"
    routes = [
        _format_route_payload("primary", primary_label, path, edge_path, total_dist, node_map, speed, landmark_hints=landmark_hints)
    ]

    # Try computing a genuinely distinct alternative route via edge penalty
    primary_pairs = set()
    for a, b in zip(path, path[1:]):
        primary_pairs.add((a, b))
        primary_pairs.add((b, a))

    alt_adj = _build_adjacency(effective_edges, accessible_only=accessible_only, penalty_edges=primary_pairs)
    alt_path, alt_edges, alt_dist = _run_dijkstra(alt_adj, start_node_id, end_node_id)
    if alt_path is not None and alt_path != path:
        alt_is_acc = all(bool(e["is_accessible"]) for e in alt_edges)
        alt_label = "Alternative Accessible Route" if alt_is_acc else "Alternative Route"
        routes.append(
            _format_route_payload(
                "alternative",
                alt_label,
                alt_path,
                alt_edges,
                alt_dist,
                node_map,
                accessible_speed if alt_is_acc else normal_speed,
                landmark_hints=landmark_hints,
            )
        )
    elif not accessible_only and any(e["edge_type"] == "stairs" for e in edge_path):
        # Offer an accessible lift-based alternative if primary used stairs
        acc_adj = _build_adjacency(effective_edges, accessible_only=True)
        acc_path, acc_edges, acc_dist = _run_dijkstra(acc_adj, start_node_id, end_node_id)
        if acc_path is not None and acc_path != path:
            routes.append(
                _format_route_payload(
                    "accessible_alt",
                    "Step-Free Accessible Route (Lift)",
                    acc_path,
                    acc_edges,
                    acc_dist,
                    node_map,
                    accessible_speed,
                    landmark_hints=landmark_hints,
                )
            )

    blocked_on_building = [
        {
            "edge_id": e["id"],
            "from_label": e["from_label"],
            "to_label": e["to_label"],
            "reason": e["block_reason"] or "Temporarily blocked",
        }
        for e in effective_edges
        if e["is_blocked"]
    ]

    return {
        "ok": True,
        "building_id": building_id,
        "accessible_only": accessible_only,
        "primary_route": routes[0],
        "alternatives": routes[1:],
        "blocked_edges_count": len(blocked_on_building),
        "blocked_edges": blocked_on_building,
    }


def validate_building_graph(
    building_id: int,
    nodes: list[dict] | None = None,
    edges: list[dict] | None = None,
    floor_bounds: dict[int, tuple[float, float]] | None = None,
) -> dict:
    """Validate graph connectivity, floor reachability, and accessible lift paths for Admin."""
    from collections import deque

    if nodes is None or edges is None:
        nodes, edges = get_building_graph(building_id)
    node_map = {n["id"]: n for n in nodes}
    degree = defaultdict(int)
    warnings = []
    cross_floor_edges = 0
    accessible_cross_floor = 0

    adj_all = defaultdict(set)
    adj_acc = defaultdict(set)

    for e in edges:
        u = e["from_node_id"]
        v = e["to_node_id"]
        degree[u] += 1
        degree[v] += 1
        if not e.get("is_blocked"):
            adj_all[u].add(v)
            if e.get("bidirectional", 1):
                adj_all[v].add(u)
            if e.get("is_accessible"):
                adj_acc[u].add(v)
                if e.get("bidirectional", 1):
                    adj_acc[v].add(u)
        n1 = node_map.get(u)
        n2 = node_map.get(v)
        if n1 and n2 and n1["floor_id"] != n2["floor_id"]:
            cross_floor_edges += 1
            if e["is_accessible"] and not e["is_blocked"]:
                accessible_cross_floor += 1

    isolated_nodes = [
        {"id": n["id"], "label": n["label"], "floor_label": n["floor_label"]}
        for n in nodes
        if degree[n["id"]] == 0
    ]
    if not nodes:
        warnings.append("No navigation nodes have been added yet.")
    if isolated_nodes:
        warnings.append(f"{len(isolated_nodes)} disconnected node(s) have no connecting edges.")

    floors = {n["floor_id"] for n in nodes}

    def _connected_components(adj_map):
        seen = set()
        comps = []
        for nid in node_map:
            if nid in seen:
                continue
            q = deque([nid])
            seen.add(nid)
            comp = []
            while q:
                cur = q.popleft()
                comp.append(cur)
                for nxt in adj_map.get(cur, ()):
                    if nxt in node_map and nxt not in seen:
                        seen.add(nxt)
                        q.append(nxt)
            comps.append(comp)
        return comps

    components = _connected_components(adj_all) if nodes else []
    disconnected_floor_groups = []
    if len(components) > 1:
        for comp in components:
            labels = sorted({node_map[nid]["floor_label"] for nid in comp})
            disconnected_floor_groups.append({"node_count": len(comp), "floors": labels})
        warnings.append(
            f"Navigation graph is split into {len(components)} disconnected area(s); "
            "some floors or rooms cannot be routed to each other."
        )

    if len(floors) > 1 and cross_floor_edges == 0:
        warnings.append("Multiple floors exist, but no stairs or lift edges connect them.")
    elif len(floors) > 1 and accessible_cross_floor == 0:
        warnings.append("No accessible (step-free lift/ramp) connection exists between floors.")
    elif len(floors) > 1 and nodes:
        # Check if all floors share at least one accessible cross-floor component
        acc_comps = _connected_components(adj_acc)
        acc_floor_sets = [{node_map[nid]["floor_id"] for nid in c} for c in acc_comps if c]
        if max((len(s) for s in acc_floor_sets), default=0) < len(floors):
            warnings.append("Not all floors are reachable via accessible (step-free lift/ramp) paths.")

    blocked_edges = sum(1 for e in edges if e["is_blocked"])
    if blocked_edges > 0:
        warnings.append(f"{blocked_edges} edge(s) are currently marked as blocked.")

    # Verify navigation node coordinates sit inside each floor's registered map bounds
    out_of_bounds_nodes = []
    try:
        if floor_bounds is None:
            from models.building import list_floors
            floor_bounds = {
                f["id"]: (float(f.get("map_width") or 1000.0), float(f.get("map_height") or 620.0))
                for f in list_floors(building_id)
            }
        for n in nodes:
            w, h = floor_bounds.get(n["floor_id"], (1000.0, 620.0))
            x = float(n.get("svg_x") or 0.0)
            y = float(n.get("svg_y") or 0.0)
            if x < 0 or y < 0 or x > w or y > h:
                out_of_bounds_nodes.append(
                    {"id": n["id"], "label": n["label"], "floor_label": n["floor_label"], "svg_x": x, "svg_y": y}
                )
        if out_of_bounds_nodes:
            warnings.append(
                f"{len(out_of_bounds_nodes)} navigation node(s) fall outside their floor plan dimensions."
            )
    except Exception:
        out_of_bounds_nodes = []

    return {
        "node_count": len(nodes),
        "edge_count": len(edges),
        "floor_count": len(floors),
        "cross_floor_edges": cross_floor_edges,
        "accessible_cross_floor_edges": accessible_cross_floor,
        "blocked_edges": blocked_edges,
        "isolated_nodes": isolated_nodes,
        "out_of_bounds_nodes": out_of_bounds_nodes,
        "component_count": len(components),
        "disconnected_groups": disconnected_floor_groups,
        "warnings": warnings,
        "healthy": (
            len(nodes) > 0
            and len(isolated_nodes) == 0
            and len(out_of_bounds_nodes) == 0
            and len(components) <= 1
            and (len(floors) <= 1 or cross_floor_edges > 0)
        ),
    }
