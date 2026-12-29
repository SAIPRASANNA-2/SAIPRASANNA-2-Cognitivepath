"""Real Emergency SOS & Caregiver Notification Service (Twilio SMS, Resend Email, VAPID Web Push).

Honesty & safety guarantees:
- Never claims 'sent' or 'delivered' unless the external provider returns confirmation.
- Never fabricates GPS or indoor locations when unavailable.
- Enforces idempotency via unique `idempotency_key` and `incident_code`.
- Rate-limits repeated SOS creation (excluding idempotent retries).
- Respects user consent for location sharing.
- Never exposes API keys or private VAPID keys to clients.
"""

from __future__ import annotations

import json
import logging
import os
import re
import secrets
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Any

import requests

from services.supabase_client import get_supabase_admin

logger = logging.getLogger("cognitivepath.sos")

PHONE_RE = re.compile(r"^\+?[0-9][0-9\s\-()]{6,18}$")
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
IDEM_KEY_RE = re.compile(r"^[A-Za-z0-9\-_:.]{4,100}$")
INCIDENT_CODE_RE = re.compile(r"^[A-Za-z0-9\-_]{4,64}$")
TIMEOUT_S = 8
MAX_SOS_PER_5MIN = 3
MAX_TEST_PER_5MIN = 3
RATE_WINDOW_S = 300
MAX_DELIVERY_RETRIES = 2
MAX_ENDPOINT_LEN = 2048
MAX_KEY_LEN = 512

_test_rate_lock = threading.Lock()
_test_rate_hits: dict[str, list[float]] = {}

try:
    from pywebpush import webpush, WebPushException  # type: ignore
    PYWEBPUSH_AVAILABLE = True
except ImportError:
    webpush = None
    WebPushException = Exception
    PYWEBPUSH_AVAILABLE = False


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def _parse_utc(ts: str | None) -> datetime | None:
    if not ts:
        return None
    try:
        return datetime.strptime(ts[:19], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _is_missing_table_error(exc: Exception) -> bool:
    txt = str(exc).lower()
    return any(tok in txt for tok in ("pgrst205", "does not exist", "could not find the table"))


def _is_duplicate_key_error(exc: Exception) -> bool:
    """Detect PostgreSQL unique-constraint violation (SQLSTATE 23505) across PostgREST/APIError shapes."""
    code = str(getattr(exc, "code", "") or "").strip()
    if code == "23505":
        return True
    txt = str(exc).lower()
    return "23505" in txt or "duplicate key value violates unique constraint" in txt


def is_valid_incident_code(code: str) -> bool:
    return bool(INCIDENT_CODE_RE.match((code or "").strip()))


def reset_test_rate_limits() -> None:
    """Clear in-memory /sos/test rate-limit buckets (intended for automated tests)."""
    with _test_rate_lock:
        _test_rate_hits.clear()


def check_and_record_test_rate_limit(user_id: str) -> tuple[bool, int]:
    """Rate-limit /api/alerts/sos/test (max 3 per 5 min per user).

    Uses BOTH a thread-safe in-memory window (blocks rapid bypass even if alert history is cleared)
    AND persistent Supabase `alert_events` (alert_type='test') across serverless instances.
    Returns (allowed, retry_after_seconds).
    """
    uid = str(user_id)
    now_mono = time.monotonic()
    with _test_rate_lock:
        hits = [t for t in _test_rate_hits.get(uid, []) if now_mono - t < RATE_WINDOW_S]
        if len(hits) >= MAX_TEST_PER_5MIN:
            retry_after = max(1, int(RATE_WINDOW_S - (now_mono - hits[0])))
            _test_rate_hits[uid] = hits
            return False, retry_after

    # Cross-instance persistent check via existing alert_events table (no schema change needed)
    try:
        sb = get_supabase_admin()
        cutoff = (datetime.now(timezone.utc) - timedelta(seconds=RATE_WINDOW_S)).strftime("%Y-%m-%d %H:%M:%S")
        recent = (
            sb.table("alert_events")
            .select("id")
            .eq("user_id", uid)
            .eq("alert_type", "test")
            .eq("title", "SOS Test Notification")
            .gte("created_at", cutoff)
            .execute()
            .data or []
        )
        if len(recent) >= MAX_TEST_PER_5MIN:
            return False, RATE_WINDOW_S
        now_utc = _utc_now()
        sb.table("alert_events").insert({
            "user_id": uid,
            "alert_type": "test",
            "title": "SOS Test Notification",
            "message": "Rate-limited SOS provider configuration test.",
            "status": "dismissed",
            "metadata_json": json.dumps({"kind": "sos_test"}),
            "created_at": now_utc,
            "resolved_at": now_utc,
        }).execute()
    except Exception as exc:
        logger.warning("SOS test persistent rate-limit check unavailable: %s", exc)

    with _test_rate_lock:
        hits = [t for t in _test_rate_hits.get(uid, []) if now_mono - t < RATE_WINDOW_S]
        hits.append(now_mono)
        _test_rate_hits[uid] = hits
    return True, 0


def normalize_phone(raw: str) -> tuple[str, str]:
    s = (raw or "").strip()
    if not s:
        return "", ""
    if not PHONE_RE.match(s):
        return "", "Enter a valid phone number (7–15 digits, optional leading +)."
    cleaned = re.sub(r"[\s\-()]", "", s)
    digits = cleaned.lstrip("+")
    if not (7 <= len(digits) <= 15):
        return "", "Phone number must contain between 7 and 15 digits."
    return cleaned, ""


def validate_email(raw: str) -> tuple[str, str]:
    s = (raw or "").strip().lower()
    if not s:
        return "", ""
    if not EMAIL_RE.match(s) or len(s) > 160:
        return "", "Enter a valid email address."
    return s, ""


def get_provider_status() -> dict[str, Any]:
    """Return honest server-side channel readiness (never exposes secret values)."""
    tw_sid = bool((os.environ.get("TWILIO_ACCOUNT_SID") or "").strip())
    tw_tok = bool((os.environ.get("TWILIO_AUTH_TOKEN") or "").strip())
    tw_from = bool((os.environ.get("TWILIO_FROM_NUMBER") or "").strip())

    re_key = bool((os.environ.get("RESEND_API_KEY") or "").strip())
    re_from = bool((os.environ.get("RESEND_FROM_EMAIL") or "").strip())

    vapid_pub = (os.environ.get("VAPID_PUBLIC_KEY") or "").strip()
    vapid_priv = bool((os.environ.get("VAPID_PRIVATE_KEY") or "").strip())

    return {
        "sms": {
            "provider": "Twilio",
            "configured": tw_sid and tw_tok and tw_from,
            "missing": [
                k for k, ok in (
                    ("TWILIO_ACCOUNT_SID", tw_sid),
                    ("TWILIO_AUTH_TOKEN", tw_tok),
                    ("TWILIO_FROM_NUMBER", tw_from),
                ) if not ok
            ],
        },
        "email": {
            "provider": "Resend",
            "configured": re_key and re_from,
            "missing": [
                k for k, ok in (
                    ("RESEND_API_KEY", re_key),
                    ("RESEND_FROM_EMAIL", re_from),
                ) if not ok
            ],
        },
        "push": {
            "provider": "Web Push (VAPID)",
            "configured": bool(vapid_pub) and vapid_priv and PYWEBPUSH_AVAILABLE,
            "public_key": vapid_pub if (vapid_pub and vapid_priv and PYWEBPUSH_AVAILABLE) else "",
            "library_installed": PYWEBPUSH_AVAILABLE,
            "missing": [
                k for k, ok in (
                    ("VAPID_PUBLIC_KEY", bool(vapid_pub)),
                    ("VAPID_PRIVATE_KEY", vapid_priv),
                    ("pywebpush", PYWEBPUSH_AVAILABLE),
                ) if not ok
            ],
        },
    }


def _generate_incident_code() -> str:
    day = datetime.now(timezone.utc).strftime("%Y%m%d")
    token = secrets.token_hex(3).upper()
    return f"SOS-{day}-{token}"


def get_app_base_url() -> str:
    """Return configured public HTTPS base URL for caregiver acknowledgement links."""
    for key in ("APP_BASE_URL", "PUBLIC_APP_URL"):
        val = (os.environ.get(key) or "").strip().rstrip("/")
        if val.startswith("http://") or val.startswith("https://"):
            return val
    vercel_host = (os.environ.get("VERCEL_PROJECT_PRODUCTION_URL") or "").strip().strip("/")
    if vercel_host:
        return f"https://{vercel_host}"
    return ""


def mask_phone(phone: str) -> str:
    s = (phone or "").strip()
    if len(s) <= 4:
        return "****" if s else ""
    return f"***{s[-4:]}"


def mask_email(email: str) -> str:
    s = (email or "").strip()
    if "@" not in s:
        return "****" if s else ""
    local, dom = s.split("@", 1)
    head = local[0] if local else "*"
    return f"{head}***@{dom}"


def build_emergency_message(
    user_name: str,
    incident_code: str,
    timestamp_utc: str,
    location_label: str,
    location_status: str,
    destination_label: str = "",
    nav_mode: str = "not_navigating",
    is_test: bool = False,
    is_escalation: bool = False,
) -> str:
    """Format a clear, honest emergency alert without fabricating missing locations."""
    prefix = "[TEST] " if is_test else ("[ESCALATION] " if is_escalation else "")
    loc_text = location_label.strip() if (location_label and location_status != "unavailable") else "Location unavailable"
    mode_label = {
        "indoor": "Indoor",
        "outdoor": "Outdoor",
        "not_navigating": "Not navigating",
    }.get(nav_mode, "Not navigating")
    ts_display = timestamp_utc or _utc_now()
    lines = [
        f"{prefix}EMERGENCY ALERT – CognitivePath",
        "",
        f"{user_name or 'A CognitivePath user'} has triggered an emergency SOS." if not is_test else f"This is a [TEST] alert from CognitivePath for {user_name or 'your account'}.",
        "",
        f"Time (UTC): {ts_display}",
        f"Last available location: {loc_text}",
    ]
    if destination_label:
        lines.append(f"Destination: {destination_label}")
    lines.extend([
        f"Navigation status: {mode_label}",
        "",
        "Please contact the user immediately." if not is_test else "No real emergency was triggered. This checks notification delivery only.",
        "",
        f"Incident ID: {incident_code}",
    ])
    if not is_test:
        base_url = get_app_base_url()
        if base_url:
            lines.append(f"Acknowledge alert: {base_url}/caregiver#incident-{incident_code}")
        else:
            lines.append("Acknowledge alert: Open CognitivePath Family Support.")
    return "\n".join(lines)


def send_single_test_notification(
    user_id: str,
    user_name: str,
    phone: str = "",
    email: str = "",
    caregiver_id: int | None = None,
) -> tuple[dict[str, Any], int]:
    """Send an explicit [TEST] notification to ONE chosen target only (never broadcasts to all caregivers).

    Masks phone/email values in the returned JSON so caregiver contact details are never exposed.
    """
    uid = str(user_id)
    target_phone = ""
    target_email = ""
    target_label = "your test destination"

    if caregiver_id is not None:
        if int(caregiver_id) <= 0:
            return {"ok": False, "error": "Invalid caregiver_id."}, 400
        rows = (
            get_supabase_admin()
            .table("caregiver_contacts")
            .select("id, name, phone, email, notify_sms, notify_email, is_active")
            .eq("id", int(caregiver_id))
            .eq("user_id", uid)
            .limit(1)
            .execute()
            .data or []
        )
        if not rows:
            return {"ok": False, "error": "Caregiver contact not found."}, 404
        cg = rows[0]
        if not cg.get("is_active", 1):
            return {"ok": False, "error": "Selected caregiver contact is inactive."}, 400
        target_phone = (cg.get("phone") or "").strip() if cg.get("notify_sms", 1) else ""
        target_email = (cg.get("email") or "").strip() if cg.get("notify_email", 1) else ""
        target_label = cg.get("name") or "Selected Caregiver"
        if not target_phone and not target_email:
            return {"ok": False, "error": "Selected caregiver has no enabled SMS or email channel."}, 400
    else:
        if (phone or "").strip():
            norm_p, perr = normalize_phone(phone)
            if perr:
                return {"ok": False, "error": perr}, 400
            target_phone = norm_p
        if (email or "").strip():
            norm_e, eerr = validate_email(email)
            if eerr:
                return {"ok": False, "error": eerr}, 400
            target_email = norm_e
        if not target_phone and not target_email:
            return {
                "ok": False,
                "error": "Enter your own test phone number and/or email address (or select a single caregiver). Test alerts are never sent to all caregivers.",
            }, 400

    msg = build_emergency_message(
        user_name=user_name,
        incident_code="TEST-CHECK",
        timestamp_utc=_utc_now(),
        location_label="",
        location_status="unavailable",
        is_test=True,
    )
    results = []
    if target_phone:
        r = send_twilio_sms(target_phone, msg)
        results.append({
            "target": target_label,
            "recipient_masked": mask_phone(target_phone),
            "channel": "sms",
            **r,
        })
    if target_email:
        r = send_resend_email(target_email, f"[TEST] CognitivePath SOS Check – {user_name}", msg)
        results.append({
            "target": target_label,
            "recipient_masked": mask_email(target_email),
            "channel": "email",
            **r,
        })

    return {
        "ok": True,
        "providers": get_provider_status(),
        "results": results,
        "sent_count": sum(1 for r in results if r.get("status") == "sent"),
        "failed_count": sum(1 for r in results if r.get("status") == "failed"),
        "not_configured_count": sum(1 for r in results if r.get("status") == "not_configured"),
    }, 200


# ---------------- Real Provider Senders (REST, zero fake success) ----------------
def send_twilio_sms(to_phone: str, body: str) -> dict[str, Any]:
    sid = (os.environ.get("TWILIO_ACCOUNT_SID") or "").strip()
    tok = (os.environ.get("TWILIO_AUTH_TOKEN") or "").strip()
    frm = (os.environ.get("TWILIO_FROM_NUMBER") or "").strip()
    if not (sid and tok and frm):
        return {"status": "not_configured", "provider": "Twilio", "error": "Twilio SMS credentials are not configured on the server."}
    if not to_phone:
        return {"status": "skipped", "provider": "Twilio", "error": "Caregiver has no phone number."}
    try:
        resp = requests.post(
            f"https://api.twilio.com/2010-04-01/Accounts/{sid}/Messages.json",
            auth=(sid, tok),
            data={"From": frm, "To": to_phone, "Body": body[:1500]},
            timeout=TIMEOUT_S,
        )
        if 200 <= resp.status_code < 300:
            data = resp.json()
            return {"status": "sent", "provider": "Twilio", "provider_message_id": str(data.get("sid") or "")}
        logger.warning("Twilio SMS rejected: HTTP %s", resp.status_code)
        return {"status": "failed", "provider": "Twilio", "error": f"Twilio rejected the request (HTTP {resp.status_code})."}
    except Exception as exc:
        logger.warning("Twilio SMS error: %s", exc)
        return {"status": "failed", "provider": "Twilio", "error": "Twilio request failed due to a network or server error."}


def send_resend_email(to_email: str, subject: str, body: str) -> dict[str, Any]:
    api_key = (os.environ.get("RESEND_API_KEY") or "").strip()
    from_email = (os.environ.get("RESEND_FROM_EMAIL") or "").strip()
    if not (api_key and from_email):
        return {"status": "not_configured", "provider": "Resend", "error": "Resend email credentials are not configured on the server."}
    if not to_email:
        return {"status": "skipped", "provider": "Resend", "error": "Caregiver has no email address."}
    try:
        resp = requests.post(
            "https://api.resend.com/emails",
            headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
            json={"from": from_email, "to": [to_email], "subject": subject, "text": body},
            timeout=TIMEOUT_S,
        )
        if 200 <= resp.status_code < 300:
            data = resp.json()
            return {"status": "sent", "provider": "Resend", "provider_message_id": str(data.get("id") or "")}
        logger.warning("Resend email rejected: HTTP %s", resp.status_code)
        return {"status": "failed", "provider": "Resend", "error": f"Resend rejected the request (HTTP {resp.status_code})."}
    except Exception as exc:
        logger.warning("Resend email error: %s", exc)
        return {"status": "failed", "provider": "Resend", "error": "Resend request failed due to a network or server error."}


def send_web_push(subscription: dict[str, Any], payload: dict[str, Any]) -> dict[str, Any]:
    pub = (os.environ.get("VAPID_PUBLIC_KEY") or "").strip()
    priv = (os.environ.get("VAPID_PRIVATE_KEY") or "").strip()
    subj = (os.environ.get("VAPID_SUBJECT") or "mailto:support@cognitivepath.app").strip()
    if not (pub and priv and PYWEBPUSH_AVAILABLE and webpush is not None):
        return {"status": "not_configured", "provider": "Web Push (VAPID)", "error": "VAPID keys or pywebpush library are not configured on the server."}
    try:
        sub_info = {
            "endpoint": subscription["endpoint"],
            "keys": {"p256dh": subscription["p256dh"], "auth": subscription["auth"]},
        }
        webpush(
            subscription_info=sub_info,
            data=json.dumps(payload),
            vapid_private_key=priv,
            vapid_claims={"sub": subj},
            ttl=300,
        )
        return {"status": "sent", "provider": "Web Push (VAPID)", "provider_message_id": subscription["endpoint"][:80]}
    except WebPushException as exc:
        logger.warning("Web Push error: %s", exc)
        return {"status": "failed", "provider": "Web Push (VAPID)", "error": "Web Push delivery was rejected by the push service."}
    except Exception as exc:
        logger.warning("Web Push error: %s", exc)
        return {"status": "failed", "provider": "Web Push (VAPID)", "error": "Web Push delivery failed due to a server error."}


# ---------------- Caregiver Contacts CRUD ----------------
def list_caregivers(user_id: str) -> list[dict[str, Any]]:
    sb = get_supabase_admin()
    rows = (
        sb.table("caregiver_contacts")
        .select("*")
        .eq("user_id", str(user_id))
        .order("priority")
        .order("id")
        .execute()
        .data or []
    )
    return [
        {
            **r,
            "notify_sms": bool(r.get("notify_sms", 1)),
            "notify_email": bool(r.get("notify_email", 1)),
            "notify_push": bool(r.get("notify_push", 1)),
            "is_active": bool(r.get("is_active", 1)),
        }
        for r in rows
    ]


def upsert_caregiver(user_id: str, data: dict[str, Any], caregiver_id: int | None = None) -> tuple[dict[str, Any] | None, str]:
    name = (data.get("name") or "").strip()[:120]
    if len(name) < 2:
        return None, "Caregiver name is required (at least 2 characters)."
    phone, perr = normalize_phone(data.get("phone") or "")
    if perr:
        return None, perr
    email, eerr = validate_email(data.get("email") or "")
    if eerr:
        return None, eerr
    if not phone and not email:
        return None, "Provide at least a phone number or an email address for the caregiver."
    priority = (data.get("priority") or "primary").strip().lower()
    if priority not in ("primary", "backup"):
        priority = "primary"
    now = _utc_now()
    payload = {
        "user_id": str(user_id),
        "name": name,
        "relationship": (data.get("relationship") or "").strip()[:60],
        "phone": phone,
        "email": email,
        "priority": priority,
        "notify_sms": 1 if data.get("notify_sms", bool(phone)) else 0,
        "notify_email": 1 if data.get("notify_email", bool(email)) else 0,
        "notify_push": 1 if data.get("notify_push", True) else 0,
        "is_active": 1 if data.get("is_active", True) else 0,
        "updated_at": now,
    }
    sb = get_supabase_admin()
    if caregiver_id is not None:
        res = sb.table("caregiver_contacts").update(payload).eq("id", int(caregiver_id)).eq("user_id", str(user_id)).execute()
        if not res.data:
            return None, "Caregiver contact not found."
        return dict(res.data[0]), ""
    payload["created_at"] = now
    res = sb.table("caregiver_contacts").insert(payload).execute()
    return dict(res.data[0]), ""


def delete_caregiver(user_id: str, caregiver_id: int) -> bool:
    res = get_supabase_admin().table("caregiver_contacts").delete().eq("id", int(caregiver_id)).eq("user_id", str(user_id)).execute()
    return bool(res.data)


# ---------------- Push Subscriptions ----------------
def save_push_subscription(user_id: str, sub: dict[str, Any], user_agent: str = "") -> tuple[dict[str, Any] | None, str]:
    endpoint = (sub.get("endpoint") or "").strip()
    keys = sub.get("keys") if isinstance(sub.get("keys"), dict) else {}
    p256dh = (keys.get("p256dh") or "").strip()
    auth = (keys.get("auth") or "").strip()
    if (
        not endpoint.startswith("https://")
        or len(endpoint) > MAX_ENDPOINT_LEN
        or not p256dh
        or len(p256dh) > MAX_KEY_LEN
        or not auth
        or len(auth) > MAX_KEY_LEN
    ):
        return None, "Invalid Web Push subscription payload (HTTPS endpoint and valid keys required)."

    uid = str(user_id)
    sb = get_supabase_admin()

    # Validate optional caregiver_id belongs to the authenticated user
    cg_id = None
    raw_cg = sub.get("caregiver_id")
    if raw_cg not in (None, ""):
        if not str(raw_cg).isdigit():
            return None, "Invalid caregiver_id."
        cg_id = int(raw_cg)
        cg_rows = (
            sb.table("caregiver_contacts")
            .select("id")
            .eq("id", cg_id)
            .eq("user_id", uid)
            .limit(1)
            .execute()
            .data or []
        )
        if not cg_rows:
            return None, "Caregiver contact not found."

    payload = {
        "user_id": uid,
        "caregiver_id": cg_id,
        "endpoint": endpoint,
        "p256dh": p256dh,
        "auth": auth,
        "user_agent": (user_agent or "")[:240],
        "is_active": 1,
    }

    # Prevent cross-user endpoint takeover (service_role bypasses RLS!)
    existing = (
        sb.table("push_subscriptions")
        .select("id, user_id")
        .eq("endpoint", endpoint)
        .limit(1)
        .execute()
        .data or []
    )
    if existing:
        if str(existing[0].get("user_id")) != uid:
            return None, "This push subscription endpoint is already registered to another account."
        res = (
            sb.table("push_subscriptions")
            .update(payload)
            .eq("id", existing[0]["id"])
            .eq("user_id", uid)
            .execute()
        )
        return dict(res.data[0]) if res.data else payload, ""

    payload["created_at"] = _utc_now()
    try:
        res = sb.table("push_subscriptions").insert(payload).execute()
        return dict(res.data[0]) if res.data else payload, ""
    except Exception as exc:
        if not _is_duplicate_key_error(exc):
            raise
        # Race condition: re-verify ownership cleanly
        raced = (
            sb.table("push_subscriptions")
            .select("*")
            .eq("endpoint", endpoint)
            .limit(1)
            .execute()
            .data or []
        )
        if raced and str(raced[0].get("user_id")) != uid:
            return None, "This push subscription endpoint is already registered to another account."
        if raced:
            res = (
                sb.table("push_subscriptions")
                .update({k: v for k, v in payload.items() if k != "created_at"})
                .eq("id", raced[0]["id"])
                .eq("user_id", uid)
                .execute()
            )
            return dict(res.data[0]) if res.data else dict(raced[0]), ""
        return None, "Duplicate push subscription conflict."


def delete_push_subscription(user_id: str, endpoint: str) -> bool:
    ep = (endpoint or "").strip()
    if not ep or len(ep) > MAX_ENDPOINT_LEN:
        return False
    res = get_supabase_admin().table("push_subscriptions").delete().eq("user_id", str(user_id)).eq("endpoint", ep).execute()
    return bool(res.data)


# ---------------- Dispatch & Incident Lifecycle ----------------
def _record_status(incident_id: int, status: str, actor_user_id: str | None, actor_name: str, note: str) -> None:
    sb = get_supabase_admin()
    sb.table("sos_status_history").insert({
        "incident_id": incident_id,
        "status": status,
        "actor_user_id": actor_user_id,
        "actor_name": actor_name[:120],
        "note": note[:400],
        "created_at": _utc_now(),
    }).execute()


def _claim_and_send_delivery(
    sb,
    incident_id: int,
    caregiver_id: int,
    caregiver_name: str,
    channel: str,
    recipient: str,
    is_escalation: bool,
    sender_fn,
    now: str,
) -> dict[str, Any] | None:
    """Atomically claim a unique delivery row BEFORE calling external providers.

    If another concurrent worker already claimed this exact slot, PostgreSQL raises
    SQLSTATE 23505 via `idx_sos_deliveries_unique_send` and we return None without
    sending a duplicate SMS/email/push.
    """
    claim_row = {
        "incident_id": incident_id,
        "caregiver_id": caregiver_id,
        "caregiver_name": caregiver_name,
        "channel": channel,
        "recipient": recipient,
        "status": "pending",
        "provider": "",
        "provider_message_id": "",
        "error_message": "",
        "attempt_count": 1,
        "is_escalation": 1 if is_escalation else 0,
        "sent_at": None,
        "created_at": now,
    }
    try:
        inserted = sb.table("sos_notification_deliveries").insert(claim_row).execute().data or []
        claim_id = inserted[0]["id"] if inserted else None
    except Exception as exc:
        if _is_duplicate_key_error(exc):
            logger.info(
                "Skipped duplicate SOS delivery claim (23505): incident=%s caregiver=%s channel=%s esc=%s",
                incident_id, caregiver_id, channel, is_escalation,
            )
            return None
        raise

    res = sender_fn()
    upd = {
        "status": res["status"],
        "provider": res.get("provider", ""),
        "provider_message_id": res.get("provider_message_id", ""),
        "error_message": res.get("error", "")[:300],
        "sent_at": now if res["status"] == "sent" else None,
    }
    if claim_id is not None:
        try:
            sb.table("sos_notification_deliveries").update(upd).eq("id", claim_id).execute()
        except Exception as exc:
            logger.warning("Failed updating delivery row %s after provider call: %s", claim_id, exc)
    return {**claim_row, **({"id": claim_id} if claim_id is not None else {}), **upd}


def _dispatch_to_caregivers(
    incident: dict[str, Any],
    caregivers: list[dict[str, Any]],
    subscriptions: list[dict[str, Any]],
    subject: str,
    body_text: str,
    is_escalation: bool = False,
    test_mode: bool = False,
) -> list[dict[str, Any]]:
    sb = get_supabase_admin()
    now = _utc_now()
    existing_rows = (
        sb.table("sos_notification_deliveries")
        .select("caregiver_id, channel, recipient, is_escalation")
        .eq("incident_id", incident["id"])
        .execute()
        .data or []
    )
    already_sent = {
        (r.get("caregiver_id"), r.get("channel"), r.get("recipient"), bool(r.get("is_escalation")))
        for r in existing_rows
    }

    results: list[dict[str, Any]] = []
    for cg in caregivers:
        if not cg.get("is_active", True):
            continue
        # SMS
        if cg.get("notify_sms") and cg.get("phone"):
            dedup_key = (cg["id"], "sms", cg["phone"], is_escalation)
            if dedup_key not in already_sent:
                row = _claim_and_send_delivery(
                    sb, incident["id"], cg["id"], cg["name"], "sms", cg["phone"], is_escalation,
                    (lambda p=cg["phone"]: {"status": "sent", "provider": "test_mode", "provider_message_id": "test-sms"} if test_mode else send_twilio_sms(p, body_text)),
                    now,
                )
                if row is not None:
                    results.append(row)
        # Email
        if cg.get("notify_email") and cg.get("email"):
            dedup_key = (cg["id"], "email", cg["email"], is_escalation)
            if dedup_key not in already_sent:
                row = _claim_and_send_delivery(
                    sb, incident["id"], cg["id"], cg["name"], "email", cg["email"], is_escalation,
                    (lambda em=cg["email"]: {"status": "sent", "provider": "test_mode", "provider_message_id": "test-email"} if test_mode else send_resend_email(em, subject, body_text)),
                    now,
                )
                if row is not None:
                    results.append(row)
        # Web Push
        if cg.get("notify_push"):
            cg_subs = [s for s in subscriptions if s.get("is_active") and (s.get("caregiver_id") in (None, cg["id"]))]
            for sub in cg_subs:
                recip = sub["endpoint"][:120]
                dedup_key = (cg["id"], "push", recip, is_escalation)
                if dedup_key in already_sent:
                    continue
                payload = {
                    "title": subject,
                    "body": f"Incident {incident['incident_code']}: {incident.get('location_label') or 'Location unavailable'}",
                    "incident_code": incident["incident_code"],
                    "url": f"/caregiver#incident-{incident['incident_code']}",
                }
                row = _claim_and_send_delivery(
                    sb, incident["id"], cg["id"], cg["name"], "push", recip, is_escalation,
                    (lambda s=sub, pl=payload: {"status": "sent", "provider": "test_mode", "provider_message_id": "test-push"} if test_mode else send_web_push(s, pl)),
                    now,
                )
                if row is not None:
                    results.append(row)
    return results


def trigger_sos(
    user_id: str,
    user_name: str,
    data: dict[str, Any],
    test_mode: bool = False,
) -> tuple[dict[str, Any], int]:
    """Create an idempotent emergency incident & notify primary caregivers across configured channels."""
    sb = get_supabase_admin()
    idem_key = (data.get("idempotency_key") or "").strip()[:100]
    if not idem_key or not IDEM_KEY_RE.match(idem_key):
        return {"ok": False, "error": "A valid idempotency_key (4–100 alphanumeric, '-', '_', ':', '.') is required to prevent duplicate SOS alerts."}, 400

    # Idempotency check FIRST (before rate limiting)
    existing = (
        sb.table("emergency_incidents")
        .select("*")
        .eq("idempotency_key", idem_key)
        .eq("user_id", str(user_id))
        .limit(1)
        .execute()
        .data or []
    )
    if existing:
        inc = existing[0]
        prov_now = get_provider_status()
        any_prov = any(prov_now[k]["configured"] for k in ("sms", "email", "push"))
        inc_status = inc.get("status")
        if inc_status == "alert_sent":
            n_status = "sent"
            s_msg = "Emergency incident already recorded and sent via a configured provider."
        elif not any_prov and not test_mode:
            n_status = "not_configured"
            s_msg = "Emergency incident recorded. Remote caregiver notifications are unavailable because notification services are not configured."
        else:
            n_status = "failed" if inc_status == "delivery_failed" else "pending"
            s_msg = "Emergency incident already recorded."
        return {
            "ok": True,
            "duplicate": True,
            "incident": get_incident_detail(user_id, inc["incident_code"]),
            "notifications_status": n_status,
            "notifications_available": any_prov or test_mode,
            "status_message": s_msg,
            "providers": prov_now,
        }, 200

    # Simple rate limiting (max 3 new incidents per 5 minutes per user)
    cutoff = (datetime.now(timezone.utc) - timedelta(minutes=5)).strftime("%Y-%m-%d %H:%M:%S")
    recent = (
        sb.table("emergency_incidents")
        .select("id")
        .eq("user_id", str(user_id))
        .gte("created_at", cutoff)
        .execute()
        .data or []
    )
    if len(recent) >= MAX_SOS_PER_5MIN and not test_mode:
        return {"ok": False, "error": "Too many SOS triggers in the last 5 minutes. Wait briefly or check your active alert."}, 429

    # Explicit consent-aware location capture (never fabricates location!)
    share_loc = bool(data.get("share_location", False))
    lat = lon = acc = None
    loc_status = "unavailable"
    loc_label = ""
    loc_ts = None
    bid = None
    if share_loc:
        raw_status = (data.get("location_status") or "").strip().lower()
        if raw_status in ("verified_indoor", "outdoor_gps", "last_known"):
            loc_status = raw_status
        try:
            if data.get("latitude") not in (None, "") and data.get("longitude") not in (None, ""):
                lv, lov = float(data["latitude"]), float(data["longitude"])
                if -90 <= lv <= 90 and -180 <= lov <= 180:
                    lat, lon = round(lv, 6), round(lov, 6)
                    if loc_status == "unavailable":
                        loc_status = "outdoor_gps"
            if data.get("accuracy_m") not in (None, ""):
                acc = round(float(data["accuracy_m"]), 1)
        except (TypeError, ValueError):
            pass
        loc_label = (data.get("location_label") or "").strip()[:240]
        if lat is not None and lon is not None and not loc_label:
            loc_label = f"{lat}, {lon}"
        loc_ts = (data.get("location_timestamp") or _utc_now())[:32] if loc_status != "unavailable" else None
        if str(data.get("building_id") or "").isdigit():
            cand_bid = int(data["building_id"])
            try:
                b_exists = sb.table("buildings").select("id").eq("id", cand_bid).limit(1).execute().data or []
                bid = cand_bid if b_exists else None
            except Exception:
                bid = None

    nav_mode = (data.get("nav_mode") or "not_navigating").strip().lower()
    if nav_mode not in ("indoor", "outdoor", "not_navigating"):
        nav_mode = "not_navigating"
    dest_label = (data.get("destination_label") or "").strip()[:160]
    try:
        ack_timeout = max(1, min(60, int(data.get("ack_timeout_minutes") or 5)))
    except (TypeError, ValueError):
        ack_timeout = 5

    now = _utc_now()
    created = None
    code = ""
    for _attempt in range(2):
        code = _generate_incident_code()
        msg_text = build_emergency_message(
            user_name=user_name,
            incident_code=code,
            timestamp_utc=now,
            location_label=loc_label if share_loc else "",
            location_status=loc_status if share_loc else "unavailable",
            destination_label=dest_label,
            nav_mode=nav_mode,
            is_test=test_mode,
        )

        inc_row = {
            "incident_code": code,
            "idempotency_key": idem_key,
            "user_id": str(user_id),
            "status": "notification_processing",
            "location_status": loc_status if share_loc else "unavailable",
            "location_shared": 1 if share_loc else 0,
            "latitude": lat,
            "longitude": lon,
            "accuracy_m": acc,
            "location_label": loc_label,
            "location_timestamp": loc_ts,
            "building_id": bid,
            "block_name": (data.get("block_name") or "").strip()[:80] if share_loc else "",
            "floor_label": (data.get("floor_label") or "").strip()[:80] if share_loc else "",
            "landmark_label": (data.get("landmark_label") or "").strip()[:120] if share_loc else "",
            "destination_label": dest_label,
            "nav_mode": nav_mode,
            "ack_timeout_minutes": ack_timeout,
            "escalation_stage": "primary",
            "message_text": msg_text,
            "created_at": now,
            "updated_at": now,
        }
        try:
            created = sb.table("emergency_incidents").insert(inc_row).execute().data[0]
            break
        except Exception as exc:
            if not _is_duplicate_key_error(exc):
                raise
            # 1) Concurrent request with the same idempotency_key for this user -> return existing without re-sending!
            raced = (
                sb.table("emergency_incidents")
                .select("*")
                .eq("idempotency_key", idem_key)
                .eq("user_id", str(user_id))
                .limit(1)
                .execute()
                .data or []
            )
            if raced:
                return {"ok": True, "duplicate": True, "incident": get_incident_detail(user_id, raced[0]["incident_code"])}, 200
            # 2) Check whether the collision was on random incident_code (retry once) vs cross-user idempotency_key
            code_hit = (
                sb.table("emergency_incidents")
                .select("id")
                .eq("incident_code", code)
                .limit(1)
                .execute()
                .data or []
            )
            if code_hit and _attempt == 0:
                continue
            return {"ok": False, "error": "Duplicate idempotency_key conflict. Generate a new key and retry."}, 409

    if created is None:
        return {"ok": False, "error": "Unable to allocate a unique incident code. Please retry."}, 409
    _record_status(created["id"], "sos_triggered", user_id, user_name, "SOS confirmed by user.")
    _record_status(created["id"], "notification_processing", user_id, "System", "Dispatching alerts to primary caregivers.")

    prov = get_provider_status()
    any_provider_configured = test_mode or any(prov[k]["configured"] for k in ("sms", "email", "push"))

    all_cgs = list_caregivers(user_id)
    primary = [c for c in all_cgs if c["priority"] == "primary" and c["is_active"]]
    subs = sb.table("push_subscriptions").select("*").eq("user_id", str(user_id)).eq("is_active", 1).execute().data or []

    subject = f"{'[TEST] ' if test_mode else ''}EMERGENCY SOS – {user_name or 'CognitivePath User'} ({code})"
    deliveries = _dispatch_to_caregivers(created, primary, subs, subject, msg_text, is_escalation=False, test_mode=test_mode)

    sent_count = sum(1 for d in deliveries if d["status"] == "sent")
    any_sent = sent_count > 0

    if any_sent:
        final_status = "alert_sent"
        notifications_status = "sent"
        status_message = f"Emergency incident recorded. Provider accepted {sent_count}/{len(deliveries)} notification(s)."
        note = status_message
    elif not any_provider_configured:
        # Honest database-only state: NEVER pretend caregivers were notified and NEVER mark as broken failure
        final_status = "sos_triggered"
        notifications_status = "not_configured"
        status_message = (
            "Emergency incident recorded. Remote caregiver notifications are unavailable "
            "because notification services are not configured."
        )
        note = status_message
    else:
        final_status = "delivery_failed"
        notifications_status = "failed"
        status_message = (
            "Emergency incident recorded, but no active primary caregivers are configured for remote alerts. Please call your caregiver directly."
            if not primary
            else "Emergency incident recorded, but notification delivery failed. Please call your caregiver directly."
        )
        note = status_message

    sb.table("emergency_incidents").update({"status": final_status, "updated_at": _utc_now()}).eq("id", created["id"]).execute()
    _record_status(created["id"], final_status, None, "System", note)

    # Also mirror into existing `alert_events` so the incident appears in Family Support -> Alert History
    try:
        sb.table("alert_events").insert({
            "user_id": str(user_id),
            "alert_type": "inactivity",  # allowed by existing CHECK constraint without SQL changes
            "title": f"Emergency SOS ({code})",
            "message": status_message + (f" Location: {loc_label}." if (share_loc and loc_label) else " Location unavailable."),
            "status": "triggered",
            "building_id": bid,
            "node_id": None,
            "metadata_json": json.dumps({
                "kind": "emergency_sos",
                "incident_code": code,
                "incident_status": final_status,
                "notifications_status": notifications_status,
                "location_shared": bool(share_loc),
                "location_label": loc_label if share_loc else "",
            }),
            "created_at": now,
            "resolved_at": None,
        }).execute()
    except Exception as exc:
        logger.warning("Could not mirror SOS incident %s into alert_events: %s", code, exc)

    return {
        "ok": True,
        "duplicate": False,
        "incident": get_incident_detail(user_id, code),
        "deliveries_count": len(deliveries),
        "sent_count": sent_count,
        "notifications_status": notifications_status,
        "notifications_available": bool(any_provider_configured),
        "status_message": status_message,
        "providers": prov,
    }, 201


def escalate_incident(user_id: str, incident_code: str, actor_name: str = "System", force: bool = False, test_mode: bool = False) -> tuple[dict[str, Any], int]:
    """Notify backup caregivers if unacknowledged after ack_timeout_minutes (never repeats)."""
    if not is_valid_incident_code(incident_code):
        return {"ok": False, "error": "Invalid incident code."}, 400
    sb = get_supabase_admin()
    rows = sb.table("emergency_incidents").select("*").eq("incident_code", incident_code).eq("user_id", str(user_id)).limit(1).execute().data or []
    if not rows:
        return {"ok": False, "error": "Incident not found."}, 404
    inc = rows[0]
    if inc["status"] in ("acknowledged", "help_on_the_way", "resolved"):
        return {"ok": True, "escalated": False, "reason": f"Escalation stopped — incident is already '{inc['status']}'."}, 200
    if inc.get("escalation_stage") == "backup":
        return {"ok": True, "escalated": False, "reason": "Backup caregivers were already notified for this incident."}, 200

    created_dt = _parse_utc(inc.get("created_at"))
    timeout_m = int(inc.get("ack_timeout_minutes") or 5)
    if not force and created_dt and datetime.now(timezone.utc) < created_dt + timedelta(minutes=timeout_m):
        rem_s = int((created_dt + timedelta(minutes=timeout_m) - datetime.now(timezone.utc)).total_seconds())
        return {"ok": True, "escalated": False, "reason": f"Acknowledgement window still open ({rem_s}s remaining)."}, 200

    all_cgs = list_caregivers(user_id)
    backups = [c for c in all_cgs if c["priority"] == "backup" and c["is_active"]]
    subs = sb.table("push_subscriptions").select("*").eq("user_id", str(user_id)).eq("is_active", 1).execute().data or []
    subject = f"[ESCALATION] EMERGENCY SOS – {incident_code}"
    body_text = build_emergency_message(
        user_name=actor_name or "CognitivePath User",
        incident_code=incident_code,
        timestamp_utc=inc["created_at"],
        location_label=inc.get("location_label") or "",
        location_status=inc.get("location_status") or "unavailable",
        destination_label=inc.get("destination_label") or "",
        nav_mode=inc.get("nav_mode") or "not_navigating",
        is_escalation=True,
    )
    deliveries = _dispatch_to_caregivers(inc, backups, subs, subject, body_text, is_escalation=True, test_mode=test_mode)
    now = _utc_now()
    sb.table("emergency_incidents").update({"escalation_stage": "backup", "escalated_at": now, "updated_at": now}).eq("id", inc["id"]).execute()
    _record_status(
        inc["id"],
        inc["status"],
        None,
        actor_name,
        f"Escalated to {len(backups)} backup caregiver(s); {sum(1 for d in deliveries if d['status'] == 'sent')} sent."
        if backups else "Escalation checked — no backup caregivers configured.",
    )
    return {"ok": True, "escalated": True, "deliveries_count": len(deliveries), "incident": get_incident_detail(user_id, incident_code)}, 200


def update_incident_response(user_id: str, incident_code: str, new_status: str, actor_user_id: str, actor_name: str, note: str = "") -> tuple[dict[str, Any], int]:
    """Acknowledge, mark Help on the Way, or Resolve an incident (immediately stops escalation)."""
    if new_status not in ("acknowledged", "help_on_the_way", "resolved"):
        return {"ok": False, "error": "Invalid response status."}, 400
    if not is_valid_incident_code(incident_code):
        return {"ok": False, "error": "Invalid incident code."}, 400
    sb = get_supabase_admin()
    rows = sb.table("emergency_incidents").select("*").eq("incident_code", incident_code).eq("user_id", str(user_id)).limit(1).execute().data or []
    if not rows:
        return {"ok": False, "error": "Incident not found."}, 404
    inc = rows[0]
    if inc.get("status") == "resolved":
        if new_status == "resolved":
            return {"ok": True, "already_resolved": True, "reason": "Incident is already resolved.", "incident": get_incident_detail(user_id, incident_code)}, 200
        return {"ok": False, "error": "Incident is already resolved and cannot be reopened."}, 409
    now = _utc_now()
    upd: dict[str, Any] = {
        "status": new_status,
        "escalation_stage": "stopped",
        "updated_at": now,
    }
    if new_status in ("acknowledged", "help_on_the_way") and not inc.get("acknowledged_at"):
        upd["acknowledged_by"] = actor_name[:120]
        upd["acknowledged_at"] = now
    if new_status == "resolved":
        upd["resolved_at"] = now
        upd["resolution_note"] = (note or "").strip()[:400]
    sb.table("emergency_incidents").update(upd).eq("id", inc["id"]).execute()
    _record_status(inc["id"], new_status, actor_user_id, actor_name, note or f"Marked {new_status.replace('_', ' ')} — escalation stopped.")
    return {"ok": True, "incident": get_incident_detail(user_id, incident_code)}, 200


def get_incident_detail(user_id: str, incident_code: str) -> dict[str, Any] | None:
    if not is_valid_incident_code(incident_code):
        return None
    sb = get_supabase_admin()
    rows = sb.table("emergency_incidents").select("*").eq("incident_code", incident_code).eq("user_id", str(user_id)).limit(1).execute().data or []
    if not rows:
        return None
    inc = dict(rows[0])
    inc["deliveries"] = (
        sb.table("sos_notification_deliveries")
        .select("*")
        .eq("incident_id", inc["id"])
        .order("id")
        .execute()
        .data or []
    )
    inc["history"] = (
        sb.table("sos_status_history")
        .select("*")
        .eq("incident_id", inc["id"])
        .order("id")
        .execute()
        .data or []
    )
    return inc


def list_incidents(user_id: str, limit: int = 25) -> list[dict[str, Any]]:
    sb = get_supabase_admin()
    rows = (
        sb.table("emergency_incidents")
        .select("*")
        .eq("user_id", str(user_id))
        .order("id", desc=True)
        .limit(max(1, min(100, int(limit))))
        .execute()
        .data or []
    )
    out = []
    for raw in rows:
        inc = dict(raw)
        inc["deliveries"] = (
            sb.table("sos_notification_deliveries")
            .select("id, caregiver_name, channel, status, provider, error_message, is_escalation, sent_at")
            .eq("incident_id", inc["id"])
            .order("id")
            .execute()
            .data or []
        )
        inc["history"] = (
            sb.table("sos_status_history")
            .select("status, actor_name, note, created_at")
            .eq("incident_id", inc["id"])
            .order("id")
            .execute()
            .data or []
        )
        out.append(inc)
    return out
