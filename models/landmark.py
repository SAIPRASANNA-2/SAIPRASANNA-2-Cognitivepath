from database.database import get_db


def list_landmarks(building_id: int | None = None, floor_id: int | None = None):
    db = get_db()
    clauses = []
    params = []
    if building_id is not None:
        clauses.append("l.building_id = ?")
        params.append(building_id)
    if floor_id is not None:
        clauses.append("l.floor_id = ?")
        params.append(floor_id)

    where_sql = ("WHERE " + " AND ".join(clauses)) if clauses else ""
    rows = db.execute(
        f"""
        SELECT l.*, f.floor_number, f.label AS floor_label, b.name AS building_name,
               n.label AS node_label
        FROM landmarks l
        JOIN floors f ON f.id = l.floor_id
        JOIN buildings b ON b.id = l.building_id
        LEFT JOIN navigation_nodes n ON n.id = l.node_id
        {where_sql}
        ORDER BY b.name ASC, f.floor_number ASC, l.name ASC
        """,
        params,
    ).fetchall()
    return [dict(r) for r in rows]


def get_landmark(landmark_id: int):
    db = get_db()
    row = db.execute(
        """
        SELECT l.*, f.floor_number, f.label AS floor_label, b.name AS building_name
        FROM landmarks l
        JOIN floors f ON f.id = l.floor_id
        JOIN buildings b ON b.id = l.building_id
        WHERE l.id = ?
        """,
        (landmark_id,),
    ).fetchone()
    return dict(row) if row else None
