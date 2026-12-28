"""
CognitivePath Global Geographical Location & Real Building Discovery Service.

Real external sources (all free, worldwide, zero API keys leaked to frontend):
  1. Local SQLite hierarchy (countries, states, cities/towns/districts/villages)
  2. OpenStreetMap Nominatim (progressive fallback across exact, relaxed, & alt queries)
  3. OpenStreetMap Overpass API (category + fuzzy name-regex around selected coordinates)
  4. Wikidata Entity Search API (official & alternate names/aliases with verified P625 coords)

Persistent SQLite caching (geo_cache):
  - Never caches empty [] building misses for 24 hours.
  - Handles network/timeout/rate-limit errors gracefully without fabricating fake results.

STRICT HONESTY:
  - "Location available"          -> geographic location found (does NOT imply indoor maps exist)
  - "Building discovered"         -> real external building found (indoor map not yet configured)
  - "Indoor navigation available" -> registered CognitivePath building with approved floor data
"""

import hashlib
import json
import logging
import math
import os
import re
import threading
import time
from datetime import datetime, timedelta, timezone

import requests

from services.supabase_client import get_supabase_admin
from services import google_maps_service

logger = logging.getLogger("cognitivepath.geo")

NOMINATIM_SEARCH_URL = os.environ.get(
    "COGNITIVEPATH_NOMINATIM_URL", "https://nominatim.openstreetmap.org/search"
)
PHOTON_SEARCH_URL = os.environ.get(
    "COGNITIVEPATH_PHOTON_URL", "https://photon.komoot.io/api/"
)
OVERPASS_URL = os.environ.get(
    "COGNITIVEPATH_OVERPASS_URL", "https://overpass-api.de/api/interpreter"
)
OVERPASS_MIRRORS = tuple(
    dict.fromkeys(
        [
            OVERPASS_URL,
            "https://overpass-api.de/api/interpreter",
            "https://overpass.private.coffee/api/interpreter",
            "https://maps.mail.ru/osm/tools/overpass/api/interpreter",
            "https://overpass.kumi.systems/api/interpreter",
        ]
    )
)
PHOTON_REVERSE_URL = os.environ.get(
    "COGNITIVEPATH_PHOTON_REVERSE_URL", "https://photon.komoot.io/reverse"
)
WIKIDATA_API_URL = os.environ.get(
    "COGNITIVEPATH_WIKIDATA_URL", "https://www.wikidata.org/w/api.php"
)
WIKIDATA_SPARQL_URL = os.environ.get(
    "COGNITIVEPATH_WIKIDATA_SPARQL_URL", "https://query.wikidata.org/sparql"
)
WIKIDATA_NEARBY_TYPES = {
    "Colleges and Universities": ("wd:Q3918", "wd:Q38723", "wd:Q189004"),
    "Schools": ("wd:Q3914",),
    "Hospitals and Clinics": ("wd:Q16917", "wd:Q1774898"),
    "Railway Stations": ("wd:Q55488",),
    "Airports": ("wd:Q1248784",),
    "Libraries": ("wd:Q7075",),
    "Museums": ("wd:Q33506",),
    "Banks": ("wd:Q22687",),
    "Banks and ATMs": ("wd:Q22687",),
    "Hotels": ("wd:Q27686",),
    "Shopping Malls": ("wd:Q11315",),
}
USER_AGENT = "CognitivePath/1.0 (Indoor Accessibility Navigation)"
REQUEST_TIMEOUT_S = 8
LOCATION_CACHE_DAYS = 7
BUILDING_CACHE_HOURS = 24

_rate_lock = threading.Lock()
_last_nominatim_ts = 0.0
_mirror_cooldown_until: dict[str, float] = {}

CATEGORY_OSM_TAGS = {
    "Colleges and Universities": [('amenity', 'university'), ('amenity', 'college')],
    "Schools": [('amenity', 'school')],
    "Hospitals and Clinics": [('amenity', 'hospital'), ('amenity', 'clinic'), ('healthcare', 'hospital'), ('healthcare', 'clinic')],
    "Shopping Malls": [('shop', 'mall')],
    "Airports": [('aeroway', 'aerodrome'), ('aeroway', 'terminal')],
    "Railway Stations": [('railway', 'station')],
    "Bus Terminals": [('amenity', 'bus_station')],
    "Government Offices": [('office', 'government'), ('amenity', 'townhall'), ('amenity', 'courthouse')],
    "Private Offices": [('office', 'company'), ('building', 'office')],
    "Banks": [('amenity', 'bank')],
    "ATMs": [('amenity', 'atm')],
    "Banks and ATMs": [('amenity', 'bank'), ('amenity', 'atm')],
    "Pharmacies": [('amenity', 'pharmacy'), ('shop', 'chemist')],
    "Bus Stations": [('amenity', 'bus_station')],
    "Hotels": [('tourism', 'hotel')],
    "Libraries": [('amenity', 'library')],
    "Restaurants": [('amenity', 'restaurant'), ('amenity', 'cafe')],
    "Religious Buildings": [('amenity', 'place_of_worship')],
    "Public Buildings": [('amenity', 'community_centre'), ('amenity', 'post_office'), ('amenity', 'police'), ('amenity', 'townhall')],
    "Museums": [('tourism', 'museum')],
    "Convention Centres": [('amenity', 'conference_centre'), ('amenity', 'events_venue')],
    "Industrial Buildings": [('landuse', 'industrial'), ('building', 'industrial')],
    "Apartment Complexes": [('building', 'apartments')],
    "Residential Buildings": [('building', 'residential')],
    "Stadiums": [('leisure', 'stadium')],
    "Entertainment Centres": [('amenity', 'cinema'), ('amenity', 'theatre'), ('leisure', 'amusement_arcade')],
}

OSM_TYPE_LABELS = {
    "country": "Country",
    "state": "State",
    "province": "Province",
    "region": "Region",
    "state_district": "District",
    "county": "District",
    "district": "District",
    "city": "City",
    "municipality": "City",
    "town": "Town",
    "borough": "Borough",
    "suburb": "Suburb",
    "neighbourhood": "Neighbourhood",
    "village": "Village",
    "hamlet": "Hamlet / Settlement",
    "isolated_dwelling": "Settlement",
    "locality": "Locality",
    "quarter": "Quarter",
}

_STOPWORDS = {
    "of", "the", "and", "in", "at", "for", "near", "by", "a", "an",
}

_BUILDING_KEYWORD_MAP = {
    "university": "Colleges and Universities",
    "academy": "Colleges and Universities",
    "college": "Colleges and Universities",
    "institute": "Colleges and Universities",
    "school": "Schools",
    "hospital": "Hospitals and Clinics",
    "clinic": "Hospitals and Clinics",
    "medical": "Hospitals and Clinics",
    "mall": "Shopping Malls",
    "airport": "Airports",
    "railway": "Railway Stations",
    "station": "Railway Stations",
    "bus": "Bus Terminals",
    "bank": "Banks",
    "banks": "Banks",
    "atm": "ATMs",
    "atms": "ATMs",
    "bank and atm": "Banks and ATMs",
    "banks and atms": "Banks and ATMs",
    "hotel": "Hotels",
    "library": "Libraries",
    "museum": "Museums",
    "auditorium": "Convention Centres",
    "convention": "Convention Centres",
    "stadium": "Stadiums",
    "cinema": "Entertainment Centres",
    "theatre": "Entertainment Centres",
    "office": "Private Offices",
    "government": "Government Offices",
}


def _haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = math.radians(lat2 - lat1), math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def _infer_category(text: str, fallback: str = "Other") -> str:
    low = (text or "").lower()
    for kw, cat in _BUILDING_KEYWORD_MAP.items():
        if kw in low:
            return cat
    return fallback


def _cache_key(prefix: str, payload: dict) -> str:
    raw = f"{prefix}:{json.dumps(payload, sort_keys=True, ensure_ascii=False)}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _get_cached(key: str):
    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    try:
        sb = get_supabase_admin()
        res = (
            sb.table("geo_cache")
            .select("response_json, source")
            .eq("cache_key", key)
            .gt("expires_at", now_iso)
            .limit(1)
            .execute()
        )
        if not res.data:
            return None, None
        row = res.data[0]
        return json.loads(row["response_json"]), row["source"]
    except Exception:
        return None, None


def _get_cached_stale(key: str):
    """Return last saved cache payload even if expired — used only when all live providers fail."""
    try:
        sb = get_supabase_admin()
        res = (
            sb.table("geo_cache")
            .select("response_json, source")
            .eq("cache_key", key)
            .limit(1)
            .execute()
        )
        if not res.data:
            return None, None
        row = res.data[0]
        return json.loads(row["response_json"]), row["source"]
    except Exception:
        return None, None


def _set_cached(key: str, query_type: str, data, source: str, ttl_hours: int) -> None:
    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    expires = (datetime.now(timezone.utc) + timedelta(hours=ttl_hours)).strftime("%Y-%m-%d %H:%M:%S")
    try:
        sb = get_supabase_admin()
        sb.table("geo_cache").upsert(
            {
                "cache_key": key,
                "query_type": query_type,
                "response_json": json.dumps(data, ensure_ascii=False),
                "source": source,
                "created_at": now_iso,
                "expires_at": expires,
            },
            on_conflict="cache_key",
        ).execute()
    except Exception:
        pass


def _polite_wait() -> None:
    global _last_nominatim_ts
    with _rate_lock:
        elapsed = time.monotonic() - _last_nominatim_ts
        if elapsed < 1.05:
            time.sleep(1.05 - elapsed)
        _last_nominatim_ts = time.monotonic()


def _external_enabled() -> bool:
    return os.environ.get("COGNITIVEPATH_ENABLE_EXTERNAL_GEO", "1") != "0"


def _country_iso(country_name: str) -> str:
    if not country_name:
        return ""
    try:
        sb = get_supabase_admin()
        rows = (
            sb.table("countries")
            .select("iso_code")
            .ilike("name", country_name.strip())
            .limit(1)
            .execute()
            .data
        )
        return (rows[0].get("iso_code") or "").lower() if rows else ""
    except Exception:
        return ""


def _local_location_matches(q: str, country: str = "", state: str = "", location_type: str = "") -> list[dict]:
    """Query Supabase countries, states, and cities/towns/villages/districts."""
    ql = q.strip().lower()
    results = []
    try:
        sb = get_supabase_admin()
    except Exception:
        return results

    if not location_type or location_type.lower() == "country":
        if not country and not state:
            try:
                rows = sb.table("countries").select("name, iso_code").ilike("name", f"%{ql}%").order("name").limit(10).execute().data or []
            except Exception:
                rows = []
            for r in rows:
                results.append(
                    {
                        "id": f"local:country:{r['name']}",
                        "name": r["name"],
                        "location_type": "Country",
                        "district": "",
                        "state": "",
                        "country": r["name"],
                        "country_code": (r.get("iso_code") or "").lower(),
                        "display_name": r["name"],
                        "lat": None,
                        "lon": None,
                        "status_label": "Location available",
                        "indoor_navigation_available": False,
                        "source": "Supabase Database",
                    }
                )

    if not location_type or location_type.lower() in ("state", "union territory", "province", "region"):
        try:
            raw_states = sb.table("states").select("name, region_type, countries(name, iso_code)").ilike("name", f"%{ql}%").order("name").limit(30).execute().data or []
        except Exception:
            raw_states = []
        for r in raw_states:
            cinfo = r.get("countries") or {}
            cname = cinfo.get("name") or ""
            if country and cname.lower() != country.lower():
                continue
            results.append(
                {
                    "id": f"local:state:{cname}:{r['name']}",
                    "name": r["name"],
                    "location_type": r.get("region_type") or "State",
                    "district": "",
                    "state": r["name"],
                    "country": cname,
                    "country_code": (cinfo.get("iso_code") or "").lower(),
                    "display_name": f"{r['name']}, {cname}",
                    "lat": None,
                    "lon": None,
                    "status_label": "Location available",
                    "indoor_navigation_available": False,
                    "source": "Supabase Database",
                }
            )
            if len([x for x in results if x["id"].startswith("local:state:")]) >= 15:
                break

    try:
        raw_cities = (
            sb.table("cities")
            .select("name, district, location_type, latitude, longitude, states(name), countries(name, iso_code)")
            .order("name")
            .limit(500)
            .execute()
            .data
            or []
        )
    except Exception:
        raw_cities = []
    matched_cities = 0
    for r in raw_cities:
        cname_raw = r.get("name") or ""
        dist_raw = r.get("district") or ""
        if ql not in cname_raw.lower() and ql not in dist_raw.lower():
            continue
        cinfo = r.get("countries") or {}
        sinfo = r.get("states") or {}
        country_name = cinfo.get("name") or ""
        state_name = sinfo.get("name") or "" if isinstance(sinfo, dict) else ""
        if country and country_name.lower() != country.lower():
            continue
        if state and state_name.lower() != state.lower():
            continue
        if location_type and location_type.lower() not in ("country", "state", "union territory", "province", "region"):
            if (r.get("location_type") or "").lower() != location_type.lower():
                continue
        parent = ", ".join(p for p in (dist_raw, state_name, country_name) if p and p.lower() != cname_raw.lower())
        results.append(
            {
                "id": f"local:city:{country_name}:{state_name}:{cname_raw}",
                "name": cname_raw,
                "location_type": r.get("location_type") or "City",
                "district": dist_raw,
                "state": state_name,
                "country": country_name,
                "country_code": (cinfo.get("iso_code") or "").lower(),
                "display_name": f"{cname_raw}, {parent}" if parent else cname_raw,
                "lat": r.get("latitude"),
                "lon": r.get("longitude"),
                "status_label": "Location available",
                "indoor_navigation_available": False,
                "source": "Supabase Database",
            }
        )
        matched_cities += 1
        if matched_cities >= 25:
            break
    return results


def _normalize_nominatim_item(item: dict) -> dict:
    addr = item.get("address") or {}
    addr_type = (item.get("addresstype") or item.get("type") or "").lower()
    loc_type = OSM_TYPE_LABELS.get(addr_type, addr_type.replace("_", " ").title() if addr_type else "Place")

    name = (
        item.get("name")
        or addr.get(addr_type)
        or addr.get("village")
        or addr.get("town")
        or addr.get("city")
        or addr.get("county")
        or addr.get("state")
        or addr.get("country")
        or (item.get("display_name") or "").split(",")[0]
    ).strip()

    district = (addr.get("state_district") or addr.get("county") or addr.get("district") or "").strip()
    state = (addr.get("state") or addr.get("region") or addr.get("province") or "").strip()
    country = (addr.get("country") or "").strip()
    cc = (addr.get("country_code") or "").lower()

    parent_parts = [p for p in (district, state, country) if p and p.lower() != name.lower()]
    display = f"{name}, {', '.join(parent_parts)}" if parent_parts else (item.get("display_name") or name)

    try:
        lat = round(float(item["lat"]), 6)
        lon = round(float(item["lon"]), 6)
    except (KeyError, TypeError, ValueError):
        lat, lon = None, None

    return {
        "id": f"osm:{item.get('osm_type', 'n')}:{item.get('osm_id', '')}",
        "name": name,
        "location_type": loc_type,
        "district": district,
        "state": state,
        "country": country,
        "country_code": cc,
        "display_name": display,
        "lat": lat,
        "lon": lon,
        "status_label": "Location available",
        "indoor_navigation_available": False,
        "source": "OpenStreetMap Nominatim",
    }


def _dedupe_locations(items: list[dict]) -> list[dict]:
    seen = set()
    out = []
    for it in items:
        key = (
            (it.get("name") or "").lower().strip(),
            (it.get("location_type") or "").lower().strip(),
            (it.get("state") or "").lower().strip(),
            (it.get("country") or "").lower().strip(),
        )
        if key in seen:
            continue
        seen.add(key)
        out.append(it)
    return out


def _resolve_bias_coords(country: str = "", state: str = "", district: str = ""):
    """Resolve approximate bias coordinates: district (Supabase -> cached Nominatim) BEFORE state average."""
    try:
        sb = get_supabase_admin()
    except Exception:
        sb = None

    # 1. Exact district match in Supabase
    if district and sb is not None:
        try:
            dl = district.strip().lower()
            rows = sb.table("cities").select("name, district, latitude, longitude").not_.is_("latitude", "null").execute().data or []
            for r in rows:
                if (r.get("name") or "").lower() == dl or (r.get("district") or "").lower() == dl:
                    return float(r["latitude"]), float(r["longitude"])
        except Exception:
            pass

    # 2. Geocode the SPECIFIC district
    if district:
        scope = ", ".join(p for p in (district, state, country) if p)
        ckey = _cache_key("bias_coords", {"s": scope.lower()})
        cached, _ = _get_cached(ckey)
        if cached and cached.get("lat") is not None:
            return float(cached["lat"]), float(cached["lon"])
        if _external_enabled():
            try:
                _polite_wait()
                resp = requests.get(
                    NOMINATIM_SEARCH_URL,
                    params={"q": scope, "format": "jsonv2", "limit": 1, "accept-language": "en"},
                    headers={"User-Agent": USER_AGENT},
                    timeout=REQUEST_TIMEOUT_S,
                )
                if resp.ok and isinstance(resp.json(), list) and resp.json():
                    item = resp.json()[0]
                    lat, lon = float(item["lat"]), float(item["lon"])
                    _set_cached(ckey, "bias_coords", {"lat": lat, "lon": lon}, "Nominatim", LOCATION_CACHE_DAYS * 24)
                    return lat, lon
            except (requests.RequestException, ValueError, KeyError):
                pass

    # 3. Only when no district coordinates were resolved, fall back to state average
    if state and sb is not None:
        try:
            sl = state.strip().lower()
            rows = sb.table("cities").select("latitude, longitude, states(name)").not_.is_("latitude", "null").execute().data or []
            pts = [
                (float(r["latitude"]), float(r["longitude"]))
                for r in rows
                if isinstance(r.get("states"), dict) and (r["states"].get("name") or "").lower() == sl and r.get("longitude") is not None
            ]
            if pts:
                return sum(p[0] for p in pts) / len(pts), sum(p[1] for p in pts) / len(pts)
        except Exception:
            pass

    return None, None


def _normalize_photon_feature(feat: dict) -> dict:
    props = feat.get("properties") or {}
    coords = (feat.get("geometry") or {}).get("coordinates") or [None, None]
    lon = round(float(coords[0]), 6) if len(coords) >= 2 and coords[0] is not None else None
    lat = round(float(coords[1]), 6) if len(coords) >= 2 and coords[1] is not None else None

    osm_key = (props.get("osm_key") or "").lower()
    osm_val = (props.get("osm_value") or "").lower()
    if osm_key == "boundary" and osm_val == "administrative":
        loc_type = "District" if not props.get("city") else "Region"
    else:
        loc_type = OSM_TYPE_LABELS.get(osm_val, osm_val.replace("_", " ").title() if osm_val else "Place")

    name = (props.get("name") or "").strip()
    district = (props.get("county") or props.get("district") or "").strip()
    state = (props.get("state") or "").strip()
    country = (props.get("country") or "").strip()
    cc = (props.get("countrycode") or "").lower()
    parent_parts = [p for p in (district, state, country) if p and p.lower() != name.lower()]
    display = f"{name}, {', '.join(parent_parts)}" if parent_parts else name

    return {
        "id": f"photon:{props.get('osm_type', 'n')}:{props.get('osm_id', '')}",
        "name": name,
        "location_type": loc_type,
        "district": district,
        "state": state,
        "country": country,
        "country_code": cc,
        "display_name": display,
        "lat": lat,
        "lon": lon,
        "status_label": "Location available",
        "indoor_navigation_available": False,
        "source": "OpenStreetMap Photon",
    }


def _photon_prefix_search(
    q: str,
    country: str = "",
    state: str = "",
    district: str = "",
    location_type: str = "",
    limit: int = 20,
) -> tuple[list[dict], str, str]:
    """Prefix-capable OpenStreetMap autocomplete via Komoot Photon (handles 'Viru' -> Virudhunagar, 'Krish' -> Krishnankoil)."""
    bias_lat, bias_lon = _resolve_bias_coords(country=country, state=state, district=district)
    lt_low = (location_type or "").lower()
    if lt_low == "district":
        osm_tag = "boundary"
    elif lt_low in ("city", "town", "village", "suburb", "hamlet", "settlement"):
        osm_tag = "place"
    else:
        osm_tag = "place"

    params = {"q": q, "limit": max(limit, 30), "lang": "en", "osm_tag": osm_tag}
    if bias_lat is not None and bias_lon is not None:
        params["lat"] = bias_lat
        params["lon"] = bias_lon
        params["location_bias_scale"] = 0.8

    ckey = _cache_key(
        "photon_loc_v2",
        {"q": q.lower(), "c": country.lower(), "s": state.lower(), "d": district.lower(), "t": lt_low},
    )
    cached, cached_src = _get_cached(ckey)
    if cached:
        return cached, "cached", cached_src or "OpenStreetMap Photon (Cached)"

    try:
        resp = requests.get(
            PHOTON_SEARCH_URL,
            params=params,
            headers={"User-Agent": USER_AGENT},
            timeout=REQUEST_TIMEOUT_S,
        )
        if resp.status_code == 429:
            return [], "rate_limited", "Autocomplete service is temporarily rate-limited."
        if not resp.ok:
            return [], "unavailable", f"Autocomplete service returned HTTP {resp.status_code}."

        raw_json = resp.json()
        feats = (raw_json.get("features") if isinstance(raw_json, dict) else []) or []
        hits = [_normalize_photon_feature(f) for f in feats if isinstance(f, dict) and (f.get("properties") or {}).get("name")]

        # If location_type is empty and Photon returned few place matches, also check boundary (districts!)
        if not lt_low and len(hits) < 6:
            p2 = dict(params)
            p2["osm_tag"] = "boundary"
            try:
                r2 = requests.get(PHOTON_SEARCH_URL, params=p2, headers={"User-Agent": USER_AGENT}, timeout=REQUEST_TIMEOUT_S)
                if r2.ok:
                    raw2 = r2.json()
                    feats2 = (raw2.get("features") if isinstance(raw2, dict) else []) or []
                    for f in feats2:
                        if isinstance(f, dict) and (f.get("properties") or {}).get("name"):
                            hits.append(_normalize_photon_feature(f))
            except requests.RequestException:
                pass

        # Soft-filter to selected country/state when matches exist (prevents noise from other continents)
        if country:
            c_low = country.lower()
            c_matches = [h for h in hits if (h.get("country") or "").lower() == c_low]
            if c_matches:
                hits = c_matches
        if state:
            s_low = state.lower().replace(" (nct)", "")
            s_matches = [h for h in hits if s_low in (h.get("state") or "").lower() or s_low in (h.get("name") or "").lower()]
            if s_matches:
                hits = s_matches

        hits = _dedupe_locations(hits)
        if hits:
            _set_cached(ckey, "photon_location", hits, "OpenStreetMap Photon (Cached)", LOCATION_CACHE_DAYS * 24)
        return hits, "ok", ""
    except requests.RequestException:
        return [], "unavailable", "Live prefix autocomplete service is currently unreachable."


def search_global_locations(
    q: str,
    country: str = "",
    state: str = "",
    district: str = "",
    location_type: str = "",
    page: int = 1,
    limit: int = 12,
    use_external: bool = True,
) -> dict:
    """Search worldwide countries, states, UTs, districts, cities, towns, villages & settlements with prefix autocomplete."""
    q = (q or "").strip()
    if len(q) < 2:
        return {
            "ok": True,
            "query": q,
            "results": [],
            "page": page,
            "limit": limit,
            "has_more": False,
            "external_status": "idle",
            "message": "Type at least 2 characters to search worldwide districts, cities, towns, or villages.",
        }

    page = max(1, int(page or 1))
    limit = max(1, min(int(limit or 12), 40))

    local_hits = _local_location_matches(q, country=country, state=state, location_type=location_type)
    external_hits: list[dict] = []
    external_status = "disabled"
    external_source = ""
    external_note = ""

    if use_external and _external_enabled():
        # 1. Prefix autocomplete via Komoot Photon (handles "Viru" -> Virudhunagar, "Krish" -> Krishnankoil!)
        ph_hits, ph_status, ph_note = _photon_prefix_search(
            q=q, country=country, state=state, district=district, location_type=location_type, limit=24
        )
        external_status = ph_status
        if ph_hits:
            external_hits.extend(ph_hits)
            external_source = "OpenStreetMap Photon (Cached)" if ph_status == "cached" else "OpenStreetMap Photon (Live)"
        if ph_note:
            external_note = ph_note

        # 2. If Photon had <4 live hits, also query Nominatim (great for exact full names)
        if len(external_hits) < 4 and external_status != "cached":
            query_parts = [q]
            if district and district.lower() not in q.lower():
                query_parts.append(district)
            if state and state.lower() not in q.lower():
                query_parts.append(state)
            if country and country.lower() not in q.lower():
                query_parts.append(country)
            full_query = ", ".join(query_parts)
            cc = _country_iso(country)

            ckey = _cache_key("nominatim_loc", {"q": full_query.lower(), "cc": cc, "limit": 20})
            cached, cached_src = _get_cached(ckey)
            if cached:
                external_hits.extend(cached)
                if external_status in ("unavailable", "rate_limited"):
                    external_status = "cached"
                external_source = external_source or cached_src or "OpenStreetMap Nominatim (Cached)"
            else:
                try:
                    _polite_wait()
                    params = {
                        "q": full_query,
                        "format": "jsonv2",
                        "addressdetails": 1,
                        "limit": 20,
                        "accept-language": "en",
                    }
                    if cc:
                        params["countrycodes"] = cc
                    resp = requests.get(
                        NOMINATIM_SEARCH_URL,
                        params=params,
                        headers={"User-Agent": USER_AGENT},
                        timeout=REQUEST_TIMEOUT_S,
                    )
                    if resp.status_code == 429:
                        if not external_hits:
                            external_status = "rate_limited"
                            external_note = "Global geocoder is temporarily rate-limited. Showing local database matches."
                    elif resp.ok:
                        raw_items = resp.json() if isinstance(resp.json(), list) else []
                        allowed_classes = {"boundary", "place"}
                        filtered = [
                            it for it in raw_items
                            if (it.get("class") or it.get("category")) in allowed_classes or it.get("addresstype") in OSM_TYPE_LABELS
                        ]
                        source_raw = filtered if filtered else raw_items
                        nom_hits = [_normalize_nominatim_item(it) for it in source_raw]
                        if nom_hits:
                            _set_cached(ckey, "location_search", nom_hits, "OpenStreetMap Nominatim (Cached)", LOCATION_CACHE_DAYS * 24)
                            external_hits.extend(nom_hits)
                            external_source = external_source or "OpenStreetMap Nominatim (Live)"
                        if external_status not in ("ok", "cached"):
                            external_status = "ok"
                    else:
                        if not external_hits:
                            external_status = "unavailable"
                            external_note = f"External location service returned HTTP {resp.status_code}. Showing local matches."
                except requests.RequestException:
                    if not external_hits:
                        external_status = "unavailable"
                        external_note = "Live global location lookup is currently unreachable. Showing local database matches."

    if location_type:
        lt_low = location_type.lower()
        typed = [h for h in external_hits if lt_low in (h.get("location_type") or "").lower()]
        # Keep non-empty typed results; otherwise keep all matches honestly labeled with their actual type
        if typed:
            external_hits = typed

    for h in external_hits:
        if not h.get("source") and external_source:
            h["source"] = external_source

    merged = _dedupe_locations(local_hits + external_hits)
    # Prioritize prefix match, local DB, AND proximity to the selected district/state!
    ql = q.lower()
    bias_lat, bias_lon = _resolve_bias_coords(country=country, state=state, district=district) if (district or state) else (None, None)

    def _loc_rank(it):
        nlow = (it.get("name") or "").lower()
        match_tier = 0 if nlow == ql else (1 if nlow.startswith(ql) else 2)
        src_tier = 0 if it.get("source") == "Local Database" else 1
        d_km = 9999.0
        if bias_lat is not None and bias_lon is not None and it.get("lat") is not None and it.get("lon") is not None:
            d_km = round(_haversine_km(bias_lat, bias_lon, float(it["lat"]), float(it["lon"])), 1)
        # Prefer actual settlements (Village/Town/City/District) over small neighbourhoods when equidistant
        t_low = (it.get("location_type") or "").lower()
        type_tier = 0 if t_low in ("district", "city", "town", "village") else 1
        return (match_tier, src_tier, int(d_km // 25), type_tier, d_km, nlow)

    merged.sort(key=_loc_rank)

    start_idx = (page - 1) * limit
    end_idx = start_idx + limit
    return {
        "ok": True,
        "query": q,
        "results": merged[start_idx:end_idx],
        "total_found": len(merged),
        "page": page,
        "limit": limit,
        "has_more": end_idx < len(merged),
        "external_status": external_status,
        "message": external_note,
    }


def _resolve_location_coords(city: str, district: str, state: str, country: str):
    """Resolve approximate (lat, lon) for a village/town/district/city when browser didn't pass coords."""
    place = ", ".join(p for p in (city, district, state, country) if p)
    if not place:
        return None, None
    loc_res = search_global_locations(
        q=city or district,
        country=country,
        state=state,
        district=district,
        limit=3,
        use_external=True,
    )
    for item in loc_res.get("results") or []:
        if item.get("lat") is not None and item.get("lon") is not None:
            return float(item["lat"]), float(item["lon"])
    return None, None


def _build_query_variants(q: str) -> list[str]:
    """Generate clean exact, normalized & core-keyword variants for building search."""
    q_clean = re.sub(r"\s+", " ", (q or "").strip())
    if not q_clean:
        return []
    variants = [q_clean]

    # Alternate '&' <-> 'and'
    if "&" in q_clean:
        variants.append(re.sub(r"\s*&\s*", " and ", q_clean))
    elif " and " in q_clean.lower():
        variants.append(re.sub(r"\band\b", "&", q_clean, flags=re.IGNORECASE))

    # Strip punctuation
    no_punct = re.sub(r"[^A-Za-z0-9\s]", " ", q_clean)
    no_punct = re.sub(r"\s+", " ", no_punct).strip()
    if no_punct and no_punct not in variants:
        variants.append(no_punct)

    # Core meaningful prefix tokens (e.g., "Kalasalingam" from "Kalasalingam Academy of Research and Education")
    tokens = [t for t in no_punct.split() if t.lower() not in _STOPWORDS and len(t) >= 3]
    if len(tokens) >= 2:
        short_2 = " ".join(tokens[:2])
        if short_2 not in variants:
            variants.append(short_2)
    if tokens and len(tokens[0]) >= 5 and tokens[0] not in variants:
        variants.append(tokens[0])

    # Dedupe preserving order
    seen = set()
    out = []
    for v in variants:
        vl = v.lower()
        if vl not in seen:
            seen.add(vl)
            out.append(v)
    return out


def _core_search_token(q: str) -> str:
    tokens = [t for t in re.sub(r"[^A-Za-z0-9\s]", " ", q or "").split() if t.lower() not in _STOPWORDS and len(t) >= 4]
    if not tokens:
        return ""
    # Prefer the longest/most distinctive leading token (e.g., "Kalasalingam")
    return max(tokens[:2], key=len)


def _search_nominatim_buildings(
    q: str,
    city: str,
    district: str,
    state: str,
    country: str,
    category: str,
    ref_lat: float | None,
    ref_lon: float | None,
) -> tuple[list[dict], str, str]:
    """Progressive Nominatim building search: full scope -> relaxed scope -> normalized variant."""
    cc = _country_iso(country)
    variants = _build_query_variants(q)
    scopes = []
    if city or district or state or country:
        scopes.append(", ".join(p for p in (city, district, state, country) if p))
    if district or state or country:
        scopes.append(", ".join(p for p in (district, state, country) if p))
    if state or country:
        scopes.append(", ".join(p for p in (state, country) if p))
    scopes.append("")

    # Build at most 4 polite queries so user response stays fast (safe when scopes has only 1 entry!)
    scope_0 = scopes[0] if len(scopes) > 0 else ""
    scope_1 = scopes[1] if len(scopes) > 1 else ""
    attempts = []
    if variants:
        attempts.append(f"{variants[0]}, {scope_0}" if scope_0 else variants[0])
        if scope_1 and scope_1 != scope_0:
            attempts.append(f"{variants[0]}, {scope_1}")
        attempts.append(variants[0])
        if len(variants) >= 2:
            fallback_scope = scope_1 or scope_0
            attempts.append(f"{variants[-1]}, {fallback_scope}" if fallback_scope else variants[-1])

    # Dedupe attempts
    seen_a = set()
    uniq_attempts = []
    for a in attempts:
        al = a.strip().lower()
        if al and al not in seen_a:
            seen_a.add(al)
            uniq_attempts.append(a.strip())

    found = []
    status = "ok"
    err_msg = ""

    for attempt_q in uniq_attempts[:4]:
        try:
            _polite_wait()
            params = {
                "q": attempt_q,
                "format": "jsonv2",
                "addressdetails": 1,
                "limit": 12,
                "accept-language": "en",
            }
            if cc:
                params["countrycodes"] = cc
            resp = requests.get(
                NOMINATIM_SEARCH_URL,
                params=params,
                headers={"User-Agent": USER_AGENT},
                timeout=REQUEST_TIMEOUT_S,
            )
            if resp.status_code == 429:
                status = "rate_limited"
                err_msg = "Location service is temporarily busy. Please try again shortly."
                break
            if not resp.ok:
                status = "unavailable"
                err_msg = "Location service is temporarily unavailable."
                continue

            raw_items = resp.json() if isinstance(resp.json(), list) else []
            for it in raw_items:
                osm_cat = (it.get("category") or it.get("class") or "").lower()
                if osm_cat == "boundary" and (it.get("type") or "").lower() == "administrative":
                    continue
                addr = it.get("address") or {}
                bname = (it.get("name") or (it.get("display_name") or "").split(",")[0]).strip()
                if not bname:
                    continue
                blat = float(it["lat"]) if it.get("lat") is not None else None
                blon = float(it["lon"]) if it.get("lon") is not None else None
                # Skip far-away false positives when user selected a specific village/location
                dist_km = _haversine_km(ref_lat, ref_lon, blat, blon) if (ref_lat is not None and ref_lon is not None and blat is not None and blon is not None) else None
                if dist_km is not None and dist_km > 80.0:
                    continue

                detected_cat = _infer_category(f"{bname} {it.get('type', '')} {osm_cat}", fallback=category or (it.get("type") or "Building").replace("_", " ").title())
                found.append(
                    {
                        "external_id": f"osm:{it.get('osm_type', '')}:{it.get('osm_id', '')}",
                        "name": bname,
                        "aliases": [],
                        "category": detected_cat,
                        "address": it.get("display_name") or "",
                        "city": addr.get("city") or addr.get("town") or addr.get("village") or city,
                        "district": addr.get("state_district") or addr.get("county") or district,
                        "state": addr.get("state") or state,
                        "country": addr.get("country") or country,
                        "lat": round(blat, 6) if blat is not None else None,
                        "lon": round(blon, 6) if blon is not None else None,
                        "distance_km": round(dist_km, 2) if dist_km is not None else None,
                        "badge_status": "Building discovered",
                        "indoor_navigation_available": False,
                        "is_registered": False,
                        "source": "OpenStreetMap Nominatim",
                    }
                )
            if found:
                break
        except requests.RequestException:
            status = "unavailable"
            err_msg = "Location service is temporarily unavailable."

    return found, status, err_msg


_BANK_EXCLUDE_TERMS = ("blood bank", "food bank", "power bank", "river bank", "embankment", "bank road", "bank street")


def _extract_overpass_name(tags: dict, raw_cat: str) -> tuple[str, bool, bool]:
    """Return (display_name, is_atm, has_atm) without dropping real brand/operator-only ATMs."""
    is_atm = (tags.get("amenity") or "").lower() == "atm" or raw_cat == "atm"
    has_atm = is_atm or (tags.get("atm") or "").lower() == "yes"
    raw_name = (tags.get("name") or "").strip()
    op_or_brand = (tags.get("brand") or tags.get("operator") or "").strip()
    if raw_name:
        return raw_name, is_atm, has_atm
    if op_or_brand:
        if is_atm and "atm" not in op_or_brand.lower():
            return f"{op_or_brand} ATM", True, True
        return op_or_brand, is_atm, has_atm
    if is_atm:
        return "ATM", True, True
    return "", False, has_atm


def _spatial_dedupe_items(items: list[dict]) -> list[dict]:
    """Deduplicate identical places returned by multiple providers while keeping distinct nearby branches/ATMs."""
    out: list[dict] = []
    for item in items:
        raw_name_low = (item.get("name") or "").strip().lower()
        if not raw_name_low:
            continue
        i_atm = bool(item.get("is_atm")) or (item.get("osm_type") or "").lower() == "atm"
        i_ext = (item.get("external_id") or "").strip().lower()
        i_norm = re.sub(r"\s+atm$", "", raw_name_low).strip() if i_atm else raw_name_low
        ilat, ilon = item.get("lat"), item.get("lon")
        is_dup = False
        for existing in out:
            e_ext = (existing.get("external_id") or "").strip().lower()
            e_atm = bool(existing.get("is_atm")) or (existing.get("osm_type") or "").lower() == "atm"
            e_raw_low = (existing.get("name") or "").strip().lower()
            e_norm = re.sub(r"\s+atm$", "", e_raw_low).strip() if e_atm else e_raw_low
            same_osm = bool(i_ext and e_ext and i_ext.startswith("osm:") and i_ext == e_ext)
            same_place = False
            if same_osm:
                same_place = True
            elif e_atm == i_atm and e_norm == i_norm:
                if ilat is not None and ilon is not None and existing.get("lat") is not None and existing.get("lon") is not None:
                    same_place = _haversine_km(float(ilat), float(ilon), float(existing["lat"]), float(existing["lon"])) < 0.08
                else:
                    same_place = True
            if same_place:
                # Merge the best fields: prefer full street address and explicit "ATM" label for ATMs
                best_name = existing["name"]
                if i_atm and "atm" in raw_name_low and "atm" not in e_raw_low:
                    best_name = item["name"]
                if not existing.get("address_available") and item.get("address_available"):
                    existing.update(item)
                elif (not existing.get("address") or existing.get("address", "").startswith("Coordinates:")) and item.get("address") and not item["address"].startswith("Coordinates:"):
                    existing["address"] = item["address"]
                    existing["address_note"] = item.get("address_note", "")
                    if item.get("city"):
                        existing["city"] = item["city"]
                    if item.get("district"):
                        existing["district"] = item["district"]
                    if item.get("state"):
                        existing["state"] = item["state"]
                existing["name"] = best_name
                is_dup = True
                break
        if not is_dup:
            out.append(item)
    return out


def _search_overpass_buildings(
    lat: float,
    lon: float,
    radius_m: int,
    category: str,
    q: str,
    city: str,
    district: str,
    state: str,
    country: str,
) -> tuple[list[dict], str, str]:
    """Query Overpass API around (lat, lon) using name-regex (handles misspellings & untagged POIs) and/or category tags."""
    filters = []
    core = _core_search_token(q)
    if core:
        safe_core = re.escape(core)
        # Also tolerate 1-letter typo/omission in long names (e.g. KALASALINGAM vs KALASAINGAM on OSM!)
        prefix = re.escape(core[:5]) if len(core) >= 6 else safe_core
        filters.append(f'nwr(around:{radius_m},{lat},{lon})["name"~"{prefix}",i];')
        # Also match acronyms of multi-word names (e.g. "KARE" for "Kalasalingam Academy of Research and Education")
        words = [w for w in re.sub(r"[^A-Za-z0-9\s]", " ", q).split() if w.lower() not in _STOPWORDS and len(w) >= 2]
        if len(words) >= 3:
            acronym = "".join(w[0] for w in words).upper()
            if len(acronym) >= 3:
                filters.append(f'nwr(around:{radius_m},{lat},{lon})["name"~"\\\\b{re.escape(acronym)}\\\\b",i];')
    elif category and category in CATEGORY_OSM_TAGS:
        for k, v in CATEGORY_OSM_TAGS[category]:
            filters.append(f'nwr(around:{radius_m},{lat},{lon})["{k}"="{v}"];')
        # Catch real banks/ATMs mapped with atm=yes or name-only tags (e.g. "POST OFFICE / BANK/ATM")
        if category == "Banks and ATMs":
            filters.append(f'nwr(around:{radius_m},{lat},{lon})["atm"="yes"];')
            filters.append(f'nwr(around:{radius_m},{lat},{lon})["name"~"\\\\b(bank|atm)\\\\b",i];')
        elif category == "ATMs":
            filters.append(f'nwr(around:{radius_m},{lat},{lon})["atm"="yes"];')
            filters.append(f'nwr(around:{radius_m},{lat},{lon})["name"~"\\\\batm\\\\b",i];')
        elif category == "Banks":
            filters.append(f'nwr(around:{radius_m},{lat},{lon})["name"~"\\\\bbank\\\\b",i];')
        elif category == "Colleges and Universities":
            filters.append(f'nwr(around:{radius_m},{lat},{lon})["name"~"\\\\b(college|university)\\\\b",i];')
        elif category == "Libraries":
            filters.append(f'nwr(around:{radius_m},{lat},{lon})["name"~"\\\\blibrary\\\\b",i];')
        elif category == "Restaurants":
            filters.append(f'nwr(around:{radius_m},{lat},{lon})["name"~"\\\\b(restaurant|cafe|canteen|bakery)\\\\b",i];')
        elif category == "Public Buildings":
            filters.append(f'nwr(around:{radius_m},{lat},{lon})["name"~"\\\\b(post office|police|collectorate|panchayat|municipality|town hall)\\\\b",i];')
        elif category == "Convention Centres":
            filters.append(f'nwr(around:{radius_m},{lat},{lon})["name"~"\\\\b(auditorium|convention|conference)\\\\b",i];')
    else:
        for pair in (
            ('amenity', 'university'), ('amenity', 'college'), ('amenity', 'school'),
            ('amenity', 'hospital'), ('amenity', 'clinic'), ('shop', 'mall'),
            ('aeroway', 'aerodrome'), ('railway', 'station'), ('amenity', 'bus_station'),
            ('amenity', 'library'), ('tourism', 'museum'), ('amenity', 'bank'), ('amenity', 'atm'),
            ('tourism', 'hotel'), ('office', 'government'), ('leisure', 'stadium'),
        ):
            filters.append(f'nwr(around:{radius_m},{lat},{lon})["{pair[0]}"="{pair[1]}"];')

    ov_query = "[out:json][timeout:10];\n(\n  " + "\n  ".join(filters) + "\n);\nout center tags 120;"
    results = []
    last_status = "unavailable"
    last_msg = "Live map service is temporarily unavailable."
    resp = None
    now_mono = time.monotonic()
    active_mirrors = [m for m in OVERPASS_MIRRORS if _mirror_cooldown_until.get(m, 0.0) <= now_mono]
    if not active_mirrors:
        active_mirrors = list(OVERPASS_MIRRORS)
    for mirror in active_mirrors:
        for attempt in range(2):
            try:
                r_try = requests.post(
                    mirror,
                    data={"data": ov_query},
                    headers={"User-Agent": USER_AGENT},
                    timeout=(4.0, 12.0),
                )
                if r_try.status_code == 429:
                    logger.warning("Overpass HTTP 429 from %s (attempt %d)", mirror, attempt + 1)
                    if attempt == 0:
                        time.sleep(0.8)
                        continue
                    _mirror_cooldown_until[mirror] = time.monotonic() + 60.0
                    last_status = "rate_limited"
                    last_msg = "Map service is temporarily busy. Please try again shortly."
                    break
                if r_try.status_code >= 500:
                    logger.warning("Overpass HTTP %d from %s (attempt %d)", r_try.status_code, mirror, attempt + 1)
                    if attempt == 0 and r_try.status_code in (502, 503):
                        time.sleep(0.6)
                        continue
                    _mirror_cooldown_until[mirror] = time.monotonic() + 60.0
                    break
                if r_try.ok:
                    resp = r_try
                    break
                logger.warning("Overpass HTTP %d from %s", r_try.status_code, mirror)
                break
            except requests.RequestException as exc:
                logger.warning("Overpass error from %s (attempt %d): %s", mirror, attempt + 1, exc)
                if attempt == 0:
                    time.sleep(0.5)
                    continue
                _mirror_cooldown_until[mirror] = time.monotonic() + 60.0
        if resp is not None:
            break

    if resp is None:
        return [], last_status, last_msg

    try:
        elements = (resp.json() or {}).get("elements") or []
        seen_keys = set()
        for el in elements:
            tags = el.get("tags") or {}
            raw_cat = (
                tags.get("amenity")
                or tags.get("healthcare")
                or tags.get("shop")
                or tags.get("tourism")
                or tags.get("railway")
                or tags.get("aeroway")
                or tags.get("office")
                or tags.get("leisure")
                or ""
            ).lower()
            bname, is_atm, has_atm = _extract_overpass_name(tags, raw_cat)
            if not bname:
                continue
            bname_low = bname.lower()
            if category in ("Banks", "Banks and ATMs", "ATMs") and any(bad in bname_low for bad in _BANK_EXCLUDE_TERMS):
                continue
            if category == "Hospitals and Clinics" and any(bad in bname_low for bad in _HOSPITAL_EXCLUDE_TERMS):
                continue

            clat = el.get("lat") if el.get("lat") is not None else (el.get("center") or {}).get("lat")
            clon = el.get("lon") if el.get("lon") is not None else (el.get("center") or {}).get("lon")
            if clat is None or clon is None:
                continue
            clat_f, clon_f = float(clat), float(clon)
            dist_km = _haversine_km(lat, lon, clat_f, clon_f)
            if dist_km > (radius_m / 1000.0):
                continue

            dk = (bname_low, is_atm, round(clat_f, 4), round(clon_f, 4))
            if dk in seen_keys:
                continue
            seen_keys.add(dk)

            if is_atm:
                inferred = "ATMs" if category == "ATMs" else ("Banks and ATMs" if category == "Banks and ATMs" else "ATMs")
                osm_type_label = "ATM"
            elif raw_cat == "bank":
                inferred = "Banks and ATMs" if category == "Banks and ATMs" else "Banks"
                osm_type_label = "Bank (with ATM)" if has_atm else "Bank"
            elif has_atm and category in ("Banks and ATMs", "ATMs"):
                inferred = category
                osm_type_label = f"{raw_cat.replace('_', ' ').title() or 'Place'} (ATM available)"
            elif category in ("Banks and ATMs", "ATMs", "Banks") and not raw_cat:
                inferred = category
                osm_type_label = "ATM" if ("atm" in bname_low and "bank" not in bname_low) else "Bank / ATM"
            else:
                inferred = _infer_category(f"{bname} {raw_cat}", fallback=category or (raw_cat.replace("_", " ").title() if raw_cat else "Building"))
                osm_type_label = raw_cat.replace("_", " ").title() if raw_cat else "Place"

            addr_full = (tags.get("addr:full") or "").strip()
            street_line = " ".join(p for p in (tags.get("addr:housenumber", ""), tags.get("addr:street", "")) if p).strip()
            loc_city = (tags.get("addr:city") or tags.get("addr:town") or tags.get("addr:village") or tags.get("addr:hamlet") or city).strip()
            loc_dist = (tags.get("addr:district") or district).strip()
            loc_state = (tags.get("addr:state") or state).strip()
            loc_post = (tags.get("addr:postcode") or "").strip()
            addr_parts = [addr_full] if addr_full else [
                street_line,
                tags.get("addr:suburb", ""),
                loc_city,
                loc_dist,
                loc_state,
                loc_post,
                country,
            ]
            clean_addr = _clean_address_join(addr_parts, exclude_name=bname)
            has_street = bool(addr_full or street_line or loc_post)
            aliases = [a for a in (tags.get("alt_name"), tags.get("short_name"), tags.get("official_name"), tags.get("operator"), tags.get("brand")) if a and a.lower() != bname_low]
            results.append(
                {
                    "external_id": f"osm:{el.get('type', '')}:{el.get('id', '')}",
                    "name": bname,
                    "aliases": list(dict.fromkeys(aliases)),
                    "category": inferred,
                    "osm_type": osm_type_label,
                    "is_atm": is_atm,
                    "has_atm": has_atm,
                    "address": clean_addr or _clean_address_join([loc_city, loc_dist, loc_state, country]),
                    "address_available": has_street,
                    "address_note": "" if has_street else "Street address not listed — showing available location details.",
                    "city": loc_city,
                    "district": loc_dist,
                    "state": loc_state,
                    "postcode": loc_post,
                    "country": country,
                    "lat": round(clat_f, 6),
                    "lon": round(clon_f, 6),
                    "distance_km": round(dist_km, 2),
                    "distance_m": round(dist_km * 1000.0, 1),
                    "badge_status": "Building discovered",
                    "indoor_navigation_available": False,
                    "is_registered": False,
                    "source": "OpenStreetMap Overpass",
                }
            )
        results.sort(key=lambda x: (x["distance_m"], (x.get("name") or "").lower()))
        return results, "ok", ""
    except (requests.RequestException, ValueError):
        return [], "unavailable", "OpenStreetMap Overpass returned an invalid response."


def _search_wikidata_buildings(
    q: str,
    city: str,
    district: str,
    state: str,
    country: str,
    category: str,
    ref_lat: float | None,
    ref_lon: float | None,
) -> tuple[list[dict], str, str]:
    """
    Query Wikidata Entity Search API for real institutions, universities, hospitals, airports, etc.
    Catches real venues missing from Nominatim's full-text index (e.g. Kalasalingam Academy of Research and Education).
    """
    if not q or len(q.strip()) < 3:
        return [], "skipped", ""
    variants = _build_query_variants(q)
    loc_hints = [x.lower() for x in (city, district, state, country) if x]
    results = []
    seen_qids = set()

    for vq in variants[:2]:
        try:
            r = requests.get(
                WIKIDATA_API_URL,
                params={
                    "action": "wbsearchentities",
                    "search": vq,
                    "language": "en",
                    "format": "json",
                    "limit": 6,
                },
                headers={"User-Agent": USER_AGENT},
                timeout=REQUEST_TIMEOUT_S,
            )
            if not r.ok:
                return [], "unavailable", f"Wikidata returned HTTP {r.status_code}."
            raw_wd = r.json()
            hits = (raw_wd.get("search") if isinstance(raw_wd, dict) else []) or []
            qids = [h["id"] for h in hits if h.get("id") and h["id"] not in seen_qids]
            if not qids:
                continue
            seen_qids.update(qids)

            er = requests.get(
                WIKIDATA_API_URL,
                params={
                    "action": "wbgetentities",
                    "ids": "|".join(qids[:6]),
                    "props": "claims|labels|aliases|descriptions",
                    "languages": "en",
                    "format": "json",
                },
                headers={"User-Agent": USER_AGENT},
                timeout=REQUEST_TIMEOUT_S,
            )
            if not er.ok:
                continue
            entities = (er.json() or {}).get("entities") or {}

            for qid in qids[:6]:
                ent = entities.get(qid) or {}
                label = ((ent.get("labels") or {}).get("en") or {}).get("value") or ""
                desc = ((ent.get("descriptions") or {}).get("en") or {}).get("value") or ""
                aliases = [a.get("value", "") for a in (ent.get("aliases") or {}).get("en") or [] if a.get("value")]
                if not label:
                    continue

                p625 = (ent.get("claims") or {}).get("P625") or []
                lat = lon = None
                if p625:
                    val = ((p625[0].get("mainsnak") or {}).get("datavalue") or {}).get("value") or {}
                    lat = val.get("latitude")
                    lon = val.get("longitude")

                dist_km = (
                    _haversine_km(ref_lat, ref_lon, float(lat), float(lon))
                    if (ref_lat is not None and ref_lon is not None and lat is not None and lon is not None)
                    else None
                )

                # Strict geographic relevance check: must match location distance OR description tokens
                desc_low = f"{label} {desc}".lower()
                hint_match = any(h in desc_low for h in loc_hints if h != "india")
                if ref_lat is not None and ref_lon is not None:
                    if dist_km is not None and dist_km > 60.0:
                        continue
                    if dist_km is None and not hint_match:
                        continue
                elif loc_hints and not hint_match:
                    # Without coordinates, still require at least one location hint (city/district/state)
                    continue

                inferred_cat = _infer_category(f"{label} {desc}", fallback=category or "Other")
                addr = ", ".join(p for p in (desc, city, district, state, country) if p)
                results.append(
                    {
                        "external_id": f"wikidata:{qid}",
                        "name": label,
                        "aliases": aliases,
                        "category": inferred_cat,
                        "address": addr,
                        "city": city,
                        "district": district,
                        "state": state,
                        "country": country,
                        "lat": round(float(lat), 6) if lat is not None else None,
                        "lon": round(float(lon), 6) if lon is not None else None,
                        "distance_km": round(dist_km, 2) if dist_km is not None else None,
                        "badge_status": "Building discovered",
                        "indoor_navigation_available": False,
                        "is_registered": False,
                        "source": "Wikidata (Open Knowledge Graph)",
                    }
                )
            if results:
                break
        except requests.RequestException:
            return [], "unavailable", "Wikidata lookup is currently unreachable."

    return results, "ok", ""


def _search_wikidata_nearby(lat: float, lon: float, radius_m: int, category: str) -> tuple[list[dict], str]:
    """Fallback real-world nearby discovery via Wikidata SPARQL wikibase:around (verified P625 coords)."""
    wd_types = WIKIDATA_NEARBY_TYPES.get(category)
    if not wd_types or not _external_enabled():
        return [], "skipped"
    radius_km = max(1.0, min(round(radius_m / 1000.0, 2), 25.0))
    values_clause = " ".join(wd_types)
    sparql = f"""SELECT DISTINCT ?item ?itemLabel ?desc ?coord WHERE {{
  SERVICE wikibase:around {{
    ?item wdt:P625 ?coord .
    bd:serviceParam wikibase:center "Point({lon} {lat})"^^geo:wktLiteral .
    bd:serviceParam wikibase:radius "{radius_km}" .
  }}
  VALUES ?type {{ {values_clause} }}
  ?item wdt:P31/wdt:P279* ?type .
  SERVICE wikibase:label {{
    bd:serviceParam wikibase:language "en".
    ?item rdfs:label ?itemLabel .
    ?item schema:description ?desc .
  }}
}} LIMIT 20"""
    try:
        r = requests.get(
            WIKIDATA_SPARQL_URL,
            params={"query": sparql, "format": "json"},
            headers={"User-Agent": USER_AGENT},
            timeout=(3.5, 6.5),
        )
        if not r.ok:
            return [], "unavailable"
        payload = r.json()
        bindings = ((payload.get("results") or {}).get("bindings") if isinstance(payload, dict) else []) or []
        out = []
        for b in bindings:
            if not isinstance(b, dict):
                continue
            label = (b.get("itemLabel") or {}).get("value") or ""
            uri = (b.get("item") or {}).get("value") or ""
            desc = (b.get("desc") or {}).get("value") or ""
            coord_raw = (b.get("coord") or {}).get("value") or ""
            m = re.match(r"Point\(\s*([-\d.]+)\s+([-\d.]+)\s*\)", coord_raw)
            if not label or not m or (label.startswith("Q") and label[1:].isdigit()):
                continue
            plon, plat = float(m.group(1)), float(m.group(2))
            dkm = _haversine_km(lat, lon, plat, plon)
            dm = round(dkm * 1000.0, 1)
            if dm > float(radius_m):
                continue
            qid = uri.rsplit("/", 1)[-1] if uri else ""
            out.append(
                {
                    "external_id": f"wikidata:{qid}",
                    "name": label,
                    "aliases": [],
                    "category": category,
                    "osm_type": "Verified Place",
                    "address": desc or "",
                    "address_available": False,
                    "address_note": "Street address not listed — showing available location details.",
                    "city": "",
                    "district": "",
                    "state": "",
                    "country": "",
                    "lat": round(plat, 6),
                    "lon": round(plon, 6),
                    "distance_m": dm,
                    "distance_km": round(dkm, 2),
                    "is_registered": False,
                    "indoor_navigation_available": False,
                    "badge_status": "Building discovered",
                    "source": "Wikidata",
                }
            )
        return out, "ok"
    except (requests.RequestException, ValueError):
        return [], "unavailable"


def _dedupe_and_rank_buildings(items: list[dict], q: str) -> list[dict]:
    ql = (q or "").strip().lower()
    uniq = _spatial_dedupe_items(items)

    def rank_key(it):
        name_low = (it.get("name") or "").lower()
        aliases_low = " ".join(it.get("aliases") or []).lower()
        exact = 0 if ql and name_low == ql else (1 if ql and (ql in name_low or ql in aliases_low) else 2)
        src_pri = 0 if "Wikidata" in (it.get("source") or "") else (1 if "Overpass" in (it.get("source") or "") else 2)
        dist = it.get("distance_km")
        return (exact, src_pri, dist if dist is not None else 9999.0, name_low)

    uniq.sort(key=rank_key)
    return uniq


def discover_external_buildings(
    lat: float | None,
    lon: float | None,
    location_name: str = "",
    city: str = "",
    district: str = "",
    state: str = "",
    country: str = "",
    category: str = "",
    q: str = "",
    radius_m: int = 8000,
    refresh: bool = False,
) -> dict:
    """
    Discover REAL external buildings using:
      1. OpenStreetMap Nominatim (progressive scope & spelling relaxation)
      2. OpenStreetMap Overpass API (category + fuzzy name-regex around selected village/city)
      3. Wikidata Entity Search API (official names & aliases with verified coordinates)
    Never caches empty [] results for 24h, and never fabricates fake buildings.
    """
    if not _external_enabled():
        return {
            "ok": True,
            "buildings": [],
            "external_status": "disabled",
            "sources_used": [],
            "message": "External building discovery is disabled by server configuration.",
        }

    place_city = (city or location_name or "").strip()
    radius_m = max(1000, min(int(radius_m or 8000), 20000))

    ckey = _cache_key(
        "multi_buildings_v6",
        {
            "lat": round(lat, 3) if lat is not None else None,
            "lon": round(lon, 3) if lon is not None else None,
            "city": place_city.lower(),
            "district": (district or "").lower(),
            "state": (state or "").lower(),
            "country": (country or "").lower(),
            "cat": (category or "").lower(),
            "q": (q or "").lower(),
            "r": radius_m,
        },
    )
    cached, cached_src = (None, None) if refresh else _get_cached(ckey)
    if cached:
        # Always recalculate distance from exact caller coordinates when supplied
        if lat is not None and lon is not None:
            for item in cached:
                if item.get("lat") is not None and item.get("lon") is not None:
                    dkm = _haversine_km(lat, lon, float(item["lat"]), float(item["lon"]))
                    item["distance_km"] = round(dkm, 2)
                    item["distance_m"] = round(dkm * 1000.0, 1)
            cached = _dedupe_and_rank_buildings(cached, q)
        return {
            "ok": True,
            "buildings": cached,
            "external_status": "cached",
            "source": cached_src or "Cached (OpenStreetMap / Wikidata)",
            "message": "",
        }

    # Resolve village/city/district coordinates automatically if caller didn't supply them
    ref_lat, ref_lon = lat, lon
    if (ref_lat is None or ref_lon is None) and (place_city or district):
        ref_lat, ref_lon = _resolve_location_coords(place_city, district, state, country)

    combined = []
    sources_ok = []
    statuses = []
    messages = []

    if q.strip():
        # Run Wikidata (catches official institutions missing from Nominatim full-text!)
        wd_hits, wd_st, wd_msg = _search_wikidata_buildings(
            q, place_city, district, state, country, category, ref_lat, ref_lon
        )
        statuses.append(wd_st)
        if wd_hits:
            combined.extend(wd_hits)
            sources_ok.append("Wikidata")
        if wd_msg:
            messages.append(wd_msg)

        # Run progressive Nominatim search
        nom_hits, nom_st, nom_msg = _search_nominatim_buildings(
            q, place_city, district, state, country, category, ref_lat, ref_lon
        )
        statuses.append(nom_st)
        if nom_hits:
            combined.extend(nom_hits)
            sources_ok.append("OpenStreetMap Nominatim")
        if nom_msg:
            messages.append(nom_msg)

    # Category browsing around resolved coordinates delegates cleanly to search_nearby_places
    # (which queries Overpass FIRST + Photon + Nominatim + strict Haversine radius & nearest-first sort).
    if ref_lat is not None and ref_lon is not None:
        if not q.strip():
            nb = search_nearby_places(
                lat=ref_lat,
                lon=ref_lon,
                category=category or "All",
                q="",
                radius_m=radius_m,
                limit=60,
                refresh=refresh,
            )
            nb_places = nb.get("nearby_places") or []
            if nb_places:
                combined.extend(nb_places)
                statuses.append(nb.get("external_status") or "ok")
                src_str = nb.get("source") or ""
                if src_str:
                    sources_ok.append(src_str.replace(" (Live)", "").replace(" (Cached)", ""))
            else:
                statuses.append(nb.get("external_status") or "ok")
                if nb.get("message") and not messages:
                    messages.append(nb["message"])
        else:
            ov_hits, ov_st, ov_msg = _search_overpass_buildings(
                ref_lat, ref_lon, radius_m, category, q, place_city, district, state, country
            )
            statuses.append(ov_st)
            if ov_hits:
                combined.extend(ov_hits)
                sources_ok.append("OpenStreetMap Overpass")
            if ov_msg:
                messages.append(ov_msg)

            if not ov_hits:
                nb = search_nearby_places(
                    lat=ref_lat,
                    lon=ref_lon,
                    category=category or "All",
                    q=q.strip(),
                    radius_m=radius_m,
                    limit=40,
                    refresh=refresh,
                )
                extra = nb.get("nearby_places") or []
                if extra:
                    combined.extend(extra)
                    statuses.append(nb.get("external_status") or "ok")
                    src_str = nb.get("source") or ""
                    if src_str:
                        sources_ok.append(src_str.replace(" (Live)", "").replace(" (Cached)", ""))
                elif nb.get("message") and not messages:
                    messages.append(nb["message"])

    ranked = _dedupe_and_rank_buildings(combined, q)
    # Enforce radius strictly for category browsing (when q is empty and ref_lat/ref_lon exist)
    if not q.strip() and ref_lat is not None and ref_lon is not None:
        rad_km = radius_m / 1000.0
        in_rad = []
        for item in ranked:
            if item.get("lat") is not None and item.get("lon") is not None:
                dkm = _haversine_km(ref_lat, ref_lon, float(item["lat"]), float(item["lon"]))
                if dkm > rad_km:
                    continue
                item["distance_km"] = round(dkm, 2)
                item["distance_m"] = round(dkm * 1000.0, 1)
            in_rad.append(item)
        in_rad.sort(key=lambda x: (x.get("distance_m") if x.get("distance_m") is not None else 999999.0, (x.get("name") or "").lower()))
        ranked = in_rad
    ranked = ranked[:60]

    if ranked:
        source_label = " + ".join(dict.fromkeys(sources_ok))
        # Cache ONLY real non-empty results!
        _set_cached(ckey, "building_discovery_v6", ranked, f"{source_label} (Cached)", BUILDING_CACHE_HOURS)
        return {
            "ok": True,
            "buildings": ranked,
            "external_status": "ok",
            "source": source_label,
            "resolved_coords": {"lat": ref_lat, "lon": ref_lon} if ref_lat is not None else None,
            "message": "",
        }

    # Honest empty or error status (never repeat raw technical strings to users!)
    if "unavailable" in statuses and "ok" not in statuses and "cached" not in statuses:
        stale_data, stale_src = _get_cached_stale(ckey)
        if stale_data:
            if lat is not None and lon is not None:
                for item in stale_data:
                    if item.get("lat") is not None and item.get("lon") is not None:
                        dkm = _haversine_km(lat, lon, float(item["lat"]), float(item["lon"]))
                        item["distance_km"] = round(dkm, 2)
                        item["distance_m"] = round(dkm * 1000.0, 1)
                stale_data = _dedupe_and_rank_buildings(stale_data, q)
            return {
                "ok": True,
                "buildings": stale_data,
                "external_status": "cached",
                "source": stale_src or "Saved Cache",
                "resolved_coords": {"lat": ref_lat, "lon": ref_lon} if ref_lat is not None else None,
                "message": "Showing saved cached results because live map services are temporarily busy.",
            }
        logger.warning("All external building providers unavailable for q=%r cat=%r (%s)", q, category, "; ".join(messages))
        overall = "unavailable"
        msg = "Live map services are temporarily unavailable. Please try again in a moment."
    elif "rate_limited" in statuses and "ok" not in statuses and "cached" not in statuses:
        overall = "rate_limited"
        msg = "Live map services are temporarily busy. Please wait a moment and click Refresh."
    else:
        overall = "ok"
        msg = " ".join(dict.fromkeys(messages)) or "No matching real buildings were found for this query."

    return {
        "ok": True,
        "buildings": [],
        "external_status": overall,
        "source": "",
        "resolved_coords": {"lat": ref_lat, "lon": ref_lon} if ref_lat is not None else None,
        "message": msg,
    }


NOMINATIM_REVERSE_URL = os.environ.get(
    "COGNITIVEPATH_NOMINATIM_REVERSE_URL", "https://nominatim.openstreetmap.org/reverse"
)
OSRM_ROUTE_URL = os.environ.get(
    "COGNITIVEPATH_OSRM_URL", "https://router.project-osrm.org/route/v1"
)


def reverse_geocode(lat: float, lon: float) -> dict:
    """
    Reverse-geocode real outdoor GPS coordinates via OpenStreetMap Nominatim into the FULL hierarchy:
    country, state, district (state_district), subdistrict (county/taluk/mandal), village,
    town_or_city, suburb, street, postcode, display_name, plus original exact coordinates.
    Never substitutes a nearby town/district silently or invents fake location names.
    """
    if not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
        return {"ok": False, "error": "Coordinates out of valid WGS84 range."}

    base = {
        "ok": True,
        "lat": round(float(lat), 6),
        "lon": round(float(lon), 6),
        "name": "",
        "street": "",
        "suburb": "",
        "village": "",
        "town_or_city": "",
        "city_or_village": "",
        "subdistrict": "",
        "district": "",
        "state": "",
        "country": "",
        "country_code": "",
        "postcode": "",
        "location_type": "",
        "display_name": f"{round(lat, 6)}, {round(lon, 6)}",
        "indoor_identified": False,
        "indoor_message": "Outdoor GPS alone cannot identify your exact indoor room or floor.",
    }

    if not _external_enabled():
        base["source"] = "GPS Coordinates Only (External Lookup Disabled)"
        base["external_status"] = "disabled"
        return base

    # Priority 1: Google Geocoding API (server-side key only, separate cache key)
    if google_maps_service.is_places_configured():
        g_ckey = _cache_key("google_rev_v1", {"lat": round(lat, 5), "lon": round(lon, 5)})
        g_cached, g_src = _get_cached(g_ckey)
        if g_cached:
            g_cached["source"] = g_src or "Google Geocoding (Cached)"
            g_cached["external_status"] = "cached"
            return g_cached
        g_rev, g_st = google_maps_service.reverse_geocode(lat, lon)
        if g_rev and g_st == "ok":
            _set_cached(g_ckey, "google_reverse_v1", g_rev, "Google Geocoding (Cached)", LOCATION_CACHE_DAYS * 24)
            return g_rev

    # Priority 2: OpenStreetMap Nominatim (+ Priority 3: Photon Reverse fallback)
    ckey = _cache_key("nominatim_rev_v2", {"lat": round(lat, 5), "lon": round(lon, 5)})
    cached, cached_src = _get_cached(ckey)
    if cached:
        cached["source"] = cached_src or "OpenStreetMap Nominatim (Cached)"
        cached["external_status"] = "cached"
        return cached

    try:
        _polite_wait()
        resp = requests.get(
            NOMINATIM_REVERSE_URL,
            params={
                "lat": lat,
                "lon": lon,
                "format": "jsonv2",
                "addressdetails": 1,
                "zoom": 18,
                "accept-language": "en",
            },
            headers={"User-Agent": USER_AGENT},
            timeout=REQUEST_TIMEOUT_S,
        )
        if not resp.ok:
            logger.warning("Nominatim reverse HTTP %d for (%s, %s)", resp.status_code, lat, lon)
            ph_rev = _photon_reverse_fallback(lat, lon, base)
            if ph_rev:
                _set_cached(ckey, "reverse_geocode_v2", ph_rev, "OpenStreetMap Photon (Cached)", LOCATION_CACHE_DAYS * 24)
                return ph_rev
            stale_rev, stale_src = _get_cached_stale(ckey)
            if stale_rev:
                stale_rev["source"] = f"{stale_src or 'Saved Cache'} (Offline Fallback)"
                stale_rev["external_status"] = "cached"
                return stale_rev
            base["source"] = "GPS Coordinates Only"
            base["external_status"] = "unavailable"
            base["message"] = "Area lookup is temporarily unavailable. Your GPS coordinates are still active."
            return base

        data = resp.json() if isinstance(resp.json(), dict) else {}
        addr = data.get("address") or {}

        house_no = (addr.get("house_number") or "").strip()
        road = (addr.get("road") or addr.get("pedestrian") or "").strip()
        street = " ".join(p for p in (house_no, road) if p)

        suburb = (
            addr.get("suburb")
            or addr.get("neighbourhood")
            or addr.get("city_district")
            or addr.get("quarter")
            or ""
        ).strip()
        village = (addr.get("village") or addr.get("hamlet") or "").strip()
        town_or_city = (addr.get("town") or addr.get("city") or addr.get("municipality") or "").strip()
        city_or_village = village or town_or_city or suburb
        subdistrict = (addr.get("county") or "").strip()
        # Distinguish official District (state_district) from taluk/mandal (county)
        district = (addr.get("state_district") or addr.get("district") or "").strip()
        state = (addr.get("state") or addr.get("region") or addr.get("province") or "").strip()
        country = (addr.get("country") or "").strip()
        postcode = (addr.get("postcode") or "").strip()

        loc_type = (
            "Village" if addr.get("village") else
            "Hamlet" if addr.get("hamlet") else
            "Town" if addr.get("town") else
            "City" if addr.get("city") else
            "Suburb" if addr.get("suburb") else
            OSM_TYPE_LABELS.get((data.get("addresstype") or "").lower(), "Area")
        )
        result = {
            **base,
            "name": (data.get("name") or city_or_village or district or state or base["display_name"]).strip(),
            "street": street,
            "suburb": suburb,
            "village": village,
            "town_or_city": town_or_city,
            "city_or_village": city_or_village,
            "subdistrict": subdistrict,
            "district": district or subdistrict,
            "district_note": "" if district else ("Using county/taluk level because OSM did not list a separate state_district." if subdistrict else ""),
            "state": state,
            "country": country,
            "country_code": (addr.get("country_code") or "").lower(),
            "postcode": postcode,
            "location_type": loc_type,
            "display_name": data.get("display_name") or ", ".join(p for p in (street, suburb, city_or_village, district, state, postcode, country) if p) or base["display_name"],
            "source": "OpenStreetMap Nominatim (Live)",
            "external_status": "ok",
        }
        _set_cached(ckey, "reverse_geocode_v2", result, "OpenStreetMap Nominatim (Cached)", LOCATION_CACHE_DAYS * 24)
        return result
    except requests.RequestException as exc:
        logger.warning("Nominatim reverse error for (%s, %s): %s", lat, lon, exc)
        ph_rev = _photon_reverse_fallback(lat, lon, base)
        if ph_rev:
            _set_cached(ckey, "reverse_geocode_v2", ph_rev, "OpenStreetMap Photon (Cached)", LOCATION_CACHE_DAYS * 24)
            return ph_rev
        stale_rev, stale_src = _get_cached_stale(ckey)
        if stale_rev:
            stale_rev["source"] = f"{stale_src or 'Saved Cache'} (Offline Fallback)"
            stale_rev["external_status"] = "cached"
            return stale_rev
        base["source"] = "GPS Coordinates Only"
        base["external_status"] = "unavailable"
        base["message"] = "Area lookup is temporarily unavailable. Your GPS coordinates are still active."
        return base


def _photon_reverse_fallback(lat: float, lon: float, base: dict) -> dict | None:
    """Fallback reverse geocoder using Komoot Photon when Nominatim is unreachable or rate-limited."""
    try:
        r = requests.get(
            PHOTON_REVERSE_URL,
            params={"lat": lat, "lon": lon, "lang": "en"},
            headers={"User-Agent": USER_AGENT},
            timeout=(4.0, 8.0),
        )
        if not r.ok:
            logger.warning("Photon reverse fallback HTTP %d", r.status_code)
            return None
        feats = (r.json().get("features") if isinstance(r.json(), dict) else []) or []
        if not feats:
            return None
        props = (feats[0].get("properties") or {})
        village = (props.get("village") or props.get("locality") or "").strip()
        town_or_city = (props.get("city") or props.get("town") or "").strip()
        city_or_village = village or town_or_city
        subdistrict = (props.get("county") or props.get("district") or "").strip()
        state = (props.get("state") or "").strip()
        country = (props.get("country") or "").strip()
        postcode = (props.get("postcode") or "").strip()
        street = (props.get("street") or "").strip()
        disp = _clean_address_join([street, city_or_village, subdistrict, state, postcode, country])
        if not disp:
            return None
        return {
            **base,
            "name": (props.get("name") or city_or_village or subdistrict or state or base["display_name"]).strip(),
            "street": street,
            "village": village,
            "town_or_city": town_or_city,
            "city_or_village": city_or_village,
            "subdistrict": subdistrict,
            "district": subdistrict,
            "district_note": "Using Photon fallback county/locality level because Nominatim is temporarily unavailable." if subdistrict else "",
            "state": state,
            "country": country,
            "country_code": (props.get("countrycode") or "").lower(),
            "postcode": postcode,
            "display_name": disp,
            "source": "OpenStreetMap Photon (Fallback)",
            "external_status": "ok",
        }
    except (requests.RequestException, ValueError) as exc:
        logger.warning("Photon reverse fallback error: %s", exc)
        return None


NEARBY_CATEGORY_TERMS = {
    "Hospitals and Clinics": ("hospital", "clinic"),
    "Pharmacies": ("pharmacy",),
    "Colleges and Universities": ("college", "university", "academy"),
    "Schools": ("school",),
    "Railway Stations": ("railway station",),
    "Bus Stations": ("bus station",),
    "Bus Terminals": ("bus station",),
    "Airports": ("airport",),
    "Banks": ("bank",),
    "ATMs": ("atm",),
    "Banks and ATMs": ("bank", "atm"),
    "Shopping Malls": ("shopping mall", "mall"),
    "Hotels": ("hotel",),
    "Government Offices": ("government office",),
    "Libraries": ("library",),
    "Restaurants": ("restaurant",),
    "Religious Buildings": ("temple", "church", "mosque"),
    "Museums": ("museum",),
    "Public Buildings": ("post office", "community centre", "police station"),
    "Other": ("building",),
    "Other Buildings": ("building",),
}

_CATEGORY_NAME_RESCUE = {
    "Schools": ("school", "vidyalaya", "vidya mandir", "matric"),
    "Colleges and Universities": ("college", "university", "academy", "polytechnic", "institute of technology"),
    "Hospitals and Clinics": ("hospital", "clinic", "nursing home", "medical centre", "medical center", "health centre"),
    "Pharmacies": ("pharmacy", "chemist", "medical hall", "medical store"),
    "Libraries": ("library",),
    "Hotels": ("hotel", "residency", "lodge", "inn"),
    "Banks and ATMs": ("bank", "atm"),
    "ATMs": ("atm",),
    "Banks": ("bank",),
    "Religious Buildings": ("temple", "koil", "kovil", "church", "mosque", "masjid", "gurudwara", "chapel"),
    "Restaurants": ("restaurant", "cafe", "hotel", "mess", "bakery", "tiffin"),
    "Shopping Malls": ("mall", "plaza", "arcade"),
    "Railway Stations": ("railway station", "junction", "train station"),
    "Bus Stations": ("bus stand", "bus station", "bus terminus", "bus terminal"),
    "Bus Terminals": ("bus stand", "bus station", "bus terminus", "bus terminal"),
    "Airports": ("airport", "aerodrome"),
    "Museums": ("museum", "gallery"),
    "Public Buildings": ("post office", "police station", "collectorate", "taluk office", "panchayat", "municipality", "town hall", "community"),
    "Government Offices": ("office", "collectorate", "taluk", "municipality", "court", "treasury", "secretariat"),
}

_GENERIC_POI_TERMS = {
    "hospital": "Hospitals and Clinics",
    "hospitals": "Hospitals and Clinics",
    "clinic": "Hospitals and Clinics",
    "clinics": "Hospitals and Clinics",
    "doctor": "Hospitals and Clinics",
    "pharmacy": "Pharmacies",
    "pharmacies": "Pharmacies",
    "medical shop": "Pharmacies",
    "medical store": "Pharmacies",
    "chemist": "Pharmacies",
    "drugstore": "Pharmacies",
    "medicine": "Pharmacies",
    "medical": "Hospitals and Clinics",
    "college": "Colleges and Universities",
    "colleges": "Colleges and Universities",
    "university": "Colleges and Universities",
    "school": "Schools",
    "schools": "Schools",
    "railway station": "Railway Stations",
    "train station": "Railway Stations",
    "station": "Railway Stations",
    "bus station": "Bus Stations",
    "bus stand": "Bus Stations",
    "bus stop": "Bus Stations",
    "bus terminal": "Bus Stations",
    "airport": "Airports",
    "bank": "Banks",
    "banks": "Banks",
    "atm": "ATMs",
    "atms": "ATMs",
    "bank and atm": "Banks and ATMs",
    "banks and atms": "Banks and ATMs",
    "mall": "Shopping Malls",
    "malls": "Shopping Malls",
    "shopping mall": "Shopping Malls",
    "shopping malls": "Shopping Malls",
    "shopping centre": "Shopping Malls",
    "shopping center": "Shopping Malls",
    "hotel": "Hotels",
    "hotels": "Hotels",
    "restaurant": "Restaurants",
    "restaurants": "Restaurants",
    "cafe": "Restaurants",
    "cafes": "Restaurants",
    "bakery": "Restaurants",
    "food": "Restaurants",
    "library": "Libraries",
    "libraries": "Libraries",
    "museum": "Museums",
    "museums": "Museums",
    "government office": "Government Offices",
    "govt office": "Government Offices",
    "police": "Public Buildings",
    "police station": "Public Buildings",
    "post office": "Public Buildings",
    "temple": "Religious Buildings",
    "temples": "Religious Buildings",
    "kovil": "Religious Buildings",
    "koil": "Religious Buildings",
    "church": "Religious Buildings",
    "churches": "Religious Buildings",
    "mosque": "Religious Buildings",
    "mosques": "Religious Buildings",
    "masjid": "Religious Buildings",
    "gurudwara": "Religious Buildings",
    "shrine": "Religious Buildings",
    "place of worship": "Religious Buildings",
    "religious building": "Religious Buildings",
    "religious": "Religious Buildings",
}

_NEARBY_PREFIX_RE = re.compile(
    r"^(?:find\s+|show\s+|search\s+)?(?:near\s*by|nearest|closest|around\s+here|local|any)\s+",
    re.IGNORECASE,
)
_NEARBY_SUFFIX_RE = re.compile(
    r"\s+(?:near\s+me|near\s*by|around\s+me|around\s+here|close\s+to\s+me|in\s+my\s+area|here)$",
    re.IGNORECASE,
)


def _parse_nearby_intent(raw_q: str) -> tuple[bool, str, str | None]:
    """Detect natural-language nearby queries like 'nearby temple', 'hospital near me', 'nearest atm'."""
    text = re.sub(r"\s+", " ", (raw_q or "").strip())
    low = text.lower()
    is_nearby = False
    cleaned = text
    m1 = _NEARBY_PREFIX_RE.sub("", cleaned)
    if m1 != cleaned:
        is_nearby = True
        cleaned = m1.strip()
    m2 = _NEARBY_SUFFIX_RE.sub("", cleaned)
    if m2 != cleaned:
        is_nearby = True
        cleaned = m2.strip()
    # Also strip trailing 'me' if someone typed 'temple near'
    cleaned_low = cleaned.lower().strip()
    if cleaned_low.startswith("me "):
        cleaned_low = cleaned_low[3:].strip()
        cleaned = cleaned[3:].strip()
    # Match exact generic POI term OR singular form without trailing 's'
    cat = _GENERIC_POI_TERMS.get(cleaned_low)
    if not cat and cleaned_low.endswith("s"):
        cat = _GENERIC_POI_TERMS.get(cleaned_low[:-1])
    if cat:
        is_nearby = True
    # Also catch phrases containing a strong POI keyword with nearby wording (e.g. "nearby shiva temple" stays custom nearby)
    if not cat and is_nearby:
        for kw, kw_cat in (
            ("temple", "Religious Buildings"), ("kovil", "Religious Buildings"), ("koil", "Religious Buildings"),
            ("church", "Religious Buildings"), ("mosque", "Religious Buildings"), ("masjid", "Religious Buildings"),
            ("hospital", "Hospitals and Clinics"), ("clinic", "Hospitals and Clinics"),
            ("pharmacy", "Pharmacies"), ("medical shop", "Pharmacies"),
            ("atm", "ATMs"), ("bank", "Banks"),
            ("college", "Colleges and Universities"), ("university", "Colleges and Universities"),
            ("school", "Schools"), ("restaurant", "Restaurants"), ("hotel", "Hotels"),
            ("bus stand", "Bus Stations"), ("bus station", "Bus Stations"), ("railway station", "Railway Stations"),
            ("library", "Libraries"), ("mall", "Shopping Malls"),
        ):
            if cleaned_low == kw:
                cat = kw_cat
                break
    return is_nearby, (cleaned or text), cat

NEARBY_CATEGORY_ALLOWED = {
    "Hospitals and Clinics": ({"amenity", "healthcare"}, {"hospital", "clinic", "doctors", "health_centre", "healthcare"}),
    "Pharmacies": ({"amenity", "shop", "healthcare"}, {"pharmacy", "chemist"}),
    "Colleges and Universities": ({"amenity"}, {"college", "university"}),
    "Schools": ({"amenity", "building", "landuse", "office"}, {"school", "education", "educational_institution"}),
    "Railway Stations": ({"railway", "public_transport"}, {"station", "halt"}),
    "Bus Stations": ({"amenity", "public_transport"}, {"bus_station"}),
    "Bus Terminals": ({"amenity", "public_transport"}, {"bus_station"}),
    "Airports": ({"aeroway"}, {"aerodrome", "terminal"}),
    "Banks": ({"amenity"}, {"bank"}),
    "ATMs": ({"amenity"}, {"atm"}),
    "Banks and ATMs": ({"amenity"}, {"bank", "atm"}),
    "Shopping Malls": ({"shop"}, {"mall"}),
    "Hotels": ({"tourism"}, {"hotel", "guest_house", "motel"}),
    "Government Offices": ({"office", "amenity"}, {"government", "townhall", "courthouse"}),
    "Libraries": ({"amenity"}, {"library"}),
    "Restaurants": ({"amenity"}, {"restaurant", "cafe", "fast_food"}),
    "Religious Buildings": ({"amenity", "building"}, {"place_of_worship", "temple", "church", "mosque"}),
    "Museums": ({"tourism"}, {"museum", "gallery"}),
    "Public Buildings": ({"amenity", "office"}, {"community_centre", "post_office", "police", "townhall", "public_building", "government"}),
}

_HOSPITAL_EXCLUDE_TERMS = ("blood bank", "director of health", "health department", "medical store", "chemist", "pharmacy", "veterinary", "animal hospital")
_RELIGIOUS_EXCLUDE_RE = re.compile(
    r"\b(?:store\s*room|machine\s*shop|auditorium|manimandabam|hostel|parking|canteen|mess|"
    r"mech\s*lab|chemical\s*lab|physics\s*lab|computer\s*lab|lab|laboratory|workshop|"
    r"classroom|seminar\s*hall|staff\s*room|department|power\s*house|substation)\b",
    re.IGNORECASE,
)


def _is_religious_mistag(raw_name: str) -> bool:
    return bool(_RELIGIOUS_EXCLUDE_RE.search(raw_name or ""))


def _matches_nearby_category(it: dict, category: str, raw_name: str) -> bool:
    """Strictly verify Nominatim/Photon (category, type) matches the requested POI category while rescuing mis-tagged real buildings by name (e.g. Linga Global School tagged building=apartments)."""
    osm_cat = (it.get("category") or it.get("class") or "").lower()
    osm_type = (it.get("type") or it.get("addresstype") or "").lower()
    low_name = (raw_name or "").lower()

    # Never accept roads, waterways, boundaries, natural features, or bare place nodes as buildings
    if osm_cat in ("highway", "boundary", "waterway", "natural", "place"):
        return False
    if osm_cat == "landuse" and not (category == "Schools" and osm_type == "education"):
        return False

    if category == "Hospitals and Clinics":
        if any(bad in low_name for bad in _HOSPITAL_EXCLUDE_TERMS):
            return False
    if category in ("Banks", "Banks and ATMs", "ATMs"):
        if any(bad in low_name for bad in _BANK_EXCLUDE_TERMS):
            return False
    if category == "Religious Buildings":
        if _is_religious_mistag(low_name):
            return False

    if not category or category in ("All", "Other", "Other Buildings"):
        return True

    rule = NEARBY_CATEGORY_ALLOWED.get(category)
    rescue_kws = _CATEGORY_NAME_RESCUE.get(category, ())
    if rule:
        allowed_cats, allowed_types = rule
        if osm_cat in allowed_cats and osm_type in allowed_types:
            return True
        # Rescue mis-tagged real buildings (e.g. Linga Global School tagged building=apartments!)
        if osm_cat in ("building", "landuse", "office", "amenity") and rescue_kws:
            if any(k in low_name for k in rescue_kws):
                return True
        return False
    return True


def _clean_address_join(parts: list[str], exclude_name: str = "") -> str:
    """Join address parts while removing blanks and case-insensitive duplicates (e.g. 'Srivilliputhur, Srivilliputhur')."""
    ex = (exclude_name or "").strip().lower()
    seen = set()
    out = []
    for p in parts:
        val = (p or "").strip()
        if not val:
            continue
        low = val.lower()
        if ex and low == ex:
            continue
        if low in seen:
            continue
        seen.add(low)
        out.append(val)
    return ", ".join(out)


def _enrich_missing_addresses(items: list[dict], category: str, max_live: int = 4) -> list[dict]:
    """
    For hospitals/clinics (or any item missing street/city/district), enrich from cached/live
    Nominatim reverse geocoding WITHOUT ever fabricating an address or hiding the hospital.
    """
    if not _external_enabled():
        return items
    live_used = 0
    for item in items:
        if item.get("lat") is None or item.get("lon") is None:
            continue
        needs_enrich = (
            not item.get("address")
            or not item.get("address_available")
            or item.get("district_is_county_fallback")
            or not item.get("city")
        )
        if not needs_enrich:
            continue
        # Only make live Nominatim reverse lookups for Hospitals & Clinics (capped at max_live) or already-cached coords!
        ckey = _cache_key("nominatim_rev_v2", {"lat": round(float(item["lat"]), 5), "lon": round(float(item["lon"]), 5)})
        cached, _ = _get_cached(ckey)
        rev = cached
        if rev is None and live_used < max_live and (
            category == "Hospitals and Clinics"
            or not item.get("address")
            or str(item.get("address", "")).startswith("Coordinates:")
        ):
            rev = reverse_geocode(float(item["lat"]), float(item["lon"]))
            live_used += 1
        if isinstance(rev, dict) and rev.get("ok") and (rev.get("display_name") or rev.get("district") or rev.get("village") or rev.get("town_or_city")):
            if not item.get("address_available") and (rev.get("street") or rev.get("postcode") or rev.get("display_name")):
                parts = [
                    rev.get("street", ""),
                    rev.get("suburb", ""),
                    rev.get("village") or rev.get("town_or_city") or item.get("city", ""),
                    rev.get("subdistrict", "") if rev.get("subdistrict") != rev.get("district") else "",
                    rev.get("district", ""),
                    rev.get("state", ""),
                    rev.get("postcode", ""),
                    rev.get("country", ""),
                ]
                cleaned = _clean_address_join(parts, exclude_name=item.get("name", ""))
                if cleaned:
                    item["address"] = cleaned
                item["address_available"] = bool(rev.get("street") or rev.get("postcode"))
                item["address_note"] = "" if item["address_available"] else "Street address not listed — showing available location details."
            if not item.get("city") and (rev.get("village") or rev.get("town_or_city")):
                item["city"] = rev.get("village") or rev.get("town_or_city")
            if rev.get("district") and not rev.get("district_note"):
                item["district"] = rev["district"]
                item["district_is_county_fallback"] = False
            if rev.get("subdistrict"):
                item["subdistrict"] = rev["subdistrict"]
            if rev.get("state"):
                item["state"] = rev["state"]
            if rev.get("postcode"):
                item["postcode"] = rev["postcode"]
            if rev.get("country"):
                item["country"] = rev["country"]
        elif not item.get("address"):
            fallback_parts = [item.get("city", ""), item.get("district", ""), item.get("state", ""), item.get("country", "")]
            item["address"] = _clean_address_join(fallback_parts, exclude_name=item.get("name", "")) or f"Coordinates: {item['lat']}, {item['lon']}"
            item["address_available"] = False
            item["address_note"] = "Address details not listed — showing available location details."
        elif not item.get("address_note") and not item.get("address_available"):
            item["address_note"] = "Street address not listed — showing available location details."
    return items


def _photon_bbox_search(lat: float, lon: float, radius_m: int, terms: tuple, category: str) -> tuple[list[dict], str]:
    """Fast real-world POI discovery using Komoot Photon bounded bbox (rescues mis-tagged buildings like Linga Global School)."""
    d_lat = radius_m / 111320.0
    cos_lat = max(0.15, math.cos(math.radians(lat)))
    d_lon = radius_m / (111320.0 * cos_lat)
    bbox = f"{lon - d_lon:.6f},{lat - d_lat:.6f},{lon + d_lon:.6f},{lat + d_lat:.6f}"
    found = []
    status = "unavailable"
    for term in terms[:3]:
        try:
            resp = requests.get(
                PHOTON_SEARCH_URL,
                params={"q": term, "bbox": bbox, "limit": 40, "lang": "en"},
                headers={"User-Agent": USER_AGENT},
                timeout=(4.0, 6.0),
            )
            if not resp.ok:
                continue
            status = "ok"
            payload = resp.json()
            feats = (payload.get("features") if isinstance(payload, dict) else []) or []
            for f in feats:
                if not isinstance(f, dict):
                    continue
                props = f.get("properties") or {}
                coords = (f.get("geometry") or {}).get("coordinates") or []
                if len(coords) < 2:
                    continue
                raw_name = (props.get("name") or "").strip()
                if not raw_name:
                    continue
                synthetic = {"category": props.get("osm_key") or "", "type": props.get("osm_value") or ""}
                if category and category != "All" and not _matches_nearby_category(synthetic, category, raw_name):
                    continue
                plon, plat = float(coords[0]), float(coords[1])
                dkm = _haversine_km(lat, lon, plat, plon)
                dm = round(dkm * 1000.0, 1)
                if dm > float(radius_m):
                    continue
                city_val = (props.get("city") or props.get("town") or props.get("village") or "").strip()
                dist_val = (props.get("county") or props.get("district") or "").strip()
                state_val = (props.get("state") or "").strip()
                country_val = (props.get("country") or "").strip()
                street_val = (props.get("street") or "").strip()
                post_val = (props.get("postcode") or "").strip()
                addr_str = _clean_address_join(
                    [street_val, props.get("locality", ""), city_val, dist_val, state_val, post_val, country_val],
                    exclude_name=raw_name,
                )
                has_street = bool(street_val or post_val)
                raw_type = (props.get("osm_value") or props.get("osm_key") or "Building").replace("_", " ").title()
                inferred_cat = category if (category and category != "All") else _infer_category(f"{raw_name} {raw_type}", fallback=raw_type)
                found.append(
                    {
                        "external_id": f"photon:{props.get('osm_type', '')}:{props.get('osm_id', '')}",
                        "name": raw_name,
                        "category": inferred_cat,
                        "osm_type": raw_type,
                        "address": addr_str or _clean_address_join([city_val, dist_val, state_val, country_val]) or f"Coordinates: {round(plat, 6)}, {round(plon, 6)}",
                        "address_available": has_street,
                        "address_note": "" if has_street else "Street address not listed — showing available location details.",
                        "city": city_val,
                        "subdistrict": dist_val,
                        "district": dist_val,
                        "district_is_county_fallback": bool(dist_val),
                        "state": state_val,
                        "postcode": post_val,
                        "country": country_val,
                        "lat": round(plat, 6),
                        "lon": round(plon, 6),
                        "distance_m": dm,
                        "distance_km": round(dkm, 2),
                        "is_registered": False,
                        "indoor_navigation_available": False,
                        "badge_status": "Building discovered",
                        "source": "OpenStreetMap Photon",
                    }
                )
        except requests.RequestException:
            continue
    return found, status


def _recompute_and_filter_nearby(items: list[dict], lat: float, lon: float, radius_m: int, ref_district: str = "", limit: int = 25, category: str = "") -> list[dict]:
    """Always recompute exact Haversine distance from user's exact GPS, exclude > radius_m, drop OSM mistags, dedupe spatially, and sort nearest-first."""
    in_rad = []
    ref_d_low = (ref_district or "").strip().lower()
    for raw in items:
        if raw.get("lat") is None or raw.get("lon") is None:
            continue
        if (category == "Religious Buildings" or raw.get("category") == "Religious Buildings") and _is_religious_mistag(raw.get("name") or ""):
            continue
        plat, plon = float(raw["lat"]), float(raw["lon"])
        dkm = _haversine_km(lat, lon, plat, plon)
        dm = round(dkm * 1000.0, 1)
        if dm > float(radius_m):
            continue

        item = dict(raw)
        item["distance_m"] = dm
        item["distance_km"] = round(dkm, 2)
        item_dist_low = (item.get("district") or "").strip().lower()
        # Only flag cross-district boundary when item["district"] is a verified state_district (NOT a taluk/county fallback!)
        if ref_d_low and item_dist_low and not item.get("district_is_county_fallback") and item_dist_low != ref_d_low:
            item["boundary_area"] = True
            item["boundary_note"] = f"Within {radius_m / 1000:g} km (across boundary in {item.get('district')} district)"
        else:
            item["boundary_area"] = False
            item["boundary_note"] = ""
        in_rad.append(item)

    in_rad.sort(key=lambda x: (x["distance_m"], (x.get("name") or "").lower()))
    return _spatial_dedupe_items(in_rad)[:limit]


def _nearby_empty_message(category: str, radius_km: float) -> str:
    if category == "Hospitals and Clinics":
        return f"No Nearby Hospitals Found within {radius_km:g} km of your current GPS coordinates. Try expanding the radius to 10 km."
    if category and category != "All":
        return f"No {category} found within {radius_km:g} km of your current GPS coordinates. Try expanding the radius."
    return f"No Nearby Places Found within {radius_km:g} km of your current GPS coordinates."


def _recompute_cache_key_nearby(lat: float, lon: float, radius_m: int, terms: tuple, category: str) -> str:
    return _cache_key(
        "nominatim_nearby_v7",
        {"lat": round(lat, 3), "lon": round(lon, 3), "r": radius_m, "terms": list(terms), "cat": category},
    )


def _nominatim_viewbox(lat: float, lon: float, radius_m: int) -> str:
    d_lat = radius_m / 111320.0
    cos_lat = max(0.15, math.cos(math.radians(lat)))
    d_lon = radius_m / (111320.0 * cos_lat)
    return f"{lon - d_lon:.6f},{lat + d_lat:.6f},{lon + d_lon:.6f},{lat - d_lat:.6f}"


def search_nearby_places(
    lat: float,
    lon: float,
    category: str = "Hospitals and Clinics",
    q: str = "",
    radius_m: int = 5000,
    limit: int = 25,
    refresh: bool = False,
) -> dict:
    """
    Search real nearby POIs (hospitals, clinics, colleges, pharmacies, stations, etc.)
    using the user's actual GPS coordinates as the search centre via OpenStreetMap Nominatim
    bounded viewbox (fast & reliable) with strict Haversine distance filtering.
    Separates registered CognitivePath buildings from external discovered places.
    """
    if not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
        return {"ok": False, "error": "Valid GPS latitude and longitude are required."}

    radius_m = max(500, min(int(radius_m or 5000), 25000))
    radius_km = radius_m / 1000.0
    q = (q or "").strip()

    # 1. Registered CognitivePath buildings within radius (Supabase)
    registered = []
    try:
        sb_rows = (
            get_supabase_admin()
            .table("buildings")
            .select("id, name, code, category, address, city, state, country, latitude, longitude, is_demo")
            .neq("status", "archived")
            .eq("is_demo", 0)
            .not_.is_("latitude", "null")
            .not_.is_("longitude", "null")
            .execute()
            .data
            or []
        )
    except Exception:
        sb_rows = []
    for row in sb_rows:
        b = dict(row)
        dkm = _haversine_km(lat, lon, float(b["latitude"]), float(b["longitude"]))
        if dkm > radius_km:
            continue
        if category and category != "All" and category.lower() not in (b["category"] or "").lower():
            continue
        if q and q.lower() not in f"{b['name']} {b['category']} {b['address']}".lower():
            continue
        registered.append(
            {
                "id": f"cp:building:{b['id']}",
                "building_id": b["id"],
                "building_code": b["code"],
                "name": b["name"],
                "category": b["category"],
                "address": ", ".join(p for p in (b["address"], b["city"], b["state"], b["country"]) if p),
                "lat": float(b["latitude"]),
                "lon": float(b["longitude"]),
                "distance_m": round(dkm * 1000.0, 1),
                "distance_km": round(dkm, 2),
                "is_demo": False,
                "demo_label": "",
                "is_registered": True,
                "indoor_navigation_available": True,
                "badge_status": "Indoor navigation available",
                "source": "CognitivePath",
            }
        )
    registered.sort(key=lambda x: x["distance_m"])

    if not _external_enabled():
        return {
            "ok": True,
            "registered_buildings": registered,
            "nearby_places": [],
            "radius_m": radius_m,
            "center": {"lat": round(lat, 6), "lon": round(lon, 6)},
            "external_status": "disabled",
            "source": "",
            "message": "External POI discovery is disabled by server configuration.",
        }

    # Priority 1: Google Places API (New) — NEVER mixed with OpenStreetMap rows to avoid duplicates
    if not q and google_maps_service.is_places_configured() and category in google_maps_service.GOOGLE_CATEGORY_TYPES:
        g_ckey = _cache_key("google_nearby_v1", {"lat": round(lat, 3), "lon": round(lon, 3), "r": radius_m, "cat": category})
        g_cached, g_src = (None, None) if refresh else _get_cached(g_ckey)
        if g_cached:
            g_filtered = _recompute_and_filter_nearby(g_cached, lat, lon, radius_m, ref_district="", limit=limit)
            return {
                "ok": True,
                "registered_buildings": registered,
                "nearby_places": g_filtered,
                "radius_m": radius_m,
                "center": {"lat": round(lat, 6), "lon": round(lon, 6)},
                "external_status": "cached",
                "provider": "google",
                "source": g_src or "Google Places (Cached)",
                "message": _nearby_empty_message(category, radius_km) if (not g_filtered and not registered) else "",
            }
        g_places, g_st, _ = google_maps_service.search_nearby_places(lat, lon, category=category, radius_m=radius_m, limit=min(limit, 20))
        if g_st == "ok" and g_places:
            _set_cached(g_ckey, "google_nearby_v1", g_places, "Google Places (Cached)", BUILDING_CACHE_HOURS)
            g_filtered = _recompute_and_filter_nearby(g_places, lat, lon, radius_m, ref_district="", limit=limit)
            return {
                "ok": True,
                "registered_buildings": registered,
                "nearby_places": g_filtered,
                "radius_m": radius_m,
                "center": {"lat": round(lat, 6), "lon": round(lon, 6)},
                "external_status": "ok",
                "provider": "google",
                "source": "Google Places (Live)",
                "message": "",
            }
        if g_st in ("rate_limited", "auth_error", "unavailable"):
            logger.info("Google Places unavailable (%s) — falling back to OpenStreetMap/Wikidata", g_st)

    # Determine search terms for real OSM Nominatim bounded viewbox lookup
    if q:
        terms = (q,)
    elif category and category != "All" and category in NEARBY_CATEGORY_TERMS:
        terms = NEARBY_CATEGORY_TERMS[category]
    elif category and category != "All":
        terms = (category,)
    else:
        terms = ("hospital", "college", "pharmacy", "railway station", "bank", "library")

    # Resolve user's district ONLY for transparent boundary labeling (never mutates result districts!)
    ref_district = ""
    try:
        rev_ck = _cache_key("nominatim_rev_v2", {"lat": round(lat, 5), "lon": round(lon, 5)})
        rev_cached, _ = _get_cached(rev_ck)
        if isinstance(rev_cached, dict):
            ref_district = (rev_cached.get("district") or "").strip()
    except Exception:
        ref_district = ""

    ckey = _recompute_cache_key_nearby(lat, lon, radius_m, terms, category)
    cached, cached_src = (None, None) if refresh else _get_cached(ckey)
    if cached:
        filtered = _recompute_and_filter_nearby(cached, lat, lon, radius_m, ref_district=ref_district, limit=limit, category=category)
        filtered = _enrich_missing_addresses(filtered, category=category, max_live=0)
        return {
            "ok": True,
            "registered_buildings": registered,
            "nearby_places": filtered,
            "radius_m": radius_m,
            "center": {"lat": round(lat, 6), "lon": round(lon, 6)},
            "external_status": "cached",
            "source": cached_src or "OpenStreetMap (Cached)",
            "message": _nearby_empty_message(category, radius_km) if (not filtered and not registered) else "",
        }

    vb = _nominatim_viewbox(lat, lon, radius_m)
    discovered = []
    sources_used = []
    provider_statuses = []
    err_msgs = []

    # 1. Query OpenStreetMap Overpass FIRST for all configured POI categories (and "All")
    #    (preserves unnamed brand/operator ATMs, atm=yes tags, untagged BANK/ATM nodes, and exact addr:full street addresses!)
    if not q and (category in CATEGORY_OSM_TAGS or category in ("", "All")):
        ov_hits, ov_st, ov_msg = _search_overpass_buildings(
            lat=lat,
            lon=lon,
            radius_m=radius_m,
            category=category,
            q="",
            city="",
            district="",
            state="",
            country="",
        )
        provider_statuses.append(ov_st)
        if ov_hits:
            sources_used.append("OpenStreetMap Overpass")
            discovered.extend(ov_hits)
        elif ov_st in ("unavailable", "rate_limited") and ov_msg:
            err_msgs.append(ov_msg)

    # 2. Komoot Photon bounded bbox search (rescues mis-tagged real buildings like Linga Global School!)
    ph_hits, ph_st = _photon_bbox_search(lat, lon, radius_m, terms, category)
    provider_statuses.append(ph_st)
    if ph_hits:
        sources_used.append("OpenStreetMap Photon")
        discovered.extend(ph_hits)

    # 3. OpenStreetMap Nominatim bounded viewbox (adds extra named & local-language amenities)
    nom_added = False
    nom_st = "skipped"
    for term in terms[:3]:
        try:
            _polite_wait()
            resp = requests.get(
                NOMINATIM_SEARCH_URL,
                params={
                    "q": term,
                    "format": "jsonv2",
                    "addressdetails": 1,
                    "viewbox": vb,
                    "bounded": 1,
                    "limit": 40,
                    "accept-language": "en",
                },
                headers={"User-Agent": USER_AGENT},
                timeout=REQUEST_TIMEOUT_S + 2,
            )
            if resp.status_code == 429:
                logger.warning("Nominatim search HTTP 429 for term=%r", term)
                nom_st = "rate_limited"
                err_msgs.append("Map search is temporarily busy.")
                break
            if not resp.ok:
                logger.warning("Nominatim search HTTP %d for term=%r", resp.status_code, term)
                nom_st = "unavailable"
                err_msgs.append("Map search is temporarily unavailable.")
                continue

            nom_st = "ok"
            items = resp.json() if isinstance(resp.json(), list) else []
            for it in items:
                if "lat" not in it or "lon" not in it:
                    continue
                named_raw = (it.get("name") or "").strip()
                raw_name = (named_raw or (it.get("display_name") or "").split(",")[0]).strip()
                if not raw_name:
                    continue
                low_name = raw_name.lower()
                if low_name in ("hospital", "clinic", "pharmacy", "bank", "atm", "school", "college", "university") and len(items) > 1:
                    continue
                if not named_raw and re.search(r"\b(street|st|road|rd|lane|ln|avenue|ave|highway|hwy)\b\.?", low_name):
                    continue
                if not q and category and category != "All" and not _matches_nearby_category(it, category, raw_name):
                    continue
                plat = float(it["lat"])
                plon = float(it["lon"])
                dkm = _haversine_km(lat, lon, plat, plon)
                dm = round(dkm * 1000.0, 1)
                if dm > float(radius_m):
                    continue

                addr = it.get("address") or {}
                raw_type = (it.get("type") or it.get("addresstype") or "").replace("_", " ").title()
                is_atm_nom = (it.get("type") or "").lower() == "atm"
                inferred_cat = (
                    category if (category and category != "All")
                    else _infer_category(f"{raw_name} {raw_type} {term}", fallback=raw_type or "Place")
                )
                actual_district = (addr.get("state_district") or "").strip()
                actual_subdistrict = (addr.get("county") or "").strip()
                nom_added = True
                discovered.append(
                    {
                        "external_id": f"osm:{it.get('osm_type', '')}:{it.get('osm_id', '')}",
                        "name": raw_name,
                        "category": inferred_cat,
                        "osm_type": "ATM" if is_atm_nom else raw_type,
                        "is_atm": is_atm_nom,
                        "address": it.get("display_name") or "",
                        "address_available": bool(addr.get("road") or addr.get("postcode")),
                        "city": addr.get("city") or addr.get("town") or addr.get("village") or "",
                        "subdistrict": actual_subdistrict,
                        "district": actual_district or actual_subdistrict,
                        "district_is_county_fallback": bool(not actual_district and actual_subdistrict),
                        "state": addr.get("state") or "",
                        "postcode": addr.get("postcode") or "",
                        "country": addr.get("country") or "",
                        "lat": round(plat, 6),
                        "lon": round(plon, 6),
                        "distance_m": dm,
                        "distance_km": round(dkm, 2),
                        "is_registered": False,
                        "indoor_navigation_available": False,
                        "badge_status": "Building discovered",
                        "source": "OpenStreetMap Nominatim",
                    }
                )
        except requests.RequestException as exc:
            logger.warning("Nominatim search error for term=%r: %s", term, exc)
            nom_st = "unavailable"
            err_msgs.append("Map search is temporarily unavailable.")

    provider_statuses.append(nom_st)
    if nom_added:
        sources_used.append("OpenStreetMap Nominatim")

    # 4. Wikidata SPARQL nearby fallback (finds verified institutions missing OSM tags,
    #    such as Kalasalingam Academy of Research and Education inside 1 km of Krishnankoil!)
    if not q and category in WIKIDATA_NEARBY_TYPES and len(discovered) < 4:
        wd_near, wd_near_st = _search_wikidata_nearby(lat, lon, radius_m, category)
        provider_statuses.append(wd_near_st)
        if wd_near:
            sources_used.append("Wikidata")
            discovered.extend(wd_near)

    if category == "Religious Buildings":
        discovered = [d for d in discovered if not _is_religious_mistag(d.get("name") or "")]
    discovered = _spatial_dedupe_items(discovered)
    discovered.sort(key=lambda x: (x["distance_m"], (x.get("name") or "").lower()))
    source_str = " + ".join(dict.fromkeys(sources_used))

    if discovered:
        _set_cached(ckey, "nearby_places_v7", discovered, f"{source_str} (Cached)", BUILDING_CACHE_HOURS)
        status = "ok"
        err_msg = ""
    elif "ok" in provider_statuses:
        status = "ok"
        err_msg = ""
    elif "rate_limited" in provider_statuses:
        stale_data, stale_src = _get_cached_stale(ckey)
        if stale_data:
            filtered = _recompute_and_filter_nearby(stale_data, lat, lon, radius_m, ref_district=ref_district, limit=limit, category=category)
            return {
                "ok": True,
                "registered_buildings": registered,
                "nearby_places": filtered,
                "radius_m": radius_m,
                "center": {"lat": round(lat, 6), "lon": round(lon, 6)},
                "external_status": "cached",
                "source": stale_src or "Saved Cache",
                "message": "Showing saved cached results because live map services are temporarily busy.",
            }
        status = "rate_limited"
        err_msg = "Live map services are temporarily busy. Please wait a moment and click Refresh."
    else:
        stale_data, stale_src = _get_cached_stale(ckey)
        if stale_data:
            filtered = _recompute_and_filter_nearby(stale_data, lat, lon, radius_m, ref_district=ref_district, limit=limit, category=category)
            return {
                "ok": True,
                "registered_buildings": registered,
                "nearby_places": filtered,
                "radius_m": radius_m,
                "center": {"lat": round(lat, 6), "lon": round(lon, 6)},
                "external_status": "cached",
                "source": stale_src or "Saved Cache",
                "message": "Showing saved cached results because live map services are temporarily unavailable.",
            }
        logger.warning("All nearby providers unavailable for (%s, %s) cat=%r r=%s (%s)", lat, lon, category, radius_m, "; ".join(err_msgs))
        status = "unavailable"
        err_msg = "Live map services are temporarily unavailable. Please try again in a moment."

    final_places = _recompute_and_filter_nearby(discovered, lat, lon, radius_m, ref_district=ref_district, limit=limit, category=category)
    final_places = _enrich_missing_addresses(final_places, category=category, max_live=2 if category != "Hospitals and Clinics" else 4)
    sparse_note = ""
    if status == "ok" and len(final_places) <= 2 and not err_msg:
        if not final_places:
            sparse_note = _nearby_empty_message(category, radius_km) + " Map coverage may be incomplete in this area."
        else:
            sparse_note = "Map coverage may be incomplete in this area; some local places may not be listed yet."
    return {
        "ok": True,
        "registered_buildings": registered,
        "nearby_places": final_places,
        "radius_m": radius_m,
        "center": {"lat": round(lat, 6), "lon": round(lon, 6)},
        "external_status": status,
        "source": f"{source_str} (Live)" if (final_places and status == "ok") else "",
        "message": err_msg or sparse_note,
    }


def search_destinations_near(q: str, lat: float | None = None, lon: float | None = None, limit: int = 12) -> dict:
    """
    Manual destination autocomplete for ANY real building, college, hospital, office,
    railway station, airport, village, town, or city worldwide — biased near user's live GPS.
    Never automatically selects a destination.
    """
    q = (q or "").strip()
    if len(q) < 2:
        return {"ok": True, "results": [], "external_status": "idle"}

    results = []
    seen = set()

    # 1. Registered CognitivePath buildings (Supabase)
    ql_dest = q.strip().lower()
    try:
        raw_b = (
            get_supabase_admin()
            .table("buildings")
            .select("id, name, code, category, address, city, state, country, latitude, longitude, is_demo")
            .neq("status", "archived")
            .eq("is_demo", 0)
            .execute()
            .data
            or []
        )
        reg_rows = [
            b
            for b in raw_b
            if any(ql_dest in str(b.get(k) or "").lower() for k in ("name", "code", "address", "city", "category"))
        ][:5]
    except Exception:
        reg_rows = []
    for b in reg_rows:
        blat, blon = b["latitude"], b["longitude"]
        dkm = _haversine_km(lat, lon, float(blat), float(blon)) if (lat is not None and lon is not None and blat is not None and blon is not None) else None
        key = b["name"].lower()
        seen.add(key)
        results.append(
            {
                "id": f"cp:building:{b['id']}",
                "name": b["name"],
                "category": b["category"],
                "address": ", ".join(p for p in (b["address"], b["city"], b["state"], b["country"]) if p),
                "city": b["city"] or "",
                "state": b["state"] or "",
                "country": b["country"] or "",
                "lat": blat,
                "lon": blon,
                "distance_km": round(dkm, 2) if dkm is not None else None,
                "is_registered": True,
                "building_id": b["id"],
                "building_code": b["code"],
                "indoor_navigation_available": True,
                "badge_status": "Indoor navigation available",
                "source": "CognitivePath Database",
            }
        )

    external_status = "disabled"
    external_msg = ""

    if _external_enabled():
        # Priority 1: Google Places Text Search (New) — returned alone without mixing OSM duplicates
        if google_maps_service.is_places_configured():
            g_list, g_st, _ = google_maps_service.search_text_places(q=q, lat=lat, lon=lon, limit=limit)
            if g_st == "ok" and g_list:
                for it in g_list:
                    k = (it["name"].lower(), round(it["lat"] or 0, 3), round(it["lon"] or 0, 3))
                    if k in seen:
                        continue
                    seen.add(k)
                    results.append(it)
                results.sort(key=lambda r: (
                    0 if r.get("is_registered") else 1,
                    r.get("distance_km") if r.get("distance_km") is not None else 9999.0,
                ))
                return {
                    "ok": True,
                    "query": q,
                    "results": results[: max(1, min(limit, 20))],
                    "external_status": "ok",
                    "provider": "google",
                    "source": "Google Places (Live)",
                    "message": "",
                }

        # Priority 2: Detect natural-language nearby queries ("nearby temple", "hospital near me", "nearest atm", "bank", etc.)
        is_nearby_intent, cleaned_q, generic_cat = _parse_nearby_intent(q)
        if generic_cat and lat is not None and lon is not None:
            # Query clean category tags strictly around user's real GPS (5 km first, expand to 10 km only if empty).
            # NEVER pass literal "nearby temple" as a name filter!
            nb = search_nearby_places(lat, lon, category=generic_cat, q="", radius_m=5000, limit=limit)
            places = list(nb.get("nearby_places") or [])
            used_radius_km = 5
            if not places:
                nb = search_nearby_places(lat, lon, category=generic_cat, q="", radius_m=10000, limit=limit)
                places = list(nb.get("nearby_places") or [])
                used_radius_km = 10
            for p in places:
                dist_km = p.get("distance_km")
                if dist_km is not None and float(dist_km) > 15.0:
                    continue
                k = (p["name"].lower(), round(p["lat"] or 0, 3), round(p["lon"] or 0, 3))
                if k in seen:
                    continue
                seen.add(k)
                results.append(
                    {
                        "id": p["external_id"],
                        "name": p["name"],
                        "category": p["category"],
                        "address": p["address"],
                        "city": p.get("city") or "",
                        "state": p.get("state") or "",
                        "country": p.get("country") or "",
                        "lat": p["lat"],
                        "lon": p["lon"],
                        "distance_km": p["distance_km"],
                        "is_registered": False,
                        "indoor_navigation_available": False,
                        "badge_status": "Nearby place",
                        "source": p["source"],
                    }
                )
            results.sort(key=lambda r: (0 if r.get("is_registered") else 1, r.get("distance_km") if r.get("distance_km") is not None else 9999.0))
            msg = nb.get("message", "")
            if not results and not msg:
                msg = f"No nearby {cleaned_q} found within {used_radius_km} km of your current location."
            return {
                "ok": True,
                "query": q,
                "results": results[: max(1, min(limit, 20))],
                "external_status": nb.get("external_status"),
                "message": msg,
            }

        # Effective search text strips "nearby" / "near me" so free-text search never fuzzy-matches "Nealey Road"!
        effective_q = cleaned_q if is_nearby_intent else q
        ckey = _cache_key(
            "dest_search_v3",
            {
                "q": effective_q.lower(),
                "nearby": is_nearby_intent,
                "lat": round(lat, 2) if lat is not None else None,
                "lon": round(lon, 2) if lon is not None else None,
            },
        )
        cached, cached_src = _get_cached(ckey)
        ext_items = []
        if cached:
            ext_items = []
            for raw_it in cached:
                it_copy = dict(raw_it)
                if lat is not None and lon is not None and it_copy.get("lat") is not None and it_copy.get("lon") is not None:
                    dkm_c = round(_haversine_km(lat, lon, float(it_copy["lat"]), float(it_copy["lon"])), 2)
                    if is_nearby_intent and dkm_c > 25.0:
                        continue
                    it_copy["distance_km"] = dkm_c
                ext_items.append(it_copy)
            external_status = "cached"
        else:
            # 2. If user asked "nearby <custom>" with GPS, search Nominatim STRICTLY bounded within 20 km FIRST!
            if is_nearby_intent and lat is not None and lon is not None:
                try:
                    _polite_wait()
                    nom_params = {
                        "q": effective_q,
                        "format": "jsonv2",
                        "addressdetails": 1,
                        "limit": max(10, min(limit, 20)),
                        "accept-language": "en",
                        "viewbox": _nominatim_viewbox(lat, lon, 20000),
                        "bounded": 1,
                    }
                    nom_resp = requests.get(
                        NOMINATIM_SEARCH_URL,
                        params=nom_params,
                        headers={"User-Agent": USER_AGENT},
                        timeout=REQUEST_TIMEOUT_S,
                    )
                    if nom_resp.ok and isinstance(nom_resp.json(), list):
                        for item in nom_resp.json():
                            pname = (item.get("name") or (item.get("display_name") or "").split(",")[0]).strip()
                            if not pname or item.get("lat") is None or item.get("lon") is None:
                                continue
                            plat, plon = float(item["lat"]), float(item["lon"])
                            dkm = _haversine_km(lat, lon, plat, plon)
                            if dkm > 25.0:
                                continue
                            addr_obj = item.get("address") or {}
                            raw_cat = (item.get("type") or item.get("category") or "Place").replace("_", " ").title()
                            cat = _infer_category(f"{pname} {raw_cat}", fallback=raw_cat)
                            ext_items.append(
                                {
                                    "id": f"nominatim:{item.get('osm_type','')}:{item.get('osm_id','')}",
                                    "name": pname,
                                    "category": cat,
                                    "address": item.get("display_name") or pname,
                                    "city": addr_obj.get("city") or addr_obj.get("town") or addr_obj.get("village") or addr_obj.get("county") or "",
                                    "state": addr_obj.get("state") or "",
                                    "country": addr_obj.get("country") or "",
                                    "lat": round(plat, 6),
                                    "lon": round(plon, 6),
                                    "distance_km": round(dkm, 2),
                                    "is_registered": False,
                                    "indoor_navigation_available": False,
                                    "badge_status": "Nearby place",
                                    "source": "OpenStreetMap Nominatim",
                                }
                            )
                        external_status = "ok"
                except requests.RequestException:
                    external_status = "unavailable"
                    external_msg = "Place search is temporarily unavailable."

            # 2b. Photon global search (handles prefixes, buildings, colleges, hospitals, stations, villages, cities!)
            if not is_nearby_intent or not ext_items:
                try:
                    params = {"q": effective_q, "limit": 12, "lang": "en"}
                    if lat is not None and lon is not None:
                        params["lat"] = lat
                        params["lon"] = lon
                        params["location_bias_scale"] = 0.2 if is_nearby_intent else 0.6
                    resp = requests.get(
                        PHOTON_SEARCH_URL,
                        params=params,
                        headers={"User-Agent": USER_AGENT},
                        timeout=REQUEST_TIMEOUT_S,
                    )
                    if resp.ok and isinstance(resp.json(), dict):
                        for f in resp.json().get("features") or []:
                            props = f.get("properties") or {}
                            coords = (f.get("geometry") or {}).get("coordinates") or [None, None]
                            pname = (props.get("name") or "").strip()
                            if not pname or len(coords) < 2:
                                continue
                            plon, plat = float(coords[0]), float(coords[1])
                            dkm = _haversine_km(lat, lon, plat, plon) if (lat is not None and lon is not None) else None
                            # Never return random results from another country when user asked for nearby places!
                            if is_nearby_intent and dkm is not None and dkm > 25.0:
                                continue
                            raw_cat = (props.get("osm_value") or props.get("type") or "Place").replace("_", " ").title()
                            cat = _infer_category(f"{pname} {raw_cat}", fallback=raw_cat)
                            addr_parts = [
                                props.get("street", ""),
                                props.get("city", "") or props.get("county", ""),
                                props.get("state", ""),
                                props.get("country", ""),
                            ]
                            ext_items.append(
                                {
                                    "id": f"photon:{props.get('osm_type','')}:{props.get('osm_id','')}",
                                    "name": pname,
                                    "category": cat,
                                    "address": ", ".join(p for p in addr_parts if p and p.lower() != pname.lower()) or pname,
                                    "city": props.get("city") or props.get("county") or "",
                                    "state": props.get("state") or "",
                                    "country": props.get("country") or "",
                                    "lat": round(plat, 6),
                                    "lon": round(plon, 6),
                                    "distance_km": round(dkm, 2) if dkm is not None else None,
                                    "is_registered": False,
                                    "indoor_navigation_available": False,
                                    "badge_status": "Destination found (Outdoor)",
                                    "source": "OpenStreetMap Photon",
                                }
                            )
                        external_status = "ok"
                    elif resp.status_code == 429:
                        external_status = "rate_limited"
                        external_msg = "Place search is temporarily busy. Please try again shortly."
                    else:
                        external_status = "unavailable"
                except requests.RequestException:
                    external_status = "unavailable"
                    external_msg = "Place search is temporarily unavailable."

            # 2c. OpenStreetMap Nominatim fallback when Photon returns few/no results or is unreachable
            if len(ext_items) < 4 and not is_nearby_intent:
                try:
                    _polite_wait()
                    nom_params = {
                        "q": effective_q,
                        "format": "jsonv2",
                        "addressdetails": 1,
                        "limit": 10,
                        "accept-language": "en",
                    }
                    if lat is not None and lon is not None:
                        vb = _nominatim_viewbox(lat, lon, 25000)
                        nom_params["viewbox"] = vb
                        nom_params["bounded"] = 0
                    nom_resp = requests.get(
                        NOMINATIM_SEARCH_URL,
                        params=nom_params,
                        headers={"User-Agent": USER_AGENT},
                        timeout=REQUEST_TIMEOUT_S,
                    )
                    if nom_resp.ok and isinstance(nom_resp.json(), list):
                        for item in nom_resp.json():
                            pname = (item.get("name") or (item.get("display_name") or "").split(",")[0]).strip()
                            if not pname or item.get("lat") is None or item.get("lon") is None:
                                continue
                            plat, plon = float(item["lat"]), float(item["lon"])
                            dkm = _haversine_km(lat, lon, plat, plon) if (lat is not None and lon is not None) else None
                            addr_obj = item.get("address") or {}
                            raw_cat = (item.get("type") or item.get("category") or "Place").replace("_", " ").title()
                            cat = _infer_category(f"{pname} {raw_cat}", fallback=raw_cat)
                            ext_items.append(
                                {
                                    "id": f"nominatim:{item.get('osm_type','')}:{item.get('osm_id','')}",
                                    "name": pname,
                                    "category": cat,
                                    "address": item.get("display_name") or pname,
                                    "city": addr_obj.get("city") or addr_obj.get("town") or addr_obj.get("village") or addr_obj.get("county") or "",
                                    "state": addr_obj.get("state") or "",
                                    "country": addr_obj.get("country") or "",
                                    "lat": round(plat, 6),
                                    "lon": round(plon, 6),
                                    "distance_km": round(dkm, 2) if dkm is not None else None,
                                    "is_registered": False,
                                    "indoor_navigation_available": False,
                                    "badge_status": "Destination found (Outdoor)",
                                    "source": "OpenStreetMap Nominatim",
                                }
                            )
                        if ext_items:
                            external_status = "ok"
                            external_msg = ""
                except requests.RequestException:
                    pass

            # 3. Also query Wikidata when query looks like a specific named institution/landmark (never for generic "nearby ..." searches)
            if not is_nearby_intent and len(effective_q) >= 4:
                wd_hits, wd_st, _ = _search_wikidata_buildings(
                    q, "", "", "", "", "", lat, lon
                )
                for w in wd_hits:
                    if w.get("lat") is not None and w.get("lon") is not None:
                        ext_items.append(
                            {
                                "id": w["external_id"],
                                "name": w["name"],
                                "aliases": w.get("aliases") or [],
                                "category": w["category"],
                                "address": w["address"] or w["name"],
                                "city": w.get("city") or "",
                                "state": w.get("state") or "",
                                "country": w.get("country") or "",
                                "lat": w["lat"],
                                "lon": w["lon"],
                                "distance_km": w.get("distance_km"),
                                "is_registered": False,
                                "indoor_navigation_available": False,
                                "badge_status": "Destination found (Outdoor)",
                                "source": w["source"],
                            }
                        )
                if wd_hits and external_status not in ("ok", "cached"):
                    external_status = "ok"

            if ext_items:
                _set_cached(ckey, "dest_search", ext_items, "OpenStreetMap / Wikidata (Cached)", BUILDING_CACHE_HOURS)

        for it in ext_items:
            k = (it["name"].lower(), round(it["lat"] or 0, 2), round(it["lon"] or 0, 2))
            if k in seen:
                continue
            seen.add(k)
            results.append(it)

    # Sort registered CognitivePath indoor venues first, then exact/substring match, then distance
    ql = (effective_q if is_nearby_intent else q).lower()
    results.sort(key=lambda r: (
        0 if (r.get("is_registered") and ql in (r["name"] or "").lower()) else 1,
        0 if (r["name"] or "").lower() == ql else (1 if ql in (r["name"] or "").lower() else 2),
        r.get("distance_km") if r.get("distance_km") is not None else 9999.0,
    ))
    if not results and is_nearby_intent and not external_msg:
        external_msg = f"No nearby {effective_q} found within 25 km of your current location."
    return {
        "ok": True,
        "query": q,
        "results": results[: max(1, min(limit, 20))],
        "external_status": external_status,
        "message": external_msg,
    }


def calculate_outdoor_route(
    start_lat: float,
    start_lon: float,
    end_lat: float,
    end_lon: float,
    dest_name: str = "Destination",
    mode: str = "driving",
) -> dict:
    """
    Calculate a real outdoor route between live GPS coordinates and a user-selected destination
    using OpenStreetMap OSRM. Falls back honestly to straight-line bearing distance if OSRM is unreachable.
    """
    if not (-90 <= start_lat <= 90 and -180 <= start_lon <= 180 and -90 <= end_lat <= 90 and -180 <= end_lon <= 180):
        return {"ok": False, "error": "Invalid GPS coordinates."}

    profile = "foot" if mode == "walking" else "driving"
    straight_km = _haversine_km(start_lat, start_lon, end_lat, end_lon)
    # Automatically use walking profile for short nearby trips (< 3 km) if requested
    if mode == "auto":
        profile = "foot" if straight_km <= 3.0 else "driving"

    if _external_enabled():
        # Priority 1: Google Routes API (when GOOGLE_ROUTES_API_KEY / GOOGLE_PLACES_API_KEY configured)
        if google_maps_service.is_routes_configured():
            g_route, g_st = google_maps_service.compute_route(
                start_lat, start_lon, end_lat, end_lon, dest_name=dest_name, profile=profile
            )
            if g_route and g_st == "ok":
                return g_route
            logger.info("Google Routes unavailable (%s) — falling back to OSRM", g_st)

        # Priority 2: OpenStreetMap OSRM (request alternatives when available)
        try:
            url = f"{OSRM_ROUTE_URL}/{profile}/{start_lon},{start_lat};{end_lon},{end_lat}"
            resp = requests.get(
                url,
                params={"overview": "full", "geometries": "geojson", "steps": "true", "alternatives": "true"},
                headers={"User-Agent": USER_AGENT},
                timeout=REQUEST_TIMEOUT_S + 2,
            )
            if resp.ok:
                payload = resp.json() if isinstance(resp.json(), dict) else {}
                routes = payload.get("routes") or []
                if routes:
                    def _parse_osrm_route(rt_obj):
                        rcoords = [[round(pt[1], 6), round(pt[0], 6)] for pt in ((rt_obj.get("geometry") or {}).get("coordinates") or [])]
                        rsteps = []
                        for leg in rt_obj.get("legs") or []:
                            for st in leg.get("steps") or []:
                                man = st.get("maneuver") or {}
                                mtype = man.get("type") or "continue"
                                mod = man.get("modifier") or ""
                                road = (st.get("name") or "").strip()
                                dist_m = round(float(st.get("distance") or 0), 1)
                                if mtype == "arrive":
                                    instr = f"You have reached {dest_name}. Once inside, use CognitivePath Indoor Map for floor and room directions."
                                elif mtype == "depart":
                                    dir_txt = f" {mod}" if mod else ""
                                    on_txt = f" on {road}" if road else ""
                                    instr = f"Head{dir_txt}{on_txt} for {int(dist_m)} meters."
                                elif mtype in ("turn", "continue", "end of road", "fork", "merge", "on ramp", "off ramp"):
                                    dir_txt = f"{mod} " if mod else ""
                                    on_txt = f" onto {road}" if road else ""
                                    instr = f"Turn {dir_txt}{on_txt} and proceed {int(dist_m)} meters.".replace("  ", " ")
                                elif mtype == "roundabout":
                                    ex = man.get("exit")
                                    on_txt = f" onto {road}" if road else ""
                                    instr = f"At the roundabout, take exit {ex or ''}{on_txt} ({int(dist_m)} meters).".replace("  ", " ")
                                else:
                                    on_txt = f" along {road}" if road else ""
                                    instr = f"Proceed {mod}{on_txt} for {int(dist_m)} meters.".replace("  ", " ")
                                loc = man.get("location")
                                rsteps.append(
                                    {
                                        "instruction": instr,
                                        "distance_m": dist_m,
                                        "duration_s": int(round(float(st.get("duration") or 0))),
                                        "type": mtype,
                                        "modifier": mod,
                                        "lat": loc[1] if isinstance(loc, list) and len(loc) >= 2 else None,
                                        "lon": loc[0] if isinstance(loc, list) and len(loc) >= 2 else None,
                                    }
                                )
                        return {
                            "distance_m": round(float(rt_obj.get("distance") or 0), 1),
                            "duration_s": int(round(float(rt_obj.get("duration") or 0))),
                            "coordinates": rcoords,
                            "steps": rsteps,
                        }

                    primary = _parse_osrm_route(routes[0])
                    alternatives = [_parse_osrm_route(r) for r in routes[1:3]]
                    return {
                        "ok": True,
                        "route_type": "outdoor",
                        "profile": profile,
                        "source": "OpenStreetMap OSRM",
                        "distance_m": primary["distance_m"],
                        "duration_s": primary["duration_s"],
                        "coordinates": primary["coordinates"],
                        "steps": primary["steps"],
                        "alternatives": alternatives,
                        "note": "Outdoor GPS route only. Use CognitivePath indoor floor maps, landmarks, or QR verification once inside the building.",
                    }
        except requests.RequestException:
            pass

    # Honest fallback: straight-line estimate (never pretends to be road turn-by-turn!)
    straight_m = round(straight_km * 1000.0, 1)
    est_s = int(straight_m / 1.3) if profile == "foot" else int(straight_m / 11.0)
    return {
        "ok": True,
        "route_type": "outdoor_estimate",
        "profile": profile,
        "source": "Direct Distance Estimate (OSRM Unavailable)",
        "distance_m": straight_m,
        "duration_s": est_s,
        "coordinates": [[round(start_lat, 6), round(start_lon, 6)], [round(end_lat, 6), round(end_lon, 6)]],
        "steps": [
            {
                "instruction": f"Outdoor routing server is currently unavailable. Direct distance to {dest_name} is {straight_km:.2f} km.",
                "distance_m": straight_m,
                "duration_s": est_s,
                "type": "depart",
                "modifier": "",
                "lat": start_lat,
                "lon": start_lon,
            },
            {
                "instruction": f"Destination: {dest_name}. Once you enter the building, switch to verified indoor navigation.",
                "distance_m": 0.0,
                "duration_s": 0,
                "type": "arrive",
                "modifier": "",
                "lat": end_lat,
                "lon": end_lon,
            },
        ],
        "note": "Road routing service unreachable — showing direct Haversine distance line only.",
    }
