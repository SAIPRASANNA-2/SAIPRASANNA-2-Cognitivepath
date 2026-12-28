import os
import re
import secrets
import uuid
from functools import wraps
from pathlib import Path

from flask import current_app, g, jsonify, redirect, request, session, url_for
from werkzeug.utils import secure_filename


def get_csrf_token() -> str:
    if "csrf_token" not in session:
        session["csrf_token"] = secrets.token_hex(32)
    return session["csrf_token"]


def inspect_csrf() -> tuple[bool, str, dict]:
    """Validate CSRF token and return (is_valid, reason_code, safe_meta_booleans).

    Never includes actual token values, cookies, passwords, or secret keys in metadata.
    """
    has_session_cookie = bool(request.cookies.get(current_app.config.get("SESSION_COOKIE_NAME", "session")))
    expected = session.get("csrf_token")
    hdr_tok = request.headers.get("X-CSRF-Token")
    form_tok = request.form.get("csrf_token")
    json_tok = (request.get_json(silent=True) or {}).get("csrf_token") if request.is_json else None
    provided = hdr_tok or form_tok or json_tok

    meta = {
        "has_session_cookie": has_session_cookie,
        "has_session_csrf": bool(expected),
        "has_header_token": bool(hdr_tok),
        "has_form_token": bool(form_tok),
        "has_json_token": bool(json_tok),
        "has_env_secret_key": bool(current_app.config.get("HAS_ENV_SECRET_KEY")),
    }
    if not has_session_cookie:
        return False, "missing_session_cookie", meta
    if not expected:
        return False, "session_unreadable_or_missing_csrf", meta
    if not provided:
        return False, "missing_submitted_token", meta
    if not secrets.compare_digest(str(expected), str(provided)):
        return False, "token_mismatch", meta
    return True, "ok", meta


def verify_csrf() -> bool:
    ok, _reason, _meta = inspect_csrf()
    return ok


def is_api_request() -> bool:
    return request.path.startswith("/api/") or request.accept_mimetypes.best == "application/json"


def get_live_current_user():
    """Fetch the signed-in user's live profile from Supabase (cached per request on `g`).

    Also synchronizes `session['user_role']` so both role promotions and demotions take
    effect immediately instead of staying stuck on a stale session cookie. Fails closed.
    """
    if "user_id" not in session:
        return None
    if hasattr(g, "_cp_live_user"):
        return g._cp_live_user
    user = None
    try:
        from models.user import find_user_by_id

        user = find_user_by_id(session["user_id"])
    except Exception:
        user = None
    if user:
        role = user.get("role") or "user"
        if session.get("user_role") != role:
            session["user_role"] = role
        if user.get("full_name") and session.get("user_name") != user.get("full_name"):
            session["user_name"] = user.get("full_name")
    g._cp_live_user = user
    return user


def is_current_user_admin() -> bool:
    """Authoritative admin check backed by the live Supabase profile role."""
    user = get_live_current_user()
    return bool(user and user.get("role") == "admin")


def login_required(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        if "user_id" not in session:
            if is_api_request():
                return jsonify({"ok": False, "error": "Authentication required."}), 401
            next_target = request.full_path.rstrip("?")
            return redirect(url_for("pages.login_page", next=next_target))
        return fn(*args, **kwargs)

    return wrapper


def admin_required(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        if "user_id" not in session:
            if is_api_request():
                return jsonify({"ok": False, "error": "Authentication required."}), 401
            next_target = request.full_path.rstrip("?")
            return redirect(url_for("pages.login_page", next=next_target))
        if not is_current_user_admin():
            if is_api_request():
                return jsonify({"ok": False, "error": "Administrator access required."}), 403
            return redirect(url_for("pages.dashboard_page"))
        return fn(*args, **kwargs)

    return wrapper


def safe_save_upload(
    file_storage,
    target_dir: str,
    allowed_extensions: set[str],
    url_prefix: str,
    cloud_folder: str = "uploads",
):
    from services.storage_service import store_uploaded_file

    return store_uploaded_file(
        file_storage=file_storage,
        target_dir=target_dir,
        allowed_extensions=allowed_extensions,
        url_prefix=url_prefix,
        cloud_folder=cloud_folder,
    )


def validate_email(email: str) -> bool:
    return bool(re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", (email or "").strip()))


def get_json_body() -> dict:
    return request.get_json(silent=True) or {}
