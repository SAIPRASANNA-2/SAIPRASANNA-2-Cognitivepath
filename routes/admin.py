"""Administrator studio CRUD API (Supabase SDK + server-side admin verification)."""

import json
import re as _re
from datetime import datetime, timezone

from flask import Blueprint, current_app, jsonify, request

from models.building import (
    _is_missing_schema_error,
    ensure_location_and_category_registered,
    get_block,
    list_blocks,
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
from services.supabase_client import get_supabase_admin

admin_bp = Blueprint("admin", __name__, url_prefix="/api/admin")


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def _is_unique_violation(exc: Exception) -> bool:
    code = str(getattr(exc, "code", "") or "")
    msg = str(exc or "").lower()
    return code == "23505" or "duplicate key" in msg or "unique constraint" in msg


def _count_rows(sb, table: str, filters: dict | None = None) -> int:
    q = sb.table(table).select("*", count="exact").limit(1)
    for k, v in (filters or {}).items():
        q = q.eq(k, v)
    res = q.execute()
    return int(res.count or 0)


@admin_bp.route("/overview", methods=["GET"])
@admin_required
def api_overview():
    """Fast single-wave parallel Supabase fetch so Vercel serverless never times out."""
    from collections import Counter
    from concurrent.futures import ThreadPoolExecutor

    import cv2 as _cv2

    from services.landmark_service import PYTESSERACT_IMPORTED, _find_tesseract_binary

    sb = get_supabase_admin()

    def _safe_blocks():
        try:
            return sb.table("building_blocks").select("*").execute().data or []
        except Exception:
            return []

    def _fetch_analytics():
        try:
            return get_analytics_summary(user_id=None)
        except Exception:
            return {}

    def _safe_active_sessions():
        try:
            return (
                sb.table("navigation_sessions")
                .select("building_id, status")
                .eq("status", "active")
                .execute()
                .data
                or []
            )
        except Exception:
            return []

    # Execute all independent Supabase reads concurrently in 1 network wave
    tasks = {
        "buildings": lambda: sb.table("buildings").select("*").execute().data or [],
        "blocks": _safe_blocks,
        "floors": lambda: sb.table("floors").select("*").execute().data or [],
        "rooms": lambda: sb.table("rooms").select("id, building_id, floor_id").execute().data or [],
        "landmarks": lambda: sb.table("landmarks").select("id, building_id, qr_code_value, reference_image_path").execute().data or [],
        "nodes": lambda: sb.table("navigation_nodes").select("*").execute().data or [],
        "edges": lambda: sb.table("navigation_edges").select("*").execute().data or [],
        "settings": lambda: sb.table("admin_settings").select("*").order("key").execute().data or [],
        "users_count": lambda: _count_rows(sb, "profiles"),
        "sessions_count": lambda: _count_rows(sb, "navigation_sessions"),
        "active_sessions": _safe_active_sessions,
        "analytics": _fetch_analytics,
    }
    raw: dict = {}
    with ThreadPoolExecutor(max_workers=8) as pool:
        futs = {k: pool.submit(fn) for k, fn in tasks.items()}
        for k, fut in futs.items():
            raw[k] = fut.result()

    all_buildings = [dict(r) for r in raw["buildings"]]
    all_blocks = [dict(r) for r in raw["blocks"]]
    all_floors = [dict(r) for r in raw["floors"]]
    all_rooms = raw["rooms"]
    all_landmarks = raw["landmarks"]
    all_nodes = [dict(r) for r in raw["nodes"]]
    all_edges = [dict(r) for r in raw["edges"]]
    settings_rows = [dict(r) for r in raw["settings"]]

    active_session_counts = Counter(
        s.get("building_id") for s in raw["active_sessions"] if s.get("building_id") is not None
    )
    non_archived_buildings = sum(1 for b in all_buildings if (b.get("status") or "").lower() != "archived")
    archived_buildings = len(all_buildings) - non_archived_buildings

    counts = {
        "buildings": len(all_buildings),
        "non_archived_buildings": non_archived_buildings,
        "archived_buildings": archived_buildings,
        "floors": len(all_floors),
        "rooms": len(all_rooms),
        "landmarks": len(all_landmarks),
        "nodes": len(all_nodes),
        "edges": len(all_edges),
        "blocked_edges": sum(1 for e in all_edges if e.get("is_blocked")),
        "users": int(raw["users_count"] or 0),
        "sessions": int(raw["sessions_count"] or 0),
    }

    # Index blocks, floors, rooms, landmarks, nodes, and edges in memory
    blocks_by_id = {bk["id"]: bk for bk in all_blocks}
    blocks_by_bldg: dict[int, list[dict]] = {}
    for bk in all_blocks:
        if (bk.get("status") or "").lower() != "archived":
            blocks_by_bldg.setdefault(bk["building_id"], []).append(
                {
                    "id": bk["id"],
                    "name": bk["name"],
                    "code": bk["code"],
                    "status": bk.get("status") or "draft",
                }
            )
    for blist in blocks_by_bldg.values():
        blist.sort(key=lambda x: (x.get("name") or "").lower())

    floor_by_id = {f["id"]: f for f in all_floors}
    floor_counts = Counter(f.get("building_id") for f in all_floors if f.get("building_id") is not None)
    room_counts = Counter(r.get("building_id") for r in all_rooms if r.get("building_id") is not None)
    lm_counts = Counter(l.get("building_id") for l in all_landmarks if l.get("building_id") is not None)

    floors_by_bldg: dict[int, list[dict]] = {}
    bounds_by_bldg: dict[int, dict[int, tuple[float, float]]] = {}
    for f in all_floors:
        bid = f["building_id"]
        blk = blocks_by_id.get(f.get("block_id")) if f.get("block_id") else None
        floors_by_bldg.setdefault(bid, []).append(
            {
                "id": f["id"],
                "floor_number": f.get("floor_number"),
                "label": f.get("label") or f"Floor {f.get('floor_number')}",
                "block_id": f.get("block_id"),
                "block_name": blk["name"] if blk else "",
                "block_code": blk["code"] if blk else "",
            }
        )
        bounds_by_bldg.setdefault(bid, {})[f["id"]] = (
            float(f.get("map_width") or 1000.0),
            float(f.get("map_height") or 620.0),
        )
    for flist in floors_by_bldg.values():
        flist.sort(key=lambda x: ((x.get("block_name") or "").lower(), x.get("floor_number") or 0))

    nodes_by_bldg: dict[int, list[dict]] = {}
    node_bldg: dict[int, int] = {}
    for n in all_nodes:
        f = floor_by_id.get(n.get("floor_id"))
        if not f:
            continue
        bid = f["building_id"]
        node_bldg[n["id"]] = bid
        nn = dict(n)
        nn["floor_number"] = f.get("floor_number")
        nn["floor_label"] = f.get("label") or f"Floor {f.get('floor_number')}"
        nn["building_id"] = bid
        nodes_by_bldg.setdefault(bid, []).append(nn)

    edges_by_bldg: dict[int, list[dict]] = {}
    for e in all_edges:
        fb = node_bldg.get(e.get("from_node_id"))
        tb = node_bldg.get(e.get("to_node_id"))
        if fb is not None and fb == tb:
            edges_by_bldg.setdefault(fb, []).append(e)

    buildings_out = []
    validations = {}
    for b in all_buildings:
        bid = b["id"]
        b_floors = floors_by_bldg.get(bid, [])
        b_blocks = blocks_by_bldg.get(bid, [])
        b_nodes = nodes_by_bldg.get(bid, [])
        b_edges = edges_by_bldg.get(bid, [])
        b["floor_count"] = floor_counts.get(bid, 0)
        b["block_count"] = len(b_blocks)
        b["blocks"] = b_blocks
        b["floors"] = b_floors
        b["floor_labels"] = [
            f"{f['block_name']} · {f['label']}" if f.get("block_name") else f["label"]
            for f in b_floors
        ]
        b["room_count"] = room_counts.get(bid, 0)
        b["landmark_count"] = lm_counts.get(bid, 0)
        b["node_count"] = len(b_nodes)
        b["edge_count"] = len(b_edges)
        b["blocked_edge_count"] = sum(1 for e in b_edges if e.get("is_blocked"))
        b["active_session_count"] = active_session_counts.get(bid, 0)
        b["maps_uploaded_count"] = sum(
            1 for f in all_floors if f.get("building_id") == bid and f.get("map_image_path")
        )
        b["has_indoor_map"] = bool(b["floor_count"] > 0 and (b["room_count"] > 0 or len(b_nodes) > 0))
        b["is_ready_for_navigation"] = bool(
            (b.get("status") or "").lower() == "active" and b["floor_count"] > 0 and len(b_nodes) > 0
        )
        buildings_out.append(b)
        validations[bid] = validate_building_graph(
            bid,
            nodes=b_nodes,
            edges=b_edges,
            floor_bounds=bounds_by_bldg.get(bid, {}),
        )

    buildings_out.sort(key=lambda r: (int(bool(r.get("is_demo"))), (r.get("name") or "").lower()))

    # Compute CV capabilities from already-fetched landmarks & settings (zero extra DB calls)
    import os as _os
    settings_map = {s.get("key"): str(s.get("value") or "") for s in settings_rows}
    tesseract_bin = _find_tesseract_binary() if PYTESSERACT_IMPORTED else None
    ocr_available = bool(PYTESSERACT_IMPORTED and tesseract_bin)
    model_path = settings_map.get("cv_model_path", "").strip()
    model_configured = bool(model_path and _os.path.isfile(model_path))
    qr_count = sum(1 for lm in all_landmarks if lm.get("qr_code_value"))
    ref_img_count = sum(1 for lm in all_landmarks if lm.get("reference_image_path"))
    mode = (
        "QR + ORB Reference Matching Active (OCR & Trained Model Optional)"
        if not ocr_available and not model_configured
        else ("OCR + QR + ORB Active" if ocr_available and not model_configured else "Full Recognition Pipeline Configured")
    )
    capabilities = {
        "opencv_available": True,
        "opencv_version": getattr(_cv2, "__version__", "unknown"),
        "qr_detector_available": hasattr(_cv2, "QRCodeDetector"),
        "pytesseract_installed": PYTESSERACT_IMPORTED,
        "tesseract_binary_found": bool(tesseract_bin),
        "ocr_available": ocr_available,
        "orb_feature_matching_available": True,
        "trained_model_path": model_path if model_configured else "",
        "trained_model_configured": model_configured,
        "registered_landmarks": len(all_landmarks),
        "qr_registered_landmarks": qr_count,
        "reference_image_landmarks": ref_img_count,
        "mode_label": mode,
    }

    return jsonify(
        {
            "ok": True,
            "counts": counts,
            "buildings": buildings_out,
            "graph_validations": validations,
            "analytics": raw["analytics"],
            "settings": settings_rows,
            "capabilities": capabilities,
        }
    )


# ---------------- Automatic Real Building Discovery & Import ----------------
def _find_duplicate_building(existing_buildings: list[dict], name: str, lat: float | None, lon: float | None, external_id: str = ""):
    """Detect already-imported buildings by external ID OR normalized name + coordinates within 120 m."""
    from services.location_service import haversine_meters

    ext_clean = (external_id or "").strip().lower()
    name_clean = _re.sub(r"[^a-z0-9]+", " ", (name or "").lower()).strip()

    for b in existing_buildings:
        desc = str(b.get("description") or "").lower()
        if ext_clean and f"ext_ref:{ext_clean}" in desc:
            return b
        b_name = _re.sub(r"[^a-z0-9]+", " ", (b.get("name") or "").lower()).strip()
        if lat is not None and lon is not None and b.get("latitude") is not None and b.get("longitude") is not None:
            try:
                dist = haversine_meters(float(lat), float(lon), float(b["latitude"]), float(b["longitude"]))
            except (TypeError, ValueError):
                dist = 999999.0
            if dist <= 120.0 and (b_name == name_clean or (name_clean and (name_clean in b_name or b_name in name_clean))):
                return b
    return None


def _generate_unique_building_code(sb, name: str) -> str:
    tokens = _re.sub(r"[^A-Z0-9]+", "-", (name or "BLDG").upper()).strip("-")
    base = (tokens[:14] or "BLDG").strip("-")
    candidate = base
    suffix = 2
    while sb.table("buildings").select("id").ilike("code", candidate).limit(1).execute().data:
        candidate = f"{base[:10]}-{suffix}"
        suffix += 1
    return candidate


@admin_bp.route("/buildings/discover", methods=["GET"])
@admin_required
def api_admin_discover_real_buildings():
    """Discover real buildings near GPS or by search query via Google Places / Photon / Nominatim / Overpass."""
    from services.geo_service import search_destinations_near, search_nearby_places

    q = request.args.get("q", "", type=str).strip()
    category = request.args.get("category", "Hospitals and Clinics", type=str).strip()
    lat = request.args.get("lat", type=float)
    lon = request.args.get("lon", type=float)
    radius_m = request.args.get("radius_m", 5000, type=int)

    existing = list_buildings(include_archived=True, include_demo=True)

    if q:
        raw = search_destinations_near(q=q, lat=lat, lon=lon, limit=15)
        items = [it for it in (raw.get("results") or []) if not it.get("is_registered")]
        ext_status = raw.get("external_status")
        msg = raw.get("message", "")
    elif lat is not None and lon is not None:
        raw = search_nearby_places(lat=lat, lon=lon, category=category, radius_m=radius_m, limit=25)
        items = list(raw.get("nearby_places") or [])
        ext_status = raw.get("external_status")
        msg = raw.get("message", "")
    else:
        return jsonify({"ok": False, "error": "Enter a building name/address or share your current location to discover nearby buildings."}), 400

    out = []
    for it in items:
        ilat = it.get("lat")
        ilon = it.get("lon")
        ext_id = str(it.get("id") or it.get("external_id") or "")
        dup = _find_duplicate_building(existing, it.get("name", ""), ilat, ilon, ext_id)
        out.append(
            {
                "external_id": ext_id,
                "name": it.get("name") or "",
                "category": it.get("category") or "Other",
                "address": it.get("address") or "",
                "city": it.get("city") or "",
                "district": it.get("district") or "",
                "state": it.get("state") or "",
                "country": it.get("country") or "India",
                "lat": ilat,
                "lon": ilon,
                "distance_m": it.get("distance_m"),
                "distance_km": it.get("distance_km"),
                "phone": it.get("phone") or "",
                "website": it.get("website") or "",
                "source": it.get("source") or "External Map",
                "already_imported": bool(dup),
                "existing_building_id": dup["id"] if dup else None,
            }
        )

    return jsonify(
        {
            "ok": True,
            "results": out,
            "external_status": ext_status,
            "message": msg,
        }
    )


@admin_bp.route("/buildings/import", methods=["POST"])
@admin_required
def api_admin_import_building():
    """One-click import of a discovered real building into Supabase as a Draft (never creates fake rooms/plans)."""
    data = get_json_body()
    name = (data.get("name") or "").strip()
    if len(name) < 2:
        return jsonify({"ok": False, "error": "Building name is required to import."}), 400

    lat = data.get("lat", data.get("latitude"))
    lon = data.get("lon", data.get("longitude"))
    try:
        lat = float(lat) if lat not in (None, "") else None
        lon = float(lon) if lon not in (None, "") else None
    except (TypeError, ValueError):
        return jsonify({"ok": False, "error": "Invalid building coordinates."}), 400
    if lat is None or lon is None or not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
        return jsonify({"ok": False, "error": "Valid latitude and longitude are required to import a building."}), 400

    external_id = (data.get("external_id") or "").strip()
    existing = list_buildings(include_archived=True, include_demo=True)
    dup = _find_duplicate_building(existing, name, lat, lon, external_id)
    if dup:
        return jsonify(
            {
                "ok": False,
                "error": f"'{dup['name']}' is already imported in CognitivePath.",
                "existing_building_id": dup["id"],
            }
        ), 409

    category = (data.get("category") or "Other").strip()
    large_venue = any(k in category.lower() for k in ("university", "college", "hospital", "mall", "airport", "stadium", "convention"))
    default_radius = 250.0 if large_venue else 150.0
    source = (data.get("source") or "External Map").strip()
    contact_bits = [b for b in (
        f"Phone: {data['phone']}" if data.get("phone") else "",
        f"Website: {data['website']}" if data.get("website") else "",
    ) if b]
    desc = f"Imported from {source}. Indoor floor plans and graph paths must be configured before publishing."
    if contact_bits:
        desc += " " + " | ".join(contact_bits)
    if external_id:
        desc += f" [ext_ref:{external_id.lower()}]"

    sb = get_supabase_admin()
    code = _generate_unique_building_code(sb, name)
    now = _utc_now()
    res = (
        sb.table("buildings")
        .insert(
            {
                "name": name,
                "code": code,
                "organization": (data.get("organization") or name).strip(),
                "address": (data.get("address") or "").strip(),
                "city": (data.get("city") or "").strip(),
                "district": (data.get("district") or "").strip(),
                "state": (data.get("state") or "").strip(),
                "country": (data.get("country") or "India").strip(),
                "postal_code": (data.get("postal_code") or "").strip(),
                "category": category,
                "description": desc,
                "accessibility_notes": (data.get("accessibility_notes") or "").strip(),
                "latitude": round(lat, 6),
                "longitude": round(lon, 6),
                "outdoor_radius_m": default_radius,
                "is_demo": 0,
                "status": "draft",
                "created_at": now,
                "updated_at": now,
            }
        )
        .execute()
    )
    new_id = res.data[0]["id"]

    ensure_location_and_category_registered(
        country_name=(data.get("country") or "India").strip(),
        state_name=(data.get("state") or "").strip(),
        city_name=(data.get("city") or "").strip(),
        category_name=category,
        latitude=lat,
        longitude=lon,
    )

    return jsonify(
        {
            "ok": True,
            "id": new_id,
            "code": code,
            "status": "draft",
            "message": f"Imported '{name}' as a draft. Next: add floors, upload floor plans, mark rooms/lifts, and connect paths.",
        }
    ), 201


@admin_bp.route("/buildings/<int:building_id>/quick-place", methods=["POST"])
@admin_required
def api_admin_quick_place(building_id: int):
    """Single-click visual map placement: creates a navigation node and optional linked room together."""
    data = get_json_body()
    try:
        floor_id = int(data.get("floor_id"))
        svg_x = float(data.get("svg_x"))
        svg_y = float(data.get("svg_y"))
    except (TypeError, ValueError):
        return jsonify({"ok": False, "error": "floor_id, svg_x, and svg_y are required."}), 400

    kind = (data.get("kind") or "corridor").strip().lower()
    label = (data.get("label") or kind.title()).strip()
    sb = get_supabase_admin()
    f_rows = sb.table("floors").select("*").eq("id", floor_id).limit(1).execute().data
    if not f_rows or f_rows[0]["building_id"] != building_id:
        return jsonify({"ok": False, "error": "Floor does not belong to this building."}), 400
    floor_block_id = f_rows[0].get("block_id")

    node_type = kind if kind in ("corridor", "room", "entrance", "exit", "stairs", "lift", "landmark", "junction") else "room"
    now = _utc_now()
    n_payload = {
        "floor_id": floor_id,
        "label": label,
        "node_type": node_type,
        "svg_x": round(svg_x, 1),
        "svg_y": round(svg_y, 1),
        "accessible": 0 if node_type == "stairs" else 1,
        "created_at": now,
    }
    if floor_block_id is not None:
        n_payload["block_id"] = floor_block_id
    n_res = sb.table("navigation_nodes").insert(n_payload).execute()
    node_id = n_res.data[0]["id"]
    room_id = None

    create_room = kind not in ("corridor", "junction") and bool(data.get("create_room", True))
    if create_room:
        rtype = kind if kind in ("department", "room", "facility", "entrance", "exit", "restroom", "lab", "office", "auditorium", "library", "stairs", "lift", "reception") else "room"
        r_payload = {
            "building_id": building_id,
            "floor_id": floor_id,
            "node_id": node_id,
            "name": label,
            "code": (data.get("code") or "").strip(),
            "room_type": rtype,
            "description": (data.get("description") or "").strip(),
            "svg_x": max(0.0, round(svg_x - 55, 1)),
            "svg_y": max(0.0, round(svg_y - 35, 1)),
            "width": 110.0,
            "height": 70.0,
            "is_accessible": 0 if rtype == "stairs" else 1,
            "keywords": label.lower(),
            "created_at": now,
        }
        if floor_block_id is not None:
            r_payload["block_id"] = floor_block_id
        r_res = sb.table("rooms").insert(r_payload).execute()
        room_id = r_res.data[0]["id"]

    return jsonify({"ok": True, "node_id": node_id, "room_id": room_id, "label": label}), 201


@admin_bp.route("/floors/<int:floor_id>/auto-connect", methods=["POST"])
@admin_required
def api_admin_auto_connect_floor(floor_id: int):
    """
    Draft graph assistant: chains corridor/junction nodes along the floor and connects
    each unlinked room/entrance/lift/stairs node to its nearest corridor node.
    Distance uses the floor's real `scale_meters_per_unit`. Requires admin validation before publish.
    """
    import math as _math

    sb = get_supabase_admin()
    f_rows = sb.table("floors").select("*").eq("id", floor_id).limit(1).execute().data
    if not f_rows:
        return jsonify({"ok": False, "error": "Floor not found."}), 404
    floor = f_rows[0]
    scale = float(floor.get("scale_meters_per_unit") or 0.08)
    nodes, edges = get_building_graph(floor["building_id"])
    f_nodes = [n for n in nodes if n["floor_id"] == floor_id]
    if len(f_nodes) < 2:
        return jsonify({"ok": False, "error": "Place at least 2 nodes on this floor before auto-connecting."}), 400

    existing_pairs = set()
    for e in edges:
        existing_pairs.add((e["from_node_id"], e["to_node_id"]))
        existing_pairs.add((e["to_node_id"], e["from_node_id"]))

    corridors = sorted(
        [n for n in f_nodes if n["node_type"] in ("corridor", "junction")],
        key=lambda n: (float(n["svg_x"]), float(n["svg_y"])),
    )
    created = 0
    now = _utc_now()

    def _add_edge(a, b, etype="corridor", acc=1):
        nonlocal created
        if a["id"] == b["id"] or (a["id"], b["id"]) in existing_pairs:
            return
        px = _math.hypot(float(a["svg_x"]) - float(b["svg_x"]), float(a["svg_y"]) - float(b["svg_y"]))
        dist_m = round(max(1.0, px * scale), 2)
        sb.table("navigation_edges").insert(
            {
                "from_node_id": a["id"],
                "to_node_id": b["id"],
                "distance_m": dist_m,
                "edge_type": etype,
                "is_accessible": acc,
                "is_blocked": 0,
                "block_reason": "",
                "bidirectional": 1,
                "created_at": now,
            }
        ).execute()
        existing_pairs.add((a["id"], b["id"]))
        existing_pairs.add((b["id"], a["id"]))
        created += 1

    # Chain corridor nodes sequentially
    for a, b in zip(corridors, corridors[1:]):
        _add_edge(a, b, "corridor", 1)

    # Connect every non-corridor node to nearest corridor (or nearest other node if no corridors yet)
    targets = corridors if corridors else f_nodes
    for n in f_nodes:
        if n["node_type"] in ("corridor", "junction"):
            continue
        candidates = [t for t in targets if t["id"] != n["id"]]
        if not candidates:
            continue
        nearest = min(
            candidates,
            key=lambda t: _math.hypot(float(n["svg_x"]) - float(t["svg_x"]), float(n["svg_y"]) - float(t["svg_y"])),
        )
        _add_edge(n, nearest, "corridor", 1)

    return jsonify(
        {
            "ok": True,
            "created_edges": created,
            "validation": validate_building_graph(floor["building_id"]),
            "message": f"Created {created} draft edge(s) on {floor['label']}. Review the map and validate connections before publishing.",
        }
    )


@admin_bp.route("/buildings/<int:building_id>/auto-connect-lifts", methods=["POST"])
@admin_required
def api_admin_auto_connect_lifts(building_id: int):
    """Connect matching `lift` (accessible) and `stairs` (non-accessible) nodes across consecutive floors."""
    sb = get_supabase_admin()
    nodes, edges = get_building_graph(building_id)
    if not nodes:
        return jsonify({"ok": False, "error": "Add floor nodes before connecting lifts and stairs."}), 400

    existing_pairs = set()
    for e in edges:
        existing_pairs.add((e["from_node_id"], e["to_node_id"]))
        existing_pairs.add((e["to_node_id"], e["from_node_id"]))

    created = 0
    now = _utc_now()
    for vtype, acc, dist in (("lift", 1, 4.5), ("stairs", 0, 5.0)):
        by_floor: dict[int, list[dict]] = {}
        for n in nodes:
            if n.get("node_type") == vtype:
                by_floor.setdefault(int(n["floor_number"]), []).append(n)
        sorted_floors = sorted(by_floor.keys())
        for fa, fb in zip(sorted_floors, sorted_floors[1:]):
            # Pair first lift/stairs node on consecutive floors (sorted by label)
            na = sorted(by_floor[fa], key=lambda x: x["label"])[0]
            nb = sorted(by_floor[fb], key=lambda x: x["label"])[0]
            if (na["id"], nb["id"]) in existing_pairs:
                continue
            sb.table("navigation_edges").insert(
                {
                    "from_node_id": na["id"],
                    "to_node_id": nb["id"],
                    "distance_m": dist,
                    "edge_type": vtype,
                    "is_accessible": acc,
                    "is_blocked": 0,
                    "block_reason": "",
                    "bidirectional": 1,
                    "created_at": now,
                }
            ).execute()
            existing_pairs.add((na["id"], nb["id"]))
            existing_pairs.add((nb["id"], na["id"]))
            created += 1

    return jsonify(
        {
            "ok": True,
            "created_edges": created,
            "validation": validate_building_graph(building_id),
            "message": f"Created {created} vertical lift/stairs connection(s). Review and validate before publishing.",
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

    sb = get_supabase_admin()
    now = _utc_now()
    try:
        res = (
            sb.table("buildings")
            .insert(
                {
                    "name": name,
                    "code": code,
                    "organization": (data.get("organization") or "").strip(),
                    "address": (data.get("address") or "").strip(),
                    "city": (data.get("city") or "").strip(),
                    "district": (data.get("district") or "").strip(),
                    "state": (data.get("state") or "").strip(),
                    "country": (data.get("country") or "India").strip(),
                    "postal_code": (data.get("postal_code") or "").strip(),
                    "category": (data.get("category") or "Other").strip(),
                    "description": (data.get("description") or "").strip(),
                    "accessibility_notes": (data.get("accessibility_notes") or "").strip(),
                    "latitude": lat,
                    "longitude": lon,
                    "outdoor_radius_m": radius,
                    "is_demo": is_demo,
                    "status": status,
                    "created_at": now,
                    "updated_at": now,
                }
            )
            .execute()
        )
        new_id = res.data[0]["id"]
    except Exception as exc:
        if _is_unique_violation(exc):
            return jsonify({"ok": False, "error": f"Building code '{code}' already exists."}), 409
        return jsonify({"ok": False, "error": "Unable to create building right now."}), 500

    ensure_location_and_category_registered(
        country_name=(data.get("country") or "India").strip(),
        state_name=(data.get("state") or "").strip(),
        city_name=(data.get("city") or "").strip(),
        category_name=(data.get("category") or "Other").strip(),
        latitude=lat,
        longitude=lon,
    )
    return jsonify({"ok": True, "id": new_id}), 201


@admin_bp.route("/buildings/<int:building_id>", methods=["PUT"])
@admin_required
def api_update_building(building_id: int):
    data = get_json_body()
    sb = get_supabase_admin()
    rows = sb.table("buildings").select("*").eq("id", building_id).limit(1).execute().data
    if not rows:
        return jsonify({"ok": False, "error": "Building not found."}), 404
    row = rows[0]

    # Validate name & code explicitly when provided
    raw_name = data.get("name", row["name"])
    raw_code = data.get("code", row["code"])
    name = (raw_name if raw_name is not None else row["name"]).strip()
    code = (raw_code if raw_code is not None else row["code"]).strip().upper()
    if not name:
        return jsonify({"ok": False, "error": "Building name is required."}), 400
    if not code:
        return jsonify({"ok": False, "error": "Building code is required."}), 400

    # Preserve existing coordinates if field is omitted or blank unless explicitly cleared via clear_coordinates=True
    clear_coords = bool(data.get("clear_coordinates", False))
    lat_in = data.get("latitude") if "latitude" in data else row["latitude"]
    lon_in = data.get("longitude") if "longitude" in data else row["longitude"]
    try:
        if lat_in in (None, ""):
            lat = None if clear_coords else row["latitude"]
        else:
            lat = float(lat_in)
        if lon_in in (None, ""):
            lon = None if clear_coords else row["longitude"]
        else:
            lon = float(lon_in)
        rad_in = data.get("outdoor_radius_m") if "outdoor_radius_m" in data else row["outdoor_radius_m"]
        radius = max(10.0, float(rad_in if rad_in not in (None, "") else (row["outdoor_radius_m"] or 150.0)))
    except (TypeError, ValueError):
        return jsonify({"ok": False, "error": "Latitude, longitude, and radius must be valid numbers."}), 400
    if lat is not None and not (-90.0 <= lat <= 90.0):
        return jsonify({"ok": False, "error": "Latitude must be between -90 and 90."}), 400
    if lon is not None and not (-180.0 <= lon <= 180.0):
        return jsonify({"ok": False, "error": "Longitude must be between -180 and 180."}), 400

    status = (data.get("status") or row["status"] or "active").strip().lower()
    if status not in ("active", "draft", "archived"):
        return jsonify({"ok": False, "error": "Invalid building status."}), 400

    validation = validate_building_graph(building_id)
    strict_publish = bool(data.get("strict_publish", False))
    transitioning_to_active = status == "active" and (row.get("status") or "").lower() != "active"
    if transitioning_to_active and strict_publish:
        fl_rows = list_floors(building_id)
        rm_rows = list_rooms(building_id)
        lm_rows = list_landmarks(building_id)
        missing_maps = [f["label"] for f in fl_rows if not f.get("map_image_path")]
        unlinked_rooms = [r["name"] for r in rm_rows if not r.get("node_id")]
        unlinked_qr = [lm["name"] for lm in lm_rows if lm.get("qr_code_value") and not lm.get("node_id")]
        missing_coords = lat is None or lon is None
        if (
            missing_coords
            or not fl_rows
            or not rm_rows
            or missing_maps
            or unlinked_rooms
            or unlinked_qr
            or not validation["healthy"]
        ):
            extra = list(validation.get("warnings") or [])
            if missing_coords:
                extra.append("Add valid building latitude and longitude before publishing.")
            if not fl_rows:
                extra.append("Add at least one floor before publishing.")
            if not rm_rows:
                extra.append("Add at least one room/destination before publishing.")
            if missing_maps:
                extra.append(f"Upload floor plans for: {', '.join(missing_maps)}.")
            if unlinked_rooms:
                extra.append(f"Link {len(unlinked_rooms)} room(s) to navigation nodes before publishing.")
            if unlinked_qr:
                extra.append(f"Link {len(unlinked_qr)} QR landmark(s) to navigation nodes before publishing.")
            validation["warnings"] = extra
            return jsonify(
                {
                    "ok": False,
                    "error": "Cannot publish building until building details, floor plans, rooms, QR markers, and navigation paths are validated.",
                    "validation": validation,
                }
            ), 422

    # Helper: preserve existing value if key is missing/None; allow intentional string update when key is present
    def _opt_str(field: str, fallback: str = "") -> str:
        if field not in data or data.get(field) is None:
            return (row.get(field) if row.get(field) is not None else fallback)
        return str(data.get(field)).strip()

    update_payload = {
        "name": name,
        "code": code,
        "organization": _opt_str("organization"),
        "address": _opt_str("address"),
        "city": _opt_str("city"),
        "district": _opt_str("district"),
        "state": _opt_str("state"),
        "country": _opt_str("country", "India") or (row.get("country") or "India"),
        "postal_code": _opt_str("postal_code"),
        "category": _opt_str("category", "Other") or (row.get("category") or "Other"),
        "description": _opt_str("description"),
        "accessibility_notes": _opt_str("accessibility_notes"),
        "latitude": lat,
        "longitude": lon,
        "outdoor_radius_m": radius,
        "is_demo": 1 if data.get("is_demo", row["is_demo"]) else 0,
        "status": status,
        "updated_at": _utc_now(),
    }

    try:
        upd_res = sb.table("buildings").update(update_payload).eq("id", building_id).execute()
    except Exception as exc:
        if _is_unique_violation(exc):
            return jsonify({"ok": False, "error": "Building code must be unique."}), 409
        current_app.logger.exception("Failed updating building %s", building_id)
        return jsonify({"ok": False, "error": "Unable to update building right now."}), 500

    updated_row = (upd_res.data or [None])[0]
    if not updated_row:
        refetch = sb.table("buildings").select("*").eq("id", building_id).limit(1).execute().data
        updated_row = refetch[0] if refetch else {**row, **update_payload}

    # Non-critical reference indexing must never falsely turn a committed building update into HTTP 500
    try:
        ensure_location_and_category_registered(
            country_name=update_payload["country"],
            state_name=update_payload["state"],
            city_name=update_payload["city"],
            category_name=update_payload["category"],
            latitude=lat,
            longitude=lon,
        )
    except Exception:
        current_app.logger.warning("Reference indexing skipped after updating building %s", building_id)

    return jsonify({"ok": True, "id": building_id, "building": updated_row, "validation": validation})


@admin_bp.route("/buildings/<int:building_id>/validate", methods=["GET"])
@admin_required
def api_validate_building(building_id: int):
    """Run full pre-publish validation of floors, graph reachability, lifts, rooms, and QR landmarks."""
    sb = get_supabase_admin()
    b_rows = (
        sb.table("buildings")
        .select("id, name, status, latitude, longitude, address")
        .eq("id", building_id)
        .limit(1)
        .execute()
        .data
    )
    if not b_rows:
        return jsonify({"ok": False, "error": "Building not found."}), 404
    b_info = b_rows[0]
    validation = validate_building_graph(building_id)
    floors = list_floors(building_id)
    rooms = list_rooms(building_id)
    lms = list_landmarks(building_id)

    missing_coords = b_info.get("latitude") is None or b_info.get("longitude") is None
    unlinked_rooms = [r["name"] for r in rooms if not r.get("node_id")]
    floors_without_rooms = [f["label"] for f in floors if not any(r["floor_id"] == f["id"] for r in rooms)]
    floors_without_map_image = [f["label"] for f in floors if not f.get("map_image_path")]
    qr_landmarks = [lm for lm in lms if lm.get("qr_code_value")]
    unlinked_qr = [lm["name"] for lm in qr_landmarks if not lm.get("node_id")]

    extra_warnings = list(validation.get("warnings") or [])
    if missing_coords:
        extra_warnings.append("Building latitude and longitude are missing.")
    if not floors:
        extra_warnings.append("No floors have been added to this building.")
    if floors_without_map_image:
        extra_warnings.append(f"Upload actual floor plan image(s) for: {', '.join(floors_without_map_image)}.")
    if floors_without_rooms:
        extra_warnings.append(f"Floor(s) without rooms/destinations: {', '.join(floors_without_rooms)}.")
    if unlinked_rooms:
        extra_warnings.append(f"{len(unlinked_rooms)} room(s) are not linked to a navigation node.")
    if unlinked_qr:
        extra_warnings.append(f"{len(unlinked_qr)} QR landmark(s) are not linked to a navigation node.")

    validation["warnings"] = extra_warnings
    validation["has_coordinates"] = not missing_coords
    validation["registered_floors"] = len(floors)
    validation["room_count"] = len(rooms)
    validation["unlinked_rooms"] = unlinked_rooms
    validation["floors_without_rooms"] = floors_without_rooms
    validation["floors_without_map_image"] = floors_without_map_image
    validation["qr_landmark_count"] = len(qr_landmarks)
    validation["unlinked_qr_landmarks"] = unlinked_qr
    validation["ready_to_publish"] = (
        bool(validation.get("healthy"))
        and not missing_coords
        and len(floors) > 0
        and len(floors_without_map_image) == 0
        and len(unlinked_rooms) == 0
        and len(unlinked_qr) == 0
        and len(rooms) > 0
    )
    return jsonify({"ok": True, "building": b_info, "validation": validation})


@admin_bp.route("/buildings/<int:building_id>/init-floors", methods=["POST"])
@admin_required
def api_init_building_floors(building_id: int):
    """Create missing empty floor records (never fake rooms/plans) for the admin-verified floor count."""
    data = get_json_body()
    try:
        floor_count = int(data.get("floor_count"))
        start_level = int(data.get("start_level", 0))
    except (TypeError, ValueError):
        return jsonify({"ok": False, "error": "Provide a valid integer floor_count."}), 400
    if not (1 <= floor_count <= 50):
        return jsonify({"ok": False, "error": "floor_count must be between 1 and 50."}), 400

    sb = get_supabase_admin()
    if not sb.table("buildings").select("id").eq("id", building_id).limit(1).execute().data:
        return jsonify({"ok": False, "error": "Building not found."}), 404

    block_id = int(data["block_id"]) if data.get("block_id") not in (None, "") else None
    if block_id is not None:
        blk = get_block(block_id)
        if not blk or blk.get("building_id") != building_id:
            return jsonify({"ok": False, "error": "Selected block does not belong to this building."}), 400

    existing_nums = {
        int(f["floor_number"])
        for f in list_floors(building_id)
        if f.get("block_id") == block_id
    }
    label_words = {
        0: "Ground Floor", 1: "First Floor", 2: "Second Floor", 3: "Third Floor",
        4: "Fourth Floor", 5: "Fifth Floor", 6: "Sixth Floor", 7: "Seventh Floor",
        8: "Eighth Floor", 9: "Ninth Floor", 10: "Tenth Floor",
    }
    created = []
    now = _utc_now()
    for lvl in range(start_level, start_level + floor_count):
        if lvl in existing_nums:
            continue
        label = label_words.get(lvl, f"Floor {lvl}" if lvl > 0 else f"Basement {abs(lvl)}")
        payload = {
            "building_id": building_id,
            "floor_number": lvl,
            "label": label,
            "map_width": 1000.0,
            "map_height": 620.0,
            "scale_meters_per_unit": 0.08,
            "calibration_json": json.dumps({"calibrated": False}),
            "created_at": now,
        }
        if block_id is not None:
            payload["block_id"] = block_id
        ins = sb.table("floors").insert(payload).execute()
        created.append(ins.data[0])
    return jsonify({
        "ok": True,
        "created_count": len(created),
        "floors": list_floors(building_id),
        "message": f"Created {len(created)} empty floor record(s). Upload the actual floor plan image for each floor next.",
    }), 201


# ---------------- AI-Assisted Indoor Map Builder ----------------
@admin_bp.route("/map-builder/analyze", methods=["POST"])
@admin_required
def api_map_builder_analyze():
    """Analyze an uploaded floor plan image (PNG/JPG/WebP/PDF check) without saving anything to Supabase."""
    from services.map_builder_service import analyze_floor_plan_image

    file_obj = request.files.get("floor_plan")
    if not file_obj or not file_obj.filename:
        return jsonify({"ok": False, "error": "Choose a PNG, JPG, WebP, or PDF floor plan to analyze."}), 400
    try:
        map_w = max(200.0, float(request.form.get("map_width") or 1000.0))
        map_h = max(200.0, float(request.form.get("map_height") or 620.0))
    except (TypeError, ValueError):
        map_w, map_h = 1000.0, 620.0
    res = analyze_floor_plan_image(file_obj.read(), filename=file_obj.filename, map_width=map_w, map_height=map_h)
    return jsonify(res), (200 if res.get("ok") else 400)


_GENERIC_CONTOUR_RE = _re.compile(
    r"^(room candidate|corridor candidate|boundary|corridor band|unlabeled contour)\s*#?\d*$",
    _re.IGNORECASE,
)


@admin_bp.route("/map-builder/approve-candidates", methods=["POST"])
@admin_required
def api_map_builder_approve():
    """Insert ONLY visually confirmed, manually labeled rooms (blocks generic labels & duplicate numbers/names)."""
    data = get_json_body()
    if data.get("verified") is not True:
        return jsonify({"ok": False, "error": "Complete the visual confirmation step before saving rooms."}), 400
    try:
        building_id = int(data.get("building_id"))
        floor_id = int(data.get("floor_id"))
    except (TypeError, ValueError):
        return jsonify({"ok": False, "error": "building_id and floor_id are required."}), 400
    items = data.get("candidates") or []
    if not isinstance(items, list) or not items:
        return jsonify({"ok": False, "error": "Select at least one verified room to save."}), 400

    sb = get_supabase_admin()
    f_rows = sb.table("floors").select("*").eq("id", floor_id).eq("building_id", building_id).limit(1).execute().data
    if not f_rows:
        return jsonify({"ok": False, "error": "Floor does not belong to this building."}), 400
    floor_block_id = f_rows[0].get("block_id")

    existing_q = sb.table("rooms").select("name, code, block_id").eq("building_id", building_id).eq("floor_id", floor_id).execute().data or []
    existing_same_block = [
        r for r in existing_q if (r.get("block_id") == floor_block_id or r.get("block_id") is None)
    ]
    existing_names = {(r.get("name") or "").strip().lower() for r in existing_same_block if (r.get("name") or "").strip()}
    existing_codes = {(r.get("code") or "").strip().lower() for r in existing_same_block if (r.get("code") or "").strip()}

    valid_types = {
        "department", "room", "facility", "entrance", "exit", "restroom",
        "lab", "office", "auditorium", "library", "stairs", "lift", "reception",
    }

    # Strict pre-validation before inserting any room
    errors = []
    batch_names = set()
    batch_codes = set()
    prepared = []
    for idx, it in enumerate(items, start=1):
        name = (it.get("name") or "").strip()
        code = (it.get("code") or "").strip()
        if not name and code:
            name = code
        if not name:
            errors.append(f"Selected item #{idx} is missing a room name or room number.")
            continue
        if _GENERIC_CONTOUR_RE.match(name):
            errors.append(f"Replace generic label '{name}' with an actual room name or room number.")
            continue
        if name.lower() in existing_names or name.lower() in batch_names:
            errors.append(f"Duplicate room name on this building/block/floor: '{name}'.")
            continue
        if code and (code.lower() in existing_codes or code.lower() in batch_codes):
            errors.append(f"Duplicate room number on this building/block/floor: '{code}'.")
            continue
        rtype = (it.get("room_type") or "room").strip().lower()
        if rtype == "corridor":
            rtype = "facility"
        if rtype not in valid_types:
            rtype = "room"
        try:
            sx = float(it.get("svg_x"))
            sy = float(it.get("svg_y"))
            rw = float(it.get("width"))
            rh = float(it.get("height"))
        except (TypeError, ValueError):
            errors.append(f"Room '{name}' has invalid coordinates or dimensions.")
            continue
        if rw < 16.0 or rh < 16.0:
            errors.append(f"Room '{name}' dimensions must be at least 16×16.")
            continue
        batch_names.add(name.lower())
        if code:
            batch_codes.add(code.lower())
        is_corridor_zone = bool(it.get("is_corridor")) or (rtype == "facility" and "corridor" in name.lower())
        prepared.append({
            "name": name,
            "code": code,
            "room_type": rtype,
            "svg_x": round(max(0.0, sx), 1),
            "svg_y": round(max(0.0, sy), 1),
            "width": round(rw, 1),
            "height": round(rh, 1),
            "create_node": bool(it.get("create_node", True)),
            "keywords": f"{name.lower()} {code.lower()}{' corridor' if is_corridor_zone else ''}".strip(),
        })

    if errors:
        return jsonify({"ok": False, "error": errors[0], "errors": errors}), 400
    if not prepared:
        return jsonify({"ok": False, "error": "No verified rooms ready to save."}), 400

    now = _utc_now()
    created_rooms = 0
    created_nodes = 0
    for p in prepared:
        node_id = None
        if p["create_node"]:
            ntype = (
                "stairs" if p["room_type"] == "stairs"
                else "lift" if p["room_type"] == "lift"
                else "entrance" if p["room_type"] in ("entrance", "exit")
                else "corridor" if p["room_type"] == "facility"
                else "room"
            )
            n_payload = {
                "floor_id": floor_id,
                "label": p["name"],
                "node_type": ntype,
                "svg_x": round(p["svg_x"] + p["width"] / 2.0, 1),
                "svg_y": round(p["svg_y"] + p["height"] / 2.0, 1),
                "accessible": 0 if p["room_type"] == "stairs" else 1,
                "created_at": now,
            }
            if floor_block_id is not None:
                n_payload["block_id"] = floor_block_id
            node_id = sb.table("navigation_nodes").insert(n_payload).execute().data[0]["id"]
            created_nodes += 1
        r_payload = {
            "building_id": building_id,
            "floor_id": floor_id,
            "node_id": node_id,
            "name": p["name"],
            "code": p["code"],
            "room_type": p["room_type"],
            "description": "Manually verified and approved via AI-Assisted Map Builder.",
            "svg_x": p["svg_x"],
            "svg_y": p["svg_y"],
            "width": p["width"],
            "height": p["height"],
            "is_accessible": 0 if p["room_type"] == "stairs" else 1,
            "keywords": p["keywords"],
            "created_at": now,
        }
        if floor_block_id is not None:
            r_payload["block_id"] = floor_block_id
        sb.table("rooms").insert(r_payload).execute()
        created_rooms += 1

    return jsonify({"ok": True, "created_rooms": created_rooms, "created_nodes": created_nodes, "skipped_existing": []}), 201


@admin_bp.route("/map-builder/template-preview", methods=["POST"])
@admin_required
def api_map_builder_template_preview():
    from services.map_builder_service import preview_floor_template_copy

    data = get_json_body()
    try:
        src_fid = int(data.get("source_floor_id"))
        targets = [int(x) for x in (data.get("target_floor_ids") or [])]
    except (TypeError, ValueError):
        return jsonify({"ok": False, "error": "Select valid source and target floors."}), 400
    if not targets:
        return jsonify({"ok": False, "error": "Select at least one target floor."}), 400
    res = preview_floor_template_copy(src_fid, targets, auto_renumber=bool(data.get("auto_renumber", True)))
    return jsonify(res), (200 if res.get("ok") else 400)


@admin_bp.route("/map-builder/template-apply", methods=["POST"])
@admin_required
def api_map_builder_template_apply():
    from services.map_builder_service import apply_floor_template_copy

    data = get_json_body()
    try:
        src_fid = int(data.get("source_floor_id"))
        targets = [int(x) for x in (data.get("target_floor_ids") or [])]
    except (TypeError, ValueError):
        return jsonify({"ok": False, "error": "Select valid source and target floors."}), 400
    if not targets:
        return jsonify({"ok": False, "error": "Select at least one target floor."}), 400
    res = apply_floor_template_copy(src_fid, targets, auto_renumber=bool(data.get("auto_renumber", True)))
    return jsonify(res), (200 if res.get("ok") else 400)


@admin_bp.route("/map-builder/progress/<int:building_id>", methods=["GET"])
@admin_required
def api_map_builder_progress(building_id: int):
    from services.map_builder_service import get_building_setup_progress

    res = get_building_setup_progress(building_id)
    return jsonify(res), (200 if res.get("ok") else 404)


@admin_bp.route("/audit/<int:building_id>", methods=["GET"])
@admin_required
def api_building_quality_audit(building_id: int):
    from services.map_builder_service import build_building_quality_audit

    res = build_building_quality_audit(building_id)
    return jsonify(res), (200 if res.get("ok") else 404)


# ---------------- Interactive Visual Floor Plan Editor ----------------
@admin_bp.route("/floor-editor/validate", methods=["POST"])
@admin_required
def api_floor_editor_validate():
    from services.map_builder_service import validate_floor_editor_state

    data = get_json_body()
    try:
        building_id = int(data.get("building_id"))
        floor_id = int(data.get("floor_id"))
        map_w = float(data.get("map_width") or 1000.0)
        map_h = float(data.get("map_height") or 620.0)
    except (TypeError, ValueError):
        return jsonify({"ok": False, "error": "building_id, floor_id, and numeric dimensions are required."}), 400

    sb = get_supabase_admin()
    f_rows = sb.table("floors").select("id").eq("id", floor_id).eq("building_id", building_id).limit(1).execute().data
    if not f_rows:
        return jsonify({"ok": False, "error": "Floor does not belong to this building."}), 404

    bldg_floors = sb.table("floors").select("id").eq("building_id", building_id).execute().data or []
    other_fids = [f["id"] for f in bldg_floors if f["id"] != floor_id]
    ext_nodes = (
        {
            str(n["id"]): n
            for n in (sb.table("navigation_nodes").select("id, floor_id, label, node_type, svg_x, svg_y").in_("floor_id", other_fids).execute().data or [])
        }
        if other_fids
        else {}
    )
    all_qr = sb.table("landmarks").select("id, floor_id, name, qr_code_value").execute().data or []
    ext_qr = {
        str(r["qr_code_value"]).strip().lower(): (r["id"], r["name"])
        for r in all_qr
        if r.get("qr_code_value") and int(r.get("floor_id") or 0) != floor_id
    }
    res = validate_floor_editor_state(
        floor_id=floor_id,
        building_id=building_id,
        rooms=list(data.get("rooms") or []),
        nodes=list(data.get("nodes") or []),
        edges=list(data.get("edges") or []),
        landmarks=list(data.get("landmarks") or []),
        map_width=map_w,
        map_height=map_h,
        external_nodes=ext_nodes,
        external_qr_values=ext_qr,
    )
    return jsonify(res), 200


@admin_bp.route("/floor-editor/save", methods=["POST"])
@admin_required
def api_floor_editor_save():
    from services.map_builder_service import save_floor_editor_changeset

    data = get_json_body()
    try:
        building_id = int(data.get("building_id"))
        floor_id = int(data.get("floor_id"))
    except (TypeError, ValueError):
        return jsonify({"ok": False, "error": "building_id and floor_id are required."}), 400
    changeset = data.get("changeset") or {}
    if not isinstance(changeset, dict):
        return jsonify({"ok": False, "error": "Invalid changeset payload."}), 400
    res, code = save_floor_editor_changeset(building_id, floor_id, changeset)
    return jsonify(res), code


@admin_bp.route("/buildings/<int:building_id>", methods=["DELETE"])
@admin_required
def api_delete_building(building_id: int):
    get_supabase_admin().table("buildings").delete().eq("id", building_id).execute()
    return jsonify({"ok": True, "deleted": building_id})


# ---------------- Internal Building Blocks / Wings ----------------
@admin_bp.route("/blocks", methods=["GET"])
@admin_required
def api_admin_list_blocks():
    bid = request.args.get("building_id", type=int)
    return jsonify({"ok": True, "blocks": list_blocks(bid, include_archived=True)})


@admin_bp.route("/blocks", methods=["POST"])
@admin_required
def api_admin_create_block():
    data = get_json_body()
    try:
        building_id = int(data.get("building_id"))
    except (TypeError, ValueError):
        return jsonify({"ok": False, "error": "building_id is required."}), 400
    name = (data.get("name") or "").strip()
    code = (data.get("code") or "").strip().upper()
    if not name or not code:
        return jsonify({"ok": False, "error": "Block name and code are required."}), 400
    status = (data.get("status") or "draft").strip().lower()
    if status not in ("active", "draft", "archived"):
        status = "draft"

    sb = get_supabase_admin()
    if not sb.table("buildings").select("id").eq("id", building_id).limit(1).execute().data:
        return jsonify({"ok": False, "error": "Building not found."}), 404
    now = _utc_now()
    try:
        res = (
            sb.table("building_blocks")
            .insert(
                {
                    "building_id": building_id,
                    "name": name,
                    "code": code,
                    "description": (data.get("description") or "").strip(),
                    "status": status,
                    "created_at": now,
                    "updated_at": now,
                }
            )
            .execute()
        )
    except Exception as exc:
        if _is_missing_schema_error(exc):
            return jsonify({"ok": False, "error": "Run the building_blocks SQL migration in Supabase SQL Editor first."}), 503
        if _is_unique_violation(exc):
            return jsonify({"ok": False, "error": f"Block code '{code}' already exists in this building."}), 409
        return jsonify({"ok": False, "error": "Unable to create block right now."}), 500
    return jsonify({"ok": True, "id": res.data[0]["id"], "block": res.data[0]}), 201


@admin_bp.route("/blocks/<int:block_id>", methods=["PUT"])
@admin_required
def api_admin_update_block(block_id: int):
    data = get_json_body()
    sb = get_supabase_admin()
    blk = get_block(block_id)
    if not blk:
        return jsonify({"ok": False, "error": "Block not found."}), 404
    status = (data.get("status") or blk.get("status") or "draft").strip().lower()
    if status not in ("active", "draft", "archived"):
        return jsonify({"ok": False, "error": "Invalid block status."}), 400
    try:
        sb.table("building_blocks").update(
            {
                "name": (data.get("name") or blk["name"]).strip(),
                "code": (data.get("code") or blk["code"]).strip().upper(),
                "description": (data.get("description", blk.get("description", "")) or "").strip(),
                "status": status,
                "updated_at": _utc_now(),
            }
        ).eq("id", block_id).execute()
    except Exception as exc:
        if _is_unique_violation(exc):
            return jsonify({"ok": False, "error": "Block code must be unique within this building."}), 409
        return jsonify({"ok": False, "error": "Unable to update block right now."}), 500
    return jsonify({"ok": True, "id": block_id})


@admin_bp.route("/blocks/<int:block_id>", methods=["DELETE"])
@admin_required
def api_admin_delete_block(block_id: int):
    try:
        get_supabase_admin().table("building_blocks").delete().eq("id", block_id).execute()
    except Exception as exc:
        if _is_missing_schema_error(exc):
            return jsonify({"ok": False, "error": "building_blocks table does not exist yet."}), 503
        raise
    return jsonify({"ok": True, "deleted": block_id})


# ---------------- Floors & Floor Plan Upload ----------------
@admin_bp.route("/floors", methods=["GET"])
@admin_required
def api_list_floors():
    bid = request.args.get("building_id", type=int)
    block_id = request.args.get("block_id", type=int)
    return jsonify({"ok": True, "floors": list_floors(bid, block_id=block_id)})


@admin_bp.route("/floors", methods=["POST"])
@admin_required
def api_create_floor():
    data = get_json_body()
    try:
        building_id = int(data.get("building_id"))
        floor_number = int(data.get("floor_number"))
    except (TypeError, ValueError):
        return jsonify({"ok": False, "error": "building_id and integer floor_number are required."}), 400
    block_id = int(data["block_id"]) if data.get("block_id") not in (None, "") else None
    if block_id is not None:
        blk = get_block(block_id)
        if not blk or blk.get("building_id") != building_id:
            return jsonify({"ok": False, "error": "Selected block does not belong to this building."}), 400
    label = (data.get("label") or f"Floor {floor_number}").strip()
    map_width = float(data.get("map_width") or 1000.0)
    map_height = float(data.get("map_height") or 620.0)
    scale = float(data.get("scale_meters_per_unit") or 0.08)
    if scale <= 0 or map_width <= 0 or map_height <= 0:
        return jsonify({"ok": False, "error": "Dimensions and scale must be positive numbers."}), 400

    payload = {
        "building_id": building_id,
        "floor_number": floor_number,
        "label": label,
        "map_width": map_width,
        "map_height": map_height,
        "scale_meters_per_unit": scale,
        "calibration_json": json.dumps({"calibrated": False}),
        "created_at": _utc_now(),
    }
    if block_id is not None:
        payload["block_id"] = block_id
    try:
        res = get_supabase_admin().table("floors").insert(payload).execute()
    except Exception as exc:
        if _is_unique_violation(exc):
            return jsonify({"ok": False, "error": "That floor number already exists for this building/block."}), 409
        return jsonify({"ok": False, "error": "Unable to create floor right now."}), 500
    return jsonify({"ok": True, "id": res.data[0]["id"]}), 201


@admin_bp.route("/floors/<int:floor_id>/upload-map", methods=["POST"])
@admin_required
def api_upload_floor_map(floor_id: int):
    sb = get_supabase_admin()
    rows = sb.table("floors").select("*").eq("id", floor_id).limit(1).execute().data
    if not rows:
        return jsonify({"ok": False, "error": "Floor not found."}), 404
    floor = rows[0]

    existing_map = (floor.get("map_image_path") or "").strip()
    confirm_replace = str(request.form.get("confirm_replace") or "").strip().lower() in ("1", "true", "yes")
    if existing_map and not confirm_replace:
        return jsonify({
            "ok": False,
            "requires_confirm": True,
            "current_map_path": existing_map,
            "error": "This floor already has an uploaded map. Confirm replacement first (the existing Storage file will be preserved).",
        }), 409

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
    sb.table("floors").update(
        {
            "map_image_path": rel_url,
            "map_width": new_w,
            "map_height": new_h,
            "scale_meters_per_unit": new_scale,
            "calibration_json": calib,
        }
    ).eq("id", floor_id).execute()
    return jsonify({"ok": True, "floor_id": floor_id, "map_image_path": rel_url})


@admin_bp.route("/floors/<int:floor_id>", methods=["PUT"])
@admin_required
def api_update_floor(floor_id: int):
    data = get_json_body()
    sb = get_supabase_admin()
    rows = sb.table("floors").select("*").eq("id", floor_id).limit(1).execute().data
    if not rows:
        return jsonify({"ok": False, "error": "Floor not found."}), 404
    floor = rows[0]
    scale = float(data.get("scale_meters_per_unit", floor["scale_meters_per_unit"]) or 0.08)
    w = float(data.get("map_width", floor["map_width"]) or 1000)
    h = float(data.get("map_height", floor["map_height"]) or 620)
    if scale <= 0 or w <= 0 or h <= 0:
        return jsonify({"ok": False, "error": "Dimensions and scale must be positive."}), 400
    sb.table("floors").update(
        {
            "label": (data.get("label") or floor["label"]).strip(),
            "map_width": w,
            "map_height": h,
            "scale_meters_per_unit": scale,
        }
    ).eq("id", floor_id).execute()
    return jsonify({"ok": True, "id": floor_id})


# ---------------- Floor Indoor Positioning Infrastructure (BLE / Wi-Fi) ----------------
def _read_floor_calibration(sb, floor_id: int):
    rows = sb.table("floors").select("id, building_id, floor_number, label, calibration_json").eq("id", floor_id).limit(1).execute().data
    if not rows:
        return None, {}
    raw = rows[0].get("calibration_json") or "{}"
    try:
        cal = json.loads(raw) if isinstance(raw, str) else (raw if isinstance(raw, dict) else {})
    except (TypeError, ValueError):
        cal = {}
    return rows[0], cal


@admin_bp.route("/floors/<int:floor_id>/confirm-scanned-landmark", methods=["POST"])
@admin_required
def api_confirm_scanned_landmark(floor_id: int):
    """
    Save an admin-confirmed camera observation (door, corridor, stairs, lift, sign, or room)
    to Supabase as a draft navigation node + landmark without generating imaginary rooms.
    Always returns live graph validation so unroutable maps are never claimed as complete.
    """
    data = get_json_body()
    name = (data.get("name") or "").strip()
    landmark_type = (data.get("landmark_type") or "sign").strip().lower()
    allowed_types = {"door", "corridor", "stairs", "lift", "exit", "entrance", "reception", "library", "lab", "room", "sign", "qr", "facility"}
    if len(name) < 2:
        return jsonify({"ok": False, "error": "Confirmed landmark name is required."}), 400
    if landmark_type not in allowed_types:
        landmark_type = "sign"
    try:
        svg_x = float(data["svg_x"])
        svg_y = float(data["svg_y"])
    except (KeyError, TypeError, ValueError):
        return jsonify({"ok": False, "error": "Valid floor-plan coordinates (svg_x, svg_y) are required."}), 400

    sb = get_supabase_admin()
    f_rows = sb.table("floors").select("*").eq("id", int(floor_id)).limit(1).execute().data
    if not f_rows:
        return jsonify({"ok": False, "error": "Floor not found."}), 404
    floor = f_rows[0]
    bid = int(floor["building_id"])
    w = float(floor.get("map_width") or 1000.0)
    h = float(floor.get("map_height") or 620.0)
    if not (0.0 <= svg_x <= w and 0.0 <= svg_y <= h):
        return jsonify({"ok": False, "error": f"Coordinates must lie within floor plan bounds (0..{int(w)}, 0..{int(h)})."}), 400

    node_type = landmark_type if landmark_type in {"corridor", "stairs", "lift", "exit", "entrance", "room"} else "junction"
    node_ins = sb.table("navigation_nodes").insert(
        {
            "floor_id": int(floor_id),
            "label": name,
            "node_type": node_type,
            "svg_x": svg_x,
            "svg_y": svg_y,
            "accessible": 0 if landmark_type == "stairs" else 1,
        }
    ).execute().data
    node_id = node_ins[0]["id"] if node_ins else None

    lm_ins = sb.table("landmarks").insert(
        {
            "building_id": bid,
            "floor_id": int(floor_id),
            "node_id": node_id,
            "name": name,
            "landmark_type": landmark_type,
            "sign_text": (data.get("sign_text") or name.upper()).strip(),
            "qr_code_value": (data.get("qr_code_value") or "").strip() or None,
            "description": (data.get("description") or "Confirmed via camera-assisted environment scan.").strip(),
            "svg_x": svg_x,
            "svg_y": svg_y,
            "confidence_threshold": 0.65,
        }
    ).execute().data

    validation = validate_building_graph(bid)
    return jsonify(
        {
            "ok": True,
            "node_id": node_id,
            "landmark": lm_ins[0] if lm_ins else None,
            "routable": bool(validation.get("healthy")),
            "validation": validation,
            "message": (
                f"Confirmed '{name}' saved. Building map is connected and routable."
                if validation.get("healthy")
                else f"Confirmed '{name}' saved as draft landmark. Connect walkable corridor/lift/stairs paths before publishing."
            ),
        }
    ), 201


@admin_bp.route("/floors/<int:floor_id>/positioning", methods=["GET"])
@admin_required
def api_get_floor_positioning(floor_id: int):
    sb = get_supabase_admin()
    floor, cal = _read_floor_calibration(sb, floor_id)
    if not floor:
        return jsonify({"ok": False, "error": "Floor not found."}), 404
    return jsonify(
        {
            "ok": True,
            "floor": {k: floor[k] for k in ("id", "building_id", "floor_number", "label")},
            "ble_beacons": list(cal.get("ble_beacons") or []),
            "wifi_fingerprints": list(cal.get("wifi_fingerprints") or []),
            "wifi_rtt_aps": list(cal.get("wifi_rtt_aps") or []),
        }
    )


@admin_bp.route("/floors/<int:floor_id>/positioning/ble", methods=["POST"])
@admin_required
def api_add_floor_ble_beacon(floor_id: int):
    data = get_json_body()
    beacon_id = (data.get("beacon_id") or "").strip().lower()
    if len(beacon_id) < 3:
        return jsonify({"ok": False, "error": "Beacon ID / UUID is required."}), 400
    sb = get_supabase_admin()
    floor, cal = _read_floor_calibration(sb, floor_id)
    if not floor:
        return jsonify({"ok": False, "error": "Floor not found."}), 404
    node_id = int(data["node_id"]) if data.get("node_id") not in (None, "") else None
    if node_id is not None and not _verify_node_in_building(sb, node_id, floor["building_id"]):
        return jsonify({"ok": False, "error": "Linked node does not belong to this building."}), 400
    try:
        svg_x = float(data["svg_x"]) if data.get("svg_x") not in (None, "") else None
        svg_y = float(data["svg_y"]) if data.get("svg_y") not in (None, "") else None
        tx_power = float(data.get("tx_power") or -59.0)
    except (TypeError, ValueError):
        return jsonify({"ok": False, "error": "Coordinates and TX power must be numeric."}), 400

    beacons = [b for b in (cal.get("ble_beacons") or []) if str(b.get("beacon_id", "")).strip().lower() != beacon_id]
    entry = {
        "beacon_id": beacon_id,
        "label": (data.get("label") or f"{floor['label']} Beacon").strip(),
        "node_id": node_id,
        "svg_x": svg_x,
        "svg_y": svg_y,
        "tx_power": tx_power,
    }
    beacons.append(entry)
    cal["ble_beacons"] = beacons
    sb.table("floors").update({"calibration_json": json.dumps(cal)}).eq("id", floor_id).execute()
    return jsonify({"ok": True, "beacon": entry, "ble_beacons": beacons}), 201


@admin_bp.route("/floors/<int:floor_id>/positioning/ble/<path:beacon_id>", methods=["DELETE"])
@admin_required
def api_delete_floor_ble_beacon(floor_id: int, beacon_id: str):
    sb = get_supabase_admin()
    floor, cal = _read_floor_calibration(sb, floor_id)
    if not floor:
        return jsonify({"ok": False, "error": "Floor not found."}), 404
    target = beacon_id.strip().lower()
    beacons = [b for b in (cal.get("ble_beacons") or []) if str(b.get("beacon_id", "")).strip().lower() != target]
    cal["ble_beacons"] = beacons
    sb.table("floors").update({"calibration_json": json.dumps(cal)}).eq("id", floor_id).execute()
    return jsonify({"ok": True, "ble_beacons": beacons})


@admin_bp.route("/floors/<int:floor_id>/positioning/wifi", methods=["POST"])
@admin_required
def api_add_floor_wifi_fingerprint(floor_id: int):
    data = get_json_body()
    label = (data.get("label") or "").strip()
    aps = data.get("aps")
    if not isinstance(aps, dict) or not aps:
        return jsonify({"ok": False, "error": "Provide a JSON object mapping BSSID -> RSSI dBm in `aps`."}), 400
    cleaned_aps = {}
    for k, v in aps.items():
        try:
            rssi = float(v)
        except (TypeError, ValueError):
            continue
        if -110.0 <= rssi <= 0.0:
            cleaned_aps[str(k).strip().lower()] = rssi
    if not cleaned_aps:
        return jsonify({"ok": False, "error": "At least one valid BSSID/RSSI (-110 to 0 dBm) entry is required."}), 400

    sb = get_supabase_admin()
    floor, cal = _read_floor_calibration(sb, floor_id)
    if not floor:
        return jsonify({"ok": False, "error": "Floor not found."}), 404
    node_id = int(data["node_id"]) if data.get("node_id") not in (None, "") else None
    if node_id is not None and not _verify_node_in_building(sb, node_id, floor["building_id"]):
        return jsonify({"ok": False, "error": "Linked node does not belong to this building."}), 400

    fp_id = (data.get("fp_id") or f"fp_{len(cal.get('wifi_fingerprints') or []) + 1}").strip()
    entry = {
        "fp_id": fp_id,
        "label": label or f"{floor['label']} Fingerprint {fp_id}",
        "node_id": node_id,
        "svg_x": float(data["svg_x"]) if data.get("svg_x") not in (None, "") else None,
        "svg_y": float(data["svg_y"]) if data.get("svg_y") not in (None, "") else None,
        "aps": cleaned_aps,
    }
    fps = [f for f in (cal.get("wifi_fingerprints") or []) if f.get("fp_id") != fp_id]
    fps.append(entry)
    cal["wifi_fingerprints"] = fps
    sb.table("floors").update({"calibration_json": json.dumps(cal)}).eq("id", floor_id).execute()
    return jsonify({"ok": True, "fingerprint": entry, "wifi_fingerprints": fps}), 201


@admin_bp.route("/floors/<int:floor_id>/positioning/wifi/<string:fp_id>", methods=["DELETE"])
@admin_required
def api_delete_floor_wifi_fingerprint(floor_id: int, fp_id: str):
    sb = get_supabase_admin()
    floor, cal = _read_floor_calibration(sb, floor_id)
    if not floor:
        return jsonify({"ok": False, "error": "Floor not found."}), 404
    fps = [f for f in (cal.get("wifi_fingerprints") or []) if f.get("fp_id") != fp_id]
    cal["wifi_fingerprints"] = fps
    sb.table("floors").update({"calibration_json": json.dumps(cal)}).eq("id", floor_id).execute()
    return jsonify({"ok": True, "wifi_fingerprints": fps})


# ---------------- Rooms ----------------
@admin_bp.route("/rooms", methods=["GET"])
@admin_required
def api_admin_rooms():
    return jsonify({"ok": True, "rooms": list_rooms(request.args.get("building_id", type=int))})


def _verify_node_in_building(sb, node_id: int, building_id: int) -> bool:
    rows = (
        sb.table("navigation_nodes")
        .select("id, floors(building_id)")
        .eq("id", node_id)
        .limit(1)
        .execute()
        .data
    )
    if not rows:
        return False
    fl = rows[0].get("floors") or {}
    return fl.get("building_id") == building_id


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
    node_id = int(data["node_id"]) if data.get("node_id") not in (None, "") else None
    room_type = data.get("room_type") or "room"
    valid_types = {
        "department", "room", "facility", "entrance", "exit", "restroom",
        "lab", "office", "auditorium", "library", "stairs", "lift", "reception"
    }
    if room_type not in valid_types:
        return jsonify({"ok": False, "error": "Invalid room_type."}), 400

    sb = get_supabase_admin()
    f_rows = sb.table("floors").select("*").eq("id", floor_id).limit(1).execute().data
    if not f_rows or f_rows[0]["building_id"] != building_id:
        return jsonify({"ok": False, "error": "Selected floor does not belong to the selected building."}), 400
    if node_id is not None and not _verify_node_in_building(sb, node_id, building_id):
        return jsonify({"ok": False, "error": "Selected navigation node does not belong to this building."}), 400
    eff_block_id = int(data["block_id"]) if data.get("block_id") not in (None, "") else f_rows[0].get("block_id")
    r_payload = {
        "building_id": building_id,
        "floor_id": floor_id,
        "node_id": node_id,
        "name": name,
        "code": (data.get("code") or "").strip(),
        "room_type": room_type,
        "description": (data.get("description") or "").strip(),
        "svg_x": float(data.get("svg_x") or 100),
        "svg_y": float(data.get("svg_y") or 100),
        "width": max(40.0, float(data.get("width") or 140)),
        "height": max(40.0, float(data.get("height") or 100)),
        "is_accessible": 1 if data.get("is_accessible", True) else 0,
        "keywords": (data.get("keywords") or "").strip(),
        "created_at": _utc_now(),
    }
    if eff_block_id is not None:
        r_payload["block_id"] = eff_block_id

    res = sb.table("rooms").insert(r_payload).execute()
    return jsonify({"ok": True, "id": res.data[0]["id"]}), 201


@admin_bp.route("/rooms/<int:room_id>", methods=["PUT"])
@admin_required
def api_update_room(room_id: int):
    data = get_json_body()
    sb = get_supabase_admin()
    rows = sb.table("rooms").select("*").eq("id", room_id).limit(1).execute().data
    if not rows:
        return jsonify({"ok": False, "error": "Room not found."}), 404
    cur = rows[0]
    room_type = (data.get("room_type") or cur["room_type"]).strip()
    valid_types = {
        "department", "room", "facility", "entrance", "exit", "restroom",
        "lab", "office", "auditorium", "library", "stairs", "lift", "reception"
    }
    if room_type not in valid_types:
        return jsonify({"ok": False, "error": "Invalid room_type."}), 400
    name = (data.get("name") or cur["name"]).strip()
    if not name:
        return jsonify({"ok": False, "error": "Room name is required."}), 400
    try:
        svg_x = float(data.get("svg_x", cur["svg_x"]))
        svg_y = float(data.get("svg_y", cur["svg_y"]))
        width = max(40.0, float(data.get("width", cur["width"])))
        height = max(40.0, float(data.get("height", cur["height"])))
    except (TypeError, ValueError):
        return jsonify({"ok": False, "error": "Room coordinates and dimensions must be valid numbers."}), 400
    node_id = cur.get("node_id")
    if "node_id" in data:
        node_id = int(data["node_id"]) if data.get("node_id") not in (None, "") else None
        if node_id is not None and not _verify_node_in_building(sb, node_id, cur["building_id"]):
            return jsonify({"ok": False, "error": "Selected navigation node does not belong to this building."}), 400
    sb.table("rooms").update(
        {
            "name": name,
            "code": (data.get("code", cur.get("code", "")) or "").strip(),
            "room_type": room_type,
            "node_id": node_id,
            "svg_x": round(svg_x, 1),
            "svg_y": round(svg_y, 1),
            "width": round(width, 1),
            "height": round(height, 1),
            "is_accessible": 1 if data.get("is_accessible", cur.get("is_accessible", 1)) else 0,
            "description": (data.get("description", cur.get("description", "")) or "").strip(),
        }
    ).eq("id", room_id).execute()
    return jsonify({"ok": True, "id": room_id})


@admin_bp.route("/rooms/<int:room_id>", methods=["DELETE"])
@admin_required
def api_delete_room(room_id: int):
    get_supabase_admin().table("rooms").delete().eq("id", room_id).execute()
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

    sb = get_supabase_admin()
    f_rows = sb.table("floors").select("*").eq("id", floor_id).limit(1).execute().data
    if not f_rows or f_rows[0]["building_id"] != building_id:
        return jsonify({"ok": False, "error": "Selected floor does not belong to the selected building."}), 400
    if node_id is not None and not _verify_node_in_building(sb, node_id, building_id):
        return jsonify({"ok": False, "error": "Selected navigation node does not belong to this building."}), 400
    eff_block_id = int(data["block_id"]) if data.get("block_id") not in (None, "") else f_rows[0].get("block_id")

    qr_val = (data.get("qr_code_value") or "").strip() or None
    if qr_val:
        dup = sb.table("landmarks").select("id, name").eq("qr_code_value", qr_val).limit(1).execute().data
        if dup:
            return jsonify(
                {
                    "ok": False,
                    "error": f"QR code '{qr_val}' is already registered to landmark '{dup[0]['name']}'. Every QR marker must be globally unique.",
                }
            ), 409

    lm_payload = {
        "building_id": building_id,
        "floor_id": floor_id,
        "node_id": node_id,
        "name": name,
        "sign_text": (data.get("sign_text") or name).strip().upper(),
        "landmark_type": data.get("landmark_type") or "sign",
        "qr_code_value": qr_val,
        "reference_image_path": ref_img_url,
        "svg_x": float(data.get("svg_x") or 200),
        "svg_y": float(data.get("svg_y") or 200),
        "description": (data.get("description") or "").strip(),
        "confidence_threshold": thresh,
        "created_at": _utc_now(),
    }
    if eff_block_id is not None:
        lm_payload["block_id"] = eff_block_id

    try:
        res = sb.table("landmarks").insert(lm_payload).execute()
    except Exception as exc:
        if _is_unique_violation(exc):
            return jsonify({"ok": False, "error": "QR code value must be globally unique across all buildings."}), 409
        return jsonify({"ok": False, "error": "Unable to register landmark right now."}), 500
    return jsonify({"ok": True, "id": res.data[0]["id"], "reference_image_path": ref_img_url, "qr_code_value": qr_val}), 201


@admin_bp.route("/landmarks/suggest-qr", methods=["GET"])
@admin_required
def api_suggest_qr():
    building_id = request.args.get("building_id", type=int)
    floor_id = request.args.get("floor_id", type=int)
    name = (request.args.get("name") or "LANDMARK").strip()
    if not building_id or not floor_id:
        return jsonify({"ok": False, "error": "building_id and floor_id are required."}), 400
    sb = get_supabase_admin()
    rows = (
        sb.table("floors")
        .select("floor_number, label, building_id, buildings(code)")
        .eq("id", floor_id)
        .eq("building_id", building_id)
        .limit(1)
        .execute()
        .data
    )
    if not rows:
        return jsonify({"ok": False, "error": "Floor does not belong to that building."}), 400
    row = rows[0]
    bcode_raw = (row.get("buildings") or {}).get("code") or "BLDG"
    slug = _re.sub(r"[^A-Z0-9]+", "_", name.upper()).strip("_") or "MARKER"
    bcode = _re.sub(r"[^A-Z0-9]+", "_", bcode_raw.upper()).strip("_")
    base = f"COGNITIVEPATH|{bcode}|F{row['floor_number']}|{slug}"
    candidate = base
    suffix = 2
    while sb.table("landmarks").select("id").eq("qr_code_value", candidate).limit(1).execute().data:
        candidate = f"{base}_{suffix}"
        suffix += 1
    return jsonify({"ok": True, "qr_code_value": candidate})


@admin_bp.route("/landmarks/<int:landmark_id>", methods=["DELETE"])
@admin_required
def api_delete_landmark(landmark_id: int):
    get_supabase_admin().table("landmarks").delete().eq("id", landmark_id).execute()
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

    sb = get_supabase_admin()
    f_rows = sb.table("floors").select("*").eq("id", floor_id).limit(1).execute().data
    eff_block_id = int(data["block_id"]) if data.get("block_id") not in (None, "") else (f_rows[0].get("block_id") if f_rows else None)
    n_payload = {
        "floor_id": floor_id,
        "label": label,
        "node_type": node_type,
        "svg_x": svg_x,
        "svg_y": svg_y,
        "accessible": 1 if data.get("accessible", True) else 0,
        "created_at": _utc_now(),
    }
    if eff_block_id is not None:
        n_payload["block_id"] = eff_block_id
    res = sb.table("navigation_nodes").insert(n_payload).execute()
    return jsonify({"ok": True, "id": res.data[0]["id"]}), 201


@admin_bp.route("/nodes/<int:node_id>", methods=["PUT"])
@admin_required
def api_update_node(node_id: int):
    data = get_json_body()
    sb = get_supabase_admin()
    rows = sb.table("navigation_nodes").select("*").eq("id", node_id).limit(1).execute().data
    if not rows:
        return jsonify({"ok": False, "error": "Navigation node not found."}), 404
    cur = rows[0]
    try:
        svg_x = float(data.get("svg_x", cur["svg_x"]))
        svg_y = float(data.get("svg_y", cur["svg_y"]))
    except (TypeError, ValueError):
        return jsonify({"ok": False, "error": "Coordinates must be valid numbers."}), 400
    label = (data.get("label") or cur["label"]).strip()
    if not label:
        return jsonify({"ok": False, "error": "Node label is required."}), 400
    sb.table("navigation_nodes").update(
        {
            "label": label,
            "svg_x": round(svg_x, 1),
            "svg_y": round(svg_y, 1),
            "accessible": 1 if data.get("accessible", cur.get("accessible", 1)) else 0,
        }
    ).eq("id", node_id).execute()
    return jsonify({"ok": True, "id": node_id})


@admin_bp.route("/nodes/<int:node_id>", methods=["DELETE"])
@admin_required
def api_delete_node(node_id: int):
    get_supabase_admin().table("navigation_nodes").delete().eq("id", node_id).execute()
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
    default_acc = False if edge_type == "stairs" else True
    is_acc = 1 if data.get("is_accessible", default_acc) else 0

    sb = get_supabase_admin()
    n_from = sb.table("navigation_nodes").select("floors(building_id)").eq("id", from_node_id).limit(1).execute().data
    n_to = sb.table("navigation_nodes").select("floors(building_id)").eq("id", to_node_id).limit(1).execute().data
    if not n_from or not n_to:
        return jsonify({"ok": False, "error": "One or both navigation nodes do not exist."}), 404
    b_from = (n_from[0].get("floors") or {}).get("building_id")
    b_to = (n_to[0].get("floors") or {}).get("building_id")
    if b_from != b_to:
        return jsonify({"ok": False, "error": "Cannot connect navigation nodes belonging to different buildings."}), 400

    res = (
        sb.table("navigation_edges")
        .insert(
            {
                "from_node_id": from_node_id,
                "to_node_id": to_node_id,
                "distance_m": round(distance_m, 2),
                "edge_type": edge_type,
                "is_accessible": is_acc,
                "is_blocked": 1 if data.get("is_blocked") else 0,
                "block_reason": (data.get("block_reason") or "").strip(),
                "bidirectional": 1 if data.get("bidirectional", True) else 0,
                "created_at": _utc_now(),
            }
        )
        .execute()
    )
    return jsonify({"ok": True, "id": res.data[0]["id"]}), 201


@admin_bp.route("/edges/<int:edge_id>", methods=["PATCH"])
@admin_required
def api_update_edge(edge_id: int):
    data = get_json_body()
    sb = get_supabase_admin()
    rows = sb.table("navigation_edges").select("*").eq("id", edge_id).limit(1).execute().data
    if not rows:
        return jsonify({"ok": False, "error": "Edge not found."}), 404
    edge = rows[0]
    is_blocked = 1 if data.get("is_blocked", edge["is_blocked"]) else 0
    reason = (data.get("block_reason", edge["block_reason"]) or "").strip() if is_blocked else ""
    is_acc = 1 if data.get("is_accessible", edge["is_accessible"]) else 0
    dist = float(data.get("distance_m", edge["distance_m"]))
    if dist <= 0:
        return jsonify({"ok": False, "error": "Distance must be positive."}), 400
    sb.table("navigation_edges").update(
        {
            "is_blocked": is_blocked,
            "block_reason": reason,
            "is_accessible": is_acc,
            "distance_m": dist,
        }
    ).eq("id", edge_id).execute()
    return jsonify({"ok": True, "id": edge_id, "is_blocked": bool(is_blocked)})


@admin_bp.route("/edges/<int:edge_id>", methods=["DELETE"])
@admin_required
def api_delete_edge(edge_id: int):
    get_supabase_admin().table("navigation_edges").delete().eq("id", edge_id).execute()
    return jsonify({"ok": True, "deleted": edge_id})


# ---------------- Settings & Sessions ----------------
@admin_bp.route("/settings", methods=["PUT"])
@admin_required
def api_update_settings():
    data = get_json_body()
    sb = get_supabase_admin()
    now = _utc_now()
    for key, val in data.items():
        if key == "csrf_token":
            continue
        sb.table("admin_settings").update({"value": str(val).strip(), "updated_at": now}).eq("key", str(key)).execute()
    return jsonify({"ok": True})


@admin_bp.route("/sessions", methods=["GET"])
@admin_required
def api_admin_sessions():
    sb = get_supabase_admin()
    res = (
        sb.table("navigation_sessions")
        .select("*, buildings(name), profiles(full_name, email)")
        .order("started_at", desc=True)
        .order("id", desc=True)
        .limit(100)
        .execute()
    )
    out = []
    for raw in res.data or []:
        d = dict(raw)
        b = d.pop("buildings", None) or {}
        p = d.pop("profiles", None) or {}
        d["building_name"] = b.get("name") or "" if isinstance(b, dict) else ""
        d["user_name"] = p.get("full_name") or "" if isinstance(p, dict) else ""
        d["user_email"] = p.get("email") or "" if isinstance(p, dict) else ""
        out.append(d)
    return jsonify({"ok": True, "sessions": out})


@admin_bp.route("/building-requests", methods=["GET"])
@admin_required
def api_list_building_requests():
    rows = (
        get_supabase_admin()
        .table("building_requests")
        .select("*")
        .order("created_at", desc=True)
        .order("id", desc=True)
        .limit(100)
        .execute()
        .data
        or []
    )
    return jsonify({"ok": True, "requests": [dict(r) for r in rows]})


@admin_bp.route("/building-requests/<int:req_id>", methods=["PATCH"])
@admin_required
def api_update_building_request(req_id: int):
    data = get_json_body()
    status = (data.get("status") or "").strip().lower()
    if status not in ("pending", "reviewed", "approved", "declined"):
        return jsonify({"ok": False, "error": "Invalid request status."}), 400
    sb = get_supabase_admin()
    if not sb.table("building_requests").select("id").eq("id", req_id).limit(1).execute().data:
        return jsonify({"ok": False, "error": "Building request not found."}), 404
    sb.table("building_requests").update({"status": status}).eq("id", req_id).execute()
    return jsonify({"ok": True, "id": req_id, "status": status})


@admin_bp.route("/building-requests/<int:req_id>/import-and-setup", methods=["POST"])
@admin_required
def api_import_building_from_request(req_id: int):
    """One-click approve + auto-import a requested building as Draft so admin jumps straight to floor setup."""
    sb = get_supabase_admin()
    rows = sb.table("building_requests").select("*").eq("id", req_id).limit(1).execute().data
    if not rows:
        return jsonify({"ok": False, "error": "Building request not found."}), 404
    rq = rows[0]

    notes = str(rq.get("notes") or "")
    lat = lon = None
    m_coords = _re.search(r"\[coords:\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*\]", notes)
    if m_coords:
        lat, lon = float(m_coords.group(1)), float(m_coords.group(2))
    m_ext = _re.search(r"\[ext_ref:([^\]]+)\]", notes)
    ext_id = m_ext.group(1).strip() if m_ext else ""
    m_src = _re.search(r"\[source:([^\]]+)\]", notes)
    source = m_src.group(1).strip() if m_src else "Onboarding Request"

    # Best-effort geocode if coordinates weren't attached
    if lat is None or lon is None:
        try:
            from services.geo_service import search_destinations_near
            query = ", ".join(p for p in (rq.get("building_name"), rq.get("city"), rq.get("state"), rq.get("country")) if p)
            hits = (search_destinations_near(q=query, limit=3).get("results") or [])
            if hits and hits[0].get("lat") is not None and hits[0].get("lon") is not None:
                lat, lon = float(hits[0]["lat"]), float(hits[0]["lon"])
                ext_id = ext_id or str(hits[0].get("id") or "")
        except Exception:
            pass

    existing = list_buildings(include_archived=True, include_demo=True)
    dup = _find_duplicate_building(existing, rq.get("building_name", ""), lat, lon, ext_id)
    if dup:
        sb.table("building_requests").update({"status": "approved"}).eq("id", req_id).execute()
        return jsonify({
            "ok": True,
            "building_id": dup["id"],
            "already_existed": True,
            "message": f"'{dup['name']}' is already imported — opening guided setup.",
        })

    # Optional city/state/floor_count corrections supplied by the reviewing admin
    req_body = get_json_body() if request.data else {}
    corrected_floors = None
    if req_body.get("floor_count") not in (None, ""):
        try:
            corrected_floors = max(1, min(50, int(req_body["floor_count"])))
        except (TypeError, ValueError):
            corrected_floors = None
    else:
        try:
            corrected_floors = max(1, min(50, int(rq.get("floors_estimate") or 1)))
        except (TypeError, ValueError):
            corrected_floors = None

    name = (rq.get("building_name") or "").strip()
    city = (req_body.get("city") or rq.get("city") or "").strip()
    state = (req_body.get("state") or rq.get("state") or "").strip()
    raw_addr = (rq.get("address") or "").strip()
    # Best-effort parse of "in <City>, <State>" style descriptions (e.g. Wikidata) when blank
    if (not city or not state) and raw_addr:
        m_loc = _re.search(r"\bin\s+([^,;]+),\s*([^,;]+)", raw_addr, flags=_re.IGNORECASE)
        if m_loc:
            city = city or m_loc.group(1).strip()
            state = state or m_loc.group(2).strip()
    category = (rq.get("category") or "Other").strip()
    large_venue = any(k in category.lower() for k in ("university", "college", "hospital", "mall", "airport", "stadium", "convention"))
    code = _generate_unique_building_code(sb, name)
    now = _utc_now()
    desc = f"Imported from {source} (request #{req_id}). Complete floor plans and connections before publishing."
    if ext_id:
        desc += f" [ext_ref:{ext_id.lower()}]"

    ins = sb.table("buildings").insert({
        "name": name,
        "code": code,
        "organization": (rq.get("organization") or name).strip(),
        "address": (rq.get("address") or "").strip(),
        "city": city,
        "district": (rq.get("district") or "").strip(),
        "state": state,
        "country": (rq.get("country") or "India").strip(),
        "postal_code": "",
        "category": category,
        "description": desc,
        "accessibility_notes": "",
        "latitude": round(lat, 6) if lat is not None else None,
        "longitude": round(lon, 6) if lon is not None else None,
        "outdoor_radius_m": 250.0 if large_venue else 150.0,
        "is_demo": 0,
        "status": "draft",
        "created_at": now,
        "updated_at": now,
    }).execute()
    new_id = ins.data[0]["id"]
    sb.table("building_requests").update({"status": "approved"}).eq("id", req_id).execute()
    ensure_location_and_category_registered(
        country_name=(rq.get("country") or "India").strip(),
        state_name=state,
        city_name=city,
        category_name=category,
        latitude=lat,
        longitude=lon,
    )
    return jsonify({
        "ok": True,
        "building_id": new_id,
        "floors_estimate": corrected_floors,
        "already_existed": False,
        "message": f"Imported '{name}' as Draft — confirm the actual floor count ({corrected_floors or 'enter count'}) and upload floor plans next.",
    }), 201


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
    try:
        res = get_supabase_admin().table("countries").insert({"name": name, "iso_code": iso, "created_at": _utc_now()}).execute()
    except Exception as exc:
        if _is_unique_violation(exc):
            return jsonify({"ok": False, "error": f"Country '{name}' already exists."}), 409
        return jsonify({"ok": False, "error": "Unable to add country right now."}), 500
    return jsonify({"ok": True, "id": res.data[0]["id"], "name": name}), 201


@admin_bp.route("/states", methods=["POST"])
@admin_required
def api_create_state():
    data = get_json_body()
    country_name = (data.get("country") or "").strip()
    name = (data.get("name") or "").strip()
    rtype = (data.get("region_type") or "State").strip()
    if not country_name or len(name) < 2:
        return jsonify({"ok": False, "error": "Country and state/region name are required."}), 400
    sb = get_supabase_admin()
    ensure_location_and_category_registered(country_name=country_name)
    crow = sb.table("countries").select("id").ilike("name", country_name).limit(1).execute().data
    try:
        res = (
            sb.table("states")
            .insert({"country_id": crow[0]["id"], "name": name, "region_type": rtype, "created_at": _utc_now()})
            .execute()
        )
    except Exception as exc:
        if _is_unique_violation(exc):
            return jsonify({"ok": False, "error": f"Region '{name}' already exists in {country_name}."}), 409
        return jsonify({"ok": False, "error": "Unable to add region right now."}), 500
    return jsonify({"ok": True, "id": res.data[0]["id"], "name": name}), 201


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
    ensure_location_and_category_registered(
        country_name=country_name, state_name=state_name, city_name=city_name, latitude=lat, longitude=lon
    )
    sb = get_supabase_admin()
    rows = (
        sb.table("cities")
        .select("id, countries(name)")
        .ilike("name", city_name)
        .order("id", desc=True)
        .execute()
        .data
        or []
    )
    new_id = next(
        (r["id"] for r in rows if ((r.get("countries") or {}).get("name") or "").lower() == country_name.lower()),
        None,
    )
    return jsonify({"ok": True, "id": new_id, "name": city_name}), 201


@admin_bp.route("/cities/<int:city_id>", methods=["DELETE"])
@admin_required
def api_delete_city(city_id: int):
    get_supabase_admin().table("cities").delete().eq("id", city_id).execute()
    return jsonify({"ok": True, "deleted": city_id})


@admin_bp.route("/categories", methods=["POST"])
@admin_required
def api_create_category():
    data = get_json_body()
    name = (data.get("name") or "").strip()
    desc = (data.get("description") or "").strip()
    if len(name) < 2:
        return jsonify({"ok": False, "error": "Category name is required."}), 400
    try:
        res = (
            get_supabase_admin()
            .table("building_categories")
            .insert({"name": name, "is_custom": 1, "description": desc, "created_at": _utc_now()})
            .execute()
        )
    except Exception as exc:
        if _is_unique_violation(exc):
            return jsonify({"ok": False, "error": f"Category '{name}' already exists."}), 409
        return jsonify({"ok": False, "error": "Unable to add category right now."}), 500
    return jsonify({"ok": True, "id": res.data[0]["id"], "name": name}), 201


@admin_bp.route("/categories/<int:category_id>", methods=["DELETE"])
@admin_required
def api_delete_category(category_id: int):
    get_supabase_admin().table("building_categories").delete().eq("id", category_id).eq("is_custom", 1).execute()
    return jsonify({"ok": True, "deleted": category_id})
