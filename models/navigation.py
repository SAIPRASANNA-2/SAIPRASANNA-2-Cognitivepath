from database.database import get_db


def get_building_graph(building_id: int):
    db = get_db()
    nodes = db.execute(
        """
        SELECT n.*, f.floor_number, f.label AS floor_label, f.building_id
        FROM navigation_nodes n
        JOIN floors f ON f.id = n.floor_id
        WHERE f.building_id = ?
        ORDER BY f.floor_number ASC, n.id ASC
        """,
        (building_id,),
    ).fetchall()

    edges = db.execute(
        """
        SELECT e.*,
               nf.label AS from_label, nf.floor_id AS from_floor_id, ff.floor_number AS from_floor_number,
               nt.label AS to_label, nt.floor_id AS to_floor_id, ft.floor_number AS to_floor_number
        FROM navigation_edges e
        JOIN navigation_nodes nf ON nf.id = e.from_node_id
        JOIN floors ff ON ff.id = nf.floor_id
        JOIN navigation_nodes nt ON nt.id = e.to_node_id
        JOIN floors ft ON ft.id = nt.floor_id
        WHERE ff.building_id = ? AND ft.building_id = ?
        ORDER BY e.id ASC
        """,
        (building_id, building_id),
    ).fetchall()

    return [dict(n) for n in nodes], [dict(e) for e in edges]


def get_floor_map_payload(floor_id: int):
    db = get_db()
    floor = db.execute(
        """
        SELECT f.*, b.name AS building_name, b.code AS building_code, b.is_demo AS building_is_demo
        FROM floors f
        JOIN buildings b ON b.id = f.building_id
        WHERE f.id = ?
        """,
        (floor_id,),
    ).fetchone()
    if not floor:
        return None

    rooms = db.execute(
        "SELECT * FROM rooms WHERE floor_id = ? ORDER BY name ASC", (floor_id,)
    ).fetchall()
    landmarks = db.execute(
        "SELECT * FROM landmarks WHERE floor_id = ? ORDER BY name ASC", (floor_id,)
    ).fetchall()
    nodes = db.execute(
        "SELECT * FROM navigation_nodes WHERE floor_id = ? ORDER BY id ASC", (floor_id,)
    ).fetchall()
    edges = db.execute(
        """
        SELECT e.*,
               nf.svg_x AS x1, nf.svg_y AS y1, nf.floor_id AS from_floor_id,
               nt.svg_x AS x2, nt.svg_y AS y2, nt.floor_id AS to_floor_id
        FROM navigation_edges e
        JOIN navigation_nodes nf ON nf.id = e.from_node_id
        JOIN navigation_nodes nt ON nt.id = e.to_node_id
        WHERE nf.floor_id = ? OR nt.floor_id = ?
        ORDER BY e.id ASC
        """,
        (floor_id, floor_id),
    ).fetchall()

    return {
        "floor": dict(floor),
        "rooms": [dict(r) for r in rooms],
        "landmarks": [dict(l) for l in landmarks],
        "nodes": [dict(n) for n in nodes],
        "edges": [dict(e) for e in edges],
    }


def get_setting(key: str, default: str = "") -> str:
    db = get_db()
    row = db.execute("SELECT value FROM admin_settings WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else default
