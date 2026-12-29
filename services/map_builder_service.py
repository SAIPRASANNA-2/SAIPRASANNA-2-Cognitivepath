"""AI-Assisted Indoor Map Builder — OpenCV Floor-Plan Analysis, Template Copy & Progress Report.

Uses existing project stack only (OpenCV 5.0 + NumPy + optional Tesseract OCR + Supabase).
Zero paid APIs, zero fabricated rooms, zero silent DB writes.
Every extracted candidate is returned with `verified: False` for explicit admin approval.
"""

from __future__ import annotations

import math
import os
import re
from datetime import datetime, timezone
from typing import Any

import cv2
import numpy as np

from models.building import get_building, get_floor, list_floors, list_rooms
from models.landmark import list_landmarks
from models.navigation import get_building_graph
from services.landmark_service import PYTESSERACT_IMPORTED, _find_tesseract_binary
from services.route_service import validate_building_graph
from services.supabase_client import get_supabase_admin

try:
    import pytesseract  # type: ignore
except ImportError:
    pytesseract = None


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def _extract_ocr_label(crop_bgr: np.ndarray) -> str:
    """Run optional local Tesseract OCR on a room bounding box (returns '' when unavailable)."""
    if not PYTESSERACT_IMPORTED or pytesseract is None:
        return ""
    tess_bin = _find_tesseract_binary()
    if not tess_bin:
        return ""
    try:
        pytesseract.pytesseract.tesseract_cmd = tess_bin
        gray = cv2.cvtColor(crop_bgr, cv2.COLOR_BGR2GRAY)
        if gray.shape[0] < 40 or gray.shape[1] < 40:
            return ""
        clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
        enhanced = clahe.apply(gray)
        _, bw = cv2.threshold(enhanced, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
        text = pytesseract.image_to_string(bw, config="--psm 6").strip()
        cleaned = re.sub(r"\s+", " ", text).strip(" |_-:;")
        return cleaned[:48] if len(cleaned) >= 2 else ""
    except Exception:
        return ""


def _guess_room_type(label: str) -> str:
    low = (label or "").lower()
    if any(k in low for k in ("stair", "st-", "steps")):
        return "stairs"
    if any(k in low for k in ("lift", "elevator")):
        return "lift"
    if any(k in low for k in ("lab", "laboratory")):
        return "lab"
    if any(k in low for k in ("seminar", "auditorium", "hall")):
        return "auditorium"
    if any(k in low for k in ("faculty", "cabin", "office", "hod")):
        return "office"
    if any(k in low for k in ("entrance", "exit", "gate")):
        return "entrance"
    if any(k in low for k in ("library",)):
        return "library"
    if any(k in low for k in ("toilet", "restroom", "washroom", "wc")):
        return "restroom"
    return "room"


def _iou(a: tuple[int, int, int, int], b: tuple[int, int, int, int]) -> float:
    ax1, ay1, aw, ah = a
    bx1, by1, bw, bh = b
    ix1, iy1 = max(ax1, bx1), max(ay1, by1)
    ix2, iy2 = min(ax1 + aw, bx1 + bw), min(ay1 + ah, by1 + bh)
    inter = max(0, ix2 - ix1) * max(0, iy2 - iy1)
    if inter <= 0:
        return 0.0
    union = aw * ah + bw * bh - inter
    return inter / max(1, union)


def analyze_floor_plan_image(
    image_bytes: bytes,
    filename: str = "",
    map_width: float = 1000.0,
    map_height: float = 620.0,
) -> dict[str, Any]:
    """Extract editable room & corridor candidates from a PNG/JPG/WebP floor plan using OpenCV.

    Never writes to Supabase and never claims unverified positions are accurate blueprints.
    """
    ext = (os.path.splitext(filename or "")[1] or "").lower().lstrip(".")
    if ext == "pdf":
        return {
            "ok": False,
            "error": (
                "Direct PDF rasterization is not installed in this serverless environment. "
                "Export the floor-plan page as PNG or JPG (300 DPI recommended) and upload it here for OpenCV analysis."
            ),
            "requires_png_export": True,
        }
    if ext == "svg":
        return {
            "ok": False,
            "error": (
                "SVG vector plans are already rendered directly as crisp floor maps. "
                "Use the interactive editor to add or adjust rooms, or upload a PNG/JPG scan for contour extraction."
            ),
        }
    if not image_bytes:
        return {"ok": False, "error": "Uploaded file is empty."}

    arr = np.frombuffer(image_bytes, dtype=np.uint8)
    img = cv2.imdecode(arr, cv2.IMREAD_COLOR)
    if img is None:
        return {"ok": False, "error": "Unable to decode image. Upload a valid PNG, JPG, or WebP floor plan."}

    h, w = img.shape[:2]
    total_area = float(h * w)
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    blur = cv2.GaussianBlur(gray, (5, 5), 0)

    # Detect crisp architectural walls via adaptive threshold + light closing
    edges = cv2.Canny(blur, 50, 150)
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (3, 3))
    closed = cv2.morphologyEx(edges, cv2.MORPH_CLOSE, kernel, iterations=2)

    contours, hierarchy = cv2.findContours(closed, cv2.RETR_TREE, cv2.CHAIN_APPROX_SIMPLE)
    ocr_available = bool(PYTESSERACT_IMPORTED and pytesseract is not None and _find_tesseract_binary())

    raw_boxes: list[tuple[int, int, int, int, float]] = []
    for cnt in contours:
        x, y, bw, bh = cv2.boundingRect(cnt)
        area = float(bw * bh)
        # Skip tiny noise & outer border shell (> 65% of full canvas)
        if area < total_area * 0.012 or area > total_area * 0.65:
            continue
        aspect = max(bw, bh) / max(1.0, min(bw, bh))
        if aspect > 8.0:
            continue
        peri = cv2.arcLength(cnt, True)
        approx = cv2.approxPolyDP(cnt, 0.04 * peri, True)
        rect_score = 0.8 if (4 <= len(approx) <= 8) else 0.55
        raw_boxes.append((x, y, bw, bh, rect_score))

    # Deduplicate overlapping contours (keep tighter/better rectangle)
    raw_boxes.sort(key=lambda b: (b[2] * b[3]), reverse=False)
    kept: list[tuple[int, int, int, int, float]] = []
    for cand in raw_boxes:
        if any(_iou(cand[:4], k[:4]) > 0.65 for k in kept):
            continue
        kept.append(cand)
        if len(kept) >= 40:
            break

    sx = float(map_width) / float(w)
    sy = float(map_height) / float(h)
    candidates: list[dict[str, Any]] = []
    corridors: list[dict[str, Any]] = []

    for idx, (x, y, bw, bh, score) in enumerate(kept, start=1):
        aspect = max(bw, bh) / max(1.0, min(bw, bh))
        mapped = {
            "svg_x": round(x * sx, 1),
            "svg_y": round(y * sy, 1),
            "width": max(40.0, round(bw * sx, 1)),
            "height": max(40.0, round(bh * sy, 1)),
        }
        if aspect >= 3.6:
            corridors.append(
                {
                    "temp_id": f"cor-{len(corridors) + 1}",
                    "label": f"Corridor Band #{len(corridors) + 1}",
                    "suggested_name": "",
                    "suggested_code": "",
                    "suggested_type": "facility",
                    "ocr_detected": False,
                    "needs_label": True,
                    **mapped,
                    "confidence": round(score * 0.85, 2),
                    "source": "opencv_contour_only",
                    "verified": False,
                }
            )
            continue

        ocr_text = _extract_ocr_label(img[y : y + bh, x : x + bw]) if ocr_available else ""
        suggested_type = _guess_room_type(ocr_text) if ocr_text else "room"
        candidates.append(
            {
                "temp_id": f"rm-{idx}",
                "label": f"Boundary #{idx}",
                "suggested_name": ocr_text if ocr_text else "",
                "suggested_code": "",
                "suggested_type": suggested_type,
                "ocr_detected": bool(ocr_text),
                "needs_label": not bool(ocr_text),
                **mapped,
                "door_node_x": round(mapped["svg_x"] + mapped["width"] / 2.0, 1),
                "door_node_y": round(mapped["svg_y"] + mapped["height"] / 2.0, 1),
                "confidence": round(score, 2),
                "source": "opencv_contour+ocr" if ocr_text else "opencv_contour_only",
                "verified": False,
            }
        )

    return {
        "ok": True,
        "image_size": {"width": w, "height": h},
        "target_canvas": {"width": map_width, "height": map_height},
        "ocr_available": ocr_available,
        "candidates": candidates,
        "corridors": corridors,
        "note": (
            "OpenCV extracts rectangle geometry only — it is NOT OCR and does not read room names. "
            "Verify, adjust, and enter real room numbers and names before confirming."
        ),
    }


def renumber_room_for_level(text: str, source_level: int, target_level: int) -> str:
    """Suggest floor-numbered classroom updates (e.g., 8102 on L1 -> 8202 on L2; leaves 'Lab A' unchanged)."""
    if not text or source_level == target_level:
        return text
    # Match 4-digit codes like 8102 where second digit matches source_level (0..9)
    pattern = re.compile(rf"\b(\d){source_level}(\d{{2}})\b")
    return pattern.sub(rf"\g<1>{target_level}\g<2>", text)


def preview_floor_template_copy(
    source_floor_id: int,
    target_floor_ids: list[int],
    auto_renumber: bool = True,
) -> dict[str, Any]:
    """Preview copying a floor's room/node/corridor structure without modifying Supabase."""
    src_floor = get_floor(source_floor_id)
    if not src_floor:
        return {"ok": False, "error": "Source floor not found."}
    bid = src_floor["building_id"]
    src_lvl = int(src_floor["floor_number"])

    all_floors = {f["id"]: f for f in list_floors(bid)}
    src_rooms = list_rooms(building_id=bid, floor_id=source_floor_id)
    all_nodes, all_edges = get_building_graph(bid)
    src_nodes = [n for n in all_nodes if n["floor_id"] == source_floor_id]
    src_node_ids = {n["id"] for n in src_nodes}
    src_intra_edges = [
        e for e in all_edges if e["from_node_id"] in src_node_ids and e["to_node_id"] in src_node_ids
    ]

    targets_preview = []
    for tfid in target_floor_ids:
        tf = all_floors.get(int(tfid))
        if not tf or tf["id"] == source_floor_id:
            continue
        t_lvl = int(tf["floor_number"])
        existing_names = {r["name"].strip().lower() for r in list_rooms(building_id=bid, floor_id=tf["id"])}
        planned_rooms = []
        skipped_rooms = []
        for rm in src_rooms:
            new_name = renumber_room_for_level(rm["name"], src_lvl, t_lvl) if auto_renumber else rm["name"]
            new_code = renumber_room_for_level(rm.get("code") or "", src_lvl, t_lvl) if auto_renumber else (rm.get("code") or "")
            if new_name.strip().lower() in existing_names:
                skipped_rooms.append(new_name)
            else:
                planned_rooms.append(
                    {
                        "source_room_id": rm["id"],
                        "name": new_name,
                        "code": new_code,
                        "room_type": rm["room_type"],
                        "svg_x": rm["svg_x"],
                        "svg_y": rm["svg_y"],
                        "width": rm["width"],
                        "height": rm["height"],
                        "is_accessible": bool(rm.get("is_accessible", 1)),
                    }
                )
        targets_preview.append(
            {
                "floor_id": tf["id"],
                "floor_number": t_lvl,
                "label": tf["label"],
                "block_id": tf.get("block_id"),
                "block_name": tf.get("block_name") or "",
                "rooms_to_create": planned_rooms,
                "rooms_skipped_existing": skipped_rooms,
                "nodes_to_copy": len(src_nodes),
                "intra_edges_to_copy": len(src_intra_edges),
            }
        )

    return {
        "ok": True,
        "source_floor": {
            "id": src_floor["id"],
            "level": src_lvl,
            "label": src_floor["label"],
            "room_count": len(src_rooms),
            "node_count": len(src_nodes),
            "intra_edge_count": len(src_intra_edges),
        },
        "targets": targets_preview,
        "auto_renumber": auto_renumber,
        "note": "Review every suggested room name/number before applying. Existing rooms are never overwritten.",
    }


def apply_floor_template_copy(
    source_floor_id: int,
    target_floor_ids: list[int],
    auto_renumber: bool = True,
) -> dict[str, Any]:
    """Idempotently copy a source floor's nodes, rooms, and intra-floor corridor edges to target floors."""
    preview = preview_floor_template_copy(source_floor_id, target_floor_ids, auto_renumber=auto_renumber)
    if not preview.get("ok"):
        return preview

    sb = get_supabase_admin()
    src_floor = get_floor(source_floor_id)
    bid = src_floor["building_id"]
    src_lvl = int(src_floor["floor_number"])
    src_rooms = list_rooms(building_id=bid, floor_id=source_floor_id)
    all_nodes, all_edges = get_building_graph(bid)
    src_nodes = [n for n in all_nodes if n["floor_id"] == source_floor_id]
    src_node_ids = {n["id"] for n in src_nodes}
    src_intra_edges = [
        e for e in all_edges if e["from_node_id"] in src_node_ids and e["to_node_id"] in src_node_ids
    ]

    now = _utc_now()
    summary = []
    for t in preview["targets"]:
        tfid = t["floor_id"]
        t_lvl = t["floor_number"]
        t_blk = t.get("block_id")

        existing_nodes = (
            sb.table("navigation_nodes").select("id, label").eq("floor_id", tfid).execute().data or []
        )
        node_by_label = {n["label"].strip().lower(): n["id"] for n in existing_nodes}
        src_to_new_node: dict[int, int] = {}
        nodes_created = 0

        for sn in src_nodes:
            new_lbl = renumber_room_for_level(sn["label"], src_lvl, t_lvl) if auto_renumber else sn["label"]
            new_lbl = re.sub(rf"\(L{src_lvl}\)", f"(L{t_lvl})", new_lbl)
            key = new_lbl.strip().lower()
            if key in node_by_label:
                src_to_new_node[sn["id"]] = node_by_label[key]
                continue
            payload = {
                "floor_id": tfid,
                "label": new_lbl,
                "node_type": sn["node_type"],
                "svg_x": sn["svg_x"],
                "svg_y": sn["svg_y"],
                "accessible": sn.get("accessible", 1),
                "created_at": now,
            }
            if t_blk is not None:
                payload["block_id"] = t_blk
            ins = sb.table("navigation_nodes").insert(payload).execute()
            new_nid = ins.data[0]["id"]
            node_by_label[key] = new_nid
            src_to_new_node[sn["id"]] = new_nid
            nodes_created += 1

        existing_rooms = (
            sb.table("rooms").select("name").eq("building_id", bid).eq("floor_id", tfid).execute().data or []
        )
        existing_rnames = {r["name"].strip().lower() for r in existing_rooms}
        rooms_created = 0
        for sr in src_rooms:
            new_name = renumber_room_for_level(sr["name"], src_lvl, t_lvl) if auto_renumber else sr["name"]
            if new_name.strip().lower() in existing_rnames:
                continue
            new_code = renumber_room_for_level(sr.get("code") or "", src_lvl, t_lvl) if auto_renumber else (sr.get("code") or "")
            mapped_nid = src_to_new_node.get(sr["node_id"]) if sr.get("node_id") else None
            r_payload = {
                "building_id": bid,
                "floor_id": tfid,
                "node_id": mapped_nid,
                "name": new_name,
                "code": new_code,
                "room_type": sr["room_type"],
                "description": f"Copied from {src_floor['label']} template — verify exact position on this floor.",
                "svg_x": sr["svg_x"],
                "svg_y": sr["svg_y"],
                "width": sr["width"],
                "height": sr["height"],
                "is_accessible": sr.get("is_accessible", 1),
                "keywords": f"{new_name.lower()} {new_code.lower()}".strip(),
                "created_at": now,
            }
            if t_blk is not None:
                r_payload["block_id"] = t_blk
            sb.table("rooms").insert(r_payload).execute()
            existing_rnames.add(new_name.strip().lower())
            rooms_created += 1

        t_nids = list(src_to_new_node.values())
        existing_e = (
            sb.table("navigation_edges").select("from_node_id, to_node_id").in_("from_node_id", t_nids).execute().data or []
            if t_nids
            else []
        )
        epairs = set()
        for e in existing_e:
            epairs.add((e["from_node_id"], e["to_node_id"]))
            epairs.add((e["to_node_id"], e["from_node_id"]))
        edges_created = 0
        for se in src_intra_edges:
            nu = src_to_new_node.get(se["from_node_id"])
            nv = src_to_new_node.get(se["to_node_id"])
            if not nu or not nv or nu == nv or (nu, nv) in epairs:
                continue
            sb.table("navigation_edges").insert(
                {
                    "from_node_id": nu,
                    "to_node_id": nv,
                    "distance_m": se["distance_m"],
                    "edge_type": se["edge_type"],
                    "is_accessible": se.get("is_accessible", 1),
                    "is_blocked": 0,
                    "block_reason": "",
                    "bidirectional": se.get("bidirectional", 1),
                    "created_at": now,
                }
            ).execute()
            epairs.add((nu, nv))
            epairs.add((nv, nu))
            edges_created += 1

        summary.append(
            {
                "floor_id": tfid,
                "label": t["label"],
                "nodes_created": nodes_created,
                "rooms_created": rooms_created,
                "edges_created": edges_created,
            }
        )

    return {"ok": True, "summary": summary, "validation": validate_building_graph(bid)}


def get_building_setup_progress(building_id: int) -> dict[str, Any]:
    """Return an honest pre-publish configuration progress checklist."""
    bldg = get_building(building_id)
    if not bldg:
        return {"ok": False, "error": "Building not found."}
    floors = list_floors(building_id)
    rooms = list_rooms(building_id=building_id)
    lms = list_landmarks(building_id=building_id)
    val = validate_building_graph(building_id)

    maps_uploaded = sum(1 for f in floors if f.get("map_image_path"))
    unlinked_rooms = [r["name"] for r in rooms if not r.get("node_id")]
    qr_lms = [lm for lm in lms if lm.get("qr_code_value")]
    unlinked_qr = [lm["name"] for lm in qr_lms if not lm.get("node_id")]

    checks = [
        {"key": "coordinates", "label": "Building Location Coordinates", "passed": bldg.get("latitude") is not None and bldg.get("longitude") is not None},
        {"key": "floors", "label": f"Floors Created ({len(floors)})", "passed": len(floors) > 0},
        {"key": "maps", "label": f"Floor Plans Uploaded ({maps_uploaded}/{len(floors)})", "passed": len(floors) > 0 and maps_uploaded == len(floors)},
        {"key": "rooms", "label": f"Rooms Registered ({len(rooms)})", "passed": len(rooms) > 0 and len(unlinked_rooms) == 0},
        {"key": "graph", "label": f"Navigation Graph Connected ({val['node_count']} nodes, {val['edge_count']} edges)", "passed": bool(val.get("healthy"))},
        {"key": "stair_or_lift", "label": f"Floor-to-Floor Connections ({val['cross_floor_edges']} stair / {val['accessible_cross_floor_edges']} step-free)", "passed": len(floors) <= 1 or val["cross_floor_edges"] > 0},
        {"key": "step_free", "label": f"Step-Free Lift / Ramp Access ({val['accessible_cross_floor_edges']})", "passed": len(floors) <= 1 or val["accessible_cross_floor_edges"] > 0},
        {"key": "qr", "label": f"QR Landmarks Linked ({len(qr_lms) - len(unlinked_qr)}/{len(qr_lms)})", "passed": len(qr_lms) > 0 and len(unlinked_qr) == 0},
    ]

    next_actions = []
    if len(floors) == 0:
        next_actions.append("Add floor records for each block.")
    if maps_uploaded < len(floors):
        next_actions.append("Upload floor plans for every remaining floor.")
    if len(rooms) == 0:
        next_actions.append("Add rooms and destinations (or analyze a floor plan).")
    if unlinked_rooms:
        next_actions.append(f"Link {len(unlinked_rooms)} unlinked room(s) to navigation nodes.")
    if not val.get("healthy"):
        next_actions.append("Connect navigation points until graph validation passes.")
    if len(floors) > 1 and val["accessible_cross_floor_edges"] == 0:
        next_actions.append("Accessible floor-to-floor connection required (currently staircase-only).")
    if len(qr_lms) == 0:
        next_actions.append("Register physical QR landmarks for reliable indoor start confirmation.")

    required_keys = {"coordinates", "floors", "maps", "rooms", "graph"}
    ready = all(c["passed"] for c in checks if c["key"] in required_keys) and len(unlinked_qr) == 0

    return {
        "ok": True,
        "building": {"id": bldg["id"], "name": bldg["name"], "status": bldg.get("status")},
        "checks": checks,
        "ready_to_publish": ready,
        "next_actions": next_actions,
    }


# ---------------- Visual Floor Plan Editor Validation & Batch Save ----------------
VALID_ROOM_TYPES = {
    "department", "room", "facility", "entrance", "exit", "restroom",
    "lab", "office", "auditorium", "library", "stairs", "lift", "reception",
}
VALID_NODE_TYPES = {
    "corridor", "room", "entrance", "exit", "stairs", "lift", "landmark", "junction",
}
VALID_EDGE_TYPES = {"corridor", "stairs", "lift", "entrance", "ramp"}
VALID_LANDMARK_TYPES = {
    "sign", "qr", "entrance", "stairs", "lift", "department",
    "facility", "exit", "reception", "lab", "library",
}


def segment_intersects_rect_interior(
    x1: float,
    y1: float,
    x2: float,
    y2: float,
    rx: float,
    ry: float,
    rw: float,
    rh: float,
    margin: float = 4.0,
) -> bool:
    """Liang-Barsky segment vs. inset rectangle check for deterministic wall-crossing guard."""
    if rw <= margin * 2 or rh <= margin * 2:
        return False
    min_x, max_x = rx + margin, rx + rw - margin
    min_y, max_y = ry + margin, ry + rh - margin
    dx, dy = x2 - x1, y2 - y1
    t0, t1 = 0.0, 1.0
    for p, q in ((-dx, x1 - min_x), (dx, max_x - x1), (-dy, y1 - min_y), (dy, max_y - y1)):
        if abs(p) < 1e-9:
            if q < 0:
                return False
        else:
            r = q / p
            if p < 0:
                if r > t1:
                    return False
                if r > t0:
                    t0 = r
            else:
                if r < t0:
                    return False
                if r < t1:
                    t1 = r
    return t0 < t1 - 1e-6


def _point_in_rect(px: float, py: float, rx: float, ry: float, rw: float, rh: float, pad: float = 6.0) -> bool:
    return (rx - pad) <= px <= (rx + rw + pad) and (ry - pad) <= py <= (ry + rh + pad)


def _is_corridor_zone(room: dict[str, Any]) -> bool:
    rtype = str(room.get("room_type") or "").lower()
    name = str(room.get("name") or "").lower()
    kw = str(room.get("keywords") or "").lower()
    return rtype == "facility" and ("corridor" in name or "corridor" in kw or "hallway" in name)


def validate_floor_editor_state(
    floor_id: int,
    building_id: int,
    rooms: list[dict[str, Any]],
    nodes: list[dict[str, Any]],
    edges: list[dict[str, Any]],
    landmarks: list[dict[str, Any]],
    map_width: float = 1000.0,
    map_height: float = 620.0,
    external_nodes: dict[str, dict[str, Any]] | None = None,
    external_qr_values: dict[str, tuple[int, str]] | None = None,
) -> dict[str, Any]:
    """Validate floor-editor geometry, duplicates, connectivity, and wall crossings before saving."""
    errors: list[str] = []
    warnings: list[str] = []
    disconnected_node_ids: list[str] = []
    wall_crossing_edges: list[dict[str, Any]] = []

    node_by_id: dict[str, dict[str, Any]] = {}
    for n in nodes:
        nid = str(n.get("id"))
        node_by_id[nid] = n
        label = (n.get("label") or "").strip()
        if not label:
            errors.append(f"Navigation node {nid} is missing a label.")
        ntype = (n.get("node_type") or "corridor").strip().lower()
        if ntype not in VALID_NODE_TYPES:
            errors.append(f"Node '{label or nid}' has invalid type '{ntype}'.")
        try:
            nx, ny = float(n.get("svg_x")), float(n.get("svg_y"))
            if nx < 0 or ny < 0 or nx > map_width or ny > map_height:
                errors.append(f"Node '{label or nid}' ({nx:.0f}, {ny:.0f}) lies outside floor bounds ({map_width:.0f}×{map_height:.0f}).")
        except (TypeError, ValueError):
            errors.append(f"Node '{label or nid}' has invalid coordinates.")

    ext_nodes = {str(k): v for k, v in (external_nodes or {}).items()}
    all_nodes_lookup = {**ext_nodes, **node_by_id}

    seen_room_names: set[str] = set()
    seen_room_codes: set[str] = set()
    valid_rooms_for_wall: list[dict[str, Any]] = []
    for r in rooms:
        name = (r.get("name") or "").strip()
        if not name:
            errors.append("Every room boundary must have a name.")
            continue
        key = name.lower()
        if key in seen_room_names:
            errors.append(f"Duplicate room name on this floor: '{name}'.")
        seen_room_names.add(key)

        code = (r.get("code") or "").strip()
        if code:
            ckey = code.lower()
            if ckey in seen_room_codes:
                errors.append(f"Duplicate room number on this floor: '{code}'.")
            seen_room_codes.add(ckey)

        rtype = (r.get("room_type") or "room").strip().lower()
        if rtype not in VALID_ROOM_TYPES:
            errors.append(f"Room '{name}' has invalid category '{rtype}'.")
        try:
            rx, ry = float(r.get("svg_x")), float(r.get("svg_y"))
            rw, rh = float(r.get("width")), float(r.get("height"))
            if rw < 16 or rh < 16:
                errors.append(f"Room '{name}' boundary is too small (minimum 16×16).")
            elif rx < 0 or ry < 0 or (rx + rw) > map_width + 1 or (ry + rh) > map_height + 1:
                errors.append(f"Room '{name}' boundary extends outside floor bounds ({map_width:.0f}×{map_height:.0f}).")
            else:
                valid_rooms_for_wall.append({**r, "_rx": rx, "_ry": ry, "_rw": rw, "_rh": rh})
        except (TypeError, ValueError):
            errors.append(f"Room '{name}' has invalid boundary coordinates.")

        rnid = r.get("node_id")
        if rnid in (None, ""):
            warnings.append(f"Room '{name}' is not linked to a navigation node yet.")
        elif str(rnid) not in all_nodes_lookup:
            errors.append(f"Room '{name}' references a navigation node that does not exist in this building.")

    degree: dict[str, int] = {str(n.get("id")): 0 for n in nodes}
    seen_pairs: set[tuple[str, str]] = set()
    for e in edges:
        eid = str(e.get("id") or "")
        u = str(e.get("from_node_id") or "")
        v = str(e.get("to_node_id") or "")
        etype = (e.get("edge_type") or "corridor").strip().lower()
        if etype not in VALID_EDGE_TYPES:
            errors.append(f"Edge {eid or f'{u}->{v}'} has invalid type '{etype}'.")
            continue
        if not u or not v or u not in all_nodes_lookup or v not in all_nodes_lookup:
            errors.append(f"Edge {eid or f'{u}->{v}'} references a missing navigation node.")
            continue
        if u == v:
            errors.append(f"Self-loop connection detected on node '{all_nodes_lookup[u].get('label', u)}'.")
            continue
        try:
            dist = float(e.get("distance_m"))
            if dist <= 0:
                errors.append(f"Edge {all_nodes_lookup[u].get('label', u)} ↔ {all_nodes_lookup[v].get('label', v)} must have positive distance.")
        except (TypeError, ValueError):
            errors.append(f"Edge {all_nodes_lookup[u].get('label', u)} ↔ {all_nodes_lookup[v].get('label', v)} has invalid distance.")

        pair = (min(u, v), max(u, v))
        if pair in seen_pairs:
            errors.append(f"Duplicate connection between '{all_nodes_lookup[u].get('label', u)}' and '{all_nodes_lookup[v].get('label', v)}'.")
        seen_pairs.add(pair)

        if u in degree:
            degree[u] += 1
        if v in degree:
            degree[v] += 1

        nu, nv = all_nodes_lookup[u], all_nodes_lookup[v]
        fu = int(nu.get("floor_id") or floor_id)
        fv = int(nv.get("floor_id") or floor_id)
        if fu != fv:
            if etype not in ("stairs", "lift"):
                errors.append(
                    f"Cross-floor edge '{nu.get('label', u)}' ↔ '{nv.get('label', v)}' must use type 'stairs' or 'lift'."
                )
            continue

        # Same-floor wall-crossing check against unrelated room rectangles
        if fu == int(floor_id) and etype in ("corridor", "ramp", "entrance"):
            try:
                x1, y1 = float(nu["svg_x"]), float(nu["svg_y"])
                x2, y2 = float(nv["svg_x"]), float(nv["svg_y"])
            except (KeyError, TypeError, ValueError):
                continue
            for rm in valid_rooms_for_wall:
                if _is_corridor_zone(rm):
                    continue
                rnid_str = str(rm.get("node_id") or "")
                # Skip rooms directly owned by either endpoint or containing either endpoint
                if rnid_str in (u, v):
                    continue
                if _point_in_rect(x1, y1, rm["_rx"], rm["_ry"], rm["_rw"], rm["_rh"]) or _point_in_rect(
                    x2, y2, rm["_rx"], rm["_ry"], rm["_rw"], rm["_rh"]
                ):
                    continue
                if segment_intersects_rect_interior(x1, y1, x2, y2, rm["_rx"], rm["_ry"], rm["_rw"], rm["_rh"], margin=6.0):
                    msg = (
                        f"Blocked path: '{nu.get('label', u)}' ↔ '{nv.get('label', v)}' "
                        f"cuts through '{rm['name']}' boundary."
                    )
                    errors.append(msg)
                    wall_crossing_edges.append({"edge_id": eid, "from_node_id": u, "to_node_id": v, "room_name": rm["name"], "reason": msg})
                    break

    for nid, deg in degree.items():
        if deg == 0:
            disconnected_node_ids.append(nid)
            warnings.append(f"Disconnected node: '{node_by_id[nid].get('label', nid)}' has no corridor/stair/lift connections.")

    seen_qr: set[str] = set()
    ext_qr = {k.lower(): v for k, v in (external_qr_values or {}).items()}
    for lm in landmarks:
        name = (lm.get("name") or "").strip()
        if not name:
            errors.append("Every landmark must have a name.")
            continue
        ltype = (lm.get("landmark_type") or "sign").strip().lower()
        if ltype not in VALID_LANDMARK_TYPES:
            errors.append(f"Landmark '{name}' has invalid type '{ltype}'.")
        try:
            lx, ly = float(lm.get("svg_x")), float(lm.get("svg_y"))
            if lx < 0 or ly < 0 or lx > map_width or ly > map_height:
                errors.append(f"Landmark '{name}' ({lx:.0f}, {ly:.0f}) lies outside floor bounds.")
        except (TypeError, ValueError):
            errors.append(f"Landmark '{name}' has invalid coordinates.")
        lnid = lm.get("node_id")
        if lnid in (None, ""):
            warnings.append(f"Landmark '{name}' is not linked to a navigation node yet.")
        elif str(lnid) not in all_nodes_lookup:
            errors.append(f"Landmark '{name}' references a missing navigation node.")
        qr = (lm.get("qr_code_value") or "").strip()
        if qr:
            qlow = qr.lower()
            if qlow in seen_qr:
                errors.append(f"Duplicate QR code on this floor: '{qr}'.")
            elif qlow in ext_qr:
                errors.append(f"QR code '{qr}' is already used by landmark '{ext_qr[qlow][1]}'.")
            seen_qr.add(qlow)

    return {
        "ok": True,
        "valid": len(errors) == 0,
        "errors": errors,
        "warnings": warnings,
        "disconnected_node_ids": disconnected_node_ids,
        "wall_crossing_edges": wall_crossing_edges,
        "stats": {
            "rooms": len(rooms),
            "nodes": len(nodes),
            "edges": len(edges),
            "landmarks": len(landmarks),
            "disconnected_nodes": len(disconnected_node_ids),
            "wall_crossings": len(wall_crossing_edges),
        },
    }


def _is_temp_id(val: Any) -> bool:
    return isinstance(val, str) and (val.startswith("tmp") or not val.strip().isdigit())


def _safe_int(val: Any) -> int | None:
    if val in (None, ""):
        return None
    if isinstance(val, int):
        return val
    s = str(val).strip()
    if s.isdigit() or (s.startswith("-") and s[1:].isdigit()):
        return int(s)
    return None


def save_floor_editor_changeset(
    building_id: int,
    floor_id: int,
    changeset: dict[str, Any],
) -> tuple[dict[str, Any], int]:
    """Validate and save an explicit Visual Floor Plan Editor changeset without modifying other floors."""
    sb = get_supabase_admin()
    f_rows = sb.table("floors").select("*").eq("id", floor_id).eq("building_id", building_id).limit(1).execute().data
    if not f_rows:
        return {"ok": False, "error": "Floor does not belong to this building."}, 404
    floor = f_rows[0]
    floor_block_id = floor.get("block_id")

    fl_upd = changeset.get("floor_updates") or {}
    map_width = float(fl_upd.get("map_width") or floor.get("map_width") or 1000.0)
    map_height = float(fl_upd.get("map_height") or floor.get("map_height") or 620.0)
    scale_m = float(fl_upd.get("scale_meters_per_unit") or floor.get("scale_meters_per_unit") or 0.08)
    if map_width <= 0 or map_height <= 0 or scale_m <= 0:
        return {"ok": False, "error": "Floor dimensions and scale must be positive numbers."}, 400

    # Load current DB state for this floor + sibling nodes in same building
    cur_rooms = sb.table("rooms").select("*").eq("building_id", building_id).eq("floor_id", floor_id).execute().data or []
    cur_nodes = sb.table("navigation_nodes").select("*").eq("floor_id", floor_id).execute().data or []
    cur_lms = sb.table("landmarks").select("*").eq("building_id", building_id).eq("floor_id", floor_id).execute().data or []
    bldg_floors = sb.table("floors").select("id, floor_number, label").eq("building_id", building_id).execute().data or []
    other_floor_ids = [f["id"] for f in bldg_floors if f["id"] != floor_id]
    ext_node_rows = (
        sb.table("navigation_nodes").select("id, floor_id, label, node_type, svg_x, svg_y").in_("floor_id", other_floor_ids).execute().data or []
        if other_floor_ids
        else []
    )
    ext_nodes_map = {str(n["id"]): n for n in ext_node_rows}
    all_floor_node_ids = [n["id"] for n in cur_nodes]
    cur_edges_raw = []
    if all_floor_node_ids:
        e_from = sb.table("navigation_edges").select("*").in_("from_node_id", all_floor_node_ids).execute().data or []
        e_to = sb.table("navigation_edges").select("*").in_("to_node_id", all_floor_node_ids).execute().data or []
        seen_e = set()
        for e in e_from + e_to:
            if e["id"] not in seen_e:
                cur_edges_raw.append(e)
                seen_e.add(e["id"])

    # External QR codes across all other landmarks in DB
    all_qr_rows = sb.table("landmarks").select("id, floor_id, name, qr_code_value").execute().data or []
    ext_qr = {
        str(r["qr_code_value"]).strip().lower(): (r["id"], r["name"])
        for r in all_qr_rows
        if r.get("qr_code_value") and int(r.get("floor_id") or 0) != floor_id
    }

    # Build merged post-save preview state for strict validation BEFORE writing
    rooms_sec = changeset.get("rooms") or {}
    nodes_sec = changeset.get("nodes") or {}
    edges_sec = changeset.get("edges") or {}
    lms_sec = changeset.get("landmarks") or {}

    del_room_ids = {str(x) for x in (rooms_sec.get("delete_ids") or [])}
    del_node_ids = {str(x) for x in (nodes_sec.get("delete_ids") or [])}
    del_edge_ids = {str(x) for x in (edges_sec.get("delete_ids") or [])}
    del_lm_ids = {str(x) for x in (lms_sec.get("delete_ids") or [])}

    merged_nodes: dict[str, dict[str, Any]] = {
        str(n["id"]): dict(n) for n in cur_nodes if str(n["id"]) not in del_node_ids
    }
    for n in nodes_sec.get("upsert") or []:
        nid = str(n.get("id"))
        merged_nodes[nid] = {**merged_nodes.get(nid, {}), **n, "id": nid, "floor_id": floor_id}

    merged_rooms: dict[str, dict[str, Any]] = {
        str(r["id"]): dict(r) for r in cur_rooms if str(r["id"]) not in del_room_ids
    }
    for r in rooms_sec.get("upsert") or []:
        rid = str(r.get("id"))
        merged_rooms[rid] = {**merged_rooms.get(rid, {}), **r, "id": rid, "building_id": building_id, "floor_id": floor_id}

    merged_edges: dict[str, dict[str, Any]] = {
        str(e["id"]): dict(e)
        for e in cur_edges_raw
        if str(e["id"]) not in del_edge_ids
        and str(e["from_node_id"]) not in del_node_ids
        and str(e["to_node_id"]) not in del_node_ids
    }
    for e in edges_sec.get("upsert") or []:
        eid = str(e.get("id"))
        merged_edges[eid] = {**merged_edges.get(eid, {}), **e, "id": eid}

    merged_lms: dict[str, dict[str, Any]] = {
        str(l["id"]): dict(l) for l in cur_lms if str(l["id"]) not in del_lm_ids
    }
    for l in lms_sec.get("upsert") or []:
        lid = str(l.get("id"))
        merged_lms[lid] = {**merged_lms.get(lid, {}), **l, "id": lid, "building_id": building_id, "floor_id": floor_id}

    validation = validate_floor_editor_state(
        floor_id=floor_id,
        building_id=building_id,
        rooms=list(merged_rooms.values()),
        nodes=list(merged_nodes.values()),
        edges=list(merged_edges.values()),
        landmarks=list(merged_lms.values()),
        map_width=map_width,
        map_height=map_height,
        external_nodes=ext_nodes_map,
        external_qr_values=ext_qr,
    )
    if not validation["valid"]:
        return {"ok": False, "error": validation["errors"][0], "errors": validation["errors"], "warnings": validation["warnings"], "validation": validation}, 400

    # Apply changes safely: deletes (edges -> unlink/delete rooms/landmarks -> nodes), then upserts
    now = _utc_now()
    summary = {"nodes_saved": 0, "rooms_saved": 0, "edges_saved": 0, "landmarks_saved": 0, "deleted": 0}
    node_id_map: dict[str, int] = {}
    room_id_map: dict[str, int] = {}
    edge_id_map: dict[str, int] = {}
    lm_id_map: dict[str, int] = {}

    def _resolve_nid(raw_nid: Any) -> int | None:
        if raw_nid in (None, ""):
            return None
        key = str(raw_nid)
        if key in node_id_map:
            return node_id_map[key]
        return _safe_int(raw_nid)

    # 1. Explicit deletions (scoped strictly to this floor/building)
    for eid in del_edge_ids:
        iid = _safe_int(eid)
        if iid:
            sb.table("navigation_edges").delete().eq("id", iid).execute()
            summary["deleted"] += 1
    for lid in del_lm_ids:
        iid = _safe_int(lid)
        if iid:
            sb.table("landmarks").delete().eq("id", iid).eq("floor_id", floor_id).eq("building_id", building_id).execute()
            summary["deleted"] += 1
    for rid in del_room_ids:
        iid = _safe_int(rid)
        if iid:
            sb.table("rooms").delete().eq("id", iid).eq("floor_id", floor_id).eq("building_id", building_id).execute()
            summary["deleted"] += 1
    for nid in del_node_ids:
        iid = _safe_int(nid)
        if iid:
            sb.table("navigation_nodes").delete().eq("id", iid).eq("floor_id", floor_id).execute()
            summary["deleted"] += 1

    # 2. Floor scale / dimension update (only when explicitly changed)
    if fl_upd and ("scale_meters_per_unit" in fl_upd or "map_width" in fl_upd or "map_height" in fl_upd):
        sb.table("floors").update(
            {
                "map_width": round(map_width, 1),
                "map_height": round(map_height, 1),
                "scale_meters_per_unit": round(scale_m, 4),
            }
        ).eq("id", floor_id).eq("building_id", building_id).execute()

    # 3. Nodes upsert (temp IDs mapped first so rooms/edges/landmarks link cleanly)
    for n in nodes_sec.get("upsert") or []:
        raw_id = str(n.get("id"))
        payload = {
            "floor_id": floor_id,
            "label": (n.get("label") or "").strip(),
            "node_type": (n.get("node_type") or "corridor").strip().lower(),
            "svg_x": round(float(n.get("svg_x")), 1),
            "svg_y": round(float(n.get("svg_y")), 1),
            "accessible": 1 if n.get("accessible", (n.get("node_type") or "") != "stairs") else 0,
        }
        if floor_block_id is not None:
            payload["block_id"] = floor_block_id
        if _is_temp_id(raw_id):
            payload["created_at"] = now
            ins = sb.table("navigation_nodes").insert(payload).execute().data[0]
            node_id_map[raw_id] = int(ins["id"])
        else:
            iid = _safe_int(raw_id)
            if iid:
                sb.table("navigation_nodes").update(payload).eq("id", iid).eq("floor_id", floor_id).execute()
                node_id_map[raw_id] = iid
        summary["nodes_saved"] += 1

    # 4. Rooms upsert
    for r in rooms_sec.get("upsert") or []:
        raw_id = str(r.get("id"))
        rtype = (r.get("room_type") or "room").strip().lower()
        name = (r.get("name") or "").strip()
        code = (r.get("code") or "").strip()
        kw = (r.get("keywords") or f"{name.lower()} {code.lower()}").strip()
        payload = {
            "building_id": building_id,
            "floor_id": floor_id,
            "node_id": _resolve_nid(r.get("node_id")),
            "name": name,
            "code": code,
            "room_type": rtype,
            "description": (r.get("description") or "").strip(),
            "svg_x": round(float(r.get("svg_x")), 1),
            "svg_y": round(float(r.get("svg_y")), 1),
            "width": round(float(r.get("width")), 1),
            "height": round(float(r.get("height")), 1),
            "is_accessible": 1 if r.get("is_accessible", rtype != "stairs") else 0,
            "keywords": kw,
        }
        if floor_block_id is not None:
            payload["block_id"] = floor_block_id
        if _is_temp_id(raw_id):
            payload["created_at"] = now
            ins = sb.table("rooms").insert(payload).execute().data[0]
            room_id_map[raw_id] = int(ins["id"])
        else:
            iid = _safe_int(raw_id)
            if iid:
                sb.table("rooms").update(payload).eq("id", iid).eq("floor_id", floor_id).eq("building_id", building_id).execute()
                room_id_map[raw_id] = iid
        summary["rooms_saved"] += 1

    # 5. Edges upsert
    for e in edges_sec.get("upsert") or []:
        raw_id = str(e.get("id"))
        u_id = _resolve_nid(e.get("from_node_id"))
        v_id = _resolve_nid(e.get("to_node_id"))
        if not u_id or not v_id or u_id == v_id:
            continue
        etype = (e.get("edge_type") or "corridor").strip().lower()
        payload = {
            "from_node_id": u_id,
            "to_node_id": v_id,
            "distance_m": round(float(e.get("distance_m")), 2),
            "edge_type": etype,
            "is_accessible": 1 if e.get("is_accessible", etype != "stairs") else 0,
            "is_blocked": 1 if e.get("is_blocked") else 0,
            "block_reason": (e.get("block_reason") or "").strip(),
            "bidirectional": 1 if e.get("bidirectional", True) else 0,
        }
        if _is_temp_id(raw_id):
            payload["created_at"] = now
            ins = sb.table("navigation_edges").insert(payload).execute().data[0]
            edge_id_map[raw_id] = int(ins["id"])
        else:
            iid = _safe_int(raw_id)
            if iid:
                sb.table("navigation_edges").update(payload).eq("id", iid).execute()
                edge_id_map[raw_id] = iid
        summary["edges_saved"] += 1

    # 6. Landmarks upsert
    for lm in lms_sec.get("upsert") or []:
        raw_id = str(lm.get("id"))
        name = (lm.get("name") or "").strip()
        qr_val = (lm.get("qr_code_value") or "").strip() or None
        payload = {
            "building_id": building_id,
            "floor_id": floor_id,
            "node_id": _resolve_nid(lm.get("node_id")),
            "name": name,
            "sign_text": (lm.get("sign_text") or name).strip().upper(),
            "landmark_type": (lm.get("landmark_type") or ("qr" if qr_val else "sign")).strip().lower(),
            "qr_code_value": qr_val,
            "svg_x": round(float(lm.get("svg_x")), 1),
            "svg_y": round(float(lm.get("svg_y")), 1),
            "description": (lm.get("description") or "").strip(),
            "confidence_threshold": min(0.99, max(0.3, float(lm.get("confidence_threshold") or 0.65))),
        }
        if floor_block_id is not None:
            payload["block_id"] = floor_block_id
        if _is_temp_id(raw_id):
            payload["created_at"] = now
            ins = sb.table("landmarks").insert(payload).execute().data[0]
            lm_id_map[raw_id] = int(ins["id"])
        else:
            iid = _safe_int(raw_id)
            if iid:
                sb.table("landmarks").update(payload).eq("id", iid).eq("floor_id", floor_id).eq("building_id", building_id).execute()
                lm_id_map[raw_id] = iid
        summary["landmarks_saved"] += 1

    return {
        "ok": True,
        "summary": summary,
        "id_map": {"nodes": node_id_map, "rooms": room_id_map, "edges": edge_id_map, "landmarks": lm_id_map},
        "warnings": validation["warnings"],
        "validation": validation,
        "building_graph": validate_building_graph(building_id),
    }, 200


def build_building_quality_audit(building_id: int) -> dict[str, Any]:
    """Read-only, record-ID-level audit of rooms, nodes, edges, maps, accessibility, and QR coverage."""
    import json
    from collections import Counter, defaultdict

    bldg = get_building(building_id)
    if not bldg:
        return {"ok": False, "error": "Building not found."}

    floors = list_floors(building_id)
    rooms = list_rooms(building_id=building_id)
    nodes, edges = get_building_graph(building_id)
    lms = list_landmarks(building_id=building_id)

    fl_by_id = {f["id"]: f for f in floors}
    node_by_id = {n["id"]: n for n in nodes}

    # Rooms audit (verified vs unverified draft/AI candidates, duplicates, mismatches)
    verified_rooms = 0
    unverified_rooms = 0
    unverified_room_ids: list[int] = []
    seen_rname = defaultdict(list)
    seen_rcode = defaultdict(list)
    room_issues: list[str] = []

    for r in rooms:
        fl = fl_by_id.get(r["floor_id"])
        if not fl:
            room_issues.append(f"Room #{r['id']} ('{r['name']}') points to missing floor #{r['floor_id']}.")
        elif r.get("block_id") is not None and fl.get("block_id") is not None and r["block_id"] != fl["block_id"]:
            room_issues.append(f"Room #{r['id']} ('{r['name']}') block #{r['block_id']} != floor #{fl['id']} block #{fl['block_id']}.")
        nid = r.get("node_id")
        if not nid:
            room_issues.append(f"Room #{r['id']} ('{r['name']}') is not linked to a navigation node.")
        elif nid not in node_by_id:
            room_issues.append(f"Room #{r['id']} ('{r['name']}') links to missing node #{nid}.")
        elif node_by_id[nid]["floor_id"] != r["floor_id"]:
            room_issues.append(f"Room #{r['id']} ('{r['name']}') links to node #{nid} on a different floor.")

        seen_rname[(r["floor_id"], r.get("block_id"), (r["name"] or "").strip().lower())].append(r["id"])
        code = (r.get("code") or "").strip()
        if code:
            seen_rcode[(r["floor_id"], r.get("block_id"), code.lower())].append(r["id"])

        desc = (r.get("description") or "").lower()
        nm = (r.get("name") or "").lower()
        if any(k in desc for k in ("draft schematic", "unverified", "candidate", "copied from", "ai-assisted")) or "candidate" in nm:
            unverified_rooms += 1
            unverified_room_ids.append(r["id"])
        else:
            verified_rooms += 1

    duplicate_room_names = [{"key": k[2], "floor_id": k[0], "ids": v} for k, v in seen_rname.items() if len(v) > 1]
    duplicate_room_codes = [{"key": k[2], "floor_id": k[0], "ids": v} for k, v in seen_rcode.items() if len(v) > 1]

    # Nodes & edges audit
    deg = Counter()
    edge_issues: list[str] = []
    stair_edges: list[dict[str, Any]] = []
    step_free_cross_edges = 0
    seen_epairs = defaultdict(list)

    for e in edges:
        u = node_by_id.get(e["from_node_id"])
        v = node_by_id.get(e["to_node_id"])
        if not u or not v:
            edge_issues.append(f"Edge #{e['id']} references a missing node endpoint.")
            continue
        deg[u["id"]] += 1
        deg[v["id"]] += 1
        if u["id"] == v["id"]:
            edge_issues.append(f"Edge #{e['id']} is a self-loop on node #{u['id']}.")
        if float(e.get("distance_m") or 0) <= 0:
            edge_issues.append(f"Edge #{e['id']} has non-positive distance.")
        seen_epairs[(min(u["id"], v["id"]), max(u["id"], v["id"]))].append(e["id"])

        if u["floor_id"] != v["floor_id"]:
            fu = fl_by_id[u["floor_id"]]["floor_number"]
            fv = fl_by_id[v["floor_id"]]["floor_number"]
            if e["edge_type"] == "stairs":
                stair_edges.append({
                    "id": e["id"],
                    "from_node_id": u["id"],
                    "to_node_id": v["id"],
                    "from_level": fu,
                    "to_level": fv,
                    "level_gap": abs(fu - fv),
                    "is_accessible": bool(e.get("is_accessible")),
                })
                if e.get("is_accessible"):
                    edge_issues.append(f"Staircase edge #{e['id']} is incorrectly marked accessible.")
                if abs(fu - fv) != 1:
                    edge_issues.append(f"Staircase edge #{e['id']} skips floor(s) (L{fu} to L{fv}).")
            elif e["edge_type"] in ("lift", "ramp") and e.get("is_accessible"):
                step_free_cross_edges += 1
            else:
                edge_issues.append(f"Cross-floor edge #{e['id']} uses invalid type '{e['edge_type']}'.")

    duplicate_edges = [{"pair": list(k), "ids": v} for k, v in seen_epairs.items() if len(v) > 1]
    disconnected_nodes = [
        {"id": n["id"], "floor_id": n["floor_id"], "label": n["label"]}
        for n in nodes if deg[n["id"]] == 0
    ]

    seen_nlabel = defaultdict(list)
    for n in nodes:
        seen_nlabel[(n["floor_id"], (n["label"] or "").strip().lower())].append(n["id"])
    duplicate_nodes = [{"floor_id": k[0], "label": k[1], "ids": v} for k, v in seen_nlabel.items() if len(v) > 1]

    def _component_count(edge_list: list[dict[str, Any]]) -> int:
        adj = defaultdict(set)
        for ed in edge_list:
            if ed.get("is_blocked"):
                continue
            adj[ed["from_node_id"]].add(ed["to_node_id"])
            adj[ed["to_node_id"]].add(ed["from_node_id"])
        vis = set()
        comps = 0
        for nd in nodes:
            if nd["id"] in vis:
                continue
            comps += 1
            stack = [nd["id"]]
            vis.add(nd["id"])
            while stack:
                cur = stack.pop()
                for nxt in adj[cur]:
                    if nxt not in vis:
                        vis.add(nxt)
                        stack.append(nxt)
        return comps

    full_components = _component_count(edges) if nodes else 0
    step_free_edges = [e for e in edges if e.get("is_accessible") and e.get("edge_type") != "stairs"]
    step_free_components = _component_count(step_free_edges) if nodes else 0
    floors_with_nodes = len({n["floor_id"] for n in nodes})
    step_free_route_available = (floors_with_nodes <= 1 and len(nodes) > 0 and step_free_components == 1) or (
        floors_with_nodes > 1 and step_free_cross_edges > 0 and step_free_components == 1
    )

    # Per-floor map & QR landmark coverage
    per_floor = []
    missing_maps = []
    missing_qr_floors = []
    floors_with_qr = 0
    for f in floors:
        fid = f["id"]
        f_rooms = [r for r in rooms if r["floor_id"] == fid]
        f_nodes = [n for n in nodes if n["floor_id"] == fid]
        f_lms = [l for l in lms if l["floor_id"] == fid]
        f_qr = [l for l in f_lms if (l.get("qr_code_value") or "").strip()]
        f_unlinked_qr = [l for l in f_qr if not l.get("node_id")]
        raw_cal = f.get("calibration_json") or "{}"
        try:
            cal = json.loads(raw_cal) if isinstance(raw_cal, str) else (raw_cal if isinstance(raw_cal, dict) else {})
        except Exception:
            cal = {}
        has_map = bool(f.get("map_image_path"))
        geo_verified = bool(cal.get("geometry_verified"))
        if not has_map:
            missing_maps.append({"id": fid, "floor_number": f["floor_number"], "label": f["label"], "block_name": f.get("block_name") or ""})
        if f_qr:
            floors_with_qr += 1
        else:
            missing_qr_floors.append({"id": fid, "floor_number": f["floor_number"], "label": f["label"], "block_name": f.get("block_name") or ""})
        per_floor.append({
            "id": fid,
            "floor_number": f["floor_number"],
            "label": f["label"],
            "block_id": f.get("block_id"),
            "block_name": f.get("block_name") or "",
            "has_map": has_map,
            "map_image_path": f.get("map_image_path") or "",
            "geometry_verified": geo_verified,
            "room_count": len(f_rooms),
            "node_count": len(f_nodes),
            "landmark_count": len(f_lms),
            "qr_count": len(f_qr),
            "unlinked_qr_count": len(f_unlinked_qr),
        })

    blocking_count = (
        len(duplicate_room_names) + len(duplicate_room_codes) + len(room_issues) +
        len(edge_issues) + len(duplicate_edges) + len(disconnected_nodes) + len(missing_maps)
    )
    ready = (
        blocking_count == 0
        and len(floors) > 0
        and len(rooms) > 0
        and unverified_rooms == 0
        and floors_with_qr == len(floors)
        and full_components == 1
    )
    status_label = (
        "Published" if (bldg.get("status") or "").lower() == "active"
        else "Ready for Publish Review" if ready
        else "Issues Found — Fix Before Publish" if (duplicate_room_names or duplicate_room_codes or edge_issues or duplicate_edges)
        else "Setup In Progress — Draft"
    )

    return {
        "ok": True,
        "building": {"id": bldg["id"], "name": bldg["name"], "status": bldg.get("status")},
        "summary": {
            "total_floors": len(floors),
            "maps_uploaded": len(floors) - len(missing_maps),
            "missing_maps_count": len(missing_maps),
            "total_rooms": len(rooms),
            "verified_rooms": verified_rooms,
            "unverified_rooms": unverified_rooms,
            "total_nodes": len(nodes),
            "connected_nodes": len(nodes) - len(disconnected_nodes),
            "disconnected_nodes": len(disconnected_nodes),
            "total_edges": len(edges),
            "staircase_edges": len(stair_edges),
            "step_free_cross_edges": step_free_cross_edges,
            "full_graph_components": full_components,
            "step_free_components": step_free_components,
            "step_free_route_available": step_free_route_available,
            "total_landmarks": len(lms),
            "floors_with_qr": floors_with_qr,
            "total_qr_floors": len(floors),
            "ready_to_publish": ready,
            "status_label": status_label,
        },
        "floors": per_floor,
        "issues": {
            "duplicate_room_names": duplicate_room_names,
            "duplicate_room_codes": duplicate_room_codes,
            "room_issues": room_issues,
            "duplicate_nodes": duplicate_nodes,
            "disconnected_nodes": disconnected_nodes,
            "duplicate_edges": duplicate_edges,
            "edge_issues": edge_issues,
            "missing_maps": missing_maps,
            "missing_qr_floors": missing_qr_floors,
        },
        "unverified_room_ids": unverified_room_ids,
    }
