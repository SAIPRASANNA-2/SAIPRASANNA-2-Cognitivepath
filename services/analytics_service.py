from database.database import get_db


def get_analytics_summary(user_id: int | None = None) -> dict:
    db = get_db()
    where = "WHERE s.user_id = ?" if user_id is not None else ""
    params = (user_id,) if user_id is not None else ()

    totals = db.execute(
        f"""
        SELECT
            COUNT(*) AS total_sessions,
            SUM(CASE WHEN s.status = 'completed' THEN 1 ELSE 0 END) AS completed_sessions,
            SUM(CASE WHEN s.status = 'active' THEN 1 ELSE 0 END) AS active_sessions,
            SUM(CASE WHEN s.status = 'paused' THEN 1 ELSE 0 END) AS paused_sessions,
            SUM(CASE WHEN s.status = 'cancelled' THEN 1 ELSE 0 END) AS cancelled_sessions,
            SUM(CASE WHEN s.accessible_only = 1 THEN 1 ELSE 0 END) AS accessible_sessions,
            COALESCE(SUM(CASE WHEN s.status = 'completed' THEN s.total_distance_m ELSE 0 END), 0) AS total_distance_m,
            COALESCE(AVG(s.total_distance_m), 0) AS avg_distance_m,
            COALESCE(SUM(s.reroute_count), 0) AS total_reroutes
        FROM navigation_sessions s
        {where}
        """,
        params,
    ).fetchone()

    total_sessions = totals["total_sessions"] or 0
    completed = totals["completed_sessions"] or 0
    completion_rate = round((completed / total_sessions) * 100.0, 1) if total_sessions > 0 else 0.0

    top_destinations = db.execute(
        f"""
        SELECT s.end_label AS destination, b.name AS building_name, COUNT(*) AS visits
        FROM navigation_sessions s
        JOIN buildings b ON b.id = s.building_id
        {where}
        GROUP BY s.end_label, b.name
        ORDER BY visits DESC, s.end_label ASC
        LIMIT 6
        """,
        params,
    ).fetchall()

    source_breakdown = db.execute(
        f"""
        SELECT s.start_source AS source, COUNT(*) AS count
        FROM navigation_sessions s
        {where}
        GROUP BY s.start_source
        ORDER BY count DESC
        """,
        params,
    ).fetchall()

    recent_activity = db.execute(
        f"""
        SELECT s.id, s.start_label, s.end_label, s.total_distance_m, s.status,
               s.start_source, s.accessible_only, s.reroute_count, s.started_at, s.completed_at,
               b.name AS building_name, u.full_name AS user_name
        FROM navigation_sessions s
        JOIN buildings b ON b.id = s.building_id
        JOIN users u ON u.id = s.user_id
        {where}
        ORDER BY s.started_at DESC, s.id DESC
        LIMIT 10
        """,
        params,
    ).fetchall()

    daily_activity = db.execute(
        f"""
        SELECT substr(s.started_at, 1, 10) AS day, COUNT(*) AS sessions
        FROM navigation_sessions s
        {where}
        GROUP BY substr(s.started_at, 1, 10)
        ORDER BY day DESC
        LIMIT 14
        """,
        params,
    ).fetchall()

    return {
        "total_sessions": total_sessions,
        "completed_sessions": completed,
        "active_sessions": totals["active_sessions"] or 0,
        "paused_sessions": totals["paused_sessions"] or 0,
        "cancelled_sessions": totals["cancelled_sessions"] or 0,
        "accessible_sessions": totals["accessible_sessions"] or 0,
        "total_distance_m": round(float(totals["total_distance_m"] or 0), 1),
        "avg_distance_m": round(float(totals["avg_distance_m"] or 0), 1),
        "total_reroutes": totals["total_reroutes"] or 0,
        "completion_rate": completion_rate,
        "top_destinations": [dict(r) for r in top_destinations],
        "source_breakdown": [dict(r) for r in source_breakdown],
        "recent_activity": [dict(r) for r in recent_activity],
        "daily_activity": list(reversed([dict(r) for r in daily_activity])),
    }
