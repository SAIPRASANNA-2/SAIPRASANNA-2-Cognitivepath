"""Supabase navigation graph, floor map payload, and admin settings access layer."""

from services.supabase_client import get_supabase_admin


def get_building_graph(building_id: int):
    sb = get_supabase_admin()
    res = sb.rpc("get_building_graph", {"p_building_id": int(building_id)}).execute()
    data = res.data or {}
    if isinstance(data, list):
        data = data[0] if data else {}
    return list(data.get("nodes") or []), list(data.get("edges") or [])


def get_floor_map_payload(floor_id: int):
    sb = get_supabase_admin()
    fid = int(floor_id)
    f_res = (
        sb.table("floors")
        .select("*, buildings(name, code, is_demo)")
        .eq("id", fid)
        .limit(1)
        .execute()
    )
    if not f_res.data:
        return None

    floor_raw = dict(f_res.data[0])
    bldg = floor_raw.pop("buildings", None) or {}
    floor_raw["building_name"] = bldg.get("name") or ""
    floor_raw["building_code"] = bldg.get("code") or ""
    floor_raw["building_is_demo"] = bldg.get("is_demo", 0)

    blk_id = floor_raw.get("block_id")
    floor_raw["block_name"] = ""
    floor_raw["block_code"] = ""
    if blk_id:
        try:
            from models.building import get_block
            blk = get_block(blk_id)
            if blk:
                floor_raw["block_name"] = blk.get("name") or ""
                floor_raw["block_code"] = blk.get("code") or ""
        except Exception:
            pass

    rooms = (
        sb.table("rooms")
        .select("*")
        .eq("floor_id", fid)
        .order("name")
        .execute()
        .data
        or []
    )
    landmarks = (
        sb.table("landmarks")
        .select("*")
        .eq("floor_id", fid)
        .order("name")
        .execute()
        .data
        or []
    )
    nodes = (
        sb.table("navigation_nodes")
        .select("*")
        .eq("floor_id", fid)
        .order("id")
        .execute()
        .data
        or []
    )

    node_ids = [n["id"] for n in nodes]
    edges_out = []
    if node_ids:
        id_csv = ",".join(str(nid) for nid in node_ids)
        e_res = (
            sb.table("navigation_edges")
            .select("*")
            .or_(f"from_node_id.in.({id_csv}),to_node_id.in.({id_csv})")
            .order("id")
            .execute()
            .data
            or []
        )
        # Fetch coordinates for all endpoint nodes (handles cross-floor edges cleanly)
        needed_ids = sorted(
            {e["from_node_id"] for e in e_res} | {e["to_node_id"] for e in e_res}
        )
        node_map = {n["id"]: n for n in nodes}
        missing_ids = [nid for nid in needed_ids if nid not in node_map]
        if missing_ids:
            extra_nodes = (
                sb.table("navigation_nodes")
                .select("id, svg_x, svg_y, floor_id")
                .in_("id", missing_ids)
                .execute()
                .data
                or []
            )
            for en in extra_nodes:
                node_map[en["id"]] = en

        for e in e_res:
            nf = node_map.get(e["from_node_id"], {})
            nt = node_map.get(e["to_node_id"], {})
            item = dict(e)
            item["x1"] = nf.get("svg_x")
            item["y1"] = nf.get("svg_y")
            item["from_floor_id"] = nf.get("floor_id")
            item["x2"] = nt.get("svg_x")
            item["y2"] = nt.get("svg_y")
            item["to_floor_id"] = nt.get("floor_id")
            edges_out.append(item)

    return {
        "floor": floor_raw,
        "rooms": [dict(r) for r in rooms],
        "landmarks": [dict(l) for l in landmarks],
        "nodes": [dict(n) for n in nodes],
        "edges": edges_out,
        "map_status": {
            "has_floor_plan_image": bool(floor_raw.get("map_image_path")),
            "has_vector_rooms": len(rooms) > 0,
            "has_nav_graph": len(nodes) > 0 and len(edges_out) > 0,
            "room_count": len(rooms),
            "node_count": len(nodes),
            "edge_count": len(edges_out),
            "map_ready": bool(floor_raw.get("map_image_path") or rooms or nodes),
        },
    }


def get_setting(key: str, default: str = "") -> str:
    try:
        sb = get_supabase_admin()
        res = (
            sb.table("admin_settings")
            .select("value")
            .eq("key", key)
            .limit(1)
            .execute()
        )
        return res.data[0]["value"] if res.data else default
    except Exception:
        return default
