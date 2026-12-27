from flask import Blueprint, jsonify, request, session
from werkzeug.security import check_password_hash, generate_password_hash

from models.user import create_user, find_user_by_email, find_user_by_id, update_user_preferences
from routes.helpers import get_csrf_token, get_json_body, login_required, validate_email

auth_bp = Blueprint("auth", __name__, url_prefix="/api/auth")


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
    if find_user_by_email(email):
        return jsonify({"ok": False, "error": "An account with that email already exists."}), 409

    pw_hash = generate_password_hash(password)
    user_id = create_user(full_name, email, pw_hash, role="user")
    user = find_user_by_id(user_id)

    session.clear()
    session.permanent = True
    session["user_id"] = user["id"]
    session["user_name"] = user["full_name"]
    session["user_email"] = user["email"]
    session["user_role"] = user["role"]
    csrf = get_csrf_token()

    return jsonify({"ok": True, "user": user, "csrf_token": csrf, "redirect": "/dashboard"}), 201


@auth_bp.route("/login", methods=["POST"])
def login():
    data = get_json_body() if request.is_json else request.form.to_dict()
    email = (data.get("email") or "").strip().lower()
    password = data.get("password") or ""

    if not email or not password:
        return jsonify({"ok": False, "error": "Email and password are required."}), 400

    record = find_user_by_email(email)
    if not record or not check_password_hash(record["password_hash"], password):
        return jsonify({"ok": False, "error": "Invalid email or password."}), 401

    session.clear()
    session.permanent = True
    session["user_id"] = record["id"]
    session["user_name"] = record["full_name"]
    session["user_email"] = record["email"]
    session["user_role"] = record["role"]
    csrf = get_csrf_token()

    user = find_user_by_id(record["id"])
    dest = "/admin" if user["role"] == "admin" else "/dashboard"
    return jsonify({"ok": True, "user": user, "csrf_token": csrf, "redirect": dest})


@auth_bp.route("/logout", methods=["POST"])
def logout():
    session.clear()
    return jsonify({"ok": True, "redirect": "/"})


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
    update_user_preferences(user["id"], accessible, voice, contrast)
    return jsonify({"ok": True, "user": find_user_by_id(user["id"])})
