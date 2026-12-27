from database.database import get_db


def list_buildings(
    search: str = "",
    city: str = "",
    category: str = "",
    country: str = "",
    state: str = "",
    include_archived: bool = False,
    include_demo: bool = True,
):
    db = get_db()
    clauses = []
    params = []

    if not include_archived:
        clauses.append("b.status != 'archived'")
    if not include_demo:
        clauses.append("b.is_demo = 0")
    if search.strip():
        like = f"%{search.strip()}%"
        clauses.append(
            "(b.name LIKE ? OR b.code LIKE ? OR b.organization LIKE ? OR b.address LIKE ? "
            "OR b.city LIKE ? OR b.state LIKE ? OR b.country LIKE ? OR b.postal_code LIKE ? OR b.category LIKE ?)"
        )
        params.extend([like] * 9)
    if country.strip():
        clauses.append("LOWER(b.country) = LOWER(?)")
        params.append(country.strip())
    if state.strip():
        clauses.append("LOWER(b.state) = LOWER(?)")
        params.append(state.strip())
    if city.strip():
        clauses.append("LOWER(b.city) LIKE LOWER(?)")
        params.append(f"%{city.strip()}%")
    if category.strip():
        clauses.append("LOWER(b.category) = LOWER(?)")
        params.append(category.strip())

    where_sql = ("WHERE " + " AND ".join(clauses)) if clauses else ""
    rows = db.execute(
        f"""
        SELECT b.*,
               (SELECT COUNT(*) FROM floors f WHERE f.building_id = b.id) AS floor_count,
               (SELECT COUNT(*) FROM rooms r WHERE r.building_id = b.id) AS room_count,
               (SELECT COUNT(*) FROM landmarks l WHERE l.building_id = b.id) AS landmark_count,
               (SELECT COUNT(*) FROM navigation_nodes n JOIN floors f ON f.id = n.floor_id WHERE f.building_id = b.id) AS node_count
        FROM buildings b
        {where_sql}
        ORDER BY b.is_demo ASC, b.name ASC
        """,
        params,
    ).fetchall()
    return [dict(r) for r in rows]


def list_countries():
    db = get_db()
    rows = db.execute(
        """
        SELECT c.id, c.name, c.iso_code,
               (SELECT COUNT(*) FROM states s WHERE s.country_id = c.id) AS state_count,
               (SELECT COUNT(*) FROM cities ct WHERE ct.country_id = c.id) AS city_count
        FROM countries c
        ORDER BY CASE WHEN c.name = 'India' THEN 0 ELSE 1 END, c.name ASC
        """
    ).fetchall()
    return [dict(r) for r in rows]


def list_states(country: str = "", country_id: int | None = None):
    db = get_db()
    clauses = []
    params = []
    if country_id:
        clauses.append("s.country_id = ?")
        params.append(country_id)
    elif country.strip():
        clauses.append("LOWER(c.name) = LOWER(?)")
        params.append(country.strip())
    where_sql = ("WHERE " + " AND ".join(clauses)) if clauses else ""
    rows = db.execute(
        f"""
        SELECT s.id, s.country_id, c.name AS country_name, s.name, s.region_type
        FROM states s
        JOIN countries c ON c.id = s.country_id
        {where_sql}
        ORDER BY s.name ASC
        """,
        params,
    ).fetchall()
    return [dict(r) for r in rows]


def list_cities(country: str = "", state: str = "", search: str = "", limit: int = 200):
    db = get_db()
    clauses = []
    params = []
    if country.strip():
        clauses.append("LOWER(c.name) = LOWER(?)")
        params.append(country.strip())
    if state.strip():
        clauses.append("LOWER(COALESCE(s.name, '')) = LOWER(?)")
        params.append(state.strip())
    if search.strip():
        clauses.append("(ct.name LIKE ? OR COALESCE(s.name, '') LIKE ? OR c.name LIKE ?)")
        like = f"%{search.strip()}%"
        params.extend([like, like, like])
    where_sql = ("WHERE " + " AND ".join(clauses)) if clauses else ""
    rows = db.execute(
        f"""
        SELECT ct.id, ct.name, ct.latitude, ct.longitude,
               c.id AS country_id, c.name AS country_name,
               s.id AS state_id, COALESCE(s.name, '') AS state_name,
               (SELECT COUNT(*) FROM buildings b WHERE LOWER(b.city) = LOWER(ct.name) AND b.status != 'archived') AS building_count
        FROM cities ct
        JOIN countries c ON c.id = ct.country_id
        LEFT JOIN states s ON s.id = ct.state_id
        {where_sql}
        ORDER BY building_count DESC, ct.name ASC
        LIMIT ?
        """,
        params + [max(1, min(limit, 500))],
    ).fetchall()
    return [dict(r) for r in rows]


def list_building_categories():
    db = get_db()
    rows = db.execute(
        """
        SELECT bc.id, bc.name, bc.is_custom, bc.description,
               (SELECT COUNT(*) FROM buildings b WHERE LOWER(b.category) = LOWER(bc.name) AND b.status != 'archived') AS building_count
        FROM building_categories bc
        ORDER BY CASE WHEN bc.name = 'Other' THEN 1 ELSE 0 END, bc.name ASC
        """
    ).fetchall()
    return [dict(r) for r in rows]


def list_building_facets():
    countries = [c["name"] for c in list_countries()]
    states = [s["name"] for s in list_states()]
    cities = [ct["name"] for ct in list_cities(limit=500)]
    categories = [bc["name"] for bc in list_building_categories()]
    return {
        "countries": countries,
        "states": states,
        "cities": cities,
        "categories": categories,
    }


def get_building(building_id: int):
    db = get_db()
    row = db.execute("SELECT * FROM buildings WHERE id = ?", (building_id,)).fetchone()
    return dict(row) if row else None


def list_floors(building_id: int | None = None):
    db = get_db()
    if building_id is not None:
        rows = db.execute(
            """
            SELECT f.*, b.name AS building_name,
                   (SELECT COUNT(*) FROM rooms r WHERE r.floor_id = f.id) AS room_count,
                   (SELECT COUNT(*) FROM navigation_nodes n WHERE n.floor_id = f.id) AS node_count
            FROM floors f
            JOIN buildings b ON b.id = f.building_id
            WHERE f.building_id = ?
            ORDER BY f.floor_number ASC
            """,
            (building_id,),
        ).fetchall()
    else:
        rows = db.execute(
            """
            SELECT f.*, b.name AS building_name
            FROM floors f
            JOIN buildings b ON b.id = f.building_id
            ORDER BY b.name ASC, f.floor_number ASC
            """
        ).fetchall()
    return [dict(r) for r in rows]


def get_floor(floor_id: int):
    db = get_db()
    row = db.execute(
        """
        SELECT f.*, b.name AS building_name, b.is_demo AS building_is_demo
        FROM floors f
        JOIN buildings b ON b.id = f.building_id
        WHERE f.id = ?
        """,
        (floor_id,),
    ).fetchone()
    return dict(row) if row else None


def list_rooms(building_id: int | None = None, floor_id: int | None = None, search: str = ""):
    db = get_db()
    clauses = []
    params = []
    if building_id is not None:
        clauses.append("r.building_id = ?")
        params.append(building_id)
    if floor_id is not None:
        clauses.append("r.floor_id = ?")
        params.append(floor_id)
    if search.strip():
        like = f"%{search.strip()}%"
        clauses.append("(r.name LIKE ? OR r.code LIKE ? OR r.room_type LIKE ? OR r.keywords LIKE ? OR r.description LIKE ?)")
        params.extend([like, like, like, like, like])

    where_sql = ("WHERE " + " AND ".join(clauses)) if clauses else ""
    rows = db.execute(
        f"""
        SELECT r.*, f.floor_number, f.label AS floor_label, b.name AS building_name, b.is_demo AS building_is_demo
        FROM rooms r
        JOIN floors f ON f.id = r.floor_id
        JOIN buildings b ON b.id = r.building_id
        {where_sql}
        ORDER BY b.name ASC, f.floor_number ASC, r.name ASC
        """,
        params,
    ).fetchall()
    return [dict(r) for r in rows]


def get_user_favorites(user_id: int):
    db = get_db()
    rows = db.execute(
        """
        SELECT r.*, f.floor_number, f.label AS floor_label, b.name AS building_name, uf.created_at AS favorited_at
        FROM user_favorites uf
        JOIN rooms r ON r.id = uf.room_id
        JOIN floors f ON f.id = r.floor_id
        JOIN buildings b ON b.id = r.building_id
        WHERE uf.user_id = ?
        ORDER BY uf.created_at DESC
        """,
        (user_id,),
    ).fetchall()
    return [dict(r) for r in rows]
