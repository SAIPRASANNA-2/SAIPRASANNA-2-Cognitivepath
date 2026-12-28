"""Navigation history, analytics, and saved routes API (Supabase)."""

from datetime import datetime, timezone

from flask import Blueprint, jsonify, request, session

from routes.helpers import get_json_body, is_current_user_admin, login_required
from services.analytics_service import get_analytics_summary
from services.supabase_client import get_supabase_admin

history_bp = Blueprint("history", __name__, url_prefix="/api")


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


@history_bp.route("/history", methods=["GET"])
@login_required
def api_history():
    sb = get_supabase_admin()
    status_filter = request.args.get("status", "").strip()
    q = (
        sb.table("navigation_sessions")
        .select(
            "id, building_id, start_node_id, end_node_id, start_label, end_label, "
            "start_source, accessible_only, total_distance_m, estimated_time_s, status, "
            "current_step_index, reroute_count, started_at, completed_at, buildings(name)"
        )
        .eq("user_id", str(session["user_id"]))
    )
    if status_filter in ("active", "paused", "completed", "cancelled"):
        q = q.eq("status", status_filter)
    res = q.order("started_at", desc=True).order("id", desc=True).limit(100).execute()
    out = []
    for raw in res.data or []:
        d = dict(raw)
        b = d.pop("buildings", None) or {}
        d["building_name"] = b.get("name") or "" if isinstance(b, dict) else ""
        out.append(d)
    return jsonify({"ok": True, "sessions": out})


@history_bp.route("/history/<int:session_id>", methods=["DELETE"])
@login_required
def api_delete_history(session_id: int):
    sb = get_supabase_admin()
    q = sb.table("navigation_sessions").select("id, user_id").eq("id", int(session_id)).limit(1).execute()
    if not q.data:
        return jsonify({"ok": False, "error": "Session not found."}), 404
    row = q.data[0]
    if str(row["user_id"]) != str(session["user_id"]) and not is_current_user_admin():
        return jsonify({"ok": False, "error": "Session not found."}), 404
    sb.table("navigation_sessions").delete().eq("id", int(session_id)).execute()
    return jsonify({"ok": True, "deleted": session_id})


@history_bp.route("/analytics", methods=["GET"])
@login_required
def api_analytics():
    scope = request.args.get("scope", "user")
    if scope == "global" and is_current_user_admin():
        data = get_analytics_summary(user_id=None)
    else:
        data = get_analytics_summary(user_id=str(session["user_id"]))
    return jsonify({"ok": True, "analytics": data})


@history_bp.route("/saved-routes", methods=["GET"])
@login_required
def api_list_saved_routes():
    sb = get_supabase_admin()
    res = (
        sb.table("saved_routes")
        .select("*, buildings(name, code)")
        .eq("user_id", str(session["user_id"]))
        .order("created_at", desc=True)
        .order("id", desc=True)
        .execute()
    )
    out = []
    for raw in res.data or []:
        d = dict(raw)
        b = d.pop("buildings", None) or {}
        d["building_name"] = b.get("name") or "" if isinstance(b, dict) else ""
        d["building_code"] = b.get("code") or "" if isinstance(b, dict) else ""
        out.append(d)
    return jsonify({"ok": True, "saved_routes": out})


@history_bp.route("/saved-routes", methods=["POST"])
@login_required
def api_save_route():
    data = get_json_body()
    try:
        building_id = int(data.get("building_id"))
        start_node_id = int(data.get("start_node_id"))
        end_node_id = int(data.get("end_node_id"))
    except (TypeError, ValueError):
        return jsonify({"ok": False, "error": "Valid building_id, start_node_id, and end_node_id are required."}), 400
    if start_node_id == end_node_id:
        return jsonify({"ok": False, "error": "Start and destination must be different."}), 400

    sb = get_supabase_admin()
    n_start = sb.table("navigation_nodes").select("label").eq("id", start_node_id).limit(1).execute().data
    n_end = sb.table("navigation_nodes").select("label").eq("id", end_node_id).limit(1).execute().data
    if not n_start or not n_end:
        return jsonify({"ok": False, "error": "Start or destination node does not exist."}), 404

    start_label = (data.get("start_label") or n_start[0]["label"]).strip()
    end_label = (data.get("end_label") or n_end[0]["label"]).strip()
    label = (data.get("label") or f"{start_label} → {end_label}").strip()
    acc = 1 if data.get("accessible_only") else 0
    uid = str(session["user_id"])

    existing = (
        sb.table("saved_routes")
        .select("id")
        .eq("user_id", uid)
        .eq("building_id", building_id)
        .eq("start_node_id", start_node_id)
        .eq("end_node_id", end_node_id)
        .eq("accessible_only", acc)
        .limit(1)
        .execute()
        .data
    )
    if existing:
        return jsonify({"ok": True, "id": existing[0]["id"], "already_saved": True})

    res = (
        sb.table("saved_routes")
        .insert(
            {
                "user_id": uid,
                "building_id": building_id,
                "start_node_id": start_node_id,
                "end_node_id": end_node_id,
                "start_label": start_label,
                "end_label": end_label,
                "label": label,
                "accessible_only": acc,
                "created_at": _utc_now(),
            }
        )
        .execute()
    )
    return jsonify({"ok": True, "id": res.data[0]["id"], "already_saved": False}), 201


@history_bp.route("/saved-routes/<int:route_id>", methods=["DELETE"])
@login_required
def api_delete_saved_route(route_id: int):
    sb = get_supabase_admin()
    row = (
        sb.table("saved_routes")
        .select("id")
        .eq("id", int(route_id))
        .eq("user_id", str(session["user_id"]))
        .limit(1)
        .execute()
        .data
    )
    if not row:
        return jsonify({"ok": False, "error": "Saved route not found."}), 404
    sb.table("saved_routes").delete().eq("id", int(route_id)).execute()
    return jsonify({"ok": True, "deleted": route_id})
