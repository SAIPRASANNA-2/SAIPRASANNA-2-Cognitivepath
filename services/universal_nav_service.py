"""Universal AI Navigation Engine — Intent Parsing, Global Destination Resolution & Transition Planning.

Combines:
  - Registered Supabase indoor buildings, blocks, rooms, and landmarks (respecting publication status).
  - Global real-world outdoor search & nearby places via `services.geo_service` (Photon/Nominatim/Overpass/Google).
  - Direct coordinate fallback ("lat, lon").
  - Honest indoor <-> outdoor transition planning with strict accessibility truthfulness.

Zero hardcoded venue names (no hardcoded KARE/CSE Block), zero fabricated coordinates,
zero fake indoor maps, and zero paid API requirements.
"""

from __future__ import annotations

import re
from typing import Any

from models.building import list_buildings, list_floors, list_rooms
from models.landmark import list_landmarks
from services.geo_service import (
    calculate_outdoor_route,
    search_destinations_near,
    search_nearby_places,
)
from services.location_service import haversine_meters
from services.route_service import validate_building_graph

# Pluggable multilingual filler prefixes for voice/natural-language queries
_LEADING_FILLERS: dict[str, tuple[str, ...]] = {
    "en": (
        "please take me to the", "please take me to", "take me to the", "take me to",
        "navigate to the", "navigate to", "guide me to the", "guide me to",
        "go to the", "go to", "find the nearest", "find nearest", "find me a",
        "find a", "find the", "find", "where is the", "where is", "show me the",
        "show me", "directions to the", "directions to", "route to the", "route to",
    ),
    "te": (
        "దయచేసి నన్ను", "నన్ను తీసుకెళ్ళు", "సమీపంలోని", "దగ్గరలో", "ఎక్కడ ఉంది",
    ),
    "hi": (
        "कृपया मुझे", "मुझे ले चलो", "मुझे ले जाएं", "नज़दीकी", "पास में", "कहाँ है",
    ),
    "ta": (
        "தயவுசெய்து என்னை", "என்னை அழைத்துச் செல்", "அருகிலுள்ள", "அருகில்", "எங்கே உள்ளது",
    ),
}

# Category synonyms across English + Telugu + Hindi + Tamil (maps to existing geo_service categories)
_OUTDOOR_CATEGORY_MAP: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("Hospitals and Clinics", ("hospital", "clinic", "emergency", "doctor", "medical", "sick", "injury", "ఆసుపత్రి", "अस्पताल", "மருத்துவமனை")),
    ("Pharmacies", ("pharmacy", "chemist", "drugstore", "medical shop", "medicine", "tablet", "మందుల షాపు", "दवा", "மருந்தகம்")),
    ("Restaurants", ("restaurant", "food", "hungry", "eat", "dinner", "lunch", "breakfast", "cafe", "canteen", "meal", "రెస్టారెంట్", "భోజనం", "रेस्टोरेंट", "खाना", "உணவகம்")),
    ("Bus Stations", ("bus stand", "bus stop", "bus station", "bus", "బస్ స్టాండ్", "बस स्टैंड", "பேருந்து நிலையம்")),
    ("Railway Stations", ("railway station", "train station", "metro station", "train", "రైల్వే స్టేషన్", "रेलवे स्टेशन", "ரயில் நிலையம்")),
    ("Airports", ("airport", "terminal", "flight", "విమానాశ్రయం", "हवाई अड्डा", "விமான நிலையம்")),
    ("Banks and ATMs", ("atm", "bank", "cash", "withdraw", "money", "బ్యాంక్", "बैंक", "வங்கி")),
    ("Shopping Malls", ("mall", "shopping", "supermarket", "market")),
    ("Libraries", ("library", "గ్రంథాలయం", "पुस्तकालय", "நூலகம்")),
    ("Hotels", ("hotel", "lodge", "stay")),
    ("Religious Buildings", ("temple", "church", "mosque", "గుడి", "मंदिर", "கோவில்")),
    ("Colleges and Universities", ("university", "college", "campus")),
    ("Schools", ("school",)),
)

_INDOOR_KEYWORDS = (
    "classroom", "class room", "room", "lab", "laboratory", "seminar hall",
    "faculty", "cabin", "office", "reception", "desk", "department",
    "auditorium", "ward", "exit", "entrance", "gate", "stairs", "staircase",
    "lift", "elevator", "restroom", "washroom", "toilet", "floor",
)

_COORD_RE = re.compile(r"^\s*(-?\d{1,2}(?:\.\d+)?)\s*[, ]\s*(-?\d{1,3}(?:\.\d+)?)\s*$")
_ROOM_NUM_RE = re.compile(r"\b(?:room|classroom|lab|hall|ward)?\s*([a-z]?\d{3,4}[a-z]?)\b", re.IGNORECASE)


def parse_voice_intent(raw_query: str, lang: str = "en") -> dict[str, Any]:
    """Parse natural-language voice/text destination queries without hardcoded venue names."""
    original = (raw_query or "").strip()
    lowered = re.sub(r"\s+", " ", original.lower()).strip(" .?!,")
    base_lang = (lang or "en").split("-")[0].lower()

    # Detect accessibility & routing preferences
    avoid_stairs = any(p in lowered for p in ("avoid stairs", "avoiding stairs", "no stairs", "without stairs", "step-free", "step free"))
    prefer_lift = any(p in lowered for p in ("lift", "elevator", "ramp", "wheelchair", "accessible"))
    prefer_shortest = any(p in lowered for p in ("shortest", "fastest", "quickest"))
    prefer_simplest = any(p in lowered for p in ("simplest", "easiest", "simple route", "calm route"))
    accessible_only = avoid_stairs or prefer_lift

    # Check direct "lat, lon" coordinate input first
    m_coord = _COORD_RE.match(original)
    if m_coord:
        lat_v, lon_v = float(m_coord.group(1)), float(m_coord.group(2))
        if -90.0 <= lat_v <= 90.0 and -180.0 <= lon_v <= 180.0:
            return {
                "original_query": original,
                "search_query": f"{lat_v:.6f}, {lon_v:.6f}",
                "intent_type": "coordinates",
                "category": "",
                "coordinates": {"lat": lat_v, "lon": lon_v},
                "is_nearby_request": False,
                "preferences": {
                    "accessible_only": accessible_only,
                    "avoid_stairs": avoid_stairs,
                    "prefer_shortest": prefer_shortest,
                    "prefer_simplest": prefer_simplest,
                },
                "lang": base_lang,
                "needs_confirmation": True,
            }

    # Strip conversational filler prefixes
    cleaned = lowered
    fillers = list(_LEADING_FILLERS.get(base_lang, ())) + list(_LEADING_FILLERS["en"])
    for prefix in sorted(fillers, key=len, reverse=True):
        if cleaned.startswith(prefix + " "):
            cleaned = cleaned[len(prefix) :].strip()
            break
    cleaned = re.sub(r"\b(nearby|near me|around here|closest|nearest)\b", "", cleaned).strip(" ,.")
    cleaned = re.sub(r"\s+", " ", cleaned) or lowered

    is_nearby = any(k in lowered for k in (
        "nearest", "nearby", "near me", "closest", "around here", "i need", "need a", "looking for",
        "సమీపంలోని", "नज़दीकी", "அருகிலுள்ள",
    ))

    # Match outdoor category if requested
    matched_cat = ""
    for cat_name, keywords in _OUTDOOR_CATEGORY_MAP:
        if any(kw in lowered for kw in keywords):
            matched_cat = cat_name
            break

    # Detect indoor-room phrasing (e.g. "classroom 8302", "reception desk", "nearest exit")
    room_num_match = _ROOM_NUM_RE.search(cleaned)
    looks_indoor = any(kw in lowered for kw in _INDOOR_KEYWORDS) or bool(room_num_match)

    if looks_indoor and (not matched_cat or room_num_match):
        intent_type = "indoor_room"
    elif matched_cat and is_nearby:
        intent_type = "nearby_category"
    elif matched_cat:
        intent_type = "outdoor_category"
    else:
        intent_type = "general_place"

    clarification = ""
    if len(cleaned) < 3 and not matched_cat and not room_num_match:
        clarification = "Could you say the place, category (e.g., hospital, food, pharmacy), or room number you want to go to?"
    elif intent_type == "indoor_room" and not room_num_match and cleaned in ("room", "classroom", "lab", "office", "floor", "exit", "entrance"):
        clarification = f"Which {cleaned} or building do you need? Include a room number or building name for a better match."

    return {
        "original_query": original,
        "search_query": cleaned,
        "room_token": room_num_match.group(1) if room_num_match else "",
        "intent_type": intent_type,
        "category": matched_cat,
        "coordinates": None,
        "is_nearby_request": is_nearby,
        "clarification_prompt": clarification,
        "preferences": {
            "accessible_only": accessible_only,
            "avoid_stairs": avoid_stairs,
            "prefer_shortest": prefer_shortest,
            "prefer_simplest": prefer_simplest,
        },
        "lang": base_lang,
        "needs_confirmation": True,
    }


def _match_indoor_candidates(query: str, room_token: str, include_draft: bool = False) -> list[dict[str, Any]]:
    """Search registered Supabase buildings, blocks, rooms, and landmarks (respecting publication)."""
    q_low = (query or "").strip().lower()
    tok_low = (room_token or "").strip().lower()
    if not q_low and not tok_low:
        return []

    buildings = list_buildings(
        include_archived=False,
        include_demo=False,
        include_draft=include_draft,
    )
    if not buildings:
        return []

    b_by_id = {b["id"]: b for b in buildings}
    candidates: list[dict[str, Any]] = []

    # 1. Matching rooms / destinations (highest priority for specific indoor queries)
    search_terms = [t for t in dict.fromkeys([tok_low, q_low]) if t and len(t) >= 2]
    seen_rooms: set[int] = set()
    for term in search_terms:
        for rm in list_rooms(search=term):
            bid = rm.get("building_id")
            if bid not in b_by_id or rm["id"] in seen_rooms:
                continue
            seen_rooms.add(rm["id"])
            b = b_by_id[bid]
            blk = rm.get("block_name") or ""
            fl = rm.get("floor_label") or ""
            loc_str = " · ".join(p for p in (b["name"], blk, fl) if p)
            candidates.append(
                {
                    "kind": "indoor_room",
                    "score": 100 if (tok_low and tok_low in str(rm.get("code") or rm.get("name") or "").lower()) else 90,
                    "title": f"{rm['name']}" + (f" ({rm['code']})" if rm.get("code") else ""),
                    "subtitle": loc_str,
                    "building_id": bid,
                    "building_name": b["name"],
                    "building_status": b.get("status") or "active",
                    "block_id": rm.get("block_id"),
                    "block_name": blk,
                    "floor_id": rm.get("floor_id"),
                    "floor_label": fl,
                    "room_id": rm["id"],
                    "node_id": rm.get("node_id"),
                    "lat": b.get("latitude"),
                    "lon": b.get("longitude"),
                    "indoor_available": bool(rm.get("node_id") is not None and b.get("is_ready_for_navigation")),
                    "requires_outdoor_to_indoor": bool(b.get("latitude") is not None and b.get("longitude") is not None),
                    "accessibility_verified": bool(rm.get("is_accessible")),
                    "source": "CognitivePath Indoor Map",
                    "navigate_url": (
                        f"/navigation?mode=indoor&building_id={bid}&end_node_id={rm['node_id']}"
                        if rm.get("node_id")
                        else f"/navigation?mode=indoor&building_id={bid}"
                    ),
                }
            )

    # 2. Matching buildings
    for b in buildings:
        hay = " ".join(
            str(b.get(k) or "") for k in ("name", "code", "organization", "address", "city", "state", "category")
        ).lower()
        if q_low and (q_low in hay or any(w in hay for w in q_low.split() if len(w) >= 4)):
            candidates.append(
                {
                    "kind": "indoor_building",
                    "score": 82 if q_low in (b.get("name") or "").lower() else 70,
                    "title": b["name"],
                    "subtitle": ", ".join(p for p in (b.get("city"), b.get("state"), b.get("country")) if p) or b.get("address") or b.get("category") or "",
                    "building_id": b["id"],
                    "building_name": b["name"],
                    "building_status": b.get("status") or "active",
                    "block_count": b.get("block_count", 0),
                    "floor_count": b.get("floor_count", 0),
                    "lat": b.get("latitude"),
                    "lon": b.get("longitude"),
                    "indoor_available": bool(b.get("is_ready_for_navigation")),
                    "requires_outdoor_to_indoor": bool(b.get("latitude") is not None and b.get("longitude") is not None),
                    "accessibility_verified": False,
                    "source": "CognitivePath Registered Building",
                    "navigate_url": f"/navigation?mode=indoor&building_id={b['id']}",
                }
            )

    # 3. Matching registered QR/sign landmarks
    if q_low and len(q_low) >= 3:
        for lm in list_landmarks():
            bid = lm.get("building_id")
            if bid not in b_by_id:
                continue
            l_hay = f"{lm.get('name', '')} {lm.get('sign_text', '')} {lm.get('landmark_type', '')}".lower()
            if q_low in l_hay:
                b = b_by_id[bid]
                candidates.append(
                    {
                        "kind": "indoor_landmark",
                        "score": 80,
                        "title": lm["name"],
                        "subtitle": " · ".join(p for p in (b["name"], lm.get("block_name"), lm.get("floor_label")) if p),
                        "building_id": bid,
                        "building_name": b["name"],
                        "floor_id": lm.get("floor_id"),
                        "floor_label": lm.get("floor_label") or "",
                        "node_id": lm.get("node_id"),
                        "lat": b.get("latitude"),
                        "lon": b.get("longitude"),
                        "indoor_available": bool(lm.get("node_id") is not None and b.get("is_ready_for_navigation")),
                        "source": "CognitivePath Registered Landmark",
                        "navigate_url": (
                            f"/navigation?mode=indoor&building_id={bid}&end_node_id={lm['node_id']}"
                            if lm.get("node_id")
                            else f"/navigation?mode=indoor&building_id={bid}"
                        ),
                    }
                )

    candidates.sort(key=lambda x: (-x["score"], x["title"].lower()))
    return candidates[:12]


def resolve_universal_destination(
    query: str,
    lat: float | None = None,
    lon: float | None = None,
    lang: str = "en",
    include_draft: bool = False,
    limit: int = 12,
) -> dict[str, Any]:
    """Resolve any indoor or outdoor destination worldwide without requiring pre-registration."""
    intent = parse_voice_intent(query, lang=lang)
    results: list[dict[str, Any]] = []
    notes: list[str] = []

    if intent["intent_type"] == "coordinates" and intent["coordinates"]:
        c = intent["coordinates"]
        dist_m = haversine_meters(lat, lon, c["lat"], c["lon"]) if (lat is not None and lon is not None) else None
        results.append(
            {
                "kind": "coordinates",
                "score": 100,
                "title": f"Location ({c['lat']:.5f}, {c['lon']:.5f})",
                "subtitle": "Direct location coordinates destination",
                "lat": c["lat"],
                "lon": c["lon"],
                "distance_m": round(dist_m, 1) if dist_m is not None else None,
                "indoor_available": False,
                "source": "Manual Coordinates",
                "navigate_url": f"/navigation?mode=outdoor&dest_lat={c['lat']}&dest_lon={c['lon']}&dest_name={intent['search_query']}",
            }
        )
        return {"ok": True, "intent": intent, "results": results, "notes": notes}

    # Priority 1: Registered indoor destinations (respecting published vs draft admin scope)
    indoor_hits = _match_indoor_candidates(
        intent["search_query"], intent.get("room_token", ""), include_draft=include_draft
    )
    results.extend(indoor_hits)

    # Priority 2: Real-world outdoor places & addresses (works everywhere without registration)
    has_gps = lat is not None and lon is not None and -90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0
    outdoor_status = "skipped"
    try:
        if intent["intent_type"] == "nearby_category" and intent["category"] and has_gps:
            raw_near = search_nearby_places(lat=lat, lon=lon, category=intent["category"], radius_m=5000, limit=limit)
            outdoor_status = raw_near.get("external_status") or "ok"
            for it in raw_near.get("nearby_places") or []:
                ilat, ilon = it.get("lat"), it.get("lon")
                results.append(
                    {
                        "kind": "outdoor_place",
                        "score": 78,
                        "title": it.get("name") or intent["category"],
                        "subtitle": it.get("address") or it.get("category") or "",
                        "category": it.get("category") or intent["category"],
                        "lat": ilat,
                        "lon": ilon,
                        "distance_m": it.get("distance_m"),
                        "indoor_available": False,
                        "source": it.get("source") or "Map Search",
                        "navigate_url": (
                            f"/navigation?mode=outdoor&dest_lat={ilat}&dest_lon={ilon}"
                            if ilat is not None and ilon is not None
                            else "/navigation?mode=outdoor"
                        ),
                    }
                )
        elif intent["search_query"]:
            raw_dest = search_destinations_near(q=intent["search_query"], lat=lat if has_gps else None, lon=lon if has_gps else None, limit=limit)
            outdoor_status = raw_dest.get("external_status") or "ok"
            for it in raw_dest.get("results") or []:
                if it.get("is_registered"):
                    continue
                ilat, ilon = it.get("lat"), it.get("lon")
                results.append(
                    {
                        "kind": "outdoor_place",
                        "score": 65,
                        "title": it.get("name") or intent["search_query"],
                        "subtitle": it.get("address") or it.get("category") or "",
                        "category": it.get("category") or "Place",
                        "lat": ilat,
                        "lon": ilon,
                        "distance_m": it.get("distance_m"),
                        "indoor_available": False,
                        "source": it.get("source") or "Geocoder",
                        "navigate_url": (
                            f"/navigation?mode=outdoor&dest_lat={ilat}&dest_lon={ilon}"
                            if ilat is not None and ilon is not None
                            else "/navigation?mode=outdoor"
                        ),
                    }
                )
    except Exception:
        outdoor_status = "error"
        notes.append("External map search is temporarily unavailable. Registered indoor matches and manual coordinates remain available.")

    if not indoor_hits and intent["intent_type"] == "indoor_room":
        notes.append(
            "No published indoor map matched that room or facility yet. You can still navigate to the building outdoors or select a starting point manually."
        )
    if intent["intent_type"] == "nearby_category" and not has_gps:
        notes.append("Enable Location Services so nearby places can be ranked from your actual position.")

    results.sort(key=lambda r: (-r.get("score", 0), r.get("distance_m") is None, r.get("distance_m") or 0))
    return {
        "ok": True,
        "intent": intent,
        "results": results[:limit],
        "outdoor_status": outdoor_status,
        "notes": notes,
    }


def plan_combined_journey(
    building_id: int | None = None,
    target_node_id: int | None = None,
    dest_lat: float | None = None,
    dest_lon: float | None = None,
    user_lat: float | None = None,
    user_lon: float | None = None,
    accessible_only: bool = False,
    is_admin: bool = False,
) -> dict[str, Any]:
    """Plan an honest Outdoor -> Building Entrance -> Indoor transition journey."""
    from models.building import get_building

    outdoor_route = None
    indoor_plan: dict[str, Any] = {
        "available": False,
        "reason": "No registered indoor building selected.",
    }
    accessibility_note = "Step-free status cannot be confirmed without verified route data."

    bldg = get_building(building_id) if building_id else None
    # Preserve outdoor coordinates for routing even if the indoor map is not yet published
    t_lat = bldg.get("latitude") if (bldg and bldg.get("latitude") is not None) else dest_lat
    t_lon = bldg.get("longitude") if (bldg and bldg.get("longitude") is not None) else dest_lon

    indoor_bldg = bldg
    if indoor_bldg and (indoor_bldg.get("status") or "").lower() != "active" and not is_admin:
        indoor_bldg = None
        indoor_plan = {
            "available": False,
            "reason": "This building's indoor map has not been published yet. Use outdoor directions to reach the venue.",
        }

    has_user_gps = (
        user_lat is not None
        and user_lon is not None
        and -90.0 <= user_lat <= 90.0
        and -180.0 <= user_lon <= 180.0
    )
    has_target_gps = t_lat is not None and t_lon is not None

    if has_user_gps and has_target_gps:
        try:
            outdoor_route = calculate_outdoor_route(
                origin_lat=float(user_lat),
                origin_lon=float(user_lon),
                dest_lat=float(t_lat),
                dest_lon=float(t_lon),
                mode="foot",
            )
        except Exception:
            outdoor_route = {"ok": False, "error": "Outdoor pedestrian routing is temporarily unavailable."}

    if indoor_bldg:
        floors = list_floors(indoor_bldg["id"])
        val = validate_building_graph(indoor_bldg["id"])
        ready = bool(floors and val.get("healthy") and (indoor_bldg.get("status") == "active" or is_admin))
        has_step_free = int(val.get("accessible_cross_floor_edges") or 0) > 0
        if ready:
            indoor_plan = {
                "available": True,
                "building_id": indoor_bldg["id"],
                "building_name": indoor_bldg["name"],
                "target_node_id": target_node_id,
                "floor_count": len(floors),
                "has_staircase_connections": int(val.get("cross_floor_edges") or 0) > 0,
                "has_step_free_connections": has_step_free,
                "start_guidance": "Scan a registered QR marker or select your starting point manually once inside.",
            }
            if int(val.get("floor_count") or 0) > 1:
                if has_step_free:
                    accessibility_note = "Verified step-free lift/ramp connections exist between floors."
                else:
                    accessibility_note = (
                        "Staircase-only connections are configured between floors. "
                        "Do not treat multi-floor routes here as step-free accessible."
                    )
            else:
                accessibility_note = "Single-floor indoor map available; verify entrance accessibility on site."
        else:
            indoor_plan = {
                "available": False,
                "building_id": indoor_bldg["id"],
                "building_name": indoor_bldg["name"],
                "reason": "Indoor floor map or connected navigation graph is incomplete. Outdoor guidance is available to the building coordinates.",
                "warnings": val.get("warnings") or [],
            }

    if outdoor_route and outdoor_route.get("ok") and indoor_plan.get("available"):
        transition_state = "outdoor_and_indoor_ready"
    elif outdoor_route and outdoor_route.get("ok"):
        transition_state = "outdoor_only_indoor_unavailable" if bldg else "outdoor_only"
    elif indoor_plan.get("available"):
        transition_state = "indoor_only_no_gps"
    else:
        transition_state = "unavailable"

    return {
        "ok": True,
        "transition_state": transition_state,
        "outdoor_route": outdoor_route,
        "indoor_plan": indoor_plan,
        "accessibility_verified": bool(indoor_plan.get("has_step_free_connections")),
        "accessibility_note": accessibility_note,
        "requested_accessible_only": bool(accessible_only),
    }
