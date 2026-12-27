from flask import Blueprint, jsonify, request, session

from database.database import get_db
from routes.helpers import get_json_body, login_required
from services.analytics_service import get_analytics_summary

history_bp = Blueprint("history", __name__, url_prefix="/api")


@history_bp.route("/history", methods=["GET"])
@login_required
def api_history():
    db = get_db()
    status_filter = request.args.get("status", "").strip()
    clauses = ["s.user_id = ?"]
    params = [session["user_id"]]
    if status_filter in ("active", "paused", "completed", "cancelled"):
        clauses.append("s.status = ?")
        params.append(status_filter)

    rows = db.execute(
        f"""
        SELECT s.id, s.building_id, s.start_node_id, s.end_node_id,
               s.start_label, s.end_label, s.start_source, s.accessible_only,
               s.total_distance_m, s.estimated_time_s, s.status,
               s.current_step_index, s.reroute_count, s.started_at, s.completed_at,
               b.name AS building_name
        FROM navigation_sessions s
        JOIN buildings b ON b.id = s.building_id
        WHERE {' AND '.join(clauses)}
        ORDER BY s.started_at DESC, s.id DESC
        LIMIT 100
        """,
        params,
    ).fetchall()
    return jsonify({"ok": True, "sessions": [dict(r) for r in rows]})


@history_bp.route("/history/<int:session_id>", methods=["DELETE"])
@login_required
def api_delete_history(session_id: int):
    db = get_db()
    row = db.execute(
        "SELECT id FROM navigation_sessions WHERE id = ? AND (user_id = ? OR ? = 'admin')",
        (session_id, session["user_id"], session.get("user_role")),
    ).fetchone()
    if not row:
        return jsonify({"ok": False, "error": "Session not found."}), 404
    db.execute("DELETE FROM navigation_sessions WHERE id = ?", (session_id,))
    db.commit()
    return jsonify({"ok": True, "deleted": session_id})


@history_bp.route("/analytics", methods=["GET"])
@login_required
def api_analytics():
    scope = request.args.get("scope", "user")
    if scope == "global" and session.get("user_role") == "admin":
        data = get_analytics_summary(user_id=None)
    else:
        data = get_analytics_summary(user_id=session["user_id"])
    return jsonify({"ok": True, "analytics": data})


@history_bp.route("/saved-routes", methods=["GET"])
@login_required
def api_list_saved_routes():
    db = get_db()
    rows = db.execute(
        """
        SELECT sr.*, b.name AS building_name, b.code AS building_code
        FROM saved_routes sr
        JOIN buildings b ON b.id = sr.building_id
        WHERE sr.user_id = ?
        ORDER BY sr.created_at DESC, sr.id DESC
        """,
        (session["user_id"],),
    ).fetchall()
    return jsonify({"ok": True, "saved_routes": [dict(r) for r in rows]})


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

    db = get_db()
    n_start = db.execute("SELECT label FROM navigation_nodes WHERE id = ?", (start_node_id,)).fetchone()
    n_end = db.execute("SELECT label FROM navigation_nodes WHERE id = ?", (end_node_id,)).fetchone()
    if not n_start or not n_end:
        return jsonify({"ok": False, "error": "Start or destination node does not exist."}), 404

    start_label = (data.get("start_label") or n_start["label"]).strip()
    end_label = (data.get("end_label") or n_end["label"]).strip()
    label = (data.get("label") or f"{start_label} → {end_label}").strip()
    acc = 1 if data.get("accessible_only") else 0

    existing = db.execute(
        """
        SELECT id FROM saved_routes
        WHERE user_id = ? AND building_id = ? AND start_node_id = ? AND end_node_id = ? AND accessible_only = ?
        """,
        (session["user_id"], building_id, start_node_id, end_node_id, acc),
    ).fetchone()
    if existing:
        return jsonify({"ok": True, "id": existing["id"], "already_saved": True})

    cur = db.execute(
        """
        INSERT INTO saved_routes (user_id, building_id, start_node_id, end_node_id, start_label, end_label, label, accessible_only)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (session["user_id"], building_id, start_node_id, end_node_id, start_label, end_label, label, acc),
    )
    db.commit()
    return jsonify({"ok": True, "id": cur.lastrowid, "already_saved": False}), 201


@history_bp.route("/saved-routes/<int:route_id>", methods=["DELETE"])
@login_required
def api_delete_saved_route(route_id: int):
    db = get_db()
    row = db.execute(
        "SELECT id FROM saved_routes WHERE id = ? AND user_id = ?",
        (route_id, session["user_id"]),
    ).fetchone()
    if not row:
        return jsonify({"ok": False, "error": "Saved route not found."}), 404
    db.execute("DELETE FROM saved_routes WHERE id = ?", (route_id,))
    db.commit()
    return jsonify({"ok": True, "deleted": route_id})
