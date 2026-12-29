"""Supabase buildings, floors, rooms, global locations, categories, and favorites layer."""

from collections import Counter

from services.supabase_client import get_supabase_admin


def _is_missing_schema_error(exc: Exception) -> bool:
    code = str(getattr(exc, "code", "") or "")
    msg = str(exc or "").lower()
    return code in ("PGRST205", "42P01", "42703") or "could not find the table" in msg or "building_blocks" in msg and "does not exist" in msg


def list_blocks(building_id: int | None = None, include_archived: bool = False) -> list[dict]:
    """Return internal blocks/wings for a building (gracefully empty before migration)."""
    sb = get_supabase_admin()
    try:
        q = sb.table("building_blocks").select("*")
        if building_id is not None:
            q = q.eq("building_id", int(building_id))
        if not include_archived:
            q = q.neq("status", "archived")
        rows = [dict(r) for r in (q.execute().data or [])]
    except Exception as exc:
        if _is_missing_schema_error(exc):
            return []
        raise
    rows.sort(key=lambda r: (r.get("building_id") or 0, (r.get("name") or "").lower()))
    return rows


def get_block(block_id: int | None) -> dict | None:
    if block_id is None:
        return None
    sb = get_supabase_admin()
    try:
        res = sb.table("building_blocks").select("*").eq("id", int(block_id)).limit(1).execute()
        return dict(res.data[0]) if res.data else None
    except Exception as exc:
        if _is_missing_schema_error(exc):
            return None
        raise


def _blocks_map() -> dict[int, dict]:
    try:
        return {b["id"]: b for b in list_blocks(include_archived=True)}
    except Exception:
        return {}


def _counts_by_key(table: str, key_col: str) -> Counter:
    sb = get_supabase_admin()
    res = sb.table(table).select(key_col).execute()
    return Counter(r[key_col] for r in (res.data or []) if r.get(key_col) is not None)


def list_buildings(
    search: str = "",
    city: str = "",
    category: str = "",
    country: str = "",
    state: str = "",
    include_archived: bool = False,
    include_demo: bool = True,
    include_draft: bool = True,
):
    sb = get_supabase_admin()
    q = sb.table("buildings").select("*")
    if not include_archived:
        q = q.neq("status", "archived")
    if not include_draft:
        q = q.eq("status", "active")
    if not include_demo:
        q = q.eq("is_demo", 0)
    if country.strip():
        q = q.ilike("country", country.strip())
    if state.strip():
        q = q.ilike("state", state.strip())
    if city.strip():
        q = q.ilike("city", f"%{city.strip()}%")
    if category.strip():
        q = q.ilike("category", category.strip())

    rows = [dict(r) for r in (q.execute().data or [])]
    if search.strip():
        needle = search.strip().lower()
        fields = (
            "name",
            "code",
            "organization",
            "address",
            "city",
            "state",
            "country",
            "postal_code",
            "category",
        )
        rows = [r for r in rows if any(needle in str(r.get(f) or "").lower() for f in fields)]

    floor_counts = _counts_by_key("floors", "building_id")
    room_counts = _counts_by_key("rooms", "building_id")
    lm_counts = _counts_by_key("landmarks", "building_id")

    # Map floor_id -> building_id for node_count and collect floor metadata per building
    blocks_by_id = _blocks_map()
    blocks_by_bldg: dict[int, list[dict]] = {}
    for blk in blocks_by_id.values():
        if (blk.get("status") or "").lower() != "archived":
            blocks_by_bldg.setdefault(blk["building_id"], []).append(
                {
                    "id": blk["id"],
                    "name": blk["name"],
                    "code": blk["code"],
                    "status": blk.get("status") or "draft",
                }
            )
    for blist in blocks_by_bldg.values():
        blist.sort(key=lambda x: (x.get("name") or "").lower())

    floors_data = sb.table("floors").select("*").execute().data or []
    floor_to_bldg = {f["id"]: f["building_id"] for f in floors_data}
    floors_by_bldg: dict[int, list[dict]] = {}
    for f in floors_data:
        b_info = blocks_by_id.get(f.get("block_id")) if f.get("block_id") else None
        lbl = f.get("label") or f"Floor {f.get('floor_number')}"
        floors_by_bldg.setdefault(f["building_id"], []).append(
            {
                "id": f["id"],
                "floor_number": f.get("floor_number"),
                "label": lbl,
                "block_id": f.get("block_id"),
                "block_name": b_info["name"] if b_info else "",
                "block_code": b_info["code"] if b_info else "",
            }
        )
    for b_floors in floors_by_bldg.values():
        b_floors.sort(key=lambda x: ((x.get("block_name") or "").lower(), x.get("floor_number") if x.get("floor_number") is not None else 0))

    node_rows = sb.table("navigation_nodes").select("floor_id").execute().data or []
    node_counts = Counter(floor_to_bldg.get(n["floor_id"]) for n in node_rows if n.get("floor_id") in floor_to_bldg)

    for r in rows:
        bid = r["id"]
        b_floors = floors_by_bldg.get(bid, [])
        b_blocks = blocks_by_bldg.get(bid, [])
        r["floor_count"] = floor_counts.get(bid, 0)
        r["block_count"] = len(b_blocks)
        r["blocks"] = b_blocks
        r["floors"] = b_floors
        r["floor_labels"] = [
            f"{f['block_name']} · {f['label']}" if f.get("block_name") else f["label"]
            for f in b_floors
        ]
        r["room_count"] = room_counts.get(bid, 0)
        r["landmark_count"] = lm_counts.get(bid, 0)
        r["node_count"] = node_counts.get(bid, 0)
        r["has_indoor_map"] = bool(r["floor_count"] > 0 and (r["room_count"] > 0 or r["node_count"] > 0))
        r["is_ready_for_navigation"] = bool(
            (r.get("status") or "").lower() == "active"
            and r["floor_count"] > 0
            and r["node_count"] > 0
        )

    rows.sort(key=lambda r: (int(bool(r.get("is_demo"))), (r.get("name") or "").lower()))
    return rows


def get_indoor_catalog_status() -> dict:
    """Return honest live Supabase counts for real vs draft vs demo indoor buildings."""
    sb = get_supabase_admin()
    try:
        bldgs = sb.table("buildings").select("id, status, is_demo").execute().data or []
    except Exception:
        bldgs = []
    published_real = sum(
        1 for b in bldgs if not b.get("is_demo") and (b.get("status") or "").lower() == "active"
    )
    draft_real = sum(
        1 for b in bldgs if not b.get("is_demo") and (b.get("status") or "").lower() == "draft"
    )
    demo_active = sum(
        1 for b in bldgs if b.get("is_demo") and (b.get("status") or "").lower() == "active"
    )
    try:
        req_rows = (
            sb.table("building_requests")
            .select("id")
            .eq("status", "pending")
            .execute()
            .data
            or []
        )
        pending_requests = len(req_rows)
    except Exception:
        pending_requests = 0

    return {
        "published_real_count": published_real,
        "draft_real_count": draft_real,
        "pending_request_count": pending_requests,
        "demo_available_count": demo_active,
    }


def list_countries():
    sb = get_supabase_admin()
    countries = [dict(r) for r in (sb.table("countries").select("id, name, iso_code").execute().data or [])]
    state_counts = _counts_by_key("states", "country_id")
    city_counts = _counts_by_key("cities", "country_id")
    for c in countries:
        c["state_count"] = state_counts.get(c["id"], 0)
        c["city_count"] = city_counts.get(c["id"], 0)
    countries.sort(key=lambda c: (0 if c["name"] == "India" else 1, c["name"].lower()))
    return countries


def list_states(country: str = "", country_id: int | None = None):
    sb = get_supabase_admin()
    q = sb.table("states").select("id, country_id, name, region_type, countries(name)")
    if country_id:
        q = q.eq("country_id", int(country_id))
    rows = []
    for raw in q.execute().data or []:
        c_info = raw.get("countries") or {}
        cname = c_info.get("name") or ""
        if country.strip() and cname.lower() != country.strip().lower():
            continue
        rows.append(
            {
                "id": raw["id"],
                "country_id": raw["country_id"],
                "country_name": cname,
                "name": raw["name"],
                "region_type": raw.get("region_type") or "State",
            }
        )
    rows.sort(key=lambda s: s["name"].lower())
    return rows


def list_cities(country: str = "", state: str = "", search: str = "", limit: int = 200):
    sb = get_supabase_admin()
    raw_cities = (
        sb.table("cities")
        .select("id, name, latitude, longitude, country_id, state_id, district, location_type, countries(name), states(name)")
        .execute()
        .data
        or []
    )
    bldg_rows = (
        sb.table("buildings")
        .select("city, status, is_demo")
        .neq("status", "archived")
        .eq("is_demo", 0)
        .execute()
        .data
        or []
    )
    city_bldg_counts = Counter((b.get("city") or "").strip().lower() for b in bldg_rows if b.get("city"))

    c_filter = country.strip().lower()
    s_filter = state.strip().lower()
    q_filter = search.strip().lower()
    out = []
    for ct in raw_cities:
        cname = (ct.get("countries") or {}).get("name") or ""
        sname = (ct.get("states") or {}).get("name") or ""
        if c_filter and cname.lower() != c_filter:
            continue
        if s_filter and sname.lower() != s_filter:
            continue
        if q_filter and not (
            q_filter in (ct.get("name") or "").lower()
            or q_filter in sname.lower()
            or q_filter in cname.lower()
        ):
            continue
        out.append(
            {
                "id": ct["id"],
                "name": ct["name"],
                "district": ct.get("district") or "",
                "location_type": ct.get("location_type") or "City",
                "latitude": ct.get("latitude"),
                "longitude": ct.get("longitude"),
                "country_id": ct["country_id"],
                "country_name": cname,
                "state_id": ct.get("state_id"),
                "state_name": sname,
                "building_count": city_bldg_counts.get((ct.get("name") or "").strip().lower(), 0),
            }
        )
    out.sort(key=lambda r: (-r["building_count"], r["name"].lower()))
    return out[: max(1, min(int(limit or 200), 500))]


def list_building_categories():
    sb = get_supabase_admin()
    cats = (
        sb.table("building_categories")
        .select("id, name, is_custom, description")
        .execute()
        .data
        or []
    )
    bldg_rows = sb.table("buildings").select("category, status").neq("status", "archived").execute().data or []
    counts = Counter((b.get("category") or "").strip().lower() for b in bldg_rows if b.get("category"))
    out = []
    for bc in cats:
        d = dict(bc)
        d["building_count"] = counts.get((bc.get("name") or "").strip().lower(), 0)
        out.append(d)
    out.sort(key=lambda r: (1 if r["name"] == "Other" else 0, r["name"].lower()))
    return out


def list_building_facets():
    return {
        "countries": [c["name"] for c in list_countries()],
        "states": [s["name"] for s in list_states()],
        "cities": [ct["name"] for ct in list_cities(limit=500)],
        "categories": [bc["name"] for bc in list_building_categories()],
    }


def get_building(building_id: int):
    sb = get_supabase_admin()
    res = sb.table("buildings").select("*").eq("id", int(building_id)).limit(1).execute()
    return dict(res.data[0]) if res.data else None


def list_floors(building_id: int | None = None, block_id: int | None = None):
    sb = get_supabase_admin()
    q = sb.table("floors").select("*, buildings(name)")
    if building_id is not None:
        q = q.eq("building_id", int(building_id))
    rows = q.execute().data or []

    blocks_by_id = _blocks_map()
    room_counts = _counts_by_key("rooms", "floor_id") if building_id is not None else Counter()
    node_counts = _counts_by_key("navigation_nodes", "floor_id") if building_id is not None else Counter()

    out = []
    for raw in rows:
        d = dict(raw)
        f_bid = d.get("block_id")
        if block_id is not None and f_bid != int(block_id):
            continue
        blk = blocks_by_id.get(f_bid) if f_bid else None
        d["building_name"] = (d.pop("buildings", None) or {}).get("name") or ""
        d["block_id"] = f_bid
        d["block_name"] = blk["name"] if blk else ""
        d["block_code"] = blk["code"] if blk else ""
        if building_id is not None:
            d["room_count"] = room_counts.get(d["id"], 0)
            d["node_count"] = node_counts.get(d["id"], 0)
        out.append(d)
    out.sort(key=lambda r: ((r.get("building_name") or "").lower(), (r.get("block_name") or "").lower(), r.get("floor_number") or 0))
    return out


def get_floor(floor_id: int):
    sb = get_supabase_admin()
    res = (
        sb.table("floors")
        .select("*, buildings(name, is_demo)")
        .eq("id", int(floor_id))
        .limit(1)
        .execute()
    )
    if not res.data:
        return None
    d = dict(res.data[0])
    b = d.pop("buildings", None) or {}
    d["building_name"] = b.get("name") or ""
    d["building_is_demo"] = b.get("is_demo", 0)
    return d


def list_rooms(building_id: int | None = None, floor_id: int | None = None, search: str = "", block_id: int | None = None):
    sb = get_supabase_admin()
    q = sb.table("rooms").select("*, floors(floor_number, label), buildings(name, is_demo)")
    if building_id is not None:
        q = q.eq("building_id", int(building_id))
    if floor_id is not None:
        q = q.eq("floor_id", int(floor_id))

    blocks_by_id = _blocks_map()
    floor_block_map = {}
    if blocks_by_id:
        try:
            fl_rows = sb.table("floors").select("id, block_id").execute().data or []
            floor_block_map = {f["id"]: f.get("block_id") for f in fl_rows}
        except Exception:
            floor_block_map = {}

    out = []
    needle = search.strip().lower()
    for raw in q.execute().data or []:
        d = dict(raw)
        f = d.pop("floors", None) or {}
        b = d.pop("buildings", None) or {}
        eff_block_id = d.get("block_id") or floor_block_map.get(d.get("floor_id"))
        if block_id is not None and eff_block_id != int(block_id):
            continue
        blk = blocks_by_id.get(eff_block_id) if eff_block_id else None
        d["block_id"] = eff_block_id
        d["block_name"] = blk["name"] if blk else ""
        d["block_code"] = blk["code"] if blk else ""
        d["floor_number"] = f.get("floor_number")
        d["floor_label"] = f.get("label") or ""
        d["building_name"] = b.get("name") or ""
        d["building_is_demo"] = b.get("is_demo", 0)
        if needle and not any(
            needle in str(d.get(k) or "").lower()
            for k in (
                "name",
                "code",
                "room_type",
                "keywords",
                "description",
                "block_name",
                "block_code",
                "floor_label",
                "building_name",
            )
        ) and not (
            d.get("floor_number") is not None
            and (needle == str(d.get("floor_number")) or needle == f"l{d.get('floor_number')}")
        ):
            continue
        out.append(d)
    out.sort(
        key=lambda r: (
            (r.get("building_name") or "").lower(),
            (r.get("block_name") or "").lower(),
            r.get("floor_number") if r.get("floor_number") is not None else 0,
            (r.get("name") or "").lower(),
        )
    )
    return out


def get_user_favorites(user_id: str):
    sb = get_supabase_admin()
    res = (
        sb.table("user_favorites")
        .select("created_at, rooms(*, floors(floor_number, label), buildings(name))")
        .eq("user_id", str(user_id))
        .order("created_at", desc=True)
        .execute()
    )
    out = []
    for raw in res.data or []:
        room = dict(raw.get("rooms") or {})
        if not room:
            continue
        f = room.pop("floors", None) or {}
        b = room.pop("buildings", None) or {}
        room["floor_number"] = f.get("floor_number")
        room["floor_label"] = f.get("label") or ""
        room["building_name"] = b.get("name") or ""
        room["favorited_at"] = raw.get("created_at") or ""
        out.append(room)
    return out


def ensure_location_and_category_registered(
    country_name: str = "",
    state_name: str = "",
    city_name: str = "",
    category_name: str = "",
    latitude: float | None = None,
    longitude: float | None = None,
) -> None:
    """Safely upsert newly referenced country/state/city/category rows via Supabase."""
    sb = get_supabase_admin()
    country_name = (country_name or "").strip()
    state_name = (state_name or "").strip()
    city_name = (city_name or "").strip()
    category_name = (category_name or "").strip()

    country_id = None
    if country_name:
        existing = (
            sb.table("countries").select("id").ilike("name", country_name).limit(1).execute().data
        )
        if existing:
            country_id = existing[0]["id"]
        else:
            ins = sb.table("countries").insert({"name": country_name}).execute().data
            country_id = ins[0]["id"] if ins else None

    state_id = None
    if country_id and state_name:
        existing = (
            sb.table("states")
            .select("id")
            .eq("country_id", country_id)
            .ilike("name", state_name)
            .limit(1)
            .execute()
            .data
        )
        if existing:
            state_id = existing[0]["id"]
        else:
            ins = (
                sb.table("states")
                .insert({"country_id": country_id, "name": state_name, "region_type": "Region"})
                .execute()
                .data
            )
            state_id = ins[0]["id"] if ins else None

    if country_id and city_name:
        q = sb.table("cities").select("id").eq("country_id", country_id).ilike("name", city_name)
        q = q.eq("state_id", state_id) if state_id else q.is_("state_id", "null")
        if not q.limit(1).execute().data:
            try:
                sb.table("cities").insert(
                    {
                        "country_id": country_id,
                        "state_id": state_id,
                        "name": city_name,
                        "latitude": latitude,
                        "longitude": longitude,
                    }
                ).execute()
            except Exception:
                pass

    if category_name:
        if not (
            sb.table("building_categories")
            .select("id")
            .ilike("name", category_name)
            .limit(1)
            .execute()
            .data
        ):
            try:
                sb.table("building_categories").insert(
                    {"name": category_name, "is_custom": 1, "description": "Custom category"}
                ).execute()
            except Exception:
                pass
