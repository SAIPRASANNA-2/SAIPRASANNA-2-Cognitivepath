"""Supabase data access helpers for Smart Memory & Safety Alerts."""

import json
import re
from datetime import datetime, timedelta, timezone

from services.supabase_client import get_supabase_admin

TIME_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")

DEFAULT_SETTINGS = {
    "scheduled_enabled": 1,
    "inactivity_enabled": 1,
    "deviation_enabled": 1,
    "inactivity_minutes": 5,
    "inactivity_cooldown_minutes": 5,
    "buzzer_enabled": 1,
    "buzzer_volume": 0.85,
    "preferred_language": "en",
    "preferred_voice_key": "",
    "voice_rate": 0.95,
    "voice_volume": 1.0,
    "emergency_contact_name": "",
    "emergency_contact_phone": "",
    "emergency_contact_relation": "",
}


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def get_alert_settings(user_id: str) -> dict:
    sb = get_supabase_admin()
    res = (
        sb.table("alert_settings")
        .select("*")
        .eq("user_id", str(user_id))
        .limit(1)
        .execute()
    )
    if not res.data:
        return {"user_id": str(user_id), **DEFAULT_SETTINGS, "updated_at": ""}
    d = dict(res.data[0])
    d["scheduled_enabled"] = bool(d["scheduled_enabled"])
    d["inactivity_enabled"] = bool(d["inactivity_enabled"])
    d["deviation_enabled"] = bool(d["deviation_enabled"])
    d["buzzer_enabled"] = bool(d["buzzer_enabled"])
    return d


def upsert_alert_settings(user_id: str, data: dict) -> dict:
    sb = get_supabase_admin()
    current = get_alert_settings(user_id)

    def _bool_int(key: str) -> int:
        val = data.get(key, current[key])
        return 1 if str(val).lower() in ("1", "true", "yes", "on") or val is True or val == 1 else 0

    def _clamp_int(key: str, lo: int, hi: int) -> int:
        try:
            return max(lo, min(hi, int(data.get(key, current[key]))))
        except (TypeError, ValueError):
            return int(current[key])

    def _clamp_float(key: str, lo: float, hi: float) -> float:
        try:
            return round(max(lo, min(hi, float(data.get(key, current[key])))), 2)
        except (TypeError, ValueError):
            return float(current[key])

    lang = str(data.get("preferred_language", current["preferred_language"]) or "en").strip().lower()[:10]
    if not re.match(r"^[a-z]{2,3}(-[a-z0-9]{2,8})?$", lang):
        lang = "en"

    payload = {
        "user_id": str(user_id),
        "scheduled_enabled": _bool_int("scheduled_enabled"),
        "inactivity_enabled": _bool_int("inactivity_enabled"),
        "deviation_enabled": _bool_int("deviation_enabled"),
        "inactivity_minutes": _clamp_int("inactivity_minutes", 1, 120),
        "inactivity_cooldown_minutes": _clamp_int("inactivity_cooldown_minutes", 1, 60),
        "buzzer_enabled": _bool_int("buzzer_enabled"),
        "buzzer_volume": _clamp_float("buzzer_volume", 0.0, 1.0),
        "preferred_language": lang,
        "preferred_voice_key": str(data.get("preferred_voice_key", current["preferred_voice_key"]) or "").strip()[:300],
        "voice_rate": _clamp_float("voice_rate", 0.6, 1.5),
        "voice_volume": _clamp_float("voice_volume", 0.0, 1.0),
        "emergency_contact_name": str(data.get("emergency_contact_name", current["emergency_contact_name"]) or "").strip()[:120],
        "emergency_contact_phone": str(data.get("emergency_contact_phone", current["emergency_contact_phone"]) or "").strip()[:40],
        "emergency_contact_relation": str(data.get("emergency_contact_relation", current["emergency_contact_relation"]) or "").strip()[:60],
        "updated_at": _utc_now(),
    }
    sb.table("alert_settings").upsert(payload, on_conflict="user_id").execute()
    return get_alert_settings(user_id)


def _normalize_days(days_raw) -> list[int]:
    if isinstance(days_raw, str):
        try:
            days_raw = json.loads(days_raw)
        except Exception:
            days_raw = []
    if not isinstance(days_raw, list):
        return [0, 1, 2, 3, 4, 5, 6]
    cleaned = sorted({int(d) for d in days_raw if str(d).isdigit() and 0 <= int(d) <= 6})
    return cleaned if cleaned else [0, 1, 2, 3, 4, 5, 6]


def _serialize_reminder(row: dict) -> dict:
    d = dict(row)
    b = d.pop("buildings", None) or {}
    n = d.pop("navigation_nodes", None) or {}
    d["building_name"] = b.get("name") or "" if isinstance(b, dict) else ""
    d["node_label"] = n.get("label") or "" if isinstance(n, dict) else ""
    d["is_enabled"] = bool(d["is_enabled"])
    try:
        d["days"] = json.loads(d.get("days_json") or "[0,1,2,3,4,5,6]")
    except Exception:
        d["days"] = [0, 1, 2, 3, 4, 5, 6]
    return d


def list_reminders(user_id: str) -> list[dict]:
    sb = get_supabase_admin()
    res = (
        sb.table("scheduled_reminders")
        .select("*, buildings(name), navigation_nodes(label)")
        .eq("user_id", str(user_id))
        .order("reminder_time")
        .order("id")
        .execute()
    )
    return [_serialize_reminder(r) for r in (res.data or [])]


def get_reminder(user_id: str, reminder_id: int) -> dict | None:
    sb = get_supabase_admin()
    res = (
        sb.table("scheduled_reminders")
        .select("*, buildings(name), navigation_nodes(label)")
        .eq("id", int(reminder_id))
        .eq("user_id", str(user_id))
        .limit(1)
        .execute()
    )
    return _serialize_reminder(res.data[0]) if res.data else None


def create_reminder(user_id: str, data: dict) -> tuple[dict | None, str]:
    title = (data.get("title") or "").strip()[:140]
    message = (data.get("message") or "").strip()[:400]
    rtime = (data.get("reminder_time") or "").strip()
    if len(title) < 2:
        return None, "Please enter a reminder title (at least 2 characters)."
    if not TIME_RE.match(rtime):
        return None, "Reminder time must be in 24-hour HH:MM format (e.g. 09:30)."

    days = _normalize_days(data.get("days", [0, 1, 2, 3, 4, 5, 6]))
    is_enabled = 1 if data.get("is_enabled", True) else 0
    bid = data.get("target_building_id")
    nid = data.get("target_node_id")
    bid = int(bid) if str(bid or "").isdigit() else None
    nid = int(nid) if str(nid or "").isdigit() else None

    sb = get_supabase_admin()
    now = _utc_now()
    res = (
        sb.table("scheduled_reminders")
        .insert(
            {
                "user_id": str(user_id),
                "title": title,
                "message": message,
                "reminder_time": rtime,
                "days_json": json.dumps(days),
                "target_building_id": bid,
                "target_node_id": nid,
                "is_enabled": is_enabled,
                "created_at": now,
                "updated_at": now,
            }
        )
        .execute()
    )
    new_id = res.data[0]["id"] if res.data else None
    return (get_reminder(user_id, new_id) if new_id is not None else None), ""


def update_reminder(user_id: str, reminder_id: int, data: dict) -> tuple[dict | None, str]:
    existing = get_reminder(user_id, reminder_id)
    if not existing:
        return None, "Reminder not found."

    title = (data.get("title", existing["title"]) or "").strip()[:140]
    message = (data.get("message", existing["message"]) or "").strip()[:400]
    rtime = (data.get("reminder_time", existing["reminder_time"]) or "").strip()
    if len(title) < 2:
        return None, "Please enter a reminder title (at least 2 characters)."
    if not TIME_RE.match(rtime):
        return None, "Reminder time must be in 24-hour HH:MM format."

    days = _normalize_days(data.get("days", existing["days"]))
    is_enabled_raw = data.get("is_enabled", existing["is_enabled"])
    is_enabled = 1 if (is_enabled_raw is True or is_enabled_raw == 1 or str(is_enabled_raw).lower() in ("1", "true", "on")) else 0

    bid = data.get("target_building_id", existing["target_building_id"])
    nid = data.get("target_node_id", existing["target_node_id"])
    bid = int(bid) if bid not in (None, "") and str(bid).isdigit() else None
    nid = int(nid) if nid not in (None, "") and str(nid).isdigit() else None

    sb = get_supabase_admin()
    (
        sb.table("scheduled_reminders")
        .update(
            {
                "title": title,
                "message": message,
                "reminder_time": rtime,
                "days_json": json.dumps(days),
                "target_building_id": bid,
                "target_node_id": nid,
                "is_enabled": is_enabled,
                "updated_at": _utc_now(),
            }
        )
        .eq("id", int(reminder_id))
        .eq("user_id", str(user_id))
        .execute()
    )
    return get_reminder(user_id, reminder_id), ""


def delete_reminder(user_id: str, reminder_id: int) -> bool:
    sb = get_supabase_admin()
    res = (
        sb.table("scheduled_reminders")
        .delete()
        .eq("id", int(reminder_id))
        .eq("user_id", str(user_id))
        .execute()
    )
    return bool(res.data)


def snooze_reminder(user_id: str, reminder_id: int, minutes: int = 5) -> dict | None:
    existing = get_reminder(user_id, reminder_id)
    if not existing:
        return None
    minutes = max(1, min(60, int(minutes or 5)))
    until = (datetime.now() + timedelta(minutes=minutes)).strftime("%Y-%m-%d %H:%M")
    sb = get_supabase_admin()
    (
        sb.table("scheduled_reminders")
        .update({"snooze_until": until, "updated_at": _utc_now()})
        .eq("id", int(reminder_id))
        .eq("user_id", str(user_id))
        .execute()
    )
    log_alert_event(
        user_id,
        "scheduled",
        existing["title"],
        f"Snoozed for {minutes} minute(s) until {until}.",
        status="snoozed",
        building_id=existing.get("target_building_id"),
        node_id=existing.get("target_node_id"),
        metadata={"reminder_id": reminder_id, "snooze_minutes": minutes},
    )
    return get_reminder(user_id, reminder_id)


def mark_reminder_triggered(user_id: str, reminder_id: int, trigger_stamp: str) -> tuple[bool, dict | None]:
    existing = get_reminder(user_id, reminder_id)
    if not existing:
        return False, None
    if existing.get("last_triggered_on") == trigger_stamp:
        return False, existing
    sb = get_supabase_admin()
    (
        sb.table("scheduled_reminders")
        .update(
            {
                "last_triggered_on": trigger_stamp,
                "snooze_until": None,
                "updated_at": _utc_now(),
            }
        )
        .eq("id", int(reminder_id))
        .eq("user_id", str(user_id))
        .execute()
    )
    ev = log_alert_event(
        user_id,
        "scheduled",
        existing["title"],
        existing["message"] or f"Scheduled reminder at {existing['reminder_time']}.",
        status="triggered",
        building_id=existing.get("target_building_id"),
        node_id=existing.get("target_node_id"),
        metadata={"reminder_id": reminder_id, "trigger_stamp": trigger_stamp},
    )
    return True, {"reminder": get_reminder(user_id, reminder_id), "event": ev}


def dismiss_reminder(user_id: str, reminder_id: int, event_id: int | None = None) -> dict | None:
    existing = get_reminder(user_id, reminder_id)
    if not existing:
        return None
    sb = get_supabase_admin()
    (
        sb.table("scheduled_reminders")
        .update({"snooze_until": None, "updated_at": _utc_now()})
        .eq("id", int(reminder_id))
        .eq("user_id", str(user_id))
        .execute()
    )
    if event_id:
        resolve_alert_event(user_id, event_id, "dismissed")
    else:
        log_alert_event(
            user_id,
            "scheduled",
            existing["title"],
            "Reminder dismissed by user.",
            status="dismissed",
            building_id=existing.get("target_building_id"),
            node_id=existing.get("target_node_id"),
            metadata={"reminder_id": reminder_id},
        )
    return get_reminder(user_id, reminder_id)


def log_alert_event(
    user_id: str,
    alert_type: str,
    title: str,
    message: str = "",
    status: str = "triggered",
    building_id: int | None = None,
    node_id: int | None = None,
    metadata: dict | None = None,
) -> dict:
    if alert_type not in ("scheduled", "inactivity", "deviation", "test"):
        alert_type = "scheduled"
    if status not in ("triggered", "dismissed", "snoozed", "resumed", "guide_back", "rerouted"):
        status = "triggered"
    now = _utc_now()
    sb = get_supabase_admin()
    res = (
        sb.table("alert_events")
        .insert(
            {
                "user_id": str(user_id),
                "alert_type": alert_type,
                "title": (title or "Alert")[:140],
                "message": (message or "")[:400],
                "status": status,
                "building_id": building_id,
                "node_id": node_id,
                "metadata_json": json.dumps(metadata or {}),
                "created_at": now,
                "resolved_at": now if status != "triggered" else None,
            }
        )
        .execute()
    )
    return dict(res.data[0]) if res.data else {}


def resolve_alert_event(user_id: str, event_id: int, status: str) -> dict | None:
    if status not in ("dismissed", "snoozed", "resumed", "guide_back", "rerouted"):
        return None
    sb = get_supabase_admin()
    res = (
        sb.table("alert_events")
        .update({"status": status, "resolved_at": _utc_now()})
        .eq("id", int(event_id))
        .eq("user_id", str(user_id))
        .execute()
    )
    return dict(res.data[0]) if res.data else None


def list_alert_history(user_id: str, alert_type: str = "", limit: int = 50) -> list[dict]:
    sb = get_supabase_admin()
    limit = max(1, min(200, int(limit or 50)))
    q = (
        sb.table("alert_events")
        .select("*, buildings(name), navigation_nodes(label)")
        .eq("user_id", str(user_id))
    )
    if alert_type in ("scheduled", "inactivity", "deviation", "test"):
        q = q.eq("alert_type", alert_type)
    res = q.order("id", desc=True).limit(limit).execute()
    out = []
    for raw in res.data or []:
        d = dict(raw)
        b = d.pop("buildings", None) or {}
        n = d.pop("navigation_nodes", None) or {}
        d["building_name"] = b.get("name") or "" if isinstance(b, dict) else ""
        d["node_label"] = n.get("label") or "" if isinstance(n, dict) else ""
        out.append(d)
    return out


def clear_alert_history(user_id: str) -> int:
    sb = get_supabase_admin()
    res = sb.table("alert_events").delete().eq("user_id", str(user_id)).execute()
    return len(res.data or [])
