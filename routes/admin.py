import json
import sqlite3

from flask import Blueprint, current_app, jsonify, request

from database.database import ensure_location_and_category_registered, get_db
from database.db_adapter import DB_INTEGRITY_ERRORS
from models.building import (
    list_building_categories,
    list_buildings,
    list_cities,
    list_countries,
    list_floors,
    list_rooms,
    list_states,
)
from models.landmark import list_landmarks
from models.navigation import get_building_graph
from routes.helpers import admin_required, get_json_body, safe_save_upload
from services.analytics_service import get_analytics_summary
from services.landmark_service import get_cv_capabilities
from services.route_service import validate_building_graph

admin_bp = Blueprint("admin", __name__, url_prefix="/api/admin")


@admin_bp.route("/overview", methods=["GET"])
@admin_required
def api_overview():
    db = get_db()
    counts = {
        "buildings": db.execute("SELECT COUNT(*) FROM buildings").fetchone()[0],
        "floors": db.execute("SELECT COUNT(*) FROM floors").fetchone()[0],
        "rooms": db.execute("SELECT COUNT(*) FROM rooms").fetchone()[0],
        "landmarks": db.execute("SELECT COUNT(*) FROM landmarks").fetchone()[0],
        "nodes": db.execute("SELECT COUNT(*) FROM navigation_nodes").fetchone()[0],
        "edges": db.execute("SELECT COUNT(*) FROM navigation_edges").fetchone()[0],
        "blocked_edges": db.execute("SELECT COUNT(*) FROM navigation_edges WHERE is_blocked = 1").fetchone()[0],
        "users": db.execute("SELECT COUNT(*) FROM users").fetchone()[0],
        "sessions": db.execute("SELECT COUNT(*) FROM navigation_sessions").fetchone()[0],
    }
    buildings = list_buildings(include_archived=True)
    validations = {b["id"]: validate_building_graph(b["id"]) for b in buildings}
    settings_rows = db.execute("SELECT * FROM admin_settings ORDER BY key ASC").fetchall()
    return jsonify(
        {
            "ok": True,
            "counts": counts,
            "buildings": buildings,
            "graph_validations": validations,
            "analytics": get_analytics_summary(user_id=None),
            "settings": [dict(r) for r in settings_rows],
            "capabilities": get_cv_capabilities(),
        }
    )


# ---------------- Buildings ----------------
@admin_bp.route("/buildings", methods=["POST"])
@admin_required
def api_create_building():
    data = get_json_body()
    name = (data.get("name") or "").strip()
    code = (data.get("code") or "").strip().upper()
    if not name or not code:
        return jsonify({"ok": False, "error": "Building name and unique code are required."}), 400
    lat = data.get("latitude")
    lon = data.get("longitude")
    try:
        lat = float(lat) if lat not in (None, "") else None
        lon = float(lon) if lon not in (None, "") else None
        radius = max(10.0, float(data.get("outdoor_radius_m") or 150.0))
    except (TypeError, ValueError):
        return jsonify({"ok": False, "error": "Latitude, longitude, and radius must be valid numbers."}), 400
    if lat is not None and not (-90.0 <= lat <= 90.0):
        return jsonify({"ok": False, "error": "Latitude must be between -90 and 90."}), 400
    if lon is not None and not (-180.0 <= lon <= 180.0):
        return jsonify({"ok": False, "error": "Longitude must be between -180 and 180."}), 400
    is_demo = 1 if data.get("is_demo") else 0
    status = (data.get("status") or "active").strip().lower()
    if status not in ("active", "draft", "archived"):
        status = "active"

    db = get_db()
    try:
        cur = db.execute(
            """
            INSERT INTO buildings (
                name, code, organization, address, city, state, country, postal_code,
                category, description, accessibility_notes, latitude, longitude,
                outdoor_radius_m, is_demo, status, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, datetime('now'))
            """,
            (
                name,
                code,
                (data.get("organization") or "").strip(),
                (data.get("address") or "").strip(),
                (data.get("city") or "").strip(),
                (data.get("state") or "").strip(),
                (data.get("country") or "India").strip(),
                (data.get("postal_code") or "").strip(),
                (data.get("category") or "Other").strip(),
                (data.get("description") or "").strip(),
                (data.get("accessibility_notes") or "").strip(),
                lat,
                lon,
                radius,
                is_demo,
                status,
            ),
        )
        new_id = cur.lastrowid
        db.commit()
        ensure_location_and_category_registered(
            db,
            country_name=(data.get("country") or "India").strip(),
            state_name=(data.get("state") or "").strip(),
            city_name=(data.get("city") or "").strip(),
            category_name=(data.get("category") or "Other").strip(),
            latitude=lat,
            longitude=lon,
        )
    except DB_INTEGRITY_ERRORS:
        return jsonify({"ok": False, "error": f"Building code '{code}' already exists."}), 409
    return jsonify({"ok": True, "id": new_id}), 201


@admin_bp.route("/buildings/<int:building_id>", methods=["PUT"])
@admin_required
def api_update_building(building_id: int):
    data = get_json_body()
    db = get_db()
    row = db.execute("SELECT * FROM buildings WHERE id = ?", (building_id,)).fetchone()
    if not row:
        return jsonify({"ok": False, "error": "Building not found."}), 404
    lat = data.get("latitude", row["latitude"])
    lon = data.get("longitude", row["longitude"])
    try:
        lat = float(lat) if lat not in (None, "") else None
        lon = float(lon) if lon not in (None, "") else None
        radius = max(10.0, float(data.get("outdoor_radius_m", row["outdoor_radius_m"]) or 150.0))
    except (TypeError, ValueError):
        return jsonify({"ok": False, "error": "Latitude, longitude, and radius must be valid numbers."}), 400
    if lat is not None and not (-90.0 <= lat <= 90.0):
        return jsonify({"ok": False, "error": "Latitude must be between -90 and 90."}), 400
    if lon is not None and not (-180.0 <= lon <= 180.0):
        return jsonify({"ok": False, "error": "Longitude must be between -180 and 180."}), 400
    status = (data.get("status") or row["status"] or "active").strip().lower()
    if status not in ("active", "draft", "archived"):
        return jsonify({"ok": False, "error": "Invalid building status."}), 400
    try:
        db.execute(
            """
            UPDATE buildings
            SET name = ?, code = ?, organization = ?, address = ?, city = ?, state = ?,
                country = ?, postal_code = ?, category = ?, description = ?,
                accessibility_notes = ?, latitude = ?, longitude = ?, outdoor_radius_m = ?,
                is_demo = ?, status = ?, updated_at = datetime('now')
            WHERE id = ?
            """,
            (
                (data.get("name") or row["name"]).strip(),
                (data.get("code") or row["code"]).strip().upper(),
                (data.get("organization", row["organization"]) or "").strip(),
                (data.get("address", row["address"]) or "").strip(),
                (data.get("city", row["city"]) or "").strip(),
                (data.get("state", row["state"]) or "").strip(),
                (data.get("country", row["country"]) or "India").strip(),
                (data.get("postal_code", row["postal_code"]) or "").strip(),
                (data.get("category") or row["category"]).strip(),
                (data.get("description", row["description"]) or "").strip(),
                (data.get("accessibility_notes", row["accessibility_notes"]) or "").strip(),
                lat,
                lon,
                radius,
                1 if data.get("is_demo", row["is_demo"]) else 0,
                status,
                building_id,
            ),
        )
        db.commit()
        ensure_location_and_category_registered(
            db,
            country_name=(data.get("country", row["country"]) or "India").strip(),
            state_name=(data.get("state", row["state"]) or "").strip(),
            city_name=(data.get("city", row["city"]) or "").strip(),
            category_name=(data.get("category") or row["category"] or "Other").strip(),
            latitude=lat,
            longitude=lon,
        )
    except DB_INTEGRITY_ERRORS:
        return jsonify({"ok": False, "error": "Building code must be unique."}), 409
    return jsonify({"ok": True, "id": building_id})


@admin_bp.route("/buildings/<int:building_id>", methods=["DELETE"])
@admin_required
def api_delete_building(building_id: int):
    db = get_db()
    db.execute("DELETE FROM buildings WHERE id = ?", (building_id,))
    db.commit()
    return jsonify({"ok": True, "deleted": building_id})


# ---------------- Floors & Floor Plan Upload ----------------
@admin_bp.route("/floors", methods=["GET"])
@admin_required
def api_list_floors():
    bid = request.args.get("building_id", type=int)
    return jsonify({"ok": True, "floors": list_floors(bid)})


@admin_bp.route("/floors", methods=["POST"])
@admin_required
def api_create_floor():
    data = get_json_body()
    try:
        building_id = int(data.get("building_id"))
        floor_number = int(data.get("floor_number"))
    except (TypeError, ValueError):
        return jsonify({"ok": False, "error": "building_id and integer floor_number are required."}), 400
    label = (data.get("label") or f"Floor {floor_number}").strip()
    map_width = float(data.get("map_width") or 1000.0)
    map_height = float(data.get("map_height") or 620.0)
    scale = float(data.get("scale_meters_per_unit") or 0.08)
    if scale <= 0 or map_width <= 0 or map_height <= 0:
        return jsonify({"ok": False, "error": "Dimensions and scale must be positive numbers."}), 400

    db = get_db()
    try:
        cur = db.execute(
            """
            INSERT INTO floors (building_id, floor_number, label, map_width, map_height, scale_meters_per_unit, calibration_json)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (building_id, floor_number, label, map_width, map_height, scale, json.dumps({"calibrated": False})),
        )
        db.commit()
    except DB_INTEGRITY_ERRORS:
        return jsonify({"ok": False, "error": "That floor number already exists for this building."}), 409
    return jsonify({"ok": True, "id": cur.lastrowid}), 201


@admin_bp.route("/floors/<int:floor_id>/upload-map", methods=["POST"])
@admin_required
def api_upload_floor_map(floor_id: int):
    db = get_db()
    floor = db.execute("SELECT * FROM floors WHERE id = ?", (floor_id,)).fetchone()
    if not floor:
        return jsonify({"ok": False, "error": "Floor not found."}), 404

    file_obj = request.files.get("map_file")
    rel_url, err = safe_save_upload(
        file_obj,
        current_app.config["UPLOAD_FOLDER_MAPS"],
        current_app.config["ALLOWED_MAP_EXTENSIONS"],
        "/static/maps",
        cloud_folder="maps",
    )
    if err:
        return jsonify({"ok": False, "error": err}), 400

    scale = request.form.get("scale_meters_per_unit")
    map_width = request.form.get("map_width")
    map_height = request.form.get("map_height")
    new_scale = float(scale) if scale else floor["scale_meters_per_unit"]
    new_w = float(map_width) if map_width else floor["map_width"]
    new_h = float(map_height) if map_height else floor["map_height"]

    calib = json.dumps({"calibrated": True, "source_file": rel_url, "scale_meters_per_unit": new_scale})
    db.execute(
        """
        UPDATE floors
        SET map_image_path = ?, map_width = ?, map_height = ?, scale_meters_per_unit = ?, calibration_json = ?
        WHERE id = ?
        """,
        (rel_url, new_w, new_h, new_scale, calib, floor_id),
    )
    db.commit()
    return jsonify({"ok": True, "floor_id": floor_id, "map_image_path": rel_url})


@admin_bp.route("/floors/<int:floor_id>", methods=["PUT"])
@admin_required
def api_update_floor(floor_id: int):
    data = get_json_body()
    db = get_db()
    floor = db.execute("SELECT * FROM floors WHERE id = ?", (floor_id,)).fetchone()
    if not floor:
        return jsonify({"ok": False, "error": "Floor not found."}), 404
    scale = float(data.get("scale_meters_per_unit", floor["scale_meters_per_unit"]) or 0.08)
    w = float(data.get("map_width", floor["map_width"]) or 1000)
    h = float(data.get("map_height", floor["map_height"]) or 620)
    if scale <= 0 or w <= 0 or h <= 0:
        return jsonify({"ok": False, "error": "Dimensions and scale must be positive."}), 400
    db.execute(
        """
        UPDATE floors SET label = ?, map_width = ?, map_height = ?, scale_meters_per_unit = ?
        WHERE id = ?
        """,
        ((data.get("label") or floor["label"]).strip(), w, h, scale, floor_id),
    )
    db.commit()
    return jsonify({"ok": True, "id": floor_id})


# ---------------- Rooms ----------------
@admin_bp.route("/rooms", methods=["GET"])
@admin_required
def api_admin_rooms():
    return jsonify({"ok": True, "rooms": list_rooms(request.args.get("building_id", type=int))})


@admin_bp.route("/rooms", methods=["POST"])
@admin_required
def api_create_room():
    data = get_json_body()
    try:
        building_id = int(data.get("building_id"))
        floor_id = int(data.get("floor_id"))
    except (TypeError, ValueError):
        return jsonify({"ok": False, "error": "building_id and floor_id are required."}), 400
    name = (data.get("name") or "").strip()
    if not name:
        return jsonify({"ok": False, "error": "Room name is required."}), 400
    node_id = data.get("node_id")
    node_id = int(node_id) if node_id not in (None, "") else None
    room_type = data.get("room_type") or "room"
    valid_types = {
        "department", "room", "facility", "entrance", "exit", "restroom",
        "lab", "office", "auditorium", "library", "stairs", "lift", "reception"
    }
    if room_type not in valid_types:
        return jsonify({"ok": False, "error": "Invalid room_type."}), 400

    db = get_db()
    # Cross-building integrity check: floor and node must belong to building_id
    floor_row = db.execute("SELECT id, building_id FROM floors WHERE id = ?", (floor_id,)).fetchone()
    if not floor_row or floor_row["building_id"] != building_id:
        return jsonify({"ok": False, "error": "Selected floor does not belong to the selected building."}), 400
    if node_id is not None:
        node_row = db.execute(
            "SELECT f.building_id FROM navigation_nodes n JOIN floors f ON f.id = n.floor_id WHERE n.id = ?",
            (node_id,),
        ).fetchone()
        if not node_row or node_row["building_id"] != building_id:
            return jsonify({"ok": False, "error": "Selected navigation node does not belong to this building."}), 400

    cur = db.execute(
        """
        INSERT INTO rooms (building_id, floor_id, node_id, name, code, room_type, description,
                           svg_x, svg_y, width, height, is_accessible, keywords)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            building_id,
            floor_id,
            node_id,
            name,
            (data.get("code") or "").strip(),
            room_type,
            (data.get("description") or "").strip(),
            float(data.get("svg_x") or 100),
            float(data.get("svg_y") or 100),
            max(40.0, float(data.get("width") or 140)),
            max(40.0, float(data.get("height") or 100)),
            1 if data.get("is_accessible", True) else 0,
            (data.get("keywords") or "").strip(),
        ),
    )
    db.commit()
    return jsonify({"ok": True, "id": cur.lastrowid}), 201


@admin_bp.route("/rooms/<int:room_id>", methods=["DELETE"])
@admin_required
def api_delete_room(room_id: int):
    db = get_db()
    db.execute("DELETE FROM rooms WHERE id = ?", (room_id,))
    db.commit()
    return jsonify({"ok": True, "deleted": room_id})


# ---------------- Landmarks ----------------
@admin_bp.route("/landmarks", methods=["GET"])
@admin_required
def api_admin_landmarks():
    return jsonify({"ok": True, "landmarks": list_landmarks(request.args.get("building_id", type=int))})


@admin_bp.route("/landmarks", methods=["POST"])
@admin_required
def api_create_landmark():
    is_form = request.content_type and "multipart/form-data" in request.content_type
    data = request.form.to_dict() if is_form else get_json_body()

    try:
        building_id = int(data.get("building_id"))
        floor_id = int(data.get("floor_id"))
    except (TypeError, ValueError):
        return jsonify({"ok": False, "error": "building_id and floor_id are required."}), 400
    name = (data.get("name") or "").strip()
    if not name:
        return jsonify({"ok": False, "error": "Landmark name is required."}), 400
    node_id = int(data["node_id"]) if data.get("node_id") not in (None, "") else None
    thresh = min(0.99, max(0.3, float(data.get("confidence_threshold") or 0.65)))

    ref_img_url = None
    if is_form and request.files.get("reference_image") and request.files["reference_image"].filename:
        ref_img_url, err = safe_save_upload(
            request.files["reference_image"],
            current_app.config["UPLOAD_FOLDER_LANDMARKS"],
            current_app.config["ALLOWED_IMAGE_EXTENSIONS"],
            "/static/images/landmarks",
            cloud_folder="landmarks",
        )
        if err:
            return jsonify({"ok": False, "error": err}), 400

    db = get_db()
    # Cross-building integrity check: floor and node must belong to building_id
    floor_row = db.execute(
        "SELECT f.id, f.building_id, f.floor_number, b.code AS building_code FROM floors f JOIN buildings b ON b.id = f.building_id WHERE f.id = ?",
        (floor_id,),
    ).fetchone()
    if not floor_row or floor_row["building_id"] != building_id:
        return jsonify({"ok": False, "error": "Selected floor does not belong to the selected building."}), 400
    if node_id is not None:
        node_row = db.execute(
            "SELECT f.building_id FROM navigation_nodes n JOIN floors f ON f.id = n.floor_id WHERE n.id = ?",
            (node_id,),
        ).fetchone()
        if not node_row or node_row["building_id"] != building_id:
            return jsonify({"ok": False, "error": "Selected navigation node does not belong to this building."}), 400

    qr_val = (data.get("qr_code_value") or "").strip() or None
    if qr_val:
        dup = db.execute("SELECT id, name FROM landmarks WHERE qr_code_value = ?", (qr_val,)).fetchone()
        if dup:
            return jsonify(
                {
                    "ok": False,
                    "error": f"QR code '{qr_val}' is already registered to landmark '{dup['name']}'. Every QR marker must be globally unique.",
                }
            ), 409

    try:
        cur = db.execute(
            """
            INSERT INTO landmarks (building_id, floor_id, node_id, name, sign_text, landmark_type,
                                   qr_code_value, reference_image_path, svg_x, svg_y, description, confidence_threshold)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                building_id,
                floor_id,
                node_id,
                name,
                (data.get("sign_text") or name).strip().upper(),
                data.get("landmark_type") or "sign",
                qr_val,
                ref_img_url,
                float(data.get("svg_x") or 200),
                float(data.get("svg_y") or 200),
                (data.get("description") or "").strip(),
                thresh,
            ),
        )
        db.commit()
    except DB_INTEGRITY_ERRORS:
        return jsonify({"ok": False, "error": "QR code value must be globally unique across all buildings."}), 409
    return jsonify({"ok": True, "id": cur.lastrowid, "reference_image_path": ref_img_url, "qr_code_value": qr_val}), 201


@admin_bp.route("/landmarks/suggest-qr", methods=["GET"])
@admin_required
def api_suggest_qr():
    import re as _re
    building_id = request.args.get("building_id", type=int)
    floor_id = request.args.get("floor_id", type=int)
    name = (request.args.get("name") or "LANDMARK").strip()
    if not building_id or not floor_id:
        return jsonify({"ok": False, "error": "building_id and floor_id are required."}), 400
    db = get_db()
    row = db.execute(
        "SELECT b.code AS bcode, f.floor_number AS fnum, f.label AS flabel FROM floors f JOIN buildings b ON b.id = f.building_id WHERE f.id = ? AND f.building_id = ?",
        (floor_id, building_id),
    ).fetchone()
    if not row:
        return jsonify({"ok": False, "error": "Floor does not belong to that building."}), 400
    slug = _re.sub(r"[^A-Z0-9]+", "_", name.upper()).strip("_") or "MARKER"
    bcode = _re.sub(r"[^A-Z0-9]+", "_", row["bcode"].upper()).strip("_")
    base = f"COGNITIVEPATH|{bcode}|F{row['fnum']}|{slug}"
    candidate = base
    suffix = 2
    while db.execute("SELECT 1 FROM landmarks WHERE qr_code_value = ?", (candidate,)).fetchone():
        candidate = f"{base}_{suffix}"
        suffix += 1
    return jsonify({"ok": True, "qr_code_value": candidate})


@admin_bp.route("/landmarks/<int:landmark_id>", methods=["DELETE"])
@admin_required
def api_delete_landmark(landmark_id: int):
    db = get_db()
    db.execute("DELETE FROM landmarks WHERE id = ?", (landmark_id,))
    db.commit()
    return jsonify({"ok": True, "deleted": landmark_id})


# ---------------- Graph Nodes & Edges ----------------
@admin_bp.route("/graph/<int:building_id>", methods=["GET"])
@admin_required
def api_admin_graph(building_id: int):
    nodes, edges = get_building_graph(building_id)
    return jsonify(
        {
            "ok": True,
            "nodes": nodes,
            "edges": edges,
            "validation": validate_building_graph(building_id),
        }
    )


@admin_bp.route("/nodes", methods=["POST"])
@admin_required
def api_create_node():
    data = get_json_body()
    try:
        floor_id = int(data.get("floor_id"))
        svg_x = float(data.get("svg_x"))
        svg_y = float(data.get("svg_y"))
    except (TypeError, ValueError):
        return jsonify({"ok": False, "error": "floor_id, svg_x, and svg_y are required."}), 400
    label = (data.get("label") or "").strip()
    if not label:
        return jsonify({"ok": False, "error": "Node label is required."}), 400
    node_type = data.get("node_type") or "corridor"
    valid_types = {"corridor", "room", "entrance", "exit", "stairs", "lift", "landmark", "junction"}
    if node_type not in valid_types:
        return jsonify({"ok": False, "error": "Invalid node_type."}), 400

    db = get_db()
    cur = db.execute(
        """
        INSERT INTO navigation_nodes (floor_id, label, node_type, svg_x, svg_y, accessible)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (floor_id, label, node_type, svg_x, svg_y, 1 if data.get("accessible", True) else 0),
    )
    db.commit()
    return jsonify({"ok": True, "id": cur.lastrowid}), 201


@admin_bp.route("/nodes/<int:node_id>", methods=["DELETE"])
@admin_required
def api_delete_node(node_id: int):
    db = get_db()
    db.execute("DELETE FROM navigation_nodes WHERE id = ?", (node_id,))
    db.commit()
    return jsonify({"ok": True, "deleted": node_id})


@admin_bp.route("/edges", methods=["POST"])
@admin_required
def api_create_edge():
    data = get_json_body()
    try:
        from_node_id = int(data.get("from_node_id"))
        to_node_id = int(data.get("to_node_id"))
        distance_m = float(data.get("distance_m"))
    except (TypeError, ValueError):
        return jsonify({"ok": False, "error": "Valid from_node_id, to_node_id, and distance_m are required."}), 400
    if from_node_id == to_node_id:
        return jsonify({"ok": False, "error": "Cannot connect a node to itself."}), 400
    if distance_m <= 0:
        return jsonify({"ok": False, "error": "Distance must be greater than zero."}), 400
    edge_type = data.get("edge_type") or "corridor"
    if edge_type not in ("corridor", "stairs", "lift", "entrance", "ramp"):
        return jsonify({"ok": False, "error": "Invalid edge_type."}), 400
    # Stairs are automatically non-accessible unless explicitly overridden
    default_acc = False if edge_type == "stairs" else True
    is_acc = 1 if data.get("is_accessible", default_acc) else 0

    db = get_db()
    # Prevent accidental cross-building graph edges
    n_from = db.execute(
        "SELECT f.building_id FROM navigation_nodes n JOIN floors f ON f.id = n.floor_id WHERE n.id = ?",
        (from_node_id,),
    ).fetchone()
    n_to = db.execute(
        "SELECT f.building_id FROM navigation_nodes n JOIN floors f ON f.id = n.floor_id WHERE n.id = ?",
        (to_node_id,),
    ).fetchone()
    if not n_from or not n_to:
        return jsonify({"ok": False, "error": "One or both navigation nodes do not exist."}), 404
    if n_from["building_id"] != n_to["building_id"]:
        return jsonify({"ok": False, "error": "Cannot connect navigation nodes belonging to different buildings."}), 400

    cur = db.execute(
        """
        INSERT INTO navigation_edges (from_node_id, to_node_id, distance_m, edge_type, is_accessible, is_blocked, block_reason, bidirectional)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            from_node_id,
            to_node_id,
            round(distance_m, 2),
            edge_type,
            is_acc,
            1 if data.get("is_blocked") else 0,
            (data.get("block_reason") or "").strip(),
            1 if data.get("bidirectional", True) else 0,
        ),
    )
    db.commit()
    return jsonify({"ok": True, "id": cur.lastrowid}), 201


@admin_bp.route("/edges/<int:edge_id>", methods=["PATCH"])
@admin_required
def api_update_edge(edge_id: int):
    data = get_json_body()
    db = get_db()
    edge = db.execute("SELECT * FROM navigation_edges WHERE id = ?", (edge_id,)).fetchone()
    if not edge:
        return jsonify({"ok": False, "error": "Edge not found."}), 404
    is_blocked = 1 if data.get("is_blocked", edge["is_blocked"]) else 0
    reason = (data.get("block_reason", edge["block_reason"]) or "").strip() if is_blocked else ""
    is_acc = 1 if data.get("is_accessible", edge["is_accessible"]) else 0
    dist = float(data.get("distance_m", edge["distance_m"]))
    if dist <= 0:
        return jsonify({"ok": False, "error": "Distance must be positive."}), 400
    db.execute(
        """
        UPDATE navigation_edges
        SET is_blocked = ?, block_reason = ?, is_accessible = ?, distance_m = ?
        WHERE id = ?
        """,
        (is_blocked, reason, is_acc, dist, edge_id),
    )
    db.commit()
    return jsonify({"ok": True, "id": edge_id, "is_blocked": bool(is_blocked)})


@admin_bp.route("/edges/<int:edge_id>", methods=["DELETE"])
@admin_required
def api_delete_edge(edge_id: int):
    db = get_db()
    db.execute("DELETE FROM navigation_edges WHERE id = ?", (edge_id,))
    db.commit()
    return jsonify({"ok": True, "deleted": edge_id})


# ---------------- Settings & Sessions ----------------
@admin_bp.route("/settings", methods=["PUT"])
@admin_required
def api_update_settings():
    data = get_json_body()
    db = get_db()
    for key, val in data.items():
        if key == "csrf_token":
            continue
        db.execute(
            "UPDATE admin_settings SET value = ?, updated_at = datetime('now') WHERE key = ?",
            (str(val).strip(), str(key)),
        )
    db.commit()
    return jsonify({"ok": True})


@admin_bp.route("/sessions", methods=["GET"])
@admin_required
def api_admin_sessions():
    db = get_db()
    rows = db.execute(
        """
        SELECT s.*, b.name AS building_name, u.full_name AS user_name, u.email AS user_email
        FROM navigation_sessions s
        JOIN buildings b ON b.id = s.building_id
        JOIN users u ON u.id = s.user_id
        ORDER BY s.started_at DESC, s.id DESC
        LIMIT 100
        """
    ).fetchall()
    return jsonify({"ok": True, "sessions": [dict(r) for r in rows]})


@admin_bp.route("/building-requests", methods=["GET"])
@admin_required
def api_list_building_requests():
    db = get_db()
    rows = db.execute("SELECT * FROM building_requests ORDER BY created_at DESC, id DESC LIMIT 100").fetchall()
    return jsonify({"ok": True, "requests": [dict(r) for r in rows]})


@admin_bp.route("/building-requests/<int:req_id>", methods=["PATCH"])
@admin_required
def api_update_building_request(req_id: int):
    data = get_json_body()
    status = (data.get("status") or "").strip().lower()
    if status not in ("pending", "reviewed", "approved", "declined"):
        return jsonify({"ok": False, "error": "Invalid request status."}), 400
    db = get_db()
    row = db.execute("SELECT id FROM building_requests WHERE id = ?", (req_id,)).fetchone()
    if not row:
        return jsonify({"ok": False, "error": "Building request not found."}), 404
    db.execute("UPDATE building_requests SET status = ? WHERE id = ?", (status, req_id))
    db.commit()
    return jsonify({"ok": True, "id": req_id, "status": status})


# ---------------- Dynamic Reference Data (Countries / States / Cities / Categories) ----------------
@admin_bp.route("/reference", methods=["GET"])
@admin_required
def api_admin_reference():
    return jsonify(
        {
            "ok": True,
            "countries": list_countries(),
            "states": list_states(),
            "cities": list_cities(limit=500),
            "categories": list_building_categories(),
        }
    )


@admin_bp.route("/countries", methods=["POST"])
@admin_required
def api_create_country():
    data = get_json_body()
    name = (data.get("name") or "").strip()
    if len(name) < 2:
        return jsonify({"ok": False, "error": "Country name is required."}), 400
    iso = (data.get("iso_code") or "").strip().upper()[:4]
    db = get_db()
    try:
        cur = db.execute("INSERT INTO countries (name, iso_code) VALUES (?, ?)", (name, iso))
        db.commit()
    except DB_INTEGRITY_ERRORS:
        return jsonify({"ok": False, "error": f"Country '{name}' already exists."}), 409
    return jsonify({"ok": True, "id": cur.lastrowid, "name": name}), 201


@admin_bp.route("/states", methods=["POST"])
@admin_required
def api_create_state():
    data = get_json_body()
    country_name = (data.get("country") or "").strip()
    name = (data.get("name") or "").strip()
    rtype = (data.get("region_type") or "State").strip()
    if not country_name or len(name) < 2:
        return jsonify({"ok": False, "error": "Country and state/region name are required."}), 400
    db = get_db()
    db.execute("INSERT OR IGNORE INTO countries (name) VALUES (?)", (country_name,))
    crow = db.execute("SELECT id FROM countries WHERE LOWER(name) = LOWER(?)", (country_name,)).fetchone()
    try:
        cur = db.execute(
            "INSERT INTO states (country_id, name, region_type) VALUES (?, ?, ?)",
            (crow["id"], name, rtype),
        )
        db.commit()
    except DB_INTEGRITY_ERRORS:
        return jsonify({"ok": False, "error": f"Region '{name}' already exists in {country_name}."}), 409
    return jsonify({"ok": True, "id": cur.lastrowid, "name": name}), 201


@admin_bp.route("/cities", methods=["POST"])
@admin_required
def api_create_city():
    data = get_json_body()
    country_name = (data.get("country") or "India").strip()
    state_name = (data.get("state") or "").strip()
    city_name = (data.get("name") or "").strip()
    if not country_name or len(city_name) < 2:
        return jsonify({"ok": False, "error": "Country and city/town name are required."}), 400
    lat = float(data["latitude"]) if data.get("latitude") not in (None, "") else None
    lon = float(data["longitude"]) if data.get("longitude") not in (None, "") else None
    db = get_db()
    ensure_location_and_category_registered(
        db, country_name=country_name, state_name=state_name, city_name=city_name, latitude=lat, longitude=lon
    )
    row = db.execute(
        "SELECT ct.id FROM cities ct JOIN countries c ON c.id = ct.country_id WHERE LOWER(c.name) = LOWER(?) AND LOWER(ct.name) = LOWER(?) ORDER BY ct.id DESC LIMIT 1",
        (country_name, city_name),
    ).fetchone()
    return jsonify({"ok": True, "id": row["id"] if row else None, "name": city_name}), 201


@admin_bp.route("/cities/<int:city_id>", methods=["DELETE"])
@admin_required
def api_delete_city(city_id: int):
    db = get_db()
    db.execute("DELETE FROM cities WHERE id = ?", (city_id,))
    db.commit()
    return jsonify({"ok": True, "deleted": city_id})


@admin_bp.route("/categories", methods=["POST"])
@admin_required
def api_create_category():
    data = get_json_body()
    name = (data.get("name") or "").strip()
    desc = (data.get("description") or "").strip()
    if len(name) < 2:
        return jsonify({"ok": False, "error": "Category name is required."}), 400
    db = get_db()
    try:
        cur = db.execute(
            "INSERT INTO building_categories (name, is_custom, description) VALUES (?, 1, ?)",
            (name, desc),
        )
        db.commit()
    except DB_INTEGRITY_ERRORS:
        return jsonify({"ok": False, "error": f"Category '{name}' already exists."}), 409
    return jsonify({"ok": True, "id": cur.lastrowid, "name": name}), 201


@admin_bp.route("/categories/<int:category_id>", methods=["DELETE"])
@admin_required
def api_delete_category(category_id: int):
    db = get_db()
    db.execute("DELETE FROM building_categories WHERE id = ? AND is_custom = 1", (category_id,))
    db.commit()
    return jsonify({"ok": True, "deleted": category_id})
