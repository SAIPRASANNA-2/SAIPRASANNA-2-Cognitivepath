"""Authentication routes backed by official Supabase Auth + `profiles` table."""

from flask import Blueprint, jsonify, request, session

from models.user import find_user_by_email, find_user_by_id, upsert_profile
from routes.helpers import get_csrf_token, get_json_body, login_required, validate_email
from services.supabase_client import get_supabase_client

auth_bp = Blueprint("auth", __name__, url_prefix="/api/auth")


def _extract_auth_error(exc: Exception, fallback: str) -> str:
    msg = str(getattr(exc, "message", "") or exc or "").strip()
    if not msg:
        return fallback
    low = msg.lower()
    if "invalid login credentials" in low:
        return "Invalid email or password."
    if "already registered" in low or "already exists" in low:
        return "An account with that email already exists."
    if "email not confirmed" in low:
        return "Please confirm your email address before signing in."
    if "rate limit" in low:
        return "Too many attempts. Please wait a moment and try again."
    return fallback


def _store_session_from_auth(auth_resp, profile: dict) -> str:
    sess = getattr(auth_resp, "session", None)
    session.clear()
    session.permanent = True
    session["user_id"] = str(profile["id"])
    session["user_name"] = profile["full_name"]
    session["user_email"] = profile["email"]
    session["user_role"] = profile["role"]
    if sess is not None:
        session["sb_access_token"] = getattr(sess, "access_token", "") or ""
        session["sb_refresh_token"] = getattr(sess, "refresh_token", "") or ""
    return get_csrf_token()


@auth_bp.route("/register", methods=["POST"])
def register():
    data = get_json_body() if request.is_json else request.form.to_dict()
    full_name = (data.get("full_name") or "").strip()
    email = (data.get("email") or "").strip().lower()
    password = data.get("password") or ""
    confirm = data.get("confirm_password") or password

    if len(full_name) < 2:
        return jsonify({"ok": False, "error": "Please enter your full name (at least 2 characters)."}), 400
    if not validate_email(email):
        return jsonify({"ok": False, "error": "Please enter a valid email address."}), 400
    if len(password) < 8:
        return jsonify({"ok": False, "error": "Password must be at least 8 characters long."}), 400
    if password != confirm:
        return jsonify({"ok": False, "error": "Passwords do not match."}), 400

    # Cleanly catch already-migrated or existing accounts before calling Supabase sign_up
    try:
        if find_user_by_email(email):
            return jsonify(
                {
                    "ok": False,
                    "error": "An account with that email already exists. Please sign in or use Forgot Password.",
                }
            ), 409
    except Exception:
        return jsonify({"ok": False, "error": "Unable to verify account status right now. Please retry."}), 503

    try:
        sb = get_supabase_client()
        resp = sb.auth.sign_up(
            {
                "email": email,
                "password": password,
                "options": {"data": {"full_name": full_name}},
            }
        )
    except Exception as exc:
        err_msg = _extract_auth_error(exc, "Unable to create account right now.")
        status = 409 if "already exists" in err_msg.lower() else 400
        return jsonify({"ok": False, "error": err_msg}), status

    auth_user = getattr(resp, "user", None)
    if not auth_user:
        return jsonify({"ok": False, "error": "Account creation failed. Please retry."}), 400

    # Supabase returns an obfuscated user with empty identities when email confirmation is on
    identities = getattr(auth_user, "identities", None)
    if identities is not None and len(identities) == 0:
        return jsonify(
            {
                "ok": False,
                "error": "An account with that email already exists. Please sign in or use Forgot Password.",
            }
        ), 409

    try:
        profile = upsert_profile(str(auth_user.id), full_name, email, role="user")
    except Exception as exc:
        msg = str(exc or "").lower()
        code = str(getattr(exc, "code", "") or "")
        if code in ("23505", "23503") or "duplicate key" in msg or "already exists" in msg:
            return jsonify(
                {
                    "ok": False,
                    "error": "An account with that email already exists. Please sign in or use Forgot Password.",
                }
            ), 409
        return jsonify({"ok": False, "error": "Unable to finish account setup right now. Please retry."}), 500
    auth_session = getattr(resp, "session", None)
    if auth_session is None:
        return jsonify(
            {
                "ok": True,
                "requires_email_confirmation": True,
                "message": "Account created. Please check your email to confirm your account before signing in.",
                "redirect": "/login",
            }
        ), 201

    csrf = _store_session_from_auth(resp, profile)
    return jsonify({"ok": True, "user": profile, "csrf_token": csrf, "redirect": "/dashboard"}), 201


@auth_bp.route("/login", methods=["POST"])
def login():
    data = get_json_body() if request.is_json else request.form.to_dict()
    email = (data.get("email") or "").strip().lower()
    password = data.get("password") or ""

    if not email or not password:
        return jsonify({"ok": False, "error": "Email and password are required."}), 400

    try:
        sb = get_supabase_client()
        resp = sb.auth.sign_in_with_password({"email": email, "password": password})
    except Exception as exc:
        return jsonify({"ok": False, "error": _extract_auth_error(exc, "Invalid email or password.")}), 401

    auth_user = getattr(resp, "user", None)
    if not auth_user:
        return jsonify({"ok": False, "error": "Invalid email or password."}), 401

    meta = getattr(auth_user, "user_metadata", None) or {}
    profile = find_user_by_id(str(auth_user.id)) or upsert_profile(
        str(auth_user.id),
        meta.get("full_name") or email.split("@")[0],
        email,
        role="user",
    )
    csrf = _store_session_from_auth(resp, profile)
    dest = "/admin" if profile["role"] == "admin" else "/dashboard"
    return jsonify({"ok": True, "user": profile, "csrf_token": csrf, "redirect": dest})


@auth_bp.route("/logout", methods=["POST"])
def logout():
    access_token = session.get("sb_access_token")
    if access_token:
        try:
            sb = get_supabase_client(access_token=access_token)
            sb.auth.sign_out()
        except Exception:
            pass
    session.clear()
    return jsonify({"ok": True, "redirect": "/"})


@auth_bp.route("/password-reset", methods=["POST"])
def request_password_reset():
    data = get_json_body() if request.is_json else request.form.to_dict()
    email = (data.get("email") or "").strip().lower()
    if not validate_email(email):
        return jsonify({"ok": False, "error": "Please enter a valid email address."}), 400
    try:
        sb = get_supabase_client()
        sb.auth.reset_password_for_email(email)
    except Exception:
        # Avoid leaking account existence
        pass
    return jsonify(
        {
            "ok": True,
            "message": "If an account exists for that email, a password-reset link has been sent.",
        }
    )


@auth_bp.route("/me", methods=["GET"])
@login_required
def me():
    user = find_user_by_id(session["user_id"])
    if not user:
        session.clear()
        return jsonify({"ok": False, "error": "Session expired."}), 401
    return jsonify({"ok": True, "user": user})


@auth_bp.route("/preferences", methods=["PATCH", "POST"])
@login_required
def update_preferences():
    data = get_json_body()
    user = find_user_by_id(session["user_id"])
    if not user:
        return jsonify({"ok": False, "error": "User not found."}), 404

    accessible = data.get("preferred_accessible_route", user["preferred_accessible_route"])
    voice = data.get("voice_enabled", user["voice_enabled"])
    contrast = data.get("high_contrast", user["high_contrast"])
    from models.user import update_user_preferences

    update_user_preferences(user["id"], accessible, voice, contrast)
    return jsonify({"ok": True, "user": find_user_by_id(user["id"])})
