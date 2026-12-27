"""SQLite data access helpers for Smart Memory & Safety Alerts."""

import json
import re
from datetime import datetime, timedelta

from database.database import get_db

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


def get_alert_settings(user_id: int) -> dict:
    db = get_db()
    row = db.execute("SELECT * FROM alert_settings WHERE user_id = ?", (user_id,)).fetchone()
    if not row:
        return {"user_id": user_id, **DEFAULT_SETTINGS, "updated_at": ""}
    d = dict(row)
    d["scheduled_enabled"] = bool(d["scheduled_enabled"])
    d["inactivity_enabled"] = bool(d["inactivity_enabled"])
    d["deviation_enabled"] = bool(d["deviation_enabled"])
    d["buzzer_enabled"] = bool(d["buzzer_enabled"])
    return d


def upsert_alert_settings(user_id: int, data: dict) -> dict:
    db = get_db()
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

    vals = (
        user_id,
        _bool_int("scheduled_enabled"),
        _bool_int("inactivity_enabled"),
        _bool_int("deviation_enabled"),
        _clamp_int("inactivity_minutes", 1, 120),
        _clamp_int("inactivity_cooldown_minutes", 1, 60),
        _bool_int("buzzer_enabled"),
        _clamp_float("buzzer_volume", 0.0, 1.0),
        lang,
        str(data.get("preferred_voice_key", current["preferred_voice_key"]) or "").strip()[:300],
        _clamp_float("voice_rate", 0.6, 1.5),
        _clamp_float("voice_volume", 0.0, 1.0),
        str(data.get("emergency_contact_name", current["emergency_contact_name"]) or "").strip()[:120],
        str(data.get("emergency_contact_phone", current["emergency_contact_phone"]) or "").strip()[:40],
        str(data.get("emergency_contact_relation", current["emergency_contact_relation"]) or "").strip()[:60],
    )
    db.execute(
        """
        INSERT INTO alert_settings (
            user_id, scheduled_enabled, inactivity_enabled, deviation_enabled,
            inactivity_minutes, inactivity_cooldown_minutes,
            buzzer_enabled, buzzer_volume,
            preferred_language, preferred_voice_key, voice_rate, voice_volume,
            emergency_contact_name, emergency_contact_phone, emergency_contact_relation,
            updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, datetime('now'))
        ON CONFLICT(user_id) DO UPDATE SET
            scheduled_enabled = excluded.scheduled_enabled,
            inactivity_enabled = excluded.inactivity_enabled,
            deviation_enabled = excluded.deviation_enabled,
            inactivity_minutes = excluded.inactivity_minutes,
            inactivity_cooldown_minutes = excluded.inactivity_cooldown_minutes,
            buzzer_enabled = excluded.buzzer_enabled,
            buzzer_volume = excluded.buzzer_volume,
            preferred_language = excluded.preferred_language,
            preferred_voice_key = excluded.preferred_voice_key,
            voice_rate = excluded.voice_rate,
            voice_volume = excluded.voice_volume,
            emergency_contact_name = excluded.emergency_contact_name,
            emergency_contact_phone = excluded.emergency_contact_phone,
            emergency_contact_relation = excluded.emergency_contact_relation,
            updated_at = datetime('now')
        """,
        vals,
    )
    db.commit()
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


def _serialize_reminder(row) -> dict:
    d = dict(row)
    d["is_enabled"] = bool(d["is_enabled"])
    try:
        d["days"] = json.loads(d.get("days_json") or "[0,1,2,3,4,5,6]")
    except Exception:
        d["days"] = [0, 1, 2, 3, 4, 5, 6]
    return d


def list_reminders(user_id: int) -> list[dict]:
    db = get_db()
    rows = db.execute(
        """
        SELECT r.*, b.name AS building_name, n.label AS node_label
        FROM scheduled_reminders r
        LEFT JOIN buildings b ON b.id = r.target_building_id
        LEFT JOIN navigation_nodes n ON n.id = r.target_node_id
        WHERE r.user_id = ?
        ORDER BY r.reminder_time ASC, r.id ASC
        """,
        (user_id,),
    ).fetchall()
    return [_serialize_reminder(r) for r in rows]


def get_reminder(user_id: int, reminder_id: int) -> dict | None:
    db = get_db()
    row = db.execute(
        """
        SELECT r.*, b.name AS building_name, n.label AS node_label
        FROM scheduled_reminders r
        LEFT JOIN buildings b ON b.id = r.target_building_id
        LEFT JOIN navigation_nodes n ON n.id = r.target_node_id
        WHERE r.id = ? AND r.user_id = ?
        """,
        (reminder_id, user_id),
    ).fetchone()
    return _serialize_reminder(row) if row else None


def create_reminder(user_id: int, data: dict) -> tuple[dict | None, str]:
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

    db = get_db()
    cur = db.execute(
        """
        INSERT INTO scheduled_reminders (
            user_id, title, message, reminder_time, days_json,
            target_building_id, target_node_id, is_enabled
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (user_id, title, message, rtime, json.dumps(days), bid, nid, is_enabled),
    )
    db.commit()
    return get_reminder(user_id, cur.lastrowid), ""


def update_reminder(user_id: int, reminder_id: int, data: dict) -> tuple[dict | None, str]:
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

    db = get_db()
    db.execute(
        """
        UPDATE scheduled_reminders
        SET title = ?, message = ?, reminder_time = ?, days_json = ?,
            target_building_id = ?, target_node_id = ?, is_enabled = ?,
            updated_at = datetime('now')
        WHERE id = ? AND user_id = ?
        """,
        (title, message, rtime, json.dumps(days), bid, nid, is_enabled, reminder_id, user_id),
    )
    db.commit()
    return get_reminder(user_id, reminder_id), ""


def delete_reminder(user_id: int, reminder_id: int) -> bool:
    db = get_db()
    cur = db.execute("DELETE FROM scheduled_reminders WHERE id = ? AND user_id = ?", (reminder_id, user_id))
    db.commit()
    return cur.rowcount > 0


def snooze_reminder(user_id: int, reminder_id: int, minutes: int = 5) -> dict | None:
    existing = get_reminder(user_id, reminder_id)
    if not existing:
        return None
    minutes = max(1, min(60, int(minutes or 5)))
    until = (datetime.now() + timedelta(minutes=minutes)).strftime("%Y-%m-%d %H:%M")
    db = get_db()
    db.execute(
        "UPDATE scheduled_reminders SET snooze_until = ?, updated_at = datetime('now') WHERE id = ? AND user_id = ?",
        (until, reminder_id, user_id),
    )
    db.commit()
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


def mark_reminder_triggered(user_id: int, reminder_id: int, trigger_stamp: str) -> tuple[bool, dict | None]:
    """Atomically claim a reminder minute slot so multiple tabs never fire the same reminder twice."""
    existing = get_reminder(user_id, reminder_id)
    if not existing:
        return False, None
    if existing.get("last_triggered_on") == trigger_stamp:
        return False, existing
    db = get_db()
    db.execute(
        "UPDATE scheduled_reminders SET last_triggered_on = ?, snooze_until = NULL, updated_at = datetime('now') WHERE id = ? AND user_id = ?",
        (trigger_stamp, reminder_id, user_id),
    )
    db.commit()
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


def dismiss_reminder(user_id: int, reminder_id: int, event_id: int | None = None) -> dict | None:
    existing = get_reminder(user_id, reminder_id)
    if not existing:
        return None
    db = get_db()
    db.execute(
        "UPDATE scheduled_reminders SET snooze_until = NULL, updated_at = datetime('now') WHERE id = ? AND user_id = ?",
        (reminder_id, user_id),
    )
    db.commit()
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
    user_id: int,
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
    resolved_sql = "datetime('now')" if status != "triggered" else "NULL"
    db = get_db()
    cur = db.execute(
        f"""
        INSERT INTO alert_events (
            user_id, alert_type, title, message, status,
            building_id, node_id, metadata_json, resolved_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, {resolved_sql})
        """,
        (
            user_id,
            alert_type,
            (title or "Alert")[:140],
            (message or "")[:400],
            status,
            building_id,
            node_id,
            json.dumps(metadata or {}),
        ),
    )
    db.commit()
    row = db.execute("SELECT * FROM alert_events WHERE id = ?", (cur.lastrowid,)).fetchone()
    return dict(row) if row else {}


def resolve_alert_event(user_id: int, event_id: int, status: str) -> dict | None:
    if status not in ("dismissed", "snoozed", "resumed", "guide_back", "rerouted"):
        return None
    db = get_db()
    db.execute(
        "UPDATE alert_events SET status = ?, resolved_at = datetime('now') WHERE id = ? AND user_id = ?",
        (status, event_id, user_id),
    )
    db.commit()
    row = db.execute("SELECT * FROM alert_events WHERE id = ? AND user_id = ?", (event_id, user_id)).fetchone()
    return dict(row) if row else None


def list_alert_history(user_id: int, alert_type: str = "", limit: int = 50) -> list[dict]:
    db = get_db()
    limit = max(1, min(200, int(limit or 50)))
    if alert_type in ("scheduled", "inactivity", "deviation", "test"):
        rows = db.execute(
            """
            SELECT e.*, b.name AS building_name, n.label AS node_label
            FROM alert_events e
            LEFT JOIN buildings b ON b.id = e.building_id
            LEFT JOIN navigation_nodes n ON n.id = e.node_id
            WHERE e.user_id = ? AND e.alert_type = ?
            ORDER BY e.id DESC LIMIT ?
            """,
            (user_id, alert_type, limit),
        ).fetchall()
    else:
        rows = db.execute(
            """
            SELECT e.*, b.name AS building_name, n.label AS node_label
            FROM alert_events e
            LEFT JOIN buildings b ON b.id = e.building_id
            LEFT JOIN navigation_nodes n ON n.id = e.node_id
            WHERE e.user_id = ?
            ORDER BY e.id DESC LIMIT ?
            """,
            (user_id, limit),
        ).fetchall()
    return [dict(r) for r in rows]


def clear_alert_history(user_id: int) -> int:
    db = get_db()
    cur = db.execute("DELETE FROM alert_events WHERE user_id = ?", (user_id,))
    db.commit()
    return cur.rowcount
