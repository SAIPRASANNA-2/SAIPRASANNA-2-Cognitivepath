from flask import Blueprint, jsonify, request, session

from models.alerts import (
    clear_alert_history,
    create_reminder,
    delete_reminder,
    dismiss_reminder,
    get_alert_settings,
    get_reminder,
    list_alert_history,
    list_reminders,
    log_alert_event,
    mark_reminder_triggered,
    resolve_alert_event,
    snooze_reminder,
    update_reminder,
    upsert_alert_settings,
)
from routes.helpers import get_json_body, login_required

alerts_bp = Blueprint("alerts", __name__, url_prefix="/api/alerts")


@alerts_bp.route("/settings", methods=["GET"])
@login_required
def api_get_settings():
    return jsonify({"ok": True, "settings": get_alert_settings(session["user_id"])})


@alerts_bp.route("/settings", methods=["PUT", "PATCH", "POST"])
@login_required
def api_save_settings():
    data = get_json_body()
    settings = upsert_alert_settings(session["user_id"], data)
    return jsonify({"ok": True, "settings": settings})


@alerts_bp.route("/bundle", methods=["GET"])
@login_required
def api_bundle():
    """Single lightweight fetch for global alerts.js polling on authenticated pages."""
    uid = session["user_id"]
    return jsonify(
        {
            "ok": True,
            "settings": get_alert_settings(uid),
            "reminders": list_reminders(uid),
        }
    )


@alerts_bp.route("/reminders", methods=["GET"])
@login_required
def api_list_reminders():
    return jsonify({"ok": True, "reminders": list_reminders(session["user_id"])})


@alerts_bp.route("/reminders", methods=["POST"])
@login_required
def api_create_reminder():
    item, err = create_reminder(session["user_id"], get_json_body())
    if err:
        return jsonify({"ok": False, "error": err}), 400
    return jsonify({"ok": True, "reminder": item}), 201


@alerts_bp.route("/reminders/<int:reminder_id>", methods=["PUT", "PATCH"])
@login_required
def api_update_reminder(reminder_id: int):
    item, err = update_reminder(session["user_id"], reminder_id, get_json_body())
    if err:
        code = 404 if err == "Reminder not found." else 400
        return jsonify({"ok": False, "error": err}), code
    return jsonify({"ok": True, "reminder": item})


@alerts_bp.route("/reminders/<int:reminder_id>", methods=["DELETE"])
@login_required
def api_delete_reminder(reminder_id: int):
    if not delete_reminder(session["user_id"], reminder_id):
        return jsonify({"ok": False, "error": "Reminder not found."}), 404
    return jsonify({"ok": True})


@alerts_bp.route("/reminders/<int:reminder_id>/trigger", methods=["POST"])
@login_required
def api_trigger_reminder(reminder_id: int):
    data = get_json_body()
    stamp = str(data.get("trigger_stamp") or "").strip()[:32]
    if not stamp:
        return jsonify({"ok": False, "error": "trigger_stamp is required."}), 400
    claimed, payload = mark_reminder_triggered(session["user_id"], reminder_id, stamp)
    if payload is None:
        return jsonify({"ok": False, "error": "Reminder not found."}), 404
    return jsonify({"ok": True, "claimed": claimed, **(payload if isinstance(payload, dict) else {})})


@alerts_bp.route("/reminders/<int:reminder_id>/snooze", methods=["POST"])
@login_required
def api_snooze_reminder(reminder_id: int):
    data = get_json_body()
    try:
        mins = int(data.get("minutes", 5))
    except (TypeError, ValueError):
        mins = 5
    item = snooze_reminder(session["user_id"], reminder_id, mins)
    if not item:
        return jsonify({"ok": False, "error": "Reminder not found."}), 404
    return jsonify({"ok": True, "reminder": item})


@alerts_bp.route("/reminders/<int:reminder_id>/dismiss", methods=["POST"])
@login_required
def api_dismiss_reminder(reminder_id: int):
    data = get_json_body()
    ev_id = data.get("event_id")
    ev_id = int(ev_id) if str(ev_id or "").isdigit() else None
    item = dismiss_reminder(session["user_id"], reminder_id, ev_id)
    if not item:
        return jsonify({"ok": False, "error": "Reminder not found."}), 404
    return jsonify({"ok": True, "reminder": item})


@alerts_bp.route("/history", methods=["GET"])
@login_required
def api_history():
    alert_type = request.args.get("type", "", type=str).strip()
    limit = request.args.get("limit", 50, type=int)
    return jsonify({"ok": True, "events": list_alert_history(session["user_id"], alert_type, limit)})


@alerts_bp.route("/history", methods=["DELETE"])
@login_required
def api_clear_history():
    deleted = clear_alert_history(session["user_id"])
    return jsonify({"ok": True, "deleted": deleted})


@alerts_bp.route("/events", methods=["POST"])
@login_required
def api_log_event():
    data = get_json_body()
    bid = data.get("building_id")
    nid = data.get("node_id")
    ev = log_alert_event(
        session["user_id"],
        alert_type=(data.get("alert_type") or "inactivity").strip(),
        title=(data.get("title") or "Safety Alert").strip(),
        message=(data.get("message") or "").strip(),
        status=(data.get("status") or "triggered").strip(),
        building_id=int(bid) if str(bid or "").isdigit() else None,
        node_id=int(nid) if str(nid or "").isdigit() else None,
        metadata=data.get("metadata") if isinstance(data.get("metadata"), dict) else {},
    )
    return jsonify({"ok": True, "event": ev}), 201


@alerts_bp.route("/events/<int:event_id>", methods=["PATCH"])
@login_required
def api_resolve_event(event_id: int):
    data = get_json_body()
    status = (data.get("status") or "").strip()
    ev = resolve_alert_event(session["user_id"], event_id, status)
    if not ev:
        return jsonify({"ok": False, "error": "Alert event not found or invalid status."}), 404
    return jsonify({"ok": True, "event": ev})


@alerts_bp.route("/help-request", methods=["POST"])
@login_required
def api_help_request():
    """
    Consent-based 'I Need Help' action for users with cognitive accessibility needs.
    Logs a persistent support event in Supabase `alert_events` (using existing allowed
    alert_type='inactivity' + metadata kind='help_request') and ONLY records indoor
    location details when the user explicitly consents (`share_location=True`).
    """
    import re as _re

    data = get_json_body()
    share_loc = bool(data.get("share_location", False))
    reason = (data.get("reason") or "User tapped I Need Help").strip()[:200]
    location_label = (data.get("location_label") or "").strip()[:160] if share_loc else ""

    bid = data.get("building_id") if share_loc else None
    nid = data.get("node_id") if share_loc else None
    bid_int = int(bid) if str(bid or "").isdigit() else None
    nid_int = int(nid) if str(nid or "").isdigit() else None

    settings = get_alert_settings(session["user_id"])
    ec_name = (settings.get("emergency_contact_name") or "").strip()
    ec_rel = (settings.get("emergency_contact_relation") or "").strip()
    ec_phone = (settings.get("emergency_contact_phone") or "").strip()
    clean_tel = _re.sub(r"[^0-9+]", "", ec_phone)

    msg = "Support requested by user."
    if share_loc and location_label:
        msg = f"Support requested near {location_label}."
    elif not share_loc:
        msg = "Support requested (location not shared)."

    ev = log_alert_event(
        session["user_id"],
        alert_type="inactivity",
        title="I Need Help — Support Requested",
        message=msg,
        status="triggered",
        building_id=bid_int,
        node_id=nid_int,
        metadata={
            "kind": "help_request",
            "reason": reason,
            "location_shared": share_loc,
            "location_label": location_label,
            "emergency_contact_configured": bool(ec_phone),
        },
    )
    return jsonify(
        {
            "ok": True,
            "event": ev,
            "location_shared": share_loc,
            "emergency_contact": {
                "name": ec_name,
                "relation": ec_rel,
                "phone": ec_phone,
                "tel_href": f"tel:{clean_tel}" if clean_tel else "",
            },
            "reassurance": "Take your time — you are safe. Your help request has been recorded. Stay in a comfortable spot and reach out to your contact or a nearby staff member.",
        }
    ), 201
