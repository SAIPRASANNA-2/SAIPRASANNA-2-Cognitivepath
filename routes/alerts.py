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


# ---------------- Real Emergency SOS & Caregiver Alert System ----------------
def _sos_json_dict() -> dict:
    body = get_json_body()
    return body if isinstance(body, dict) else {}


def _sos_schema_missing_resp():
    return jsonify({
        "ok": False,
        "migration_required": True,
        "error": (
            "Emergency SOS tables are not created in Supabase yet. "
            "Run database/migrations/20261229_add_sos_caregiver_system.sql in Supabase SQL Editor first."
        ),
    }), 503


def _sos_handle_exception(exc: Exception, context: str):
    import logging
    from services.sos_service import _is_missing_table_error

    if _is_missing_table_error(exc):
        return _sos_schema_missing_resp()
    logging.getLogger("cognitivepath.sos").exception("SOS endpoint error in %s", context)
    return jsonify({"ok": False, "error": "An unexpected error occurred while processing the SOS request."}), 500


@alerts_bp.route("/sos/status", methods=["GET"])
@login_required
def api_sos_status():
    from services.sos_service import get_provider_status

    try:
        settings = get_alert_settings(session["user_id"])
    except Exception as exc:
        return _sos_handle_exception(exc, "sos_status")
    return jsonify({
        "ok": True,
        "providers": get_provider_status(),
        "ack_timeout_minutes": int(settings.get("sos_ack_timeout_minutes") or 5),
        "emergency_contact": {
            "name": settings.get("emergency_contact_name") or "",
            "relation": settings.get("emergency_contact_relation") or "",
            "phone": settings.get("emergency_contact_phone") or "",
        },
    })


@alerts_bp.route("/sos/caregivers", methods=["GET"])
@login_required
def api_sos_list_caregivers():
    from services.sos_service import list_caregivers

    try:
        return jsonify({"ok": True, "caregivers": list_caregivers(session["user_id"])})
    except Exception as exc:
        return _sos_handle_exception(exc, "list_caregivers")


@alerts_bp.route("/sos/caregivers", methods=["POST"])
@login_required
def api_sos_create_caregiver():
    from services.sos_service import upsert_caregiver

    try:
        cg, err = upsert_caregiver(session["user_id"], _sos_json_dict())
    except Exception as exc:
        return _sos_handle_exception(exc, "create_caregiver")
    if err:
        return jsonify({"ok": False, "error": err}), 400
    return jsonify({"ok": True, "caregiver": cg}), 201


@alerts_bp.route("/sos/caregivers/<int:caregiver_id>", methods=["PUT", "PATCH"])
@login_required
def api_sos_update_caregiver(caregiver_id: int):
    from services.sos_service import upsert_caregiver

    if caregiver_id <= 0:
        return jsonify({"ok": False, "error": "Invalid caregiver ID."}), 400
    try:
        cg, err = upsert_caregiver(session["user_id"], _sos_json_dict(), caregiver_id=caregiver_id)
    except Exception as exc:
        return _sos_handle_exception(exc, "update_caregiver")
    if err:
        return jsonify({"ok": False, "error": err}), (404 if "not found" in err.lower() else 400)
    return jsonify({"ok": True, "caregiver": cg})


@alerts_bp.route("/sos/caregivers/<int:caregiver_id>", methods=["DELETE"])
@login_required
def api_sos_delete_caregiver(caregiver_id: int):
    from services.sos_service import delete_caregiver

    if caregiver_id <= 0:
        return jsonify({"ok": False, "error": "Invalid caregiver ID."}), 400
    try:
        ok = delete_caregiver(session["user_id"], caregiver_id)
    except Exception as exc:
        return _sos_handle_exception(exc, "delete_caregiver")
    if not ok:
        return jsonify({"ok": False, "error": "Caregiver contact not found."}), 404
    return jsonify({"ok": True, "deleted": caregiver_id})


@alerts_bp.route("/sos/push/subscribe", methods=["POST"])
@login_required
def api_sos_push_subscribe():
    from services.sos_service import save_push_subscription

    try:
        sub, err = save_push_subscription(
            session["user_id"],
            _sos_json_dict(),
            user_agent=request.headers.get("User-Agent", ""),
        )
    except Exception as exc:
        return _sos_handle_exception(exc, "push_subscribe")
    if err:
        low = err.lower()
        code = 409 if "already registered" in low or "conflict" in low else (404 if "not found" in low else 400)
        return jsonify({"ok": False, "error": err}), code
    return jsonify({"ok": True, "subscription": {"endpoint": sub.get("endpoint", "")}}), 201


@alerts_bp.route("/sos/push/subscribe", methods=["DELETE"])
@login_required
def api_sos_push_unsubscribe():
    from services.sos_service import delete_push_subscription

    endpoint = (_sos_json_dict().get("endpoint") or "").strip()
    if not endpoint:
        return jsonify({"ok": False, "error": "endpoint is required."}), 400
    try:
        delete_push_subscription(session["user_id"], endpoint)
    except Exception as exc:
        return _sos_handle_exception(exc, "push_unsubscribe")
    return jsonify({"ok": True})


@alerts_bp.route("/sos/trigger", methods=["POST"])
@login_required
def api_sos_trigger():
    from routes.helpers import get_live_current_user
    from services.sos_service import trigger_sos

    data = _sos_json_dict()
    if data.get("confirmed") is not True:
        return jsonify({"ok": False, "error": "Explicit SOS confirmation is required before triggering alerts."}), 400
    user = get_live_current_user() or {}
    uname = user.get("full_name") or session.get("user_name") or "CognitivePath User"
    try:
        res, code = trigger_sos(session["user_id"], uname, data, test_mode=False)
    except Exception as exc:
        return _sos_handle_exception(exc, "trigger_sos")
    return jsonify(res), code


@alerts_bp.route("/sos/test", methods=["POST"])
@login_required
def api_sos_test():
    """Send an explicit [TEST] notification through configured real providers (rate-limited, never fakes success)."""
    from routes.helpers import get_live_current_user
    from services.sos_service import (
        build_emergency_message,
        check_and_record_test_rate_limit,
        get_provider_status,
        list_caregivers,
        send_resend_email,
        send_twilio_sms,
    )

    allowed, retry_after = check_and_record_test_rate_limit(session["user_id"])
    if not allowed:
        resp = jsonify({
            "ok": False,
            "error": "Too many test notifications sent in the last 5 minutes. Please wait before retrying.",
            "retry_after_seconds": retry_after,
        })
        resp.headers["Retry-After"] = str(retry_after)
        return resp, 429

    user = get_live_current_user() or {}
    uname = user.get("full_name") or "CognitivePath User"
    prov = get_provider_status()
    try:
        cgs = [c for c in list_caregivers(session["user_id"]) if c["is_active"]]
    except Exception as exc:
        return _sos_handle_exception(exc, "test_sos")
    msg = build_emergency_message(
        user_name=uname,
        incident_code="TEST-CHECK",
        timestamp_utc="",
        location_label="",
        location_status="unavailable",
        is_test=True,
    )
    results = []
    for cg in cgs:
        if cg.get("notify_sms") and cg.get("phone"):
            r = send_twilio_sms(cg["phone"], msg)
            results.append({"caregiver": cg["name"], "channel": "sms", **r})
        if cg.get("notify_email") and cg.get("email"):
            r = send_resend_email(cg["email"], f"[TEST] CognitivePath SOS Check – {uname}", msg)
            results.append({"caregiver": cg["name"], "channel": "email", **r})
    return jsonify({
        "ok": True,
        "providers": prov,
        "caregivers_checked": len(cgs),
        "results": results,
        "sent_count": sum(1 for r in results if r.get("status") == "sent"),
    })


@alerts_bp.route("/sos/incidents", methods=["GET"])
@login_required
def api_sos_list_incidents():
    from services.sos_service import list_incidents

    limit = max(1, min(100, request.args.get("limit", 25, type=int) or 25))
    try:
        return jsonify({"ok": True, "incidents": list_incidents(session["user_id"], limit=limit)})
    except Exception as exc:
        return _sos_handle_exception(exc, "list_incidents")


@alerts_bp.route("/sos/incidents/<string:incident_code>", methods=["GET"])
@login_required
def api_sos_get_incident(incident_code: str):
    from services.sos_service import get_incident_detail, is_valid_incident_code

    if not is_valid_incident_code(incident_code):
        return jsonify({"ok": False, "error": "Invalid incident code."}), 400
    try:
        inc = get_incident_detail(session["user_id"], incident_code)
    except Exception as exc:
        return _sos_handle_exception(exc, "get_incident")
    if not inc:
        return jsonify({"ok": False, "error": "Incident not found."}), 404
    return jsonify({"ok": True, "incident": inc})


@alerts_bp.route("/sos/incidents/<string:incident_code>/acknowledge", methods=["POST"])
@login_required
def api_sos_acknowledge(incident_code: str):
    from routes.helpers import get_live_current_user
    from services.sos_service import is_valid_incident_code, update_incident_response

    if not is_valid_incident_code(incident_code):
        return jsonify({"ok": False, "error": "Invalid incident code."}), 400
    data = _sos_json_dict()
    status = "help_on_the_way" if data.get("help_on_the_way") is True else "acknowledged"
    user = get_live_current_user() or {}
    actor = str(data.get("actor_name") or user.get("full_name") or "Caregiver").strip()[:120]
    note = str(data.get("note") or "").strip()[:400]
    try:
        res, code = update_incident_response(
            session["user_id"], incident_code, status, session["user_id"], actor, note
        )
    except Exception as exc:
        return _sos_handle_exception(exc, "acknowledge_incident")
    return jsonify(res), code


@alerts_bp.route("/sos/incidents/<string:incident_code>/resolve", methods=["POST"])
@login_required
def api_sos_resolve(incident_code: str):
    from routes.helpers import get_live_current_user
    from services.sos_service import is_valid_incident_code, update_incident_response

    if not is_valid_incident_code(incident_code):
        return jsonify({"ok": False, "error": "Invalid incident code."}), 400
    data = _sos_json_dict()
    user = get_live_current_user() or {}
    actor = str(data.get("actor_name") or user.get("full_name") or "Caregiver").strip()[:120]
    note = str(data.get("note") or "").strip()[:400]
    try:
        res, code = update_incident_response(
            session["user_id"], incident_code, "resolved", session["user_id"], actor, note
        )
    except Exception as exc:
        return _sos_handle_exception(exc, "resolve_incident")
    return jsonify(res), code


@alerts_bp.route("/sos/incidents/<string:incident_code>/escalate", methods=["POST"])
@login_required
def api_sos_escalate(incident_code: str):
    from routes.helpers import get_live_current_user
    from services.sos_service import escalate_incident, is_valid_incident_code

    if not is_valid_incident_code(incident_code):
        return jsonify({"ok": False, "error": "Invalid incident code."}), 400
    data = _sos_json_dict()
    user = get_live_current_user() or {}
    actor = str(user.get("full_name") or "System")[:120]
    try:
        res, code = escalate_incident(
            session["user_id"], incident_code, actor_name=actor, force=(data.get("force") is True)
        )
    except Exception as exc:
        return _sos_handle_exception(exc, "escalate_incident")
    return jsonify(res), code
