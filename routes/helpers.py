import os
import re
import secrets
import uuid
from functools import wraps
from pathlib import Path

from flask import current_app, jsonify, redirect, request, session, url_for
from werkzeug.utils import secure_filename


def get_csrf_token() -> str:
    if "csrf_token" not in session:
        session["csrf_token"] = secrets.token_hex(32)
    return session["csrf_token"]


def verify_csrf() -> bool:
    expected = session.get("csrf_token")
    if not expected:
        return False
    provided = (
        request.headers.get("X-CSRF-Token")
        or request.form.get("csrf_token")
        or (request.get_json(silent=True) or {}).get("csrf_token")
    )
    return bool(provided and secrets.compare_digest(str(expected), str(provided)))


def is_api_request() -> bool:
    return request.path.startswith("/api/") or request.accept_mimetypes.best == "application/json"


def login_required(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        if "user_id" not in session:
            if is_api_request():
                return jsonify({"ok": False, "error": "Authentication required."}), 401
            return redirect(url_for("pages.login_page", next=request.path))
        return fn(*args, **kwargs)

    return wrapper


def admin_required(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        if "user_id" not in session:
            if is_api_request():
                return jsonify({"ok": False, "error": "Authentication required."}), 401
            return redirect(url_for("pages.login_page", next=request.path))
        if session.get("user_role") != "admin":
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
