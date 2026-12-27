"""Supabase analytics service powered by the `get_analytics_summary` SQL RPC."""

from services.supabase_client import get_supabase_admin


def get_analytics_summary(user_id: str | None = None) -> dict:
    sb = get_supabase_admin()
    params = {"p_user_id": str(user_id) if user_id else None}
    res = sb.rpc("get_analytics_summary", params).execute()
    data = res.data or {}
    if isinstance(data, list):
        data = data[0] if data else {}
    return {
        "total_sessions": int(data.get("total_sessions") or 0),
        "completed_sessions": int(data.get("completed_sessions") or 0),
        "active_sessions": int(data.get("active_sessions") or 0),
        "paused_sessions": int(data.get("paused_sessions") or 0),
        "cancelled_sessions": int(data.get("cancelled_sessions") or 0),
        "accessible_sessions": int(data.get("accessible_sessions") or 0),
        "total_distance_m": round(float(data.get("total_distance_m") or 0.0), 1),
        "avg_distance_m": round(float(data.get("avg_distance_m") or 0.0), 1),
        "total_reroutes": int(data.get("total_reroutes") or 0),
        "completion_rate": round(float(data.get("completion_rate") or 0.0), 1),
        "top_destinations": data.get("top_destinations") or [],
        "source_breakdown": data.get("source_breakdown") or [],
        "recent_activity": data.get("recent_activity") or [],
        "daily_activity": data.get("daily_activity") or [],
    }
