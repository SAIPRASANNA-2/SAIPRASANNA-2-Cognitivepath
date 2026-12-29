from pathlib import Path

from flask import Blueprint, current_app, jsonify, request

from models.building import list_buildings
from models.landmark import list_landmarks
from routes.helpers import get_json_body
from services.geo_service import (
    calculate_outdoor_route,
    discover_external_buildings,
    reverse_geocode,
    search_destinations_near,
    search_global_locations,
    search_nearby_places,
)
from services.google_maps_service import get_provider_status
from services.landmark_service import (
    get_cv_capabilities,
    identify_landmark_from_image,
    match_manual_sign_text,
)
from services.location_service import evaluate_outdoor_position

locations_bp = Blueprint("locations", __name__, url_prefix="/api")


@locations_bp.route("/locations/gps", methods=["POST"])
def api_eval_gps():
    data = get_json_body()
    lat = data.get("latitude")
    lon = data.get("longitude")
    acc = data.get("accuracy")
    try:
        lat = float(lat)
        lon = float(lon)
        acc_val = float(acc) if acc is not None else None
    except (TypeError, ValueError):
        return jsonify({"ok": False, "error": "Valid numeric latitude and longitude are required."}), 400

    if not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
        return jsonify({"ok": False, "error": "Coordinates out of valid WGS84 range."}), 400

    include_demo = bool(data.get("include_demo", False))
    result = evaluate_outdoor_position(lat, lon, acc_val, include_demo=include_demo)
    rev = reverse_geocode(lat, lon)
    result["place"] = rev
    return jsonify({"ok": True, **result})


@locations_bp.route("/locations/indoor-capabilities", methods=["GET"])
def api_indoor_capabilities():
    """Live honest report of which indoor positioning technologies work on this platform."""
    from services.indoor_positioning_service import get_positioning_capabilities

    return jsonify({"ok": True, **get_positioning_capabilities()})


@locations_bp.route("/locations/indoor-detect", methods=["POST"])
def api_indoor_detect():
    """
    Real multi-signal automatic indoor positioning endpoint:
      - Uses GPS strictly to identify an enclosing registered building (`include_demo=False`).
      - Uses Visual Anchor (QR/ORB), Wi-Fi RTT, BLE beacon RSSI, Wi-Fi fingerprints, or
        confidence-decayed anchored PDR motion fusion.
      - NEVER fabricates indoor floor/room positions when signals are missing or weak.
    """
    from services.indoor_positioning_service import resolve_indoor_position

    data = get_json_body()
    raw_bid = data.get("building_id")
    building_id = None
    if raw_bid not in (None, ""):
        try:
            building_id = int(raw_bid)
        except (TypeError, ValueError):
            return jsonify({"ok": False, "error": "Invalid building_id."}), 400

    lat = lon = acc_f = None
    if data.get("latitude") not in (None, "") and data.get("longitude") not in (None, ""):
        try:
            lat = float(data.get("latitude"))
            lon = float(data.get("longitude"))
            acc_f = float(data.get("accuracy")) if data.get("accuracy") not in (None, "") else None
        except (TypeError, ValueError):
            lat = lon = acc_f = None

    static_root = Path(current_app.root_path) / "static"
    result = resolve_indoor_position(
        building_id=building_id,
        latitude=lat,
        longitude=lon,
        accuracy_m=acc_f,
        ble_beacons_obs=data.get("ble_beacons") if isinstance(data.get("ble_beacons"), list) else None,
        wifi_aps_obs=data.get("wifi_aps") if isinstance(data.get("wifi_aps"), list) else None,
        wifi_rtt_obs=data.get("wifi_rtt") if isinstance(data.get("wifi_rtt"), list) else None,
        visual_image_data=data.get("visual_image_data") if isinstance(data.get("visual_image_data"), str) else None,
        visual_static_root=static_root,
        pdr_motion=data.get("pdr_motion") if isinstance(data.get("pdr_motion"), dict) else None,
        include_demo=False,
    )
    return jsonify(result)


@locations_bp.route("/locations/indoor-position/update", methods=["POST"])
def api_indoor_position_update():
    """
    Continuous indoor position update & route-deviation evaluation endpoint.
    Called whenever new live BLE / Wi-Fi RTT / Wi-Fi fingerprint / visual / PDR readings arrive.
    """
    from services.indoor_positioning_service import resolve_indoor_position

    data = get_json_body()
    try:
        building_id = int(data.get("building_id"))
    except (TypeError, ValueError):
        return jsonify({"ok": False, "error": "Valid building_id is required."}), 400

    static_root = Path(current_app.root_path) / "static"
    result = resolve_indoor_position(
        building_id=building_id,
        ble_beacons_obs=data.get("ble_beacons") if isinstance(data.get("ble_beacons"), list) else None,
        wifi_aps_obs=data.get("wifi_aps") if isinstance(data.get("wifi_aps"), list) else None,
        wifi_rtt_obs=data.get("wifi_rtt") if isinstance(data.get("wifi_rtt"), list) else None,
        visual_image_data=data.get("visual_image_data") if isinstance(data.get("visual_image_data"), str) else None,
        visual_static_root=static_root,
        pdr_motion=data.get("pdr_motion") if isinstance(data.get("pdr_motion"), dict) else None,
        include_demo=False,
    )

    prev_floor_id = data.get("previous_floor_id")
    route_node_ids = data.get("active_route_node_ids") or []
    try:
        prev_floor_int = int(prev_floor_id) if prev_floor_id not in (None, "") else None
        route_nodes_set = {int(n) for n in route_node_ids}
    except (TypeError, ValueError):
        prev_floor_int = None
        route_nodes_set = set()

    if result.get("indoor_identified") and result.get("node_id") is not None:
        result["floor_changed"] = (
            prev_floor_int is not None and int(result["floor_id"]) != prev_floor_int
        )
        result["off_route"] = (
            bool(route_nodes_set) and int(result["node_id"]) not in route_nodes_set
        )
    else:
        result["floor_changed"] = False
        result["off_route"] = False

    return jsonify(result)


@locations_bp.route("/geo/status", methods=["GET"])
def api_geo_status():
    """Public provider capability booleans ONLY (never exposes API keys)."""
    return jsonify({"ok": True, **get_provider_status()})


@locations_bp.route("/geo/reverse", methods=["GET"])
def api_geo_reverse():
    lat = request.args.get("lat", type=float)
    lon = request.args.get("lon", type=float)
    if lat is None or lon is None:
        return jsonify({"ok": False, "error": "Query parameters lat and lon are required."}), 400
    res = reverse_geocode(lat, lon)
    return jsonify(res), (200 if res.get("ok") else 400)


@locations_bp.route("/geo/nearby", methods=["GET"])
def api_geo_nearby():
    """Real nearby hospitals, clinics, colleges, pharmacies, stations & public buildings around user GPS."""
    lat = request.args.get("lat", type=float)
    lon = request.args.get("lon", type=float)
    if lat is None or lon is None:
        return jsonify({"ok": False, "error": "Actual latitude and longitude coordinates (lat, lon) are required."}), 400
    category = request.args.get("category", "Hospitals and Clinics", type=str).strip()
    q = request.args.get("q", "", type=str).strip()
    radius_m = request.args.get("radius_m", 5000, type=int)
    limit = request.args.get("limit", 25, type=int)
    refresh = request.args.get("refresh", "0") == "1"
    res = search_nearby_places(lat=lat, lon=lon, category=category, q=q, radius_m=radius_m, limit=limit, refresh=refresh)
    return jsonify(res), (200 if res.get("ok") else 400)


@locations_bp.route("/geo/destination-search", methods=["GET"])
def api_geo_destination_search():
    q = request.args.get("q", "", type=str)
    lat = request.args.get("lat", type=float)
    lon = request.args.get("lon", type=float)
    limit = request.args.get("limit", 12, type=int)
    country = request.args.get("country", "", type=str).strip()
    return jsonify(search_destinations_near(q=q, lat=lat, lon=lon, limit=limit, country=country))


@locations_bp.route("/geo/route", methods=["POST"])
def api_geo_route():
    data = get_json_body()
    try:
        s_lat = float(data.get("start_lat"))
        s_lon = float(data.get("start_lon"))
        e_lat = float(data.get("end_lat"))
        e_lon = float(data.get("end_lon"))
    except (TypeError, ValueError):
        return jsonify({"ok": False, "error": "Valid numeric start and destination coordinates are required."}), 400
    dest_name = (data.get("destination_name") or "Destination").strip()
    mode = (data.get("mode") or "auto").strip().lower()
    if mode not in ("auto", "walking", "driving"):
        mode = "auto"
    res = calculate_outdoor_route(s_lat, s_lon, e_lat, e_lon, dest_name=dest_name, mode=mode)
    return jsonify(res), (200 if res.get("ok") else 400)


@locations_bp.route("/landmarks", methods=["GET"])
def api_landmarks():
    building_id = request.args.get("building_id", type=int)
    floor_id = request.args.get("floor_id", type=int)
    return jsonify({"ok": True, "landmarks": list_landmarks(building_id, floor_id)})


@locations_bp.route("/landmarks/capabilities", methods=["GET"])
def api_landmark_capabilities():
    return jsonify({"ok": True, "capabilities": get_cv_capabilities()})


@locations_bp.route("/landmarks/analyze-scene", methods=["POST"])
def api_analyze_scene():
    """Assistive camera scene cues (door, corridor, stairs, sign, obstacle). NOT localization."""
    from services.landmark_service import analyze_indoor_scene

    if request.content_type and "multipart/form-data" in request.content_type:
        file_obj = request.files.get("image")
        if not file_obj or not file_obj.filename:
            return jsonify({"ok": False, "error": "No image file provided."}), 400
        result = analyze_indoor_scene(image_bytes=file_obj.read())
    else:
        data = get_json_body()
        data_url = data.get("image_data")
        if not data_url:
            return jsonify({"ok": False, "error": "No camera frame image_data provided."}), 400
        result = analyze_indoor_scene(data_url=data_url)

    return jsonify(result), (200 if result.get("ok") else 400)


@locations_bp.route("/landmarks/identify", methods=["POST"])
def api_identify_landmark():
    static_root = Path(current_app.root_path) / "static"
    building_id = None

    if request.content_type and "multipart/form-data" in request.content_type:
        file_obj = request.files.get("image")
        raw_bid = request.form.get("building_id")
        if raw_bid:
            try:
                building_id = int(raw_bid)
            except ValueError:
                return jsonify({"ok": False, "error": "Invalid building_id."}), 400
        if not file_obj or not file_obj.filename:
            return jsonify({"ok": False, "error": "No image file provided."}), 400
        result = identify_landmark_from_image(
            image_bytes=file_obj.read(),
            building_id=building_id,
            static_root=static_root,
        )
    else:
        data = get_json_body()
        raw_bid = data.get("building_id")
        if raw_bid is not None and raw_bid != "":
            try:
                building_id = int(raw_bid)
            except (TypeError, ValueError):
                return jsonify({"ok": False, "error": "Invalid building_id."}), 400
        data_url = data.get("image_data")
        if not data_url:
            return jsonify({"ok": False, "error": "No camera frame image_data provided."}), 400
        result = identify_landmark_from_image(
            data_url=data_url,
            building_id=building_id,
            static_root=static_root,
        )

    status_code = 200 if result.get("ok") else 400
    return jsonify(result), status_code


@locations_bp.route("/landmarks/match-text", methods=["POST"])
def api_match_manual_text():
    data = get_json_body()
    sign_text = (data.get("sign_text") or "").strip()
    building_id = data.get("building_id")
    if len(sign_text) < 2:
        return jsonify({"ok": False, "error": "Please enter at least 2 characters seen on the sign."}), 400
    if building_id is not None and building_id != "":
        try:
            building_id = int(building_id)
        except (TypeError, ValueError):
            return jsonify({"ok": False, "error": "Invalid building_id."}), 400
    else:
        building_id = None
    return jsonify(match_manual_sign_text(sign_text, building_id))


# ---------------- Universal AI Navigation Engine ----------------
@locations_bp.route("/universal/parse-intent", methods=["POST"])
def api_universal_parse_intent():
    from services.universal_nav_service import parse_voice_intent

    data = get_json_body()
    q = (data.get("query") or "").strip()
    if len(q) < 2:
        return jsonify({"ok": False, "error": "Provide a destination query (at least 2 characters)."}), 400
    return jsonify({"ok": True, "intent": parse_voice_intent(q, lang=str(data.get("lang") or "en"))})


@locations_bp.route("/universal/resolve", methods=["POST"])
def api_universal_resolve():
    from routes.helpers import is_current_user_admin
    from services.universal_nav_service import resolve_universal_destination

    data = get_json_body()
    q = (data.get("query") or "").strip()
    if len(q) < 2:
        return jsonify({"ok": False, "error": "Enter or speak at least 2 characters to search."}), 400
    lat = data.get("lat")
    lon = data.get("lon")
    try:
        lat = float(lat) if lat not in (None, "") else None
        lon = float(lon) if lon not in (None, "") else None
    except (TypeError, ValueError):
        return jsonify({"ok": False, "error": "Invalid latitude or longitude."}), 400
    limit = max(1, min(25, int(data.get("limit") or 12)))
    return jsonify(
        resolve_universal_destination(
            query=q,
            lat=lat,
            lon=lon,
            lang=str(data.get("lang") or "en"),
            include_draft=is_current_user_admin(),
            limit=limit,
        )
    )


@locations_bp.route("/universal/plan-journey", methods=["POST"])
def api_universal_plan_journey():
    from routes.helpers import is_current_user_admin
    from services.universal_nav_service import plan_combined_journey

    data = get_json_body()

    def _opt_float(key):
        val = data.get(key)
        if val in (None, ""):
            return None
        return float(val)

    def _opt_int(key):
        val = data.get(key)
        if val in (None, ""):
            return None
        return int(val)

    try:
        res = plan_combined_journey(
            building_id=_opt_int("building_id"),
            target_node_id=_opt_int("target_node_id"),
            dest_lat=_opt_float("dest_lat"),
            dest_lon=_opt_float("dest_lon"),
            user_lat=_opt_float("user_lat"),
            user_lon=_opt_float("user_lon"),
            accessible_only=bool(data.get("accessible_only", False)),
            is_admin=is_current_user_admin(),
        )
    except (TypeError, ValueError):
        return jsonify({"ok": False, "error": "Invalid coordinates or identifiers."}), 400
    return jsonify(res)


@locations_bp.route("/geo/search", methods=["GET"])
def api_geo_search():
    """Global autocomplete for countries, states, UTs, districts, cities, towns, villages & settlements."""
    q = request.args.get("q", "", type=str)
    country = request.args.get("country", "", type=str)
    state = request.args.get("state", "", type=str)
    district = request.args.get("district", "", type=str)
    location_type = request.args.get("type", "", type=str)
    page = request.args.get("page", 1, type=int)
    limit = request.args.get("limit", 12, type=int)
    use_external = request.args.get("external", "1") != "0"

    data = search_global_locations(
        q=q,
        country=country,
        state=state,
        district=district,
        location_type=location_type,
        page=page,
        limit=limit,
        use_external=use_external,
    )
    return jsonify(data)


@locations_bp.route("/geo/buildings", methods=["GET"])
def api_geo_buildings():
    """
    Separate:
      1. registered_buildings -> "Indoor navigation available" (verified SQLite data)
      2. discovered_buildings -> "Building discovered" (real OSM / Wikidata venues, no indoor map yet)
    """
    q = request.args.get("q", "", type=str).strip()
    location_name = request.args.get("location_name", "", type=str).strip()
    city = request.args.get("city", "", type=str).strip()
    district = request.args.get("district", "", type=str).strip()
    state = request.args.get("state", "", type=str).strip()
    country = request.args.get("country", "", type=str).strip()
    category = request.args.get("category", "", type=str).strip()
    lat = request.args.get("lat", type=float)
    lon = request.args.get("lon", type=float)
    radius_m = request.args.get("radius_m", 10000, type=int)
    refresh = request.args.get("refresh", "0") == "1"
    if radius_m <= 0:
        radius_m = 20000  # "Entire locality" default search span around resolved locality center

    # 1. Genuine administrator-configured CognitivePath buildings (excludes sample/demo rows by default)
    include_demo = request.args.get("include_demo", "0") == "1"
    registered = list_buildings(
        search=q,
        city=city or location_name,
        category=category,
        country=country,
        state=state,
        include_archived=False,
        include_demo=include_demo,
    )
    demo_buildings = []
    real_registered = []
    for b in registered:
        is_demo = bool(b.get("is_demo"))
        b["is_demo"] = is_demo
        b["demo_label"] = ""
        b["badge_status"] = "Indoor navigation available"
        b["indoor_navigation_available"] = True
        b["is_registered"] = True
        (demo_buildings if is_demo else real_registered).append(b)

    # 2. Real external buildings discovered via OpenStreetMap / Wikidata (no indoor map yet)
    ext = discover_external_buildings(
        lat=lat,
        lon=lon,
        location_name=location_name,
        city=city or location_name,
        district=district,
        state=state,
        country=country,
        category=category,
        q=q,
        radius_m=radius_m,
        refresh=refresh,
    )

    reg_names = {b["name"].strip().lower() for b in registered}
    discovered = [
        d for d in (ext.get("buildings") or [])
        if d["name"].strip().lower() not in reg_names
    ]

    return jsonify(
        {
            "ok": True,
            "registered_buildings": registered,
            "real_registered_buildings": real_registered,
            "demo_buildings": demo_buildings,
            "discovered_buildings": discovered,
            "external_status": ext.get("external_status"),
            "external_source": ext.get("source", ""),
            "external_message": ext.get("message", ""),
            "resolved_coords": ext.get("resolved_coords"),
        }
    )


@locations_bp.route("/geo/buildings/suggest", methods=["GET"])
def api_geo_building_suggest():
    """Live building name autocomplete combining registered SQLite venues + real OSM/Wikidata results."""
    q = request.args.get("q", "", type=str).strip()
    if len(q) < 2:
        return jsonify({"ok": True, "suggestions": []})
    city = request.args.get("city", "", type=str).strip()
    district = request.args.get("district", "", type=str).strip()
    state = request.args.get("state", "", type=str).strip()
    country = request.args.get("country", "", type=str).strip()
    category = request.args.get("category", "", type=str).strip()
    lat = request.args.get("lat", type=float)
    lon = request.args.get("lon", type=float)

    suggestions = []
    for b in list_buildings(search=q, city=city, category=category, country=country, state=state)[:5]:
        suggestions.append(
            {
                "name": b["name"],
                "category": b["category"],
                "address": ", ".join(p for p in (b.get("city"), b.get("state"), b.get("country")) if p),
                "badge_status": "Indoor navigation available",
                "is_registered": True,
                "code": b["code"],
                "source": "CognitivePath Database",
            }
        )

    ext = discover_external_buildings(
        lat=lat, lon=lon, city=city, district=district, state=state, country=country, category=category, q=q
    )
    reg_names = {s["name"].lower() for s in suggestions}
    for d in (ext.get("buildings") or [])[:7]:
        if d["name"].lower() in reg_names:
            continue
        suggestions.append(
            {
                "name": d["name"],
                "aliases": d.get("aliases") or [],
                "category": d["category"],
                "address": d.get("address") or "",
                "city": d.get("city") or city,
                "state": d.get("state") or state,
                "country": d.get("country") or country,
                "badge_status": "Building discovered",
                "is_registered": False,
                "source": d["source"],
            }
        )

    return jsonify(
        {
            "ok": True,
            "suggestions": suggestions[:10],
            "external_status": ext.get("external_status"),
            "external_message": ext.get("message", ""),
        }
    )
