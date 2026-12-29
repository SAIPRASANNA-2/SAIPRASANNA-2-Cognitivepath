"""Buildings, discovery, maps, favorites, and onboarding request routes (Supabase)."""

from datetime import datetime, timezone

from flask import Blueprint, jsonify, request, session

from models.building import (
    get_building,
    get_indoor_catalog_status,
    get_user_favorites,
    list_blocks,
    list_building_categories,
    list_building_facets,
    list_buildings,
    list_cities,
    list_countries,
    list_floors,
    list_rooms,
    list_states,
)
from models.landmark import list_landmarks
from models.navigation import get_floor_map_payload
from routes.helpers import get_json_body, is_current_user_admin, login_required, validate_email
from services.location_service import haversine_meters
from services.supabase_client import get_supabase_admin

buildings_bp = Blueprint("buildings", __name__, url_prefix="/api")


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


@buildings_bp.route("/locations/countries", methods=["GET"])
def api_countries():
    return jsonify({"ok": True, "countries": list_countries()})


@buildings_bp.route("/locations/states", methods=["GET"])
def api_states():
    country = request.args.get("country", "", type=str)
    country_id = request.args.get("country_id", type=int)
    return jsonify({"ok": True, "states": list_states(country=country, country_id=country_id)})


@buildings_bp.route("/locations/cities", methods=["GET"])
def api_cities():
    country = request.args.get("country", "", type=str)
    state = request.args.get("state", "", type=str)
    q = request.args.get("q", "", type=str)
    limit = request.args.get("limit", 200, type=int)
    return jsonify({"ok": True, "cities": list_cities(country=country, state=state, search=q, limit=limit)})


@buildings_bp.route("/categories", methods=["GET"])
def api_categories():
    return jsonify({"ok": True, "categories": list_building_categories()})


@buildings_bp.route("/buildings", methods=["GET"])
def api_buildings():
    q = request.args.get("q", "", type=str)
    country = request.args.get("country", "", type=str)
    state = request.args.get("state", "", type=str)
    city = request.args.get("city", "", type=str)
    category = request.args.get("category", "", type=str)
    include_demo = request.args.get("include_demo", "0") == "1"
    # Only authenticated admins may view unpublished draft buildings on /api/buildings
    is_admin_user = is_current_user_admin()
    include_draft = is_admin_user and request.args.get("include_draft", "0") == "1"
    buildings = list_buildings(
        search=q,
        city=city,
        category=category,
        country=country,
        state=state,
        include_archived=False,
        include_demo=include_demo,
        include_draft=include_draft,
    )
    return jsonify({
        "ok": True,
        "buildings": buildings,
        "facets": list_building_facets(),
        "indoor_status": get_indoor_catalog_status(),
    })


@buildings_bp.route("/buildings/discover", methods=["GET"])
def api_discover_buildings():
    """Search registered buildings globally and optionally rank by outdoor GPS."""
    q = request.args.get("q", "", type=str)
    country = request.args.get("country", "", type=str)
    state = request.args.get("state", "", type=str)
    city = request.args.get("city", "", type=str)
    category = request.args.get("category", "", type=str)
    lat = request.args.get("lat", type=float)
    lon = request.args.get("lon", type=float)
    include_demo = request.args.get("include_demo", "0") == "1"
    is_admin_user = is_current_user_admin()
    include_draft = is_admin_user and request.args.get("include_draft", "0") == "1"

    buildings = list_buildings(
        search=q,
        city=city,
        category=category,
        country=country,
        state=state,
        include_archived=False,
        include_demo=include_demo,
        include_draft=include_draft,
    )
    if lat is not None and lon is not None and -90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0:
        for b in buildings:
            if b.get("latitude") is not None and b.get("longitude") is not None:
                d = haversine_meters(lat, lon, float(b["latitude"]), float(b["longitude"]))
                b["distance_m"] = d
                b["within_campus_radius"] = d <= float(b.get("outdoor_radius_m") or 150.0)
            else:
                b["distance_m"] = None
                b["within_campus_radius"] = False
        buildings.sort(key=lambda b: (b["distance_m"] is None, b["distance_m"] or 0.0, b["name"]))
    return jsonify({
        "ok": True,
        "buildings": buildings,
        "facets": list_building_facets(),
        "indoor_status": get_indoor_catalog_status(),
    })


def _can_view_building(b: dict | None) -> bool:
    if not b:
        return False
    return (b.get("status") or "").lower() == "active" or is_current_user_admin()


@buildings_bp.route("/buildings/<int:building_id>", methods=["GET"])
def api_building_detail(building_id: int):
    b = get_building(building_id)
    if not _can_view_building(b):
        return jsonify({"ok": False, "error": "Building not found."}), 404
    return jsonify({"ok": True, "building": b, "blocks": list_blocks(building_id), "floors": list_floors(building_id)})


@buildings_bp.route("/buildings/<int:building_id>/blocks", methods=["GET"])
def api_building_blocks(building_id: int):
    if not _can_view_building(get_building(building_id)):
        return jsonify({"ok": False, "error": "Building not found."}), 404
    return jsonify({"ok": True, "blocks": list_blocks(building_id)})


@buildings_bp.route("/buildings/<int:building_id>/floors", methods=["GET"])
def api_building_floors(building_id: int):
    if not _can_view_building(get_building(building_id)):
        return jsonify({"ok": False, "error": "Building not found."}), 404
    block_id = request.args.get("block_id", type=int)
    return jsonify({"ok": True, "floors": list_floors(building_id, block_id=block_id)})


@buildings_bp.route("/floors/<int:floor_id>/map", methods=["GET"])
def api_floor_map(floor_id: int):
    payload = get_floor_map_payload(floor_id)
    if not payload:
        return jsonify({"ok": False, "error": "Floor not found."}), 404
    bid = (payload.get("floor") or {}).get("building_id")
    if bid and not _can_view_building(get_building(int(bid))):
        return jsonify({"ok": False, "error": "Floor not found."}), 404
    return jsonify({"ok": True, **payload})


@buildings_bp.route("/rooms", methods=["GET"])
def api_rooms():
    building_id = request.args.get("building_id", type=int)
    if building_id is not None and not _can_view_building(get_building(building_id)):
        return jsonify({"ok": False, "error": "Building not found."}), 404
    floor_id = request.args.get("floor_id", type=int)
    block_id = request.args.get("block_id", type=int)
    q = request.args.get("q", "", type=str)
    return jsonify({"ok": True, "rooms": list_rooms(building_id, floor_id, q, block_id=block_id)})


@buildings_bp.route("/destinations/search", methods=["GET"])
def api_search_destinations():
    q = request.args.get("q", "", type=str).strip()
    building_id = request.args.get("building_id", type=int)
    floor_id = request.args.get("floor_id", type=int)
    block_id = request.args.get("block_id", type=int)
    include_circulation = request.args.get("include_circulation", "0") == "1"
    is_admin_user = is_current_user_admin()

    if building_id is not None and not _can_view_building(get_building(building_id)):
        return jsonify({"ok": False, "error": "Building not found."}), 404

    allowed_active_ids = None
    if building_id is None and not is_admin_user:
        active_bldgs = list_buildings(include_archived=False, include_demo=False, include_draft=False)
        allowed_active_ids = {b["id"] for b in active_bldgs}

    rooms = list_rooms(building_id=building_id, floor_id=floor_id, search=q, block_id=block_id)
    if allowed_active_ids is not None:
        rooms = [r for r in rooms if r.get("building_id") in allowed_active_ids]
    if not q and not include_circulation:
        rooms = [r for r in rooms if r["room_type"] not in ("stairs", "lift")]

    landmarks = list_landmarks(building_id=building_id, floor_id=floor_id)
    if allowed_active_ids is not None:
        landmarks = [lm for lm in landmarks if lm.get("building_id") in allowed_active_ids]
    if block_id is not None:
        landmarks = [lm for lm in landmarks if lm.get("block_id") == block_id]
    if q:
        ql = q.lower()
        landmarks = [
            lm
            for lm in landmarks
            if any(
                ql in str(lm.get(k) or "").lower()
                for k in ("name", "sign_text", "landmark_type", "description", "floor_label", "building_name", "block_name")
            )
        ]
    return jsonify({"ok": True, "rooms": rooms, "landmarks": landmarks})


@buildings_bp.route("/favorites", methods=["GET"])
@login_required
def api_list_favorites():
    return jsonify({"ok": True, "favorites": get_user_favorites(session["user_id"])})


@buildings_bp.route("/favorites", methods=["POST"])
@login_required
def api_toggle_favorite():
    data = get_json_body()
    room_id = data.get("room_id")
    if not isinstance(room_id, int):
        return jsonify({"ok": False, "error": "Valid room_id is required."}), 400
    sb = get_supabase_admin()
    exists = sb.table("rooms").select("id").eq("id", room_id).limit(1).execute().data
    if not exists:
        return jsonify({"ok": False, "error": "Room not found."}), 404

    uid = str(session["user_id"])
    row = (
        sb.table("user_favorites")
        .select("id")
        .eq("user_id", uid)
        .eq("room_id", room_id)
        .limit(1)
        .execute()
        .data
    )
    if row:
        sb.table("user_favorites").delete().eq("id", row[0]["id"]).execute()
        return jsonify({"ok": True, "favorited": False, "room_id": room_id})
    sb.table("user_favorites").insert({"user_id": uid, "room_id": room_id, "created_at": _utc_now()}).execute()
    return jsonify({"ok": True, "favorited": True, "room_id": room_id}), 201


@buildings_bp.route("/buildings/by-code/<string:code>", methods=["GET"])
def api_building_by_code(code: str):
    sb = get_supabase_admin()
    rows = (
        sb.table("buildings")
        .select("*")
        .ilike("code", code.strip())
        .neq("status", "archived")
        .limit(1)
        .execute()
        .data
    )
    if not rows:
        return jsonify({"ok": False, "error": f"No registered building matches code '{code}'."}), 404
    b = dict(rows[0])
    return jsonify({"ok": True, "building": b, "floors": list_floors(b["id"])})


@buildings_bp.route("/buildings/requests", methods=["POST"])
def api_submit_building_request():
    """Allow visitors or institutions to request onboarding of an unregistered building."""
    data = get_json_body()
    bname = (data.get("building_name") or "").strip()
    contact_name = (data.get("contact_name") or "").strip()
    contact_email = (data.get("contact_email") or "").strip().lower()

    if len(bname) < 2:
        return jsonify({"ok": False, "error": "Please enter the building name."}), 400
    if len(contact_name) < 2:
        return jsonify({"ok": False, "error": "Please enter your contact name."}), 400
    if not validate_email(contact_email):
        return jsonify({"ok": False, "error": "Please enter a valid contact email address."}), 400

    try:
        floors_est = max(1, min(200, int(data.get("floors_estimate") or 1)))
    except (TypeError, ValueError):
        floors_est = 1

    sb = get_supabase_admin()
    res = (
        sb.table("building_requests")
        .insert(
            {
                "building_name": bname,
                "organization": (data.get("organization") or "").strip(),
                "category": (data.get("category") or "Other").strip(),
                "city": (data.get("city") or "").strip(),
                "district": (data.get("district") or "").strip(),
                "state": (data.get("state") or "").strip(),
                "country": (data.get("country") or "India").strip(),
                "address": (data.get("address") or "").strip(),
                "contact_name": contact_name,
                "contact_email": contact_email,
                "floors_estimate": floors_est,
                "notes": (data.get("notes") or "").strip(),
                "status": "pending",
                "requested_by_user_id": str(session["user_id"]) if session.get("user_id") else None,
                "created_at": _utc_now(),
            }
        )
        .execute()
    )
    new_id = res.data[0]["id"] if res.data else None
    return jsonify(
        {
            "ok": True,
            "id": new_id,
            "message": "Your building onboarding request has been saved. An administrator must upload accurate floor plans, landmarks, and navigation graph data before indoor navigation is enabled.",
        }
    ), 201
