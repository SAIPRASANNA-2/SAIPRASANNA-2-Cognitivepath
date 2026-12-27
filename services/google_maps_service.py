"""
CognitivePath Google Maps Platform Service (Server-Side Proxy).

Uses environment variables ONLY — never hardcodes, logs, or returns API keys:
  - GOOGLE_MAPS_API_KEY   : Browser-restricted Maps JavaScript API key
  - GOOGLE_PLACES_API_KEY : Server-side key for Places API (New), Geocoding API, and Routes API
  - GOOGLE_ROUTES_API_KEY : Optional override for Routes API (defaults to GOOGLE_PLACES_API_KEY)

When keys are not configured or Google APIs fail (quota/billing/network/auth),
every method returns a clean failure tuple so geo_service.py falls back to
OpenStreetMap / Photon / Nominatim / Wikidata without mixing duplicate sources.
"""

import logging
import math
import os
import re

import requests

logger = logging.getLogger("cognitivepath.google_maps")

PLACES_NEARBY_URL = "https://places.googleapis.com/v1/places:searchNearby"
PLACES_TEXT_URL = "https://places.googleapis.com/v1/places:searchText"
GEOCODE_URL = "https://maps.googleapis.com/maps/api/geocode/json"
ROUTES_URL = "https://routes.googleapis.com/directions/v2:computeRoutes"
REQUEST_TIMEOUT = (4.0, 10.0)

# Official Google Places API (New) Table A place types per CognitivePath category
GOOGLE_CATEGORY_TYPES = {
    "Banks": ["bank"],
    "ATMs": ["atm"],
    "Banks and ATMs": ["bank", "atm"],
    "Colleges and Universities": ["university"],
    "Schools": ["school"],
    "Hospitals and Clinics": ["hospital", "doctor"],
    "Pharmacies": ["pharmacy", "drugstore"],
    "Restaurants": ["restaurant", "cafe"],
    "Hotels": ["hotel", "lodging"],
    "Railway Stations": ["train_station"],
    "Bus Stations": ["bus_station"],
    "Bus Terminals": ["bus_station"],
    "Shopping Malls": ["shopping_mall"],
    "Airports": ["airport"],
    "Libraries": ["library"],
    "Museums": ["museum"],
    "Government Offices": ["city_hall", "courthouse", "local_government_office"],
    "Public Buildings": ["post_office", "police", "community_center", "city_hall"],
    "Convention Centres": ["convention_center", "event_venue"],
    "Stadiums": ["stadium"],
    "Entertainment Centres": ["movie_theater", "performing_arts_theater"],
    "All": [
        "bank", "atm", "hospital", "pharmacy", "university",
        "restaurant", "train_station", "bus_station", "library",
    ],
}

_FIELD_MASK_PLACES = (
    "places.id,places.displayName,places.formattedAddress,places.location,"
    "places.primaryType,places.primaryTypeDisplayName,places.types,places.addressComponents"
)


def _maps_js_key() -> str:
    return os.environ.get("GOOGLE_MAPS_API_KEY", "").strip()


def _places_key() -> str:
    return os.environ.get("GOOGLE_PLACES_API_KEY", "").strip()


def _routes_key() -> str:
    return (os.environ.get("GOOGLE_ROUTES_API_KEY", "") or _places_key()).strip()


def _external_enabled() -> bool:
    return os.environ.get("COGNITIVEPATH_ENABLE_EXTERNAL_GEO", "1") != "0"


def is_maps_js_configured() -> bool:
    return bool(_maps_js_key())


def is_places_configured() -> bool:
    return bool(_places_key()) and _external_enabled()


def is_routes_configured() -> bool:
    return bool(_routes_key()) and _external_enabled()


def get_provider_status() -> dict:
    """Public capability flags ONLY — never returns any key or secret material."""
    return {
        "google_maps_js_configured": is_maps_js_configured(),
        "google_places_configured": bool(_places_key()),
        "google_routes_configured": bool(_routes_key()),
        "fallback_provider": "OpenStreetMap (Overpass / Photon / Nominatim / Wikidata) + Leaflet",
    }


def _sanitize_err(text: str, secret: str) -> str:
    """Guarantee an API key never leaks into logs even if echoed in an upstream exception."""
    msg = str(text or "")
    if secret:
        msg = msg.replace(secret, "[REDACTED]")
    return re.sub(r"key=[^&\s\"']+", "key=[REDACTED]", msg)


def _haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = math.radians(lat2 - lat1), math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def _parse_google_address_components(components: list[dict]) -> dict:
    """Map Google addressComponents (new Places or Geocoding format) into hierarchy fields."""
    out = {
        "street": "",
        "suburb": "",
        "village": "",
        "town_or_city": "",
        "subdistrict": "",
        "district": "",
        "state": "",
        "country": "",
        "country_code": "",
        "postcode": "",
    }
    street_num = ""
    route = ""
    for comp in components or []:
        if not isinstance(comp, dict):
            continue
        types = comp.get("types") or []
        long_t = (comp.get("longText") or comp.get("long_name") or "").strip()
        short_t = (comp.get("shortText") or comp.get("short_name") or "").strip()
        if "street_number" in types:
            street_num = long_t
        elif "route" in types:
            route = long_t
        elif "sublocality_level_1" in types or "sublocality" in types or "neighborhood" in types:
            out["suburb"] = out["suburb"] or long_t
        elif "locality" in types:
            out["town_or_city"] = out["town_or_city"] or long_t
        elif "administrative_area_level_3" in types:
            out["subdistrict"] = out["subdistrict"] or long_t
        elif "administrative_area_level_2" in types:
            out["district"] = out["district"] or long_t
        elif "administrative_area_level_1" in types:
            out["state"] = out["state"] or long_t
        elif "country" in types:
            out["country"] = out["country"] or long_t
            out["country_code"] = (short_t or "").lower()
        elif "postal_code" in types:
            out["postcode"] = out["postcode"] or long_t
    out["street"] = " ".join(p for p in (street_num, route) if p).strip()
    return out


def _normalize_place(place: dict, ref_lat: float | None, ref_lon: float | None, requested_category: str) -> dict | None:
    if not isinstance(place, dict):
        return None
    loc = place.get("location") or {}
    plat = loc.get("latitude")
    plon = loc.get("longitude")
    if plat is None or plon is None:
        return None
    plat_f, plon_f = float(plat), float(plon)
    name = ((place.get("displayName") or {}).get("text") or "").strip()
    if not name:
        return None

    dkm = _haversine_km(ref_lat, ref_lon, plat_f, plon_f) if (ref_lat is not None and ref_lon is not None) else None
    types = [str(t).lower() for t in (place.get("types") or [])]
    primary_type = (place.get("primaryType") or "").lower()
    primary_label = ((place.get("primaryTypeDisplayName") or {}).get("text") or "").strip()
    is_atm = primary_type == "atm" or ("atm" in types and "bank" not in types)
    has_atm = "atm" in types or is_atm

    if not primary_label:
        if is_atm:
            primary_label = "ATM"
        elif "bank" in types and has_atm:
            primary_label = "Bank (with ATM)"
        elif primary_type:
            primary_label = primary_type.replace("_", " ").title()
        else:
            primary_label = requested_category or "Place"

    comp = _parse_google_address_components(place.get("addressComponents") or [])
    addr = (place.get("formattedAddress") or "").strip()
    return {
        "external_id": f"gplaces:{place.get('id', '')}",
        "name": name,
        "aliases": [],
        "category": requested_category if (requested_category and requested_category != "All") else primary_label,
        "osm_type": primary_label,
        "is_atm": is_atm,
        "has_atm": has_atm,
        "address": addr,
        "address_available": bool(addr),
        "address_note": "",
        "city": comp["town_or_city"] or comp["suburb"],
        "subdistrict": comp["subdistrict"],
        "district": comp["district"] or comp["subdistrict"],
        "district_is_county_fallback": bool(not comp["district"] and comp["subdistrict"]),
        "state": comp["state"],
        "postcode": comp["postcode"],
        "country": comp["country"],
        "lat": round(plat_f, 6),
        "lon": round(plon_f, 6),
        "distance_km": round(dkm, 2) if dkm is not None else None,
        "distance_m": round(dkm * 1000.0, 1) if dkm is not None else None,
        "is_registered": False,
        "indoor_navigation_available": False,
        "badge_status": "Building discovered",
        "source": "Google Places",
    }


def search_nearby_places(lat: float, lon: float, category: str = "Hospitals and Clinics", radius_m: int = 5000, limit: int = 20) -> tuple[list[dict], str, str]:
    """
    Google Places API (New) Nearby Search.
    Returns (places, status, safe_message) where status is one of:
      "ok", "unconfigured", "rate_limited", "auth_error", "unavailable"
    """
    api_key = _places_key()
    if not api_key or not _external_enabled():
        return [], "unconfigured", ""

    included_types = GOOGLE_CATEGORY_TYPES.get(category)
    if not included_types:
        return [], "unconfigured", ""

    radius_val = float(max(100, min(int(radius_m or 5000), 50000)))
    body = {
        "includedTypes": included_types,
        "maxResultCount": max(1, min(int(limit or 20), 20)),
        "rankPreference": "DISTANCE",
        "locationRestriction": {
            "circle": {
                "center": {"latitude": float(lat), "longitude": float(lon)},
                "radius": radius_val,
            }
        },
        "languageCode": "en",
    }
    headers = {
        "Content-Type": "application/json",
        "X-Goog-Api-Key": api_key,
        "X-Goog-FieldMask": _FIELD_MASK_PLACES,
    }
    try:
        r = requests.post(PLACES_NEARBY_URL, json=body, headers=headers, timeout=REQUEST_TIMEOUT)
        if r.status_code == 429:
            logger.warning("Google Places Nearby HTTP 429 (quota/rate limit)")
            return [], "rate_limited", "Google Places quota temporarily reached."
        if r.status_code in (401, 403):
            logger.warning("Google Places Nearby HTTP %d (check API key, billing & API restrictions)", r.status_code)
            return [], "auth_error", "Google Places API key or billing configuration rejected the request."
        if not r.ok:
            logger.warning("Google Places Nearby HTTP %d", r.status_code)
            return [], "unavailable", "Google Places is temporarily unavailable."

        raw = r.json() if isinstance(r.json(), dict) else {}
        out = []
        seen = set()
        for pl in raw.get("places") or []:
            norm = _normalize_place(pl, lat, lon, category)
            if not norm:
                continue
            if norm["distance_m"] is not None and norm["distance_m"] > radius_val:
                continue
            key = norm["external_id"]
            if key in seen:
                continue
            seen.add(key)
            out.append(norm)
        out.sort(key=lambda x: (x["distance_m"] if x["distance_m"] is not None else 999999.0, x["name"].lower()))
        return out, "ok", ""
    except (requests.RequestException, ValueError) as exc:
        logger.warning("Google Places Nearby error: %s", _sanitize_err(exc, api_key))
        return [], "unavailable", "Google Places is temporarily unavailable."


def search_text_places(q: str, lat: float | None = None, lon: float | None = None, limit: int = 12) -> tuple[list[dict], str, str]:
    """Google Places API (New) Text Search for manual destination autocomplete."""
    api_key = _places_key()
    if not api_key or not _external_enabled():
        return [], "unconfigured", ""
    body: dict = {
        "textQuery": q.strip(),
        "maxResultCount": max(1, min(int(limit or 12), 20)),
        "languageCode": "en",
    }
    if lat is not None and lon is not None:
        body["locationBias"] = {
            "circle": {
                "center": {"latitude": float(lat), "longitude": float(lon)},
                "radius": 25000.0,
            }
        }
    headers = {
        "Content-Type": "application/json",
        "X-Goog-Api-Key": api_key,
        "X-Goog-FieldMask": _FIELD_MASK_PLACES,
    }
    try:
        r = requests.post(PLACES_TEXT_URL, json=body, headers=headers, timeout=REQUEST_TIMEOUT)
        if r.status_code == 429:
            logger.warning("Google Places Text HTTP 429")
            return [], "rate_limited", "Google Places quota temporarily reached."
        if r.status_code in (401, 403):
            logger.warning("Google Places Text HTTP %d", r.status_code)
            return [], "auth_error", "Google Places API key or billing rejected the request."
        if not r.ok:
            logger.warning("Google Places Text HTTP %d", r.status_code)
            return [], "unavailable", "Google Places search is temporarily unavailable."
        raw = r.json() if isinstance(r.json(), dict) else {}
        out = []
        seen = set()
        for pl in raw.get("places") or []:
            norm = _normalize_place(pl, lat, lon, "")
            if not norm or norm["external_id"] in seen:
                continue
            seen.add(norm["external_id"])
            out.append({
                "id": norm["external_id"],
                "name": norm["name"],
                "category": norm["category"],
                "address": norm["address"] or norm["name"],
                "city": norm["city"],
                "state": norm["state"],
                "country": norm["country"],
                "lat": norm["lat"],
                "lon": norm["lon"],
                "distance_km": norm["distance_km"],
                "is_registered": False,
                "indoor_navigation_available": False,
                "badge_status": "Destination found (Outdoor)",
                "source": "Google Places",
            })
        return out, "ok", ""
    except (requests.RequestException, ValueError) as exc:
        logger.warning("Google Places Text error: %s", _sanitize_err(exc, api_key))
        return [], "unavailable", "Google Places search is temporarily unavailable."


def reverse_geocode(lat: float, lon: float) -> tuple[dict | None, str]:
    """Google Geocoding API reverse lookup. Never exposes or logs the API key."""
    api_key = _places_key()
    if not api_key or not _external_enabled():
        return None, "unconfigured"
    try:
        r = requests.get(
            GEOCODE_URL,
            params={"latlng": f"{lat},{lon}", "language": "en", "key": api_key},
            timeout=REQUEST_TIMEOUT,
        )
        if not r.ok:
            logger.warning("Google Geocoding HTTP %d", r.status_code)
            return None, "unavailable"
        payload = r.json() if isinstance(r.json(), dict) else {}
        st = payload.get("status") or ""
        if st == "OVER_QUERY_LIMIT":
            logger.warning("Google Geocoding OVER_QUERY_LIMIT")
            return None, "rate_limited"
        if st == "REQUEST_DENIED":
            logger.warning("Google Geocoding REQUEST_DENIED (check API key, billing & Geocoding API enablement)")
            return None, "auth_error"
        if st != "OK" or not (payload.get("results") or []):
            return None, "empty"

        first = payload["results"][0]
        comp = _parse_google_address_components(first.get("address_components") or [])
        locality = comp["town_or_city"] or comp["suburb"]
        label_name = comp["suburb"] or comp["town_or_city"] or comp["district"] or comp["state"] or f"{round(lat, 6)}, {round(lon, 6)}"
        return {
            "ok": True,
            "lat": round(float(lat), 6),
            "lon": round(float(lon), 6),
            "name": label_name,
            "street": comp["street"],
            "suburb": comp["suburb"],
            "village": "",
            "town_or_city": locality,
            "city_or_village": locality,
            "subdistrict": comp["subdistrict"],
            "district": comp["district"] or comp["subdistrict"],
            "district_note": "" if comp["district"] else ("Using sub-district level because Google did not list a separate district." if comp["subdistrict"] else ""),
            "state": comp["state"],
            "country": comp["country"],
            "country_code": comp["country_code"],
            "postcode": comp["postcode"],
            "location_type": "Locality" if locality else "Area",
            "display_name": (first.get("formatted_address") or label_name).strip(),
            "indoor_identified": False,
            "indoor_message": "Outdoor GPS alone cannot identify your exact indoor room or floor.",
            "source": "Google Geocoding (Live)",
            "external_status": "ok",
        }, "ok"
    except (requests.RequestException, ValueError) as exc:
        logger.warning("Google Geocoding error: %s", _sanitize_err(exc, api_key))
        return None, "unavailable"


def _decode_polyline(encoded: str) -> list[list[float]]:
    """Decode a Google encoded polyline string into [[lat, lon], ...] points."""
    coords = []
    idx = 0
    lat = 0
    lng = 0
    length = len(encoded or "")
    while idx < length:
        shift = 0
        result = 0
        while idx < length:
            b = ord(encoded[idx]) - 63
            idx += 1
            result |= (b & 0x1F) << shift
            shift += 5
            if b < 0x20:
                break
        lat += ~(result >> 1) if (result & 1) else (result >> 1)

        shift = 0
        result = 0
        while idx < length:
            b = ord(encoded[idx]) - 63
            idx += 1
            result |= (b & 0x1F) << shift
            shift += 5
            if b < 0x20:
                break
        lng += ~(result >> 1) if (result & 1) else (result >> 1)
        coords.append([round(lat / 1e5, 6), round(lng / 1e5, 6)])
    return coords


def compute_route(start_lat: float, start_lon: float, end_lat: float, end_lon: float, dest_name: str, profile: str = "driving") -> tuple[dict | None, str]:
    """Google Routes API (v2) outdoor route calculation."""
    api_key = _routes_key()
    if not api_key or not _external_enabled():
        return None, "unconfigured"
    travel_mode = "WALK" if profile == "foot" else "DRIVE"
    body = {
        "origin": {"location": {"latLng": {"latitude": float(start_lat), "longitude": float(start_lon)}}},
        "destination": {"location": {"latLng": {"latitude": float(end_lat), "longitude": float(end_lon)}}},
        "travelMode": travel_mode,
        "languageCode": "en-US",
        "units": "METRIC",
    }
    headers = {
        "Content-Type": "application/json",
        "X-Goog-Api-Key": api_key,
        "X-Goog-FieldMask": (
            "routes.duration,routes.distanceMeters,routes.polyline.encodedPolyline,"
            "routes.legs.steps.navigationInstruction,routes.legs.steps.distanceMeters,"
            "routes.legs.steps.staticDuration,routes.legs.steps.startLocation"
        ),
    }
    try:
        r = requests.post(ROUTES_URL, json=body, headers=headers, timeout=REQUEST_TIMEOUT)
        if not r.ok:
            logger.warning("Google Routes HTTP %d", r.status_code)
            return None, "unavailable" if r.status_code != 429 else "rate_limited"
        payload = r.json() if isinstance(r.json(), dict) else {}
        routes = payload.get("routes") or []
        if not routes:
            return None, "empty"
        rt = routes[0]
        encoded = ((rt.get("polyline") or {}).get("encodedPolyline") or "")
        coords = _decode_polyline(encoded)
        dur_raw = str(rt.get("duration") or "0s").rstrip("s")
        try:
            total_s = int(round(float(dur_raw)))
        except ValueError:
            total_s = 0
        steps = []
        for leg in rt.get("legs") or []:
            for st in leg.get("steps") or []:
                ni = st.get("navigationInstruction") or {}
                sl = ((st.get("startLocation") or {}).get("latLng") or {})
                s_dur = str(st.get("staticDuration") or "0s").rstrip("s")
                try:
                    sd_int = int(round(float(s_dur)))
                except ValueError:
                    sd_int = 0
                steps.append({
                    "instruction": (ni.get("instructions") or "Continue ahead.").strip(),
                    "distance_m": round(float(st.get("distanceMeters") or 0), 1),
                    "duration_s": sd_int,
                    "type": (ni.get("maneuver") or "continue").lower(),
                    "modifier": "",
                    "lat": sl.get("latitude"),
                    "lon": sl.get("longitude"),
                })
        steps.append({
            "instruction": f"You have reached {dest_name}. Once inside, use CognitivePath Indoor Map for floor and room directions.",
            "distance_m": 0.0,
            "duration_s": 0,
            "type": "arrive",
            "modifier": "",
            "lat": end_lat,
            "lon": end_lon,
        })
        return {
            "ok": True,
            "route_type": "outdoor",
            "profile": profile,
            "source": "Google Routes API",
            "distance_m": round(float(rt.get("distanceMeters") or 0), 1),
            "duration_s": total_s,
            "coordinates": coords,
            "steps": steps,
            "note": "Outdoor GPS route only. Use CognitivePath indoor floor maps, landmarks, or QR verification once inside the building.",
        }, "ok"
    except (requests.RequestException, ValueError) as exc:
        logger.warning("Google Routes error: %s", _sanitize_err(exc, api_key))
        return None, "unavailable"
