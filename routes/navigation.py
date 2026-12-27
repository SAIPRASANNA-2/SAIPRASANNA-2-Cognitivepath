import json

from flask import Blueprint, jsonify, session

from database.database import get_db
from models.navigation import get_building_graph
from routes.helpers import get_json_body, login_required
from services.route_service import calculate_routes

navigation_bp = Blueprint("navigation", __name__, url_prefix="/api/navigation")


@navigation_bp.route("/graph/<int:building_id>", methods=["GET"])
def api_graph(building_id: int):
    nodes, edges = get_building_graph(building_id)
    return jsonify({"ok": True, "building_id": building_id, "nodes": nodes, "edges": edges})


@navigation_bp.route("/route", methods=["POST"])
def api_calculate_route():
    data = get_json_body()
    try:
        building_id = int(data.get("building_id"))
        start_node_id = int(data.get("start_node_id"))
        end_node_id = int(data.get("end_node_id"))
    except (TypeError, ValueError):
        return jsonify(
            {"ok": False, "error": "Valid building_id, start_node_id, and end_node_id are required."}
        ), 400

    accessible_only = bool(data.get("accessible_only", False))
    extra_blocked = data.get("blocked_edge_ids") or []
    try:
        extra_blocked = [int(x) for x in extra_blocked]
    except (TypeError, ValueError):
        extra_blocked = []

    result = calculate_routes(building_id, start_node_id, end_node_id, accessible_only, extra_blocked)
    if not result["ok"]:
        return jsonify(result), 404
    return jsonify(result)


@navigation_bp.route("/sessions", methods=["POST"])
@login_required
def api_create_session():
    data = get_json_body()
    try:
        building_id = int(data.get("building_id"))
        start_node_id = int(data.get("start_node_id"))
        end_node_id = int(data.get("end_node_id"))
    except (TypeError, ValueError):
        return jsonify({"ok": False, "error": "Valid building, start, and destination nodes are required."}), 400

    accessible_only = bool(data.get("accessible_only", False))
    start_source = (data.get("start_source") or "Manually Selected").strip()
    if start_source not in (
        "GPS Detected",
        "Camera Landmark Identified",
        "Manually Selected",
        "Indoor Location Unavailable",
    ):
        start_source = "Manually Selected"

    calc = calculate_routes(building_id, start_node_id, end_node_id, accessible_only)
    if not calc["ok"]:
        return jsonify(calc), 404

    route_choice = data.get("route_id") or "primary"
    chosen = calc["primary_route"]
    if route_choice != "primary":
        for alt in calc["alternatives"]:
            if alt["route_id"] == route_choice:
                chosen = alt
                break

    db = get_db()
    start_label = (data.get("start_label") or chosen["nodes"][0]["label"]).strip()
    end_label = (data.get("end_label") or chosen["nodes"][-1]["label"]).strip()

    cur = db.execute(
        """
        INSERT INTO navigation_sessions (
            user_id, building_id, start_node_id, end_node_id,
            start_label, end_label, start_source, accessible_only,
            total_distance_m, estimated_time_s, route_json,
            status, current_node_id, current_step_index
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'active', ?, 0)
        """,
        (
            session["user_id"],
            building_id,
            start_node_id,
            end_node_id,
            start_label,
            end_label,
            start_source,
            int(accessible_only or chosen["is_accessible"]),
            chosen["total_distance_m"],
            chosen["estimated_time_s"],
            json.dumps(chosen),
            start_node_id,
        ),
    )
    db.commit()
    sid = cur.lastrowid
    return jsonify(
        {
            "ok": True,
            "session_id": sid,
            "route": chosen,
            "alternatives": calc["alternatives"],
            "blocked_edges": calc["blocked_edges"],
        }
    ), 201


@navigation_bp.route("/sessions/<int:session_id>", methods=["GET"])
@login_required
def api_get_session(session_id: int):
    db = get_db()
    row = db.execute(
        """
        SELECT s.*, b.name AS building_name
        FROM navigation_sessions s
        JOIN buildings b ON b.id = s.building_id
        WHERE s.id = ? AND (s.user_id = ? OR ? = 'admin')
        """,
        (session_id, session["user_id"], session.get("user_role")),
    ).fetchone()
    if not row:
        return jsonify({"ok": False, "error": "Navigation session not found."}), 404
    item = dict(row)
    item["route"] = json.loads(item["route_json"] or "{}")
    return jsonify({"ok": True, "session": item})


@navigation_bp.route("/sessions/<int:session_id>", methods=["PATCH"])
@login_required
def api_update_session(session_id: int):
    db = get_db()
    row = db.execute(
        "SELECT * FROM navigation_sessions WHERE id = ? AND (user_id = ? OR ? = 'admin')",
        (session_id, session["user_id"], session.get("user_role")),
    ).fetchone()
    if not row:
        return jsonify({"ok": False, "error": "Navigation session not found."}), 404

    data = get_json_body()
    new_status = data.get("status", row["status"])
    if new_status not in ("active", "paused", "completed", "cancelled"):
        return jsonify({"ok": False, "error": "Invalid session status."}), 400

    current_node_id = data.get("current_node_id", row["current_node_id"])
    if current_node_id is not None and current_node_id != "":
        try:
            current_node_id = int(current_node_id)
        except (TypeError, ValueError):
            return jsonify({"ok": False, "error": "Invalid current_node_id."}), 400
        exists = db.execute("SELECT id FROM navigation_nodes WHERE id = ?", (current_node_id,)).fetchone()
        if not exists:
            return jsonify({"ok": False, "error": "Referenced navigation node does not exist."}), 400
    else:
        current_node_id = row["current_node_id"]
    current_step_index = data.get("current_step_index", row["current_step_index"])
    try:
        current_step_index = max(0, int(current_step_index))
    except (TypeError, ValueError):
        current_step_index = row["current_step_index"]

    completed_clause = "completed_at = datetime('now')" if new_status == "completed" else "completed_at = completed_at"
    db.execute(
        f"""
        UPDATE navigation_sessions
        SET status = ?, current_node_id = ?, current_step_index = ?, {completed_clause}
        WHERE id = ?
        """,
        (new_status, current_node_id, current_step_index, session_id),
    )
    db.commit()
    return jsonify({"ok": True, "session_id": session_id, "status": new_status})


@navigation_bp.route("/sessions/<int:session_id>/recalculate", methods=["POST"])
@login_required
def api_recalculate_session(session_id: int):
    db = get_db()
    row = db.execute(
        "SELECT * FROM navigation_sessions WHERE id = ? AND (user_id = ? OR ? = 'admin')",
        (session_id, session["user_id"], session.get("user_role")),
    ).fetchone()
    if not row:
        return jsonify({"ok": False, "error": "Navigation session not found."}), 404

    data = get_json_body()
    start_node_id = data.get("current_node_id", row["current_node_id"] or row["start_node_id"])
    try:
        start_node_id = int(start_node_id)
    except (TypeError, ValueError):
        return jsonify({"ok": False, "error": "Invalid current_node_id."}), 400

    accessible_only = bool(data.get("accessible_only", row["accessible_only"]))
    blocked_edge_ids = data.get("blocked_edge_ids") or []
    reason = (data.get("reason") or "Route recalculated using current graph status.").strip()
    start_source = data.get("start_source", row["start_source"])
    prefer_alt = bool(data.get("prefer_alternative", False))

    calc = calculate_routes(
        row["building_id"], start_node_id, row["end_node_id"], accessible_only, blocked_edge_ids
    )
    if not calc["ok"]:
        return jsonify(calc), 404

    chosen = calc["primary_route"]
    if prefer_alt and calc["alternatives"]:
        chosen = calc["alternatives"][0]

    db.execute(
        """
        UPDATE navigation_sessions
        SET current_node_id = ?, current_step_index = 0,
            start_source = ?, accessible_only = ?,
            total_distance_m = ?, estimated_time_s = ?,
            route_json = ?, reroute_count = reroute_count + 1, status = 'active'
        WHERE id = ?
        """,
        (
            start_node_id,
            start_source,
            int(accessible_only),
            chosen["total_distance_m"],
            chosen["estimated_time_s"],
            json.dumps(chosen),
            session_id,
        ),
    )
    db.commit()
    return jsonify(
        {
            "ok": True,
            "session_id": session_id,
            "reason": reason,
            "route": chosen,
            "alternatives": calc["alternatives"],
            "blocked_edges": calc["blocked_edges"],
        }
    )
