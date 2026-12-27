"""Supabase `profiles` data access layer (Authentication lives in Supabase Auth)."""

from datetime import datetime, timezone

from services.supabase_client import get_supabase_admin

PROFILE_PUBLIC_COLS = (
    "id, legacy_sqlite_id, full_name, email, role, "
    "preferred_accessible_route, voice_enabled, high_contrast, created_at, updated_at"
)


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def row_to_dict(row):
    return dict(row) if row is not None else None


def find_user_by_email(email: str):
    sb = get_supabase_admin()
    res = (
        sb.table("profiles")
        .select(PROFILE_PUBLIC_COLS)
        .ilike("email", email.strip().lower())
        .limit(1)
        .execute()
    )
    return dict(res.data[0]) if res.data else None


def find_user_by_id(user_id: str):
    if not user_id:
        return None
    sb = get_supabase_admin()
    res = (
        sb.table("profiles")
        .select(PROFILE_PUBLIC_COLS)
        .eq("id", str(user_id))
        .limit(1)
        .execute()
    )
    return dict(res.data[0]) if res.data else None


def upsert_profile(user_id: str, full_name: str, email: str, role: str = "user") -> dict:
    sb = get_supabase_admin()
    now = _utc_now()
    existing = find_user_by_id(user_id)
    if existing:
        res = (
            sb.table("profiles")
            .update({"full_name": full_name.strip(), "updated_at": now})
            .eq("id", str(user_id))
            .execute()
        )
        return dict(res.data[0]) if res.data else existing

    payload = {
        "id": str(user_id),
        "full_name": full_name.strip(),
        "email": email.strip().lower(),
        "role": role if role in ("user", "admin") else "user",
        "preferred_accessible_route": 0,
        "voice_enabled": 1,
        "high_contrast": 0,
        "created_at": now,
        "updated_at": now,
    }
    res = sb.table("profiles").upsert(payload, on_conflict="id").execute()
    return dict(res.data[0]) if res.data else payload


def update_user_preferences(user_id: str, accessible: int, voice: int, high_contrast: int) -> None:
    sb = get_supabase_admin()
    sb.table("profiles").update(
        {
            "preferred_accessible_route": int(bool(accessible)),
            "voice_enabled": int(bool(voice)),
            "high_contrast": int(bool(high_contrast)),
            "updated_at": _utc_now(),
        }
    ).eq("id", str(user_id)).execute()
