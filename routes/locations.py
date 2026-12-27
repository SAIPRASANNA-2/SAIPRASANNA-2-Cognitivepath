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


@locations_bp.route("/locations/indoor-detect", methods=["POST"])
def api_indoor_detect():
    """
    Honest indoor current-location detection endpoint:
      1. If real BLE beacon sightings are supplied (from Web Bluetooth or an installed gateway),
         match against registered beacon IDs in `floors.calibration_json` (`ble_beacons`)
         or `landmarks.qr_code_value`. ONLY returns indoor_identified=True on an exact match.
      2. If outdoor GPS coordinates are supplied, identify whether the user is inside a
         registered building's campus radius (`within_campus_radius`).
         NEVER claims GPS alone identifies an exact indoor floor, room, or corridor.
    """
    import json as _json
    from models.building import get_building, list_floors

    data = get_json_body()
    raw_bid = data.get("building_id")
    building_id = None
    if raw_bid not in (None, ""):
        try:
            building_id = int(raw_bid)
        except (TypeError, ValueError):
            return jsonify({"ok": False, "error": "Invalid building_id."}), 400

    lat = data.get("latitude")
    lon = data.get("longitude")
    acc = data.get("accuracy")
    gps_eval = None
    matched_building = None

    if lat not in (None, "") and lon not in (None, ""):
        try:
            lat_f = float(lat)
            lon_f = float(lon)
            acc_f = float(acc) if acc not in (None, "") else None
            if -90.0 <= lat_f <= 90.0 and -180.0 <= lon_f <= 180.0:
                gps_eval = evaluate_outdoor_position(lat_f, lon_f, acc_f, include_demo=False)
                matched_building = gps_eval.get("matched_building")
                if building_id is None and matched_building:
                    building_id = matched_building["building_id"]
        except (TypeError, ValueError):
            pass

    # Check if building has real registered BLE beacons or QR landmarks
    target_building = get_building(building_id) if building_id else None
    floors = list_floors(building_id) if building_id else []
    landmarks = list_landmarks(building_id=building_id) if building_id else []
    qr_landmarks = [lm for lm in landmarks if lm.get("qr_code_value") and lm.get("node_id")]

    registered_beacons = []
    for f in floors:
        try:
            cal = _json.loads(f.get("calibration_json") or "{}")
        except (TypeError, ValueError):
            cal = {}
        for b in (cal.get("ble_beacons") or []):
            if isinstance(b, dict) and b.get("beacon_id") and b.get("node_id"):
                registered_beacons.append(
                    {
                        "beacon_id": str(b["beacon_id"]).strip().lower(),
                        "node_id": int(b["node_id"]),
                        "label": str(b.get("label") or f["label"]),
                        "floor_id": f["id"],
                        "floor_number": f["floor_number"],
                        "floor_label": f["label"],
                    }
                )

    # Match real BLE sightings if provided (strongest RSSI wins)
    sightings = data.get("ble_beacons") or []
    best_match = None
    best_rssi = -999
    if isinstance(sightings, list) and registered_beacons:
        beacon_map = {b["beacon_id"]: b for b in registered_beacons}
        for s in sightings:
            if not isinstance(s, dict):
                continue
            sid = str(s.get("beacon_id") or s.get("uuid") or s.get("id") or "").strip().lower()
            if not sid or sid not in beacon_map:
                continue
            try:
                rssi = float(s.get("rssi", -90))
            except (TypeError, ValueError):
                rssi = -90.0
            if rssi > best_rssi:
                best_rssi = rssi
                best_match = beacon_map[sid]

    if best_match and target_building:
        return jsonify(
            {
                "ok": True,
                "indoor_identified": True,
                "method": "BLE Beacon Positioning",
                "source_label": "BLE Beacon Detected",
                "building_id": target_building["id"],
                "building_name": target_building["name"],
                "floor_id": best_match["floor_id"],
                "floor_number": best_match["floor_number"],
                "floor_label": best_match["floor_label"],
                "node_id": best_match["node_id"],
                "label": best_match["label"],
                "rssi": best_rssi,
                "has_ble_beacons_configured": True,
                "qr_landmarks_available": len(qr_landmarks),
                "message": f"Indoor position detected via BLE beacon near {best_match['label']} on {best_match['floor_label']}.",
            }
        )

    if target_building and not registered_beacons:
        reason = (
            f"Building detected: {target_building['name']}. "
            "No BLE beacons are configured for this building yet, and browser GPS cannot determine your exact indoor floor or room. "
            f"{'Scan one of ' + str(len(qr_landmarks)) + ' registered QR code(s)' if qr_landmarks else 'Select your starting room/corridor manually'} to set your exact starting position."
        )
    elif target_building and registered_beacons and not sightings:
        reason = (
            f"{target_building['name']} has {len(registered_beacons)} BLE beacon(s) registered, "
            "but no live BLE beacon signal was received from this browser."
        )
    else:
        reason = (
            "Your exact indoor floor and room could not be detected automatically. "
            "Outdoor GPS alone cannot determine indoor location. Scan a registered QR code or select your building and starting point manually."
        )

    return jsonify(
        {
            "ok": True,
            "indoor_identified": False,
            "method": "Unavailable",
            "source_label": "Indoor Location Unavailable",
            "matched_building": matched_building,
            "building_id": target_building["id"] if target_building else None,
            "building_name": target_building["name"] if target_building else "",
            "has_ble_beacons_configured": len(registered_beacons) > 0,
            "ble_beacon_count": len(registered_beacons),
            "qr_landmarks_available": len(qr_landmarks),
            "gps_evaluated": bool(gps_eval),
            "message": reason,
        }
    )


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
        return jsonify({"ok": False, "error": "Actual GPS latitude and longitude (lat, lon) are required."}), 400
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
    return jsonify(search_destinations_near(q=q, lat=lat, lon=lon, limit=limit))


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
