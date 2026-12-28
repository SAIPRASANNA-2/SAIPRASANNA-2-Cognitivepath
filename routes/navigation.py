"""Indoor routing & navigation session lifecycle API (Supabase)."""

import json
from datetime import datetime, timezone

from flask import Blueprint, jsonify, session

from models.navigation import get_building_graph
from routes.helpers import get_json_body, login_required
from services.route_service import calculate_routes
from services.supabase_client import get_supabase_admin

navigation_bp = Blueprint("navigation", __name__, url_prefix="/api/navigation")


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def _load_owned_session(session_id: int):
    sb = get_supabase_admin()
    res = (
        sb.table("navigation_sessions")
        .select("*, buildings(name)")
        .eq("id", int(session_id))
        .limit(1)
        .execute()
    )
    if not res.data:
        return None
    row = dict(res.data[0])
    if str(row["user_id"]) != str(session["user_id"]) and session.get("user_role") != "admin":
        return None
    b = row.pop("buildings", None) or {}
    row["building_name"] = b.get("name") or "" if isinstance(b, dict) else ""
    return row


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
        "GPS Building Entrance Estimate",
        "Motion Estimate (Anchored)",
        "Camera Landmark Identified",
        "BLE Beacon Detected",
        "Wi-Fi Position Detected",
        "Wi-Fi RTT Detected",
        "Simulated Demo Position",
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

    start_label = (data.get("start_label") or chosen["nodes"][0]["label"]).strip()
    end_label = (data.get("end_label") or chosen["nodes"][-1]["label"]).strip()

    sb = get_supabase_admin()
    res = (
        sb.table("navigation_sessions")
        .insert(
            {
                "user_id": str(session["user_id"]),
                "building_id": building_id,
                "start_node_id": start_node_id,
                "end_node_id": end_node_id,
                "start_label": start_label,
                "end_label": end_label,
                "start_source": start_source,
                "accessible_only": int(accessible_only or chosen["is_accessible"]),
                "total_distance_m": chosen["total_distance_m"],
                "estimated_time_s": chosen["estimated_time_s"],
                "route_json": json.dumps(chosen),
                "status": "active",
                "current_node_id": start_node_id,
                "current_step_index": 0,
                "reroute_count": 0,
                "started_at": _utc_now(),
            }
        )
        .execute()
    )
    sid = res.data[0]["id"]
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
    item = _load_owned_session(session_id)
    if not item:
        return jsonify({"ok": False, "error": "Navigation session not found."}), 404
    item["route"] = json.loads(item.get("route_json") or "{}")
    return jsonify({"ok": True, "session": item})


@navigation_bp.route("/sessions/<int:session_id>", methods=["PATCH"])
@login_required
def api_update_session(session_id: int):
    row = _load_owned_session(session_id)
    if not row:
        return jsonify({"ok": False, "error": "Navigation session not found."}), 404

    data = get_json_body()
    new_status = data.get("status", row["status"])
    if new_status not in ("active", "paused", "completed", "cancelled"):
        return jsonify({"ok": False, "error": "Invalid session status."}), 400

    sb = get_supabase_admin()
    current_node_id = data.get("current_node_id", row["current_node_id"])
    if current_node_id is not None and current_node_id != "":
        try:
            current_node_id = int(current_node_id)
        except (TypeError, ValueError):
            return jsonify({"ok": False, "error": "Invalid current_node_id."}), 400
        exists = sb.table("navigation_nodes").select("id").eq("id", current_node_id).limit(1).execute().data
        if not exists:
            return jsonify({"ok": False, "error": "Referenced navigation node does not exist."}), 400
    else:
        current_node_id = row["current_node_id"]

    current_step_index = data.get("current_step_index", row["current_step_index"])
    try:
        current_step_index = max(0, int(current_step_index))
    except (TypeError, ValueError):
        current_step_index = row["current_step_index"]

    upd = {
        "status": new_status,
        "current_node_id": current_node_id,
        "current_step_index": current_step_index,
    }
    if new_status == "completed":
        upd["completed_at"] = _utc_now()
    sb.table("navigation_sessions").update(upd).eq("id", int(session_id)).execute()
    return jsonify({"ok": True, "session_id": session_id, "status": new_status})


@navigation_bp.route("/sessions/<int:session_id>/recalculate", methods=["POST"])
@login_required
def api_recalculate_session(session_id: int):
    row = _load_owned_session(session_id)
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

    sb = get_supabase_admin()
    sb.table("navigation_sessions").update(
        {
            "current_node_id": start_node_id,
            "current_step_index": 0,
            "start_source": start_source,
            "accessible_only": int(accessible_only),
            "total_distance_m": chosen["total_distance_m"],
            "estimated_time_s": chosen["estimated_time_s"],
            "route_json": json.dumps(chosen),
            "reroute_count": int(row.get("reroute_count") or 0) + 1,
            "status": "active",
        }
    ).eq("id", int(session_id)).execute()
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
