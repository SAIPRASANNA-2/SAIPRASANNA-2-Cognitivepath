"""Official Supabase Python SDK (supabase-py v2) client factory for CognitivePath.

Security model:
  - Public/user client (`SUPABASE_URL` + `SUPABASE_KEY`): respects Row Level Security (RLS).
    When an `access_token` is provided, a lightweight per-request client is returned so user
    JWTs are never shared across concurrent requests.
  - Admin client (`SUPABASE_URL` + `SUPABASE_SERVICE_ROLE_KEY`): STRICTLY server-side only.
    Never pass this key or client to templates, frontend JavaScript, logs, or public APIs.
"""

from __future__ import annotations

import os
import threading
from typing import Any

try:
    from supabase import Client, ClientOptions, create_client  # type: ignore

    SUPABASE_SDK_AVAILABLE = True
except ImportError:
    Client = Any  # type: ignore
    ClientOptions = None  # type: ignore
    create_client = None  # type: ignore
    SUPABASE_SDK_AVAILABLE = False

_lock = threading.Lock()
_anon_client: Client | None = None
_admin_client: Client | None = None


def get_supabase_config() -> dict[str, str]:
    """Read Supabase settings from environment variables (no secrets hardcoded)."""
    return {
        "url": os.environ.get("SUPABASE_URL", "").strip().rstrip("/"),
        "anon_key": os.environ.get("SUPABASE_KEY", "").strip(),
        "service_role_key": os.environ.get("SUPABASE_SERVICE_ROLE_KEY", "").strip(),
        "storage_bucket": os.environ.get("SUPABASE_STORAGE_BUCKET", "cognitivepath-uploads").strip()
        or "cognitivepath-uploads",
    }


def is_supabase_configured() -> bool:
    cfg = get_supabase_config()
    return bool(cfg["url"] and cfg["anon_key"])


def is_supabase_admin_configured() -> bool:
    cfg = get_supabase_config()
    return bool(cfg["url"] and cfg["service_role_key"])


def _require_sdk() -> None:
    if not SUPABASE_SDK_AVAILABLE:
        raise RuntimeError(
            "The official 'supabase' Python SDK is not installed. Run: pip install 'supabase>=2.12.0'"
        )


def _build_client(url: str, key: str, access_token: str | None = None) -> Client:
    _require_sdk()
    headers = {"Authorization": f"Bearer {access_token}"} if access_token else {}
    opts = ClientOptions(
        auto_refresh_token=False,
        persist_session=False,
        headers=headers,
        postgrest_client_timeout=15,
        storage_client_timeout=20,
    )
    client = create_client(url, key, options=opts)
    if access_token and hasattr(client, "postgrest") and hasattr(client.postgrest, "auth"):
        client.postgrest.auth(access_token)
    return client


def get_supabase_client(access_token: str | None = None) -> Client:
    """Return an RLS-enforced Supabase client (per-request scoped when access_token is given)."""
    global _anon_client
    cfg = get_supabase_config()
    if not cfg["url"] or not cfg["anon_key"]:
        raise RuntimeError(
            "Supabase is not configured. Set SUPABASE_URL and SUPABASE_KEY environment variables."
        )
    if access_token:
        return _build_client(cfg["url"], cfg["anon_key"], access_token=access_token)
    with _lock:
        if _anon_client is None:
            _anon_client = _build_client(cfg["url"], cfg["anon_key"])
        return _anon_client


def get_supabase_admin() -> Client:
    """Return the privileged server-side Supabase client (service_role key ONLY).

    Use strictly for admin operations, Auth user management, Storage uploads, and geo_cache.
    """
    global _admin_client
    cfg = get_supabase_config()
    if not cfg["url"] or not cfg["service_role_key"]:
        raise RuntimeError(
            "Supabase admin client is not configured. Set SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY."
        )
    with _lock:
        if _admin_client is None:
            _admin_client = _build_client(cfg["url"], cfg["service_role_key"])
        return _admin_client


def get_supabase_public_status() -> dict[str, bool | str]:
    """Return safe configuration booleans ONLY (never exposes URLs or keys)."""
    return {
        "sdk_installed": SUPABASE_SDK_AVAILABLE,
        "supabase_configured": is_supabase_configured(),
        "supabase_admin_configured": is_supabase_admin_configured(),
    }


def reset_supabase_clients() -> None:
    """Clear cached client singletons (intended for automated tests)."""
    global _anon_client, _admin_client
    with _lock:
        _anon_client = None
        _admin_client = None
