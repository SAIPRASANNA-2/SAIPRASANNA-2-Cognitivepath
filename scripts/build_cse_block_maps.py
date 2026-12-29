"""Build and upload 7 draft 2D SVG floor maps + indoor graph for KARE CSE Block.

Target (fixed, never creates duplicates or new buildings/blocks):
  - building_id = 3 (Kalasalingam Academy of Research and Education)
  - block_id    = 1 (CSE Block / CSE)
  - floor IDs   = 7..13 (Levels 0..6)

Strict accuracy guarantees:
  - Exactly 3 staircases per floor: Left Staircase, Right Staircase, Back Staircase.
  - ZERO lifts, ZERO invented entrances/exits, ZERO unconfirmed rooms.
  - Every SVG is clearly stamped DRAFT SCHEMATIC (geometry not surveyed).
  - Keeps building_id=3 and block_id=1 in status='draft'.
  - Does NOT touch CSE101 (block_id=2), floors.id=6, or demo buildings 1 & 2.
  - Idempotent: checks existing records before inserting.
"""

from __future__ import annotations

import json
import math
import os
import sys
from datetime import datetime, timezone
from html import escape
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# Load .env safely without printing any secret values
env_file = ROOT / ".env"
if env_file.is_file():
    for line in env_file.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))

from services.route_service import calculate_routes, validate_building_graph
from services.supabase_client import get_supabase_admin, get_supabase_config

BUILDING_ID = 3
BLOCK_ID = 1
MAP_W = 1000.0
MAP_H = 620.0
SCALE_M_PER_UNIT = 0.08  # Unsurveyed draft schematic scale

# Exact confirmed floor inventory (floor_id, floor_number, label, rooms[])
# Each room dict: (name, code, room_type, svg_x, svg_y, w, h, door_node_x, door_node_y, attach_corridor_key, is_accessible)
# Shared staircase geometry across ALL 7 floors (vertical alignment L0..L6):
#   Left Staircase:  x=70,  y=250, w=100, h=120  -> node (120, 310) -> west corridor
#   Right Staircase: x=830, y=250, w=100, h=120  -> node (880, 310) -> east corridor
#   Back Staircase:  x=435, y=82,  w=130, h=100  -> node (500, 132) -> center corridor
# Central corridor junctions across ALL 7 floors:
#   west=(280, 310), center=(500, 310), east=(720, 310)

STAIRS_TEMPLATE = [
    ("Left Staircase", "ST-L", "stairs", 70, 250, 100, 120, 120, 310, "west", 0),
    ("Right Staircase", "ST-R", "stairs", 830, 250, 100, 120, 880, 310, "east", 0),
    ("Back Staircase", "ST-B", "stairs", 435, 82, 130, 100, 500, 132, "center", 0),
]

CORRIDOR_NODES = {
    "west": ("West Corridor", 280.0, 310.0),
    "center": ("Center Corridor", 500.0, 310.0),
    "east": ("East Corridor", 720.0, 310.0),
}

FLOOR_DEFS = [
    {
        "floor_id": 7,
        "level": 0,
        "label": "Ground Floor",
        "rooms": [
            ("Seminar Hall", "SEM-0", "auditorium", 185, 390, 240, 135, 305, 458, "west", 1),
            ("Faculty Cabins", "FAC-0", "office", 445, 390, 150, 135, 520, 458, "center", 1),
            ("Lab 8001", "8001", "lab", 615, 390, 200, 135, 715, 458, "east", 1),
            *STAIRS_TEMPLATE,
        ],
    },
    *[
        {
            "floor_id": 7 + lvl,
            "level": lvl,
            "label": {
                1: "First Floor",
                2: "Second Floor",
                3: "Third Floor",
                4: "Fourth Floor",
                5: "Fifth Floor",
                6: "Sixth Floor",
            }[lvl],
            "rooms": [
                ("Lab A", f"LAB-A{lvl}", "lab", 185, 92, 210, 135, 290, 160, "west", 1),
                ("Lab B", f"LAB-B{lvl}", "lab", 605, 92, 210, 135, 710, 160, "east", 1),
                (f"Classroom 8{lvl}02", f"8{lvl}02", "room", 185, 390, 260, 135, 315, 458, "west", 1),
                (f"Classroom 8{lvl}10", f"8{lvl}10", "room", 555, 390, 260, 135, 685, 458, "east", 1),
                *STAIRS_TEMPLATE,
            ],
        }
        for lvl in range(1, 7)
    ],
]


def _stair_lines_svg(x: int, y: int, w: int, h: int, horizontal: bool) -> str:
    """Pure SVG architectural stair-tread hatch lines (no scripts)."""
    lines = []
    if horizontal:
        for i in range(1, 7):
            sx = x + (w * i / 7.0)
            lines.append(
                f'<line x1="{sx:.1f}" y1="{y + 10}" x2="{sx:.1f}" y2="{y + h - 10}" '
                f'stroke="rgba(226,139,232,0.28)" stroke-width="1.5"/>'
            )
    else:
        for i in range(1, 6):
            sy = y + (h * i / 6.0)
            lines.append(
                f'<line x1="{x + 12}" y1="{sy:.1f}" x2="{x + w - 12}" y2="{sy:.1f}" '
                f'stroke="rgba(226,139,232,0.28)" stroke-width="1.5"/>'
            )
    return "\n    ".join(lines)


def _room_style(room_type: str) -> tuple[str, str, str]:
    if room_type == "stairs":
        return "#2F1E3F", "#E28BE8", "#F8E8FF"
    if room_type == "lab":
        return "#281D45", "#C84ED0", "#F5E9FF"
    if room_type == "auditorium":
        return "#3B1E4F", "#D52B75", "#FFFFFF"
    if room_type == "office":
        return "#22203B", "#8E7BB8", "#EDE6F7"
    return "#241936", "#654477", "#FFFFFF"


def render_floor_svg(floor_def: dict) -> str:
    """Generate a clean, pure 2D architectural-style SVG floor plan (safe, no scripts)."""
    lvl = floor_def["level"]
    label = floor_def["label"]
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {int(MAP_W)} {int(MAP_H)}" width="{int(MAP_W)}" height="{int(MAP_H)}" role="img" aria-label="KARE CSE Block {escape(label)} draft schematic">',
        "  <defs>",
        '    <pattern id="bp-grid" width="40" height="40" patternUnits="userSpaceOnUse">',
        '      <path d="M 40 0 L 0 0 0 40" fill="none" stroke="rgba(232,220,239,0.06)" stroke-width="1"/>',
        "    </pattern>",
        "  </defs>",
        '  <rect x="0" y="0" width="1000" height="620" fill="#171022"/>',
        '  <rect x="0" y="0" width="1000" height="620" fill="url(#bp-grid)"/>',
        # Outer building shell
        '  <rect x="42" y="54" width="916" height="500" rx="18" fill="#1E142D" stroke="#654477" stroke-width="2.5"/>',
        # Top title + explicit DRAFT SCHEMATIC honesty stamp
        f'  <text x="58" y="34" font-family="Inter, Arial, sans-serif" font-size="16" font-weight="700" fill="#FFFFFF">KARE · CSE Block — {escape(label)} (L{lvl})</text>',
        '  <rect x="654" y="14" width="304" height="28" rx="14" fill="#3B2314" stroke="#E0A14A" stroke-width="1"/>',
        '  <text x="806" y="33" text-anchor="middle" font-family="Inter, Arial, sans-serif" font-size="11" font-weight="700" fill="#F5D393">DRAFT SCHEMATIC · Geometry Not Surveyed</text>',
        # Central horizontal corridor + vertical back-stair connector
        '  <rect x="170" y="266" width="660" height="88" rx="10" fill="#2A1C3E" stroke="rgba(232,220,239,0.22)" stroke-width="1.5"/>',
        '  <rect x="466" y="182" width="68" height="88" fill="#2A1C3E" stroke="rgba(232,220,239,0.16)" stroke-width="1.2"/>',
        '  <line x1="205" y1="310" x2="795" y2="310" stroke="rgba(232,220,239,0.22)" stroke-width="2" stroke-dasharray="6,6"/>',
        '  <line x1="500" y1="184" x2="500" y2="310" stroke="rgba(232,220,239,0.22)" stroke-width="2" stroke-dasharray="6,6"/>',
        '  <text x="500" y="315" text-anchor="middle" font-family="Inter, Arial, sans-serif" font-size="11" font-weight="700" letter-spacing="2" fill="rgba(232,220,239,0.52)">MAIN CORRIDOR</text>',
        # Back-side orientation cue (no invented entrance/exit label)
        '  <text x="500" y="73" text-anchor="middle" font-family="Inter, Arial, sans-serif" font-size="10" fill="rgba(232,220,239,0.55)">BACK SIDE</text>',
        '  <text x="500" y="544" text-anchor="middle" font-family="Inter, Arial, sans-serif" font-size="10" fill="rgba(232,220,239,0.45)">No lift configured · Use Left, Right, or Back Staircase between floors · Edit positions in Admin Studio</text>',
    ]

    # Rooms & staircases
    for name, code, rtype, x, y, w, h, _nx, _ny, _ck, _acc in floor_def["rooms"]:
        fill, stroke, text_col = _room_style(rtype)
        cx = x + w / 2.0
        cy = y + h / 2.0
        parts.append(f'  <g aria-label="{escape(name)}">')
        parts.append(
            f'    <rect x="{x}" y="{y}" width="{w}" height="{h}" rx="10" '
            f'fill="{fill}" stroke="{stroke}" stroke-width="2"/>'
        )
        if rtype == "stairs":
            is_horiz = name in ("Left Staircase", "Right Staircase")
            parts.append("    " + _stair_lines_svg(x, y, w, h, horizontal=is_horiz))
            short = name.replace(" Staircase", "")
            parts.append(
                f'    <text x="{cx:.1f}" y="{cy - 4:.1f}" text-anchor="middle" font-family="Inter, Arial, sans-serif" '
                f'font-size="12" font-weight="700" fill="{text_col}">{escape(short)}</text>'
            )
            parts.append(
                f'    <text x="{cx:.1f}" y="{cy + 14:.1f}" text-anchor="middle" font-family="Inter, Arial, sans-serif" '
                f'font-size="11" font-weight="600" fill="#E28BE8">Stairs</text>'
            )
        else:
            type_tag = {"lab": "LAB", "auditorium": "SEMINAR HALL", "office": "FACULTY", "room": "CLASSROOM"}.get(rtype, rtype.upper())
            parts.append(
                f'    <text x="{cx:.1f}" y="{cy - 4:.1f}" text-anchor="middle" font-family="Inter, Arial, sans-serif" '
                f'font-size="15" font-weight="700" fill="{text_col}">{escape(name)}</text>'
            )
            parts.append(
                f'    <text x="{cx:.1f}" y="{cy + 16:.1f}" text-anchor="middle" font-family="Inter, Arial, sans-serif" '
                f'font-size="10.5" font-weight="600" fill="rgba(232,220,239,0.72)">{escape(type_tag)} · {escape(code)}</text>'
            )
        parts.append("  </g>")

    # Footer legend
    parts.extend([
        '  <rect x="42" y="566" width="916" height="36" rx="10" fill="#1C1329" stroke="rgba(232,220,239,0.12)" stroke-width="1"/>',
        '  <rect x="64" y="577" width="14" height="14" rx="3" fill="#241936" stroke="#654477" stroke-width="1.5"/>',
        '  <text x="84" y="588" font-family="Inter, Arial, sans-serif" font-size="11" fill="#E8DCEF">Classroom</text>',
        '  <rect x="166" y="577" width="14" height="14" rx="3" fill="#281D45" stroke="#C84ED0" stroke-width="1.5"/>',
        '  <text x="186" y="588" font-family="Inter, Arial, sans-serif" font-size="11" fill="#E8DCEF">Lab</text>',
        '  <rect x="234" y="577" width="14" height="14" rx="3" fill="#3B1E4F" stroke="#D52B75" stroke-width="1.5"/>',
        '  <text x="254" y="588" font-family="Inter, Arial, sans-serif" font-size="11" fill="#E8DCEF">Seminar Hall</text>',
        '  <rect x="352" y="577" width="14" height="14" rx="3" fill="#22203B" stroke="#8E7BB8" stroke-width="1.5"/>',
        '  <text x="372" y="588" font-family="Inter, Arial, sans-serif" font-size="11" fill="#E8DCEF">Faculty Cabins</text>',
        '  <rect x="480" y="577" width="14" height="14" rx="3" fill="#2F1E3F" stroke="#E28BE8" stroke-width="1.5"/>',
        '  <text x="500" y="588" font-family="Inter, Arial, sans-serif" font-size="11" fill="#E8DCEF">Staircase (3 per floor)</text>',
        '  <text x="940" y="588" text-anchor="end" font-family="Inter, Arial, sans-serif" font-size="10.5" fill="rgba(232,220,239,0.6)">Editable Draft · Positions unverified</text>',
        "</svg>",
    ])
    return "\n".join(parts) + "\n"


def main():
    sb = get_supabase_admin()
    cfg = get_supabase_config()
    bucket_name = cfg["storage_bucket"]
    storage_bucket = sb.storage.from_(bucket_name)

    # Safety check: verify building_id=3, block_id=1, and floors 7..13 match exactly
    bldg = sb.table("buildings").select("id, status").eq("id", BUILDING_ID).limit(1).execute().data
    blk = sb.table("building_blocks").select("id, building_id, code, status").eq("id", BLOCK_ID).limit(1).execute().data
    if not bldg or not blk or blk[0]["building_id"] != BUILDING_ID or blk[0]["code"].upper() != "CSE":
        raise SystemExit(f"Safety check failed: bldg={bldg}, blk={blk}")

    fl_rows = sb.table("floors").select("id, building_id, block_id, floor_number, label").in_("id", [f["floor_id"] for f in FLOOR_DEFS]).execute().data or []
    fl_by_id = {f["id"]: f for f in fl_rows}
    for fd in FLOOR_DEFS:
        row = fl_by_id.get(fd["floor_id"])
        if not row or row["building_id"] != BUILDING_ID or row["block_id"] != BLOCK_ID or row["floor_number"] != fd["level"]:
            raise SystemExit(f"Floor safety mismatch for {fd['floor_id']}: {row}")

    local_dir = ROOT / "static" / "maps" / "cse"
    local_dir.mkdir(parents=True, exist_ok=True)
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")

    # 1. Generate & upload all 7 draft SVG maps to Supabase Storage
    uploaded_urls: dict[int, str] = {}
    for fd in FLOOR_DEFS:
        svg_text = render_floor_svg(fd)
        fname = f"kare_cse_l{fd['level']}.svg"
        (local_dir / fname).write_text(svg_text, encoding="utf-8")

        obj_path = f"maps/{fname}"
        storage_bucket.upload(
            path=obj_path,
            file=svg_text.encode("utf-8"),
            file_options={"content-type": "image/svg+xml", "upsert": "true"},
        )
        pub_url = storage_bucket.get_public_url(obj_path)
        if isinstance(pub_url, dict):
            pub_url = pub_url.get("publicUrl") or pub_url.get("public_url") or ""
        if not pub_url:
            raise SystemExit(f"Failed to get public URL for {obj_path}")
        uploaded_urls[fd["floor_id"]] = str(pub_url)

        calib = json.dumps({
            "calibrated": False,
            "layout_status": "draft_schematic",
            "geometry_verified": False,
            "has_lift": False,
            "staircases": ["Left Staircase", "Right Staircase", "Back Staircase"],
            "source_file": str(pub_url),
            "note": "Draft schematic layout based on confirmed room inventory. Exact dimensions and positions must be surveyed and adjusted in Admin Studio.",
        })
        sb.table("floors").update({
            "map_image_path": str(pub_url),
            "map_width": MAP_W,
            "map_height": MAP_H,
            "scale_meters_per_unit": SCALE_M_PER_UNIT,
            "calibration_json": calib,
        }).eq("id", fd["floor_id"]).eq("building_id", BUILDING_ID).eq("block_id", BLOCK_ID).execute()
        print(f"UPLOADED floor_id={fd['floor_id']} L{fd['level']} -> {obj_path}")

    # 2. Idempotently create navigation nodes, rooms, and edges
    existing_nodes = sb.table("navigation_nodes").select("*").in_("floor_id", [f["floor_id"] for f in FLOOR_DEFS]).execute().data or []
    node_lookup: dict[tuple[int, str], int] = {(n["floor_id"], n["label"]): n["id"] for n in existing_nodes}

    existing_rooms = sb.table("rooms").select("*").eq("building_id", BUILDING_ID).eq("block_id", BLOCK_ID).execute().data or []
    room_lookup: dict[tuple[int, str], int] = {(r["floor_id"], r["name"]): r["id"] for r in existing_rooms}

    def ensure_node(floor_id: int, label: str, ntype: str, x: float, y: float, accessible: int) -> int:
        key = (floor_id, label)
        if key in node_lookup:
            return node_lookup[key]
        ins = sb.table("navigation_nodes").insert({
            "floor_id": floor_id,
            "block_id": BLOCK_ID,
            "label": label,
            "node_type": ntype,
            "svg_x": round(x, 1),
            "svg_y": round(y, 1),
            "accessible": accessible,
            "created_at": now,
        }).execute()
        nid = ins.data[0]["id"]
        node_lookup[key] = nid
        return nid

    def ensure_room(floor_id: int, node_id: int, name: str, code: str, rtype: str, x: int, y: int, w: int, h: int, acc: int) -> int:
        key = (floor_id, name)
        if key in room_lookup:
            return room_lookup[key]
        desc = "Draft schematic placement — exact position and dimensions not yet surveyed."
        ins = sb.table("rooms").insert({
            "building_id": BUILDING_ID,
            "block_id": BLOCK_ID,
            "floor_id": floor_id,
            "node_id": node_id,
            "name": name,
            "code": code,
            "room_type": rtype,
            "description": desc,
            "svg_x": float(x),
            "svg_y": float(y),
            "width": float(w),
            "height": float(h),
            "is_accessible": acc,
            "keywords": f"cse block {name.lower()} {code.lower()}".strip(),
            "created_at": now,
        }).execute()
        rid = ins.data[0]["id"]
        room_lookup[key] = rid
        return rid

    all_node_ids = list(node_lookup.values())
    existing_edges = []
    if all_node_ids:
        existing_edges = (
            sb.table("navigation_edges")
            .select("from_node_id, to_node_id")
            .in_("from_node_id", all_node_ids)
            .execute()
            .data
            or []
        )
    edge_pairs: set[tuple[int, int]] = set()
    for e in existing_edges:
        edge_pairs.add((e["from_node_id"], e["to_node_id"]))
        edge_pairs.add((e["to_node_id"], e["from_node_id"]))

    def ensure_edge(u: int, v: int, dist_m: float, etype: str, acc: int) -> bool:
        if u == v or (u, v) in edge_pairs:
            return False
        sb.table("navigation_edges").insert({
            "from_node_id": u,
            "to_node_id": v,
            "distance_m": round(max(1.0, dist_m), 2),
            "edge_type": etype,
            "is_accessible": acc,
            "is_blocked": 0,
            "block_reason": "",
            "bidirectional": 1,
            "created_at": now,
        }).execute()
        edge_pairs.add((u, v))
        edge_pairs.add((v, u))
        return True

    stair_nodes_by_level: dict[int, dict[str, int]] = {}
    edges_created = 0

    for fd in FLOOR_DEFS:
        fid = fd["floor_id"]
        lvl = fd["level"]
        c_ids: dict[str, int] = {}
        c_pts: dict[str, tuple[float, float]] = {}

        # Corridor junctions
        for ck, (cname, cx, cy) in CORRIDOR_NODES.items():
            full_label = f"{cname} (L{lvl})"
            c_ids[ck] = ensure_node(fid, full_label, "corridor", cx, cy, 1)
            c_pts[ck] = (cx, cy)

        # Chain west <-> center <-> east
        for a, b in (("west", "center"), ("center", "east")):
            ax, ay = c_pts[a]
            bx, by = c_pts[b]
            d = math.hypot(bx - ax, by - ay) * SCALE_M_PER_UNIT
            if ensure_edge(c_ids[a], c_ids[b], d, "corridor", 1):
                edges_created += 1

        # Rooms + 3 staircases
        stair_nodes_by_level[lvl] = {}
        for name, code, rtype, x, y, w, h, nx, ny, ck, acc in fd["rooms"]:
            ntype = "stairs" if rtype == "stairs" else "room"
            node_label = f"{name} (L{lvl})"
            nid = ensure_node(fid, node_label, ntype, float(nx), float(ny), acc)
            ensure_room(fid, nid, name, code, rtype, x, y, w, h, acc)
            cx, cy = c_pts[ck]
            d = math.hypot(float(nx) - cx, float(ny) - cy) * SCALE_M_PER_UNIT
            if ensure_edge(nid, c_ids[ck], d, "corridor", acc):
                edges_created += 1
            if rtype == "stairs":
                stair_nodes_by_level[lvl][name] = nid

    # Vertical staircase connections between consecutive floors (L0<->L1 ... L5<->L6)
    vert_edges = 0
    for lvl in range(0, 6):
        for sname in ("Left Staircase", "Right Staircase", "Back Staircase"):
            u = stair_nodes_by_level[lvl][sname]
            v = stair_nodes_by_level[lvl + 1][sname]
            if ensure_edge(u, v, 5.0, "stairs", 0):
                vert_edges += 1
                edges_created += 1

    # 3. Verification
    val = validate_building_graph(BUILDING_ID)
    total_nodes = len(sb.table("navigation_nodes").select("id").in_("floor_id", [f["floor_id"] for f in FLOOR_DEFS]).execute().data or [])
    total_rooms = len(sb.table("rooms").select("id").eq("building_id", BUILDING_ID).eq("block_id", BLOCK_ID).execute().data or [])
    print("\n=== SUMMARY ===")
    print(f"FLOORS_UPDATED: {len(uploaded_urls)} (IDs 7..13)")
    print(f"TOTAL_ROOMS: {total_rooms}")
    print(f"TOTAL_NODES: {total_nodes}")
    print(f"NEW_EDGES_CREATED: {edges_created} (vertical staircase created={vert_edges})")
    print(f"GRAPH_VALIDATION: {json.dumps(val)}")

    # Route tests: same-floor (L0 Seminar Hall -> Lab 8001) & multi-floor (L0 Seminar Hall -> L6 Classroom 8610)
    l0_sem = node_lookup[(7, "Seminar Hall (L0)")]
    l0_lab = node_lookup[(7, "Lab 8001 (L0)")]
    l6_cls = node_lookup[(13, "Classroom 8610 (L6)")]
    r_same = calculate_routes(BUILDING_ID, l0_sem, l0_lab, accessible_only=False)
    r_multi = calculate_routes(BUILDING_ID, l0_sem, l6_cls, accessible_only=False)
    r_acc_blocked = calculate_routes(BUILDING_ID, l0_sem, l6_cls, accessible_only=True)
    print("ROUTE_SAME_FLOOR:", r_same.get("ok"), (r_same.get("primary_route") or {}).get("total_distance_m"), "m")
    pr_m = r_multi.get("primary_route") or {}
    print("ROUTE_MULTI_FLOOR_L0_TO_L6:", r_multi.get("ok"), pr_m.get("total_distance_m"), "m floors=", [f["floor_number"] for f in pr_m.get("floors_visited", [])], "steps=", len(pr_m.get("steps", [])))
    print("ROUTE_MULTI_ACCESSIBLE_NO_LIFT:", r_acc_blocked.get("ok"), r_acc_blocked.get("error", ""))

    # Verify untouched records
    print("KARE_STATUS:", sb.table("buildings").select("id, status").eq("id", 3).execute().data)
    print("CSE_BLOCK_STATUS:", sb.table("building_blocks").select("id, code, status").eq("id", 1).execute().data)
    print("CSE101_UNTOUCHED:", sb.table("building_blocks").select("id, code, status").eq("id", 2).execute().data)
    print("FLOOR_6_UNTOUCHED:", sb.table("floors").select("id, block_id, floor_number, label, map_image_path").eq("id", 6).execute().data)


if __name__ == "__main__":
    main()
