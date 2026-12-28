"""Supabase `landmarks` data access layer."""

from services.supabase_client import get_supabase_admin


def _flatten_landmark(row: dict, blocks_by_id: dict | None = None) -> dict:
    d = dict(row)
    floor = d.pop("floors", None) or {}
    bldg = d.pop("buildings", None) or {}
    node = d.pop("navigation_nodes", None) or {}
    d["floor_number"] = floor.get("floor_number")
    d["floor_label"] = floor.get("label") or ""
    d["building_name"] = bldg.get("name") or ""
    d["node_label"] = node.get("label") or "" if isinstance(node, dict) else ""
    blk = (blocks_by_id or {}).get(d.get("block_id")) if d.get("block_id") else None
    d["block_name"] = blk["name"] if blk else ""
    d["block_code"] = blk["code"] if blk else ""
    return d


def list_landmarks(building_id: int | None = None, floor_id: int | None = None):
    sb = get_supabase_admin()
    q = sb.table("landmarks").select(
        "*, floors(floor_number, label), buildings(name), navigation_nodes(label)"
    )
    if building_id is not None:
        q = q.eq("building_id", int(building_id))
    if floor_id is not None:
        q = q.eq("floor_id", int(floor_id))
    res = q.execute()
    try:
        from models.building import _blocks_map
        blocks_by_id = _blocks_map()
    except Exception:
        blocks_by_id = {}
    rows = [_flatten_landmark(r, blocks_by_id) for r in (res.data or [])]
    rows.sort(
        key=lambda r: (
            (r.get("building_name") or "").lower(),
            (r.get("block_name") or "").lower(),
            r.get("floor_number") if r.get("floor_number") is not None else 0,
            (r.get("name") or "").lower(),
        )
    )
    return rows


def get_landmark(landmark_id: int):
    sb = get_supabase_admin()
    res = (
        sb.table("landmarks")
        .select("*, floors(floor_number, label), buildings(name), navigation_nodes(label)")
        .eq("id", int(landmark_id))
        .limit(1)
        .execute()
    )
    if not res.data:
        return None
    try:
        from models.building import _blocks_map
        blocks_by_id = _blocks_map()
    except Exception:
        blocks_by_id = {}
    return _flatten_landmark(res.data[0], blocks_by_id)
