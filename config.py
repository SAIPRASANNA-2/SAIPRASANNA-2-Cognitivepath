import os
import secrets
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent


def _load_dotenv_if_present() -> None:
    """Load simple KEY=VALUE pairs from .env without overriding real environment variables."""
    env_path = BASE_DIR / ".env"
    if not env_path.is_file():
        return
    try:
        for raw in env_path.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, val = line.split("=", 1)
            key = key.strip()
            val = val.strip().strip('"').strip("'")
            if key:
                os.environ.setdefault(key, val)
    except OSError:
        pass


_load_dotenv_if_present()


class Config:
    ON_VERCEL = bool(os.environ.get("VERCEL") or os.environ.get("VERCEL_ENV"))
    HAS_ENV_SECRET_KEY = bool(os.environ.get("COGNITIVEPATH_SECRET_KEY"))
    SECRET_KEY = os.environ.get("COGNITIVEPATH_SECRET_KEY") or secrets.token_hex(32)
    DATABASE_URL = os.environ.get("DATABASE_URL", "").strip()
    DATABASE_PATH = os.environ.get(
        "COGNITIVEPATH_DB_PATH", str(BASE_DIR / "database" / "cognitivepath.db")
    )
    SEED_DEMO = os.environ.get("COGNITIVEPATH_SEED_DEMO", "1") == "1"
    UPLOAD_FOLDER_MAPS = str(BASE_DIR / "static" / "maps")
    UPLOAD_FOLDER_LANDMARKS = str(BASE_DIR / "static" / "images" / "landmarks")
    MAX_CONTENT_LENGTH = 4 * 1024 * 1024  # 4 MB limit (safely under Vercel's 4.5 MB payload cap)
    ALLOWED_MAP_EXTENSIONS = {"png", "jpg", "jpeg", "webp", "svg"}
    ALLOWED_IMAGE_EXTENSIONS = {"png", "jpg", "jpeg", "webp"}
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    SESSION_COOKIE_SECURE = (
        os.environ.get("COGNITIVEPATH_SECURE_COOKIES", "1" if ON_VERCEL else "0") == "1"
    )
    PERMANENT_SESSION_LIFETIME = 60 * 60 * 24 * 7  # 7 days
    DEFAULT_CONFIDENCE_THRESHOLD = 0.65
    DEFAULT_WALKING_SPEED_MPS = 1.2
    DEFAULT_ACCESSIBLE_SPEED_MPS = 0.9
    APP_NAME = "CognitivePath"
    APP_TAGLINE = "Navigate Indoors. Independently. Confidently."

    # Supabase platform (official supabase-py SDK: Database + Auth + Storage)
    SUPABASE_URL = os.environ.get("SUPABASE_URL", "").strip().rstrip("/")
    SUPABASE_KEY = os.environ.get("SUPABASE_KEY", "").strip()
    SUPABASE_SERVICE_ROLE_KEY = os.environ.get("SUPABASE_SERVICE_ROLE_KEY", "").strip()
    SUPABASE_STORAGE_BUCKET = (
        os.environ.get("SUPABASE_STORAGE_BUCKET", "cognitivepath-uploads").strip()
        or "cognitivepath-uploads"
    )

    # Google Maps Platform (leave empty to use OpenStreetMap / Leaflet fallback automatically)
    # GOOGLE_MAPS_API_KEY: browser-restricted HTTP referrer key (Maps JavaScript API only)
    # GOOGLE_PLACES_API_KEY: server-side IP-restricted key (Places API New, Geocoding API, Routes API)
    GOOGLE_MAPS_API_KEY = os.environ.get("GOOGLE_MAPS_API_KEY", "").strip()
    GOOGLE_PLACES_API_KEY = os.environ.get("GOOGLE_PLACES_API_KEY", "").strip()
    GOOGLE_ROUTES_API_KEY = os.environ.get("GOOGLE_ROUTES_API_KEY", "").strip()
