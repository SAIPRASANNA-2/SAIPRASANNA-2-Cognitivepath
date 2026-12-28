import os
from pathlib import Path

from flask import Blueprint, Flask, jsonify, redirect, render_template, request, send_from_directory, session, url_for
from werkzeug.middleware.proxy_fix import ProxyFix

from config import Config
from models.building import list_buildings
from models.navigation import get_setting
from models.user import find_user_by_id
from routes.admin import admin_bp
from routes.alerts import alerts_bp
from routes.auth import auth_bp
from routes.buildings import buildings_bp
from routes.helpers import admin_required, get_csrf_token, inspect_csrf, is_api_request, login_required
from routes.history import history_bp
from routes.locations import locations_bp
from routes.navigation import navigation_bp
from services.google_maps_service import get_provider_status
from services.landmark_service import get_cv_capabilities
from services.supabase_client import get_supabase_admin, get_supabase_public_status, is_supabase_configured

pages_bp = Blueprint("pages", __name__)


@pages_bp.route("/")
def index_page():
    try:
        venues = list_buildings(include_demo=False)
    except Exception:
        venues = []
    return render_template("index.html", buildings=venues)


@pages_bp.route("/buildings")
def buildings_page():
    return render_template("buildings.html")


@pages_bp.route("/onboard")
def onboard_page():
    return render_template("onboard.html", prefill_name=request.args.get("name", ""))


@pages_bp.route("/b/<string:building_code>")
def building_share_link(building_code: str):
    """Unique shareable URL per registered building — works with or without optional QR codes."""
    sb = get_supabase_admin()
    rows = (
        sb.table("buildings")
        .select("id, code")
        .ilike("code", building_code.strip())
        .neq("status", "archived")
        .limit(1)
        .execute()
        .data
    )
    if not rows:
        return render_template(
            "onboard.html",
            prefill_name=building_code,
            missing_code=building_code,
        ), 404
    target = url_for("pages.navigation_page", building_id=rows[0]["id"])
    if "user_id" not in session:
        return redirect(url_for("pages.login_page", next=target))
    return redirect(target)


@pages_bp.route("/manifest.json")
def pwa_manifest():
    return send_from_directory(
        os.path.join(os.path.dirname(__file__), "static"),
        "manifest.json",
        mimetype="application/manifest+json",
    )


@pages_bp.route("/sw.js")
def pwa_service_worker():
    resp = send_from_directory(
        os.path.join(os.path.dirname(__file__), "static"),
        "sw.js",
        mimetype="application/javascript",
    )
    resp.headers["Service-Worker-Allowed"] = "/"
    return resp


@pages_bp.route("/login")
def login_page():
    return render_template("login.html", next_url=request.args.get("next", ""))


@pages_bp.route("/register")
def register_page():
    return render_template("register.html")


@pages_bp.route("/dashboard")
@login_required
def dashboard_page():
    return render_template("dashboard.html", capabilities=get_cv_capabilities())


@pages_bp.route("/navigation")
@login_required
def navigation_page():
    return render_template(
        "navigation.html",
        capabilities=get_cv_capabilities(),
        initial_building=request.args.get("building_id", ""),
        initial_start=request.args.get("start_node_id", ""),
        initial_end=request.args.get("end_node_id", ""),
        initial_source=request.args.get("start_source", "Indoor Location Unavailable"),
        initial_accessible=request.args.get("accessible", "0"),
        initial_session_id=request.args.get("session_id", ""),
    )


@pages_bp.route("/history")
@login_required
def history_page():
    return render_template("history.html")


@pages_bp.route("/caregiver")
@login_required
def caregiver_page():
    return render_template("caregiver.html")


@pages_bp.route("/admin")
@admin_required
def admin_page():
    return render_template("admin.html", capabilities=get_cv_capabilities())


def create_app(test_config: dict | None = None) -> Flask:
    app = Flask(__name__)
    app.config.from_object(Config)
    if test_config:
        app.config.update(test_config)

    # Trust reverse proxy headers (X-Forwarded-Proto/For/Host) on Vercel / Nginx HTTPS
    if not app.config.get("TESTING"):
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)

    on_vercel = bool(os.environ.get("VERCEL") or os.environ.get("VERCEL_ENV"))

    if not app.config.get("TESTING") and not app.config.get("HAS_ENV_SECRET_KEY"):
        if on_vercel:
            app.logger.error(
                "CRITICAL: COGNITIVEPATH_SECRET_KEY is missing on Vercel! "
                "Each serverless instance will generate a different key, breaking CSRF tokens and sessions. "
                "Set COGNITIVEPATH_SECRET_KEY in Vercel Project Settings -> Environment Variables."
            )
        elif os.environ.get("FLASK_DEBUG", "0") != "1":
            app.logger.warning(
                "COGNITIVEPATH_SECRET_KEY is not set; using an ephemeral key. "
                "Set COGNITIVEPATH_SECRET_KEY in production so sessions persist across restarts and workers."
            )

    if not app.config.get("TESTING") and not is_supabase_configured():
        app.logger.error(
            "CRITICAL: Supabase is not configured. Set SUPABASE_URL, SUPABASE_KEY, and SUPABASE_SERVICE_ROLE_KEY."
        )

    # Only ensure local fallback upload folders outside Vercel
    if not on_vercel and not app.config.get("TESTING"):
        for folder in (app.config["UPLOAD_FOLDER_MAPS"], app.config["UPLOAD_FOLDER_LANDMARKS"]):
            try:
                Path(folder).mkdir(parents=True, exist_ok=True)
            except OSError:
                pass

    # Register blueprints
    app.register_blueprint(pages_bp)
    app.register_blueprint(auth_bp)
    app.register_blueprint(buildings_bp)
    app.register_blueprint(locations_bp)
    app.register_blueprint(navigation_bp)
    app.register_blueprint(history_bp)
    app.register_blueprint(alerts_bp)
    app.register_blueprint(admin_bp)

    @app.before_request
    def _csrf_guard():
        if request.method in ("POST", "PUT", "PATCH", "DELETE"):
            if app.config.get("WTF_CSRF_ENABLED", True) is False:
                get_csrf_token()
                return None
            ok, reason, meta = inspect_csrf()
            if not ok:
                app.logger.warning(
                    "CSRF validation failed: method=%s path=%s reason=%s cookie=%s session_csrf=%s hdr=%s form=%s json=%s env_secret=%s",
                    request.method,
                    request.path,
                    reason,
                    meta["has_session_cookie"],
                    meta["has_session_csrf"],
                    meta["has_header_token"],
                    meta["has_form_token"],
                    meta["has_json_token"],
                    meta["has_env_secret_key"],
                )
                get_csrf_token()
                if is_api_request():
                    return jsonify(
                        {
                            "ok": False,
                            "error": "Invalid or missing CSRF token. Refresh the page and retry.",
                            "reason": reason,
                        }
                    ), 403
                return render_template("error.html", code=403, message="Invalid or missing CSRF token."), 403
        # Ensure every visitor on GET/HEAD/OPTIONS receives a valid CSRF token in session
        get_csrf_token()

    @app.after_request
    def _security_headers(response):
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        response.headers.setdefault("Permissions-Policy", "geolocation=(self), camera=(self), microphone=(self)")
        if request.path in (
            "/login",
            "/register",
            "/dashboard",
            "/navigation",
            "/caregiver",
            "/history",
            "/admin",
        ) or request.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store, private"
        if app.config.get("SESSION_COOKIE_SECURE"):
            response.headers.setdefault(
                "Strict-Transport-Security", "max-age=31536000; includeSubDomains"
            )
        return response

    @app.context_processor
    def _inject_globals():
        current_user = None
        if "user_id" in session:
            try:
                current_user = find_user_by_id(session["user_id"])
            except Exception:
                current_user = None
        demo_banner = False
        try:
            demo_banner = get_setting("demo_mode_banner", "0") == "1"
        except Exception:
            demo_banner = False
        g_status = get_provider_status()
        return {
            "app_name": app.config["APP_NAME"],
            "app_tagline": app.config["APP_TAGLINE"],
            "csrf_token": get_csrf_token(),
            "current_user": current_user,
            "demo_banner": demo_banner,
            "google_maps_js_key": app.config.get("GOOGLE_MAPS_API_KEY", ""),
            "google_maps_configured": g_status["google_maps_js_configured"],
            "google_places_configured": g_status["google_places_configured"],
            "supabase_status": get_supabase_public_status(),
        }

    @app.errorhandler(404)
    def _not_found(err):
        if is_api_request():
            return jsonify({"ok": False, "error": "Resource not found."}), 404
        return render_template("error.html", code=404, message="The requested page could not be found."), 404

    @app.errorhandler(413)
    def _too_large(err):
        if is_api_request():
            return jsonify({"ok": False, "error": "Uploaded file exceeds the 4 MB limit."}), 413
        return render_template("error.html", code=413, message="Uploaded file exceeds the 4 MB limit."), 413

    @app.errorhandler(500)
    def _server_error(err):
        if is_api_request():
            return jsonify({"ok": False, "error": "An internal server error occurred."}), 500
        return render_template("error.html", code=500, message="An unexpected server error occurred."), 500

    return app


app = create_app()

if __name__ == "__main__":
    host = os.environ.get("FLASK_HOST", "127.0.0.1")
    port = int(os.environ.get("FLASK_PORT", "5000"))
    debug = os.environ.get("FLASK_DEBUG", "0") == "1"
    print(f"CognitivePath running at http://{host}:{port}")
    app.run(host=host, port=port, debug=debug)
