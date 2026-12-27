import math
from models.building import list_buildings


def haversine_meters(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Return great-circle distance in meters between two WGS84 coordinates."""
    r = 6371000.0
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2.0) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2.0) ** 2
    c = 2.0 * math.atan2(math.sqrt(a), math.sqrt(1.0 - a))
    return round(r * c, 1)


def evaluate_outdoor_position(
    latitude: float,
    longitude: float,
    accuracy_m: float | None = None,
    limit: int = 10,
    include_demo: bool = False,
) -> dict:
    """
    Evaluate approximate outdoor GPS position against active genuine configured buildings.
    Excludes seeded sample/demo buildings from public nearby lists by default.
    NEVER fabricates or claims exact indoor room/floor identification from GPS.
    """
    buildings = list_buildings(include_archived=False, include_demo=include_demo)
    nearby = []
    matched_building = None

    for b in buildings:
        if b.get("latitude") is None or b.get("longitude") is None:
            continue
        dist = haversine_meters(latitude, longitude, float(b["latitude"]), float(b["longitude"]))
        radius = float(b.get("outdoor_radius_m") or 150.0)
        entry = {
            "building_id": b["id"],
            "name": b["name"],
            "code": b["code"],
            "organization": b.get("organization") or "",
            "address": b.get("address") or "",
            "city": b.get("city") or "",
            "state": b.get("state") or "",
            "country": b.get("country") or "",
            "category": b["category"],
            "floor_count": b.get("floor_count", 0),
            "room_count": b.get("room_count", 0),
            "landmark_count": b.get("landmark_count", 0),
            "distance_m": dist,
            "within_campus_radius": dist <= radius,
            "radius_m": radius,
            "is_demo": bool(b["is_demo"]),
        }
        nearby.append(entry)
        if dist <= radius:
            if matched_building is None or dist < matched_building["distance_m"]:
                matched_building = entry

    nearby.sort(key=lambda item: item["distance_m"])

    return {
        "outdoor_source": "GPS Detected",
        "latitude": round(float(latitude), 6),
        "longitude": round(float(longitude), 6),
        "accuracy_m": round(float(accuracy_m), 1) if accuracy_m is not None else None,
        "matched_building": matched_building,
        "nearby_buildings": nearby[: max(1, min(limit, 50))],
        "indoor_identified": False,
        "indoor_source": "Indoor Location Unavailable",
        "indoor_message": "Indoor location not identified. Please select your starting location manually.",
        "note": (
            "Browser GPS provides approximate outdoor coordinates only and cannot reliably "
            "identify your indoor room, corridor, or floor. Use Camera Landmark Recognition "
            "or select Building → Floor → Starting Location manually."
        ),
    }
