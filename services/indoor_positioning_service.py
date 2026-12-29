"""Real multi-signal Indoor Positioning Engine (BLE Beacons, Wi-Fi Fingerprinting, Wi-Fi RTT).

Reuses Supabase `floors.calibration_json` and existing `navigation_nodes` — no new tables
and no SQLite/psycopg dependencies.

STRICT HONESTY CONTRACT:
- Never guesses an exact indoor floor, room, or corridor from ordinary browser GPS.
- Never fabricates coordinates, beacons, or live tracking updates.
- Always returns a calibrated `position_confidence` ("accurate" | "approximate" | "unavailable")
  and refuses to auto-assign a starting node when confidence falls below threshold.
"""

from __future__ import annotations

import json
import math
from typing import Any

from models.building import get_building, list_floors
from models.landmark import list_landmarks
from models.navigation import get_building_graph
from services.location_service import evaluate_outdoor_position

# Log-distance path-loss defaults for indoor corridors
DEFAULT_TX_POWER_DBM = -59.0
DEFAULT_PATH_LOSS_EXPONENT = 2.6

# Confidence thresholds
ACCURATE_THRESHOLD = 0.78
APPROXIMATE_THRESHOLD = 0.45

HARDWARE_REQUIREMENTS = [
    "BLE Beacons: Install iBeacon/Eddystone beacons every 8–12 m along corridors, lifts, stairs, and key rooms (txPower calibrated at 1 m).",
    "Beacon Mapping: Register each beacon ID/UUID with its exact floor, (svg_x, svg_y) floor-plan coordinate, and linked navigation node in Admin Studio.",
    "Wi-Fi Fingerprinting / RTT: Requires an Android companion app (Wi-Fi RTT / 802.11mc on Android 9+) or an RTLS gateway, because standard web browsers block raw Wi-Fi RSSI scanning.",
    "Device Compatibility: Web Bluetooth requires HTTPS and user permission (supported in Chromium desktop/Android; limited on iOS Safari without a native wrapper).",
    "Floor Calibration: Set accurate `scale_meters_per_unit` and floor-plan dimensions on every floor so estimated coordinates map accurately onto the SVG plan.",
]


def _parse_calibration(raw: Any) -> dict:
    if isinstance(raw, dict):
        return dict(raw)
    try:
        parsed = json.loads(raw or "{}")
        return parsed if isinstance(parsed, dict) else {}
    except (TypeError, ValueError):
        return {}


def rssi_to_distance_m(
    rssi_dbm: float,
    tx_power_dbm: float = DEFAULT_TX_POWER_DBM,
    path_loss_n: float = DEFAULT_PATH_LOSS_EXPONENT,
) -> float:
    """Estimate distance in meters using the log-distance indoor path-loss model."""
    n = max(1.6, min(4.5, float(path_loss_n or DEFAULT_PATH_LOSS_EXPONENT)))
    tx = float(tx_power_dbm if tx_power_dbm is not None else DEFAULT_TX_POWER_DBM)
    rssi = float(rssi_dbm)
    exp = (tx - rssi) / (10.0 * n)
    dist = 10.0 ** max(-1.5, min(2.0, exp))
    return round(dist, 2)


def _load_floor_infrastructure(building_id: int) -> tuple[list[dict], list[dict], list[dict], list[dict]]:
    """Return (floors, ble_beacons, wifi_fingerprints, wifi_rtt_aps) registered in Supabase."""
    floors = list_floors(building_id)
    ble_beacons: list[dict] = []
    wifi_fps: list[dict] = []
    wifi_rtt_aps: list[dict] = []

    for f in floors:
        cal = _parse_calibration(f.get("calibration_json"))
        fid = f["id"]
        fnum = f["floor_number"]
        flabel = f["label"]
        scale = float(f.get("scale_meters_per_unit") or 0.08)

        for b in (cal.get("ble_beacons") or []):
            if not isinstance(b, dict) or not b.get("beacon_id"):
                continue
            ble_beacons.append(
                {
                    "beacon_id": str(b["beacon_id"]).strip().lower(),
                    "label": str(b.get("label") or flabel),
                    "node_id": int(b["node_id"]) if b.get("node_id") not in (None, "") else None,
                    "svg_x": float(b["svg_x"]) if b.get("svg_x") not in (None, "") else None,
                    "svg_y": float(b["svg_y"]) if b.get("svg_y") not in (None, "") else None,
                    "tx_power": float(b.get("tx_power") or DEFAULT_TX_POWER_DBM),
                    "floor_id": fid,
                    "floor_number": fnum,
                    "floor_label": flabel,
                    "scale_meters_per_unit": scale,
                }
            )

        for fp in (cal.get("wifi_fingerprints") or []):
            if not isinstance(fp, dict) or not isinstance(fp.get("aps"), dict) or not fp["aps"]:
                continue
            wifi_fps.append(
                {
                    "fp_id": str(fp.get("fp_id") or ""),
                    "label": str(fp.get("label") or flabel),
                    "node_id": int(fp["node_id"]) if fp.get("node_id") not in (None, "") else None,
                    "svg_x": float(fp["svg_x"]) if fp.get("svg_x") not in (None, "") else None,
                    "svg_y": float(fp["svg_y"]) if fp.get("svg_y") not in (None, "") else None,
                    "aps": {str(k).strip().lower(): float(v) for k, v in fp["aps"].items()},
                    "floor_id": fid,
                    "floor_number": fnum,
                    "floor_label": flabel,
                }
            )

        for ap in (cal.get("wifi_rtt_aps") or []):
            if not isinstance(ap, dict) or not ap.get("bssid"):
                continue
            if ap.get("svg_x") in (None, "") or ap.get("svg_y") in (None, ""):
                continue
            wifi_rtt_aps.append(
                {
                    "bssid": str(ap["bssid"]).strip().lower(),
                    "label": str(ap.get("label") or flabel),
                    "svg_x": float(ap["svg_x"]),
                    "svg_y": float(ap["svg_y"]),
                    "floor_id": fid,
                    "floor_number": fnum,
                    "floor_label": flabel,
                }
            )

    return floors, ble_beacons, wifi_fps, wifi_rtt_aps


def _nearest_node_on_floor(nodes: list[dict], floor_id: int, svg_x: float | None, svg_y: float | None, preferred_node_id: int | None = None):
    floor_nodes = [n for n in nodes if n["floor_id"] == floor_id]
    if preferred_node_id is not None:
        exact = next((n for n in floor_nodes if n["id"] == int(preferred_node_id)), None)
        if exact:
            return exact, 0.0
    if not floor_nodes or svg_x is None or svg_y is None:
        return None, float("inf")
    best = None
    best_d = float("inf")
    for n in floor_nodes:
        d = math.hypot(float(n["svg_x"]) - svg_x, float(n["svg_y"]) - svg_y)
        if d < best_d:
            best_d = d
            best = n
    return best, round(best_d, 1)


def _classify_confidence(score: float) -> str:
    if score >= ACCURATE_THRESHOLD:
        return "accurate"
    if score >= APPROXIMATE_THRESHOLD:
        return "approximate"
    return "unavailable"


def estimate_position_from_ble(
    sightings: list[dict],
    ble_beacons: list[dict],
    nodes: list[dict],
) -> dict | None:
    """
    Estimate floor and indoor (svg_x, svg_y) using real BLE beacon RSSI sightings.
    Floor selection uses strongest cumulative RF signal power per floor (never GPS altitude).
    Coordinates use inverse-distance-squared weighted centroid when >=2 beacons match.
    """
    if not sightings or not ble_beacons:
        return None

    beacon_map = {b["beacon_id"]: b for b in ble_beacons}
    node_by_id = {n["id"]: n for n in nodes}
    by_floor: dict[int, list[tuple[dict, float, float]]] = {}

    for s in sightings:
        if not isinstance(s, dict):
            continue
        sid = str(s.get("beacon_id") or s.get("uuid") or s.get("id") or "").strip().lower()
        if not sid or sid not in beacon_map:
            continue
        try:
            rssi = float(s.get("rssi"))
        except (TypeError, ValueError):
            continue
        if not (-115.0 <= rssi <= 0.0):
            continue
        b = beacon_map[sid]
        tx = float(s.get("tx_power") if s.get("tx_power") not in (None, "") else b["tx_power"])
        est_dist = rssi_to_distance_m(rssi, tx_power_dbm=tx)
        by_floor.setdefault(b["floor_id"], []).append((b, rssi, est_dist))

    if not by_floor:
        return None

    # Score floors by RF energy so multi-beacon floors win reliably over bleed-through
    def _floor_energy(items):
        return sum(10.0 ** ((rssi + 100.0) / 20.0) for _, rssi, _ in items)

    best_floor_id, floor_hits = max(by_floor.items(), key=lambda kv: _floor_energy(kv[1]))
    floor_hits.sort(key=lambda t: t[1], reverse=True)
    strongest_b, strongest_rssi, strongest_dist = floor_hits[0]

    # Resolve coordinates from beacon (or its linked node) for weighted centroid
    weighted_pts = []
    for b, rssi, dist_m in floor_hits:
        bx, by = b["svg_x"], b["svg_y"]
        if (bx is None or by is None) and b.get("node_id") in node_by_id:
            bx = float(node_by_id[b["node_id"]]["svg_x"])
            by = float(node_by_id[b["node_id"]]["svg_y"])
        if bx is not None and by is not None:
            w = 1.0 / max(dist_m * dist_m, 0.25)
            weighted_pts.append((bx, by, w))

    if weighted_pts:
        w_sum = sum(w for _, _, w in weighted_pts)
        est_x = round(sum(x * w for x, _, w in weighted_pts) / w_sum, 1)
        est_y = round(sum(y * w for _, y, w in weighted_pts) / w_sum, 1)
    else:
        est_x, est_y = None, None

    # Confidence scoring based on beacon count + strongest RSSI + floor margin
    if len(floor_hits) >= 2 and strongest_rssi >= -72:
        score = min(0.96, 0.78 + 0.05 * min(len(floor_hits) - 1, 3) + max(0.0, (strongest_rssi + 72) / 100.0))
    elif strongest_rssi >= -62:
        score = 0.82
    elif strongest_rssi >= -78:
        score = 0.62
    elif strongest_rssi >= -90:
        score = 0.46 if len(floor_hits) >= 2 else 0.36
    else:
        score = 0.22

    confidence = _classify_confidence(score)
    pref_node = strongest_b["node_id"] if len(floor_hits) == 1 else None
    nearest_node, snap_px = _nearest_node_on_floor(nodes, best_floor_id, est_x, est_y, preferred_node_id=pref_node)
    if not nearest_node and strongest_b["node_id"] in node_by_id:
        nearest_node = node_by_id[strongest_b["node_id"]]
        snap_px = 0.0

    if not nearest_node:
        return None

    return {
        "method": "BLE Beacon Positioning",
        "source_label": "BLE Beacon Detected",
        "floor_id": best_floor_id,
        "floor_number": strongest_b["floor_number"],
        "floor_label": strongest_b["floor_label"],
        "estimated_x": est_x if est_x is not None else float(nearest_node["svg_x"]),
        "estimated_y": est_y if est_y is not None else float(nearest_node["svg_y"]),
        "node_id": nearest_node["id"],
        "label": nearest_node["label"],
        "snap_distance_units": snap_px,
        "estimated_accuracy_m": round(strongest_dist, 1),
        "rssi": strongest_rssi,
        "matched_beacons": len(floor_hits),
        "confidence_score": round(score, 3),
        "position_confidence": confidence,
    }


def estimate_position_from_wifi_fingerprints(
    wifi_aps: list[dict],
    wifi_fps: list[dict],
    nodes: list[dict],
    k: int = 3,
) -> dict | None:
    """Weighted K-Nearest Neighbors (WKNN) Wi-Fi RSSI fingerprinting matcher."""
    if not wifi_aps or not wifi_fps:
        return None

    obs = {}
    for ap in wifi_aps:
        if not isinstance(ap, dict) or not ap.get("bssid"):
            continue
        try:
            rssi = float(ap.get("rssi"))
        except (TypeError, ValueError):
            continue
        if -110.0 <= rssi <= 0.0:
            obs[str(ap["bssid"]).strip().lower()] = rssi

    if not obs:
        return None

    scored = []
    for fp in wifi_fps:
        ref = fp["aps"]
        common = set(obs.keys()) & set(ref.keys())
        if not common:
            continue
        # Penalize missing APs lightly while ranking common AP Euclidean distance
        sq = sum((obs[b] - ref[b]) ** 2 for b in common)
        rmse = math.sqrt(sq / len(common))
        overlap_ratio = len(common) / max(1, len(ref))
        dist = rmse / max(0.35, overlap_ratio)
        scored.append((dist, len(common), fp))

    if not scored:
        return None

    scored.sort(key=lambda t: t[0])
    top = scored[: max(1, min(k, len(scored)))]
    best_dist, best_overlap, best_fp = top[0]

    # Pick dominant floor among top-K neighbors
    floor_weights: dict[int, float] = {}
    for d, _, fp in top:
        w = 1.0 / max(d * d, 1.0)
        floor_weights[fp["floor_id"]] = floor_weights.get(fp["floor_id"], 0.0) + w
    best_floor_id = max(floor_weights.items(), key=lambda kv: kv[1])[0]
    floor_neighbors = [(d, fp) for d, _, fp in top if fp["floor_id"] == best_floor_id]

    w_sum = sum(1.0 / max(d * d, 1.0) for d, _ in floor_neighbors)
    pts = [(fp["svg_x"], fp["svg_y"], 1.0 / max(d * d, 1.0)) for d, fp in floor_neighbors if fp["svg_x"] is not None and fp["svg_y"] is not None]
    if pts:
        est_x = round(sum(x * w for x, _, w in pts) / sum(w for _, _, w in pts), 1)
        est_y = round(sum(y * w for _, y, w in pts) / sum(w for _, _, w in pts), 1)
    else:
        est_x, est_y = None, None

    # Map RMSE distance to confidence score
    if best_dist <= 6.0 and best_overlap >= 3:
        score = 0.88
    elif best_dist <= 10.0 and best_overlap >= 2:
        score = 0.72
    elif best_dist <= 18.0:
        score = 0.54
    else:
        score = 0.30

    confidence = _classify_confidence(score)
    pref_node = best_fp["node_id"] if len(floor_neighbors) == 1 else None
    nearest_node, snap_px = _nearest_node_on_floor(nodes, best_floor_id, est_x, est_y, preferred_node_id=pref_node)
    if not nearest_node:
        return None

    return {
        "method": "Wi-Fi Fingerprinting (WKNN)",
        "source_label": "Wi-Fi Position Detected",
        "floor_id": best_floor_id,
        "floor_number": best_fp["floor_number"],
        "floor_label": best_fp["floor_label"],
        "estimated_x": est_x if est_x is not None else float(nearest_node["svg_x"]),
        "estimated_y": est_y if est_y is not None else float(nearest_node["svg_y"]),
        "node_id": nearest_node["id"],
        "label": nearest_node["label"],
        "snap_distance_units": snap_px,
        "matched_aps": best_overlap,
        "rssi_rmse": round(best_dist, 2),
        "confidence_score": round(score, 3),
        "position_confidence": confidence,
    }


def estimate_position_from_wifi_rtt(
    rtt_ranges: list[dict],
    wifi_rtt_aps: list[dict],
    nodes: list[dict],
) -> dict | None:
    """Weighted centroid using real 802.11mc Wi-Fi RTT range measurements (Android 9+ bridge)."""
    if not rtt_ranges or not wifi_rtt_aps:
        return None

    ap_map = {a["bssid"]: a for a in wifi_rtt_aps}
    by_floor: dict[int, list[tuple[dict, float]]] = {}
    for m in rtt_ranges:
        if not isinstance(m, dict) or not m.get("bssid"):
            continue
        bssid = str(m["bssid"]).strip().lower()
        if bssid not in ap_map:
            continue
        try:
            dm = float(m["distance_m"])
        except (TypeError, ValueError):
            continue
        if not (0.1 <= dm <= 120.0):
            continue
        ap = ap_map[bssid]
        by_floor.setdefault(ap["floor_id"], []).append((ap, dm))

    if not by_floor:
        return None

    best_floor_id, hits = max(by_floor.items(), key=lambda kv: (len(kv[1]), -min(d for _, d in kv[1])))
    hits.sort(key=lambda t: t[1])
    w_sum = sum(1.0 / max(d * d, 0.25) for _, d in hits)
    est_x = round(sum(ap["svg_x"] * (1.0 / max(d * d, 0.25)) for ap, d in hits) / w_sum, 1)
    est_y = round(sum(ap["svg_y"] * (1.0 / max(d * d, 0.25)) for ap, d in hits) / w_sum, 1)

    score = 0.90 if len(hits) >= 3 else (0.76 if len(hits) == 2 else 0.52)
    confidence = _classify_confidence(score)
    nearest_node, snap_px = _nearest_node_on_floor(nodes, best_floor_id, est_x, est_y)
    if not nearest_node:
        return None

    return {
        "method": "Wi-Fi RTT (802.11mc)",
        "source_label": "Wi-Fi RTT Detected",
        "floor_id": best_floor_id,
        "floor_number": hits[0][0]["floor_number"],
        "floor_label": hits[0][0]["floor_label"],
        "estimated_x": est_x,
        "estimated_y": est_y,
        "node_id": nearest_node["id"],
        "label": nearest_node["label"],
        "snap_distance_units": snap_px,
        "estimated_accuracy_m": round(hits[0][1], 1),
        "matched_aps": len(hits),
        "confidence_score": round(score, 3),
        "position_confidence": confidence,
    }


def get_positioning_capabilities() -> dict:
    """Honest, live report of indoor positioning technologies vs Vercel web platform limits."""
    return {
        "platform": "Web App (Flask on Vercel Serverless + Supabase)",
        "technologies": [
            {
                "id": "qr_visual_anchor",
                "name": "QR Marker Visual Anchor",
                "web_supported": True,
                "server_ready": True,
                "requires_hardware": "Printed QR markers linked to registered building nodes",
                "accuracy_note": "Exact node-level fix when scanned; works on laptop and mobile browsers.",
                "status": "ready",
            },
            {
                "id": "orb_visual_localization",
                "name": "Visual Reference Matching (ORB)",
                "web_supported": True,
                "server_ready": True,
                "requires_hardware": "Uploaded reference sign/wall photos per landmark in Admin Studio",
                "accuracy_note": "Feature-matching anchor; requires >= 20 consistent ORB keypoints.",
                "status": "ready_when_photos_uploaded",
            },
            {
                "id": "ble_beacons",
                "name": "BLE Beacon Positioning (RSSI Path-Loss)",
                "web_supported": False,
                "web_note": "Web Bluetooth passive scanning (`requestLEScan`) is experimental and unavailable on iOS Safari and most desktop browsers.",
                "server_ready": True,
                "requires_hardware": "Physical iBeacon/Eddystone beacons calibrated every 8-12 m + native app or Chromium gateway",
                "accuracy_note": "2-5 m typical corridor accuracy with multi-beacon calibration.",
                "status": "requires_hardware_and_native_or_chromium",
            },
            {
                "id": "wifi_fingerprinting",
                "name": "Wi-Fi Fingerprinting (WKNN)",
                "web_supported": False,
                "web_note": "Standard browsers block raw Wi-Fi AP BSSID/RSSI scanning for privacy.",
                "server_ready": True,
                "requires_hardware": "Native Android companion app or RTLS gateway + surveyed floor fingerprints",
                "accuracy_note": "3-8 m typical indoor accuracy when calibrated.",
                "status": "requires_native_app",
            },
            {
                "id": "wifi_rtt",
                "name": "Wi-Fi RTT (802.11mc)",
                "web_supported": False,
                "web_note": "No browser API exposes IEEE 802.11mc fine timing measurements.",
                "server_ready": True,
                "requires_hardware": "Android 9+ device + 802.11mc-capable Wi-Fi access points",
                "accuracy_note": "1-2 m range-based indoor accuracy.",
                "status": "requires_native_android_and_aps",
            },
            {
                "id": "pdr_motion_fusion",
                "name": "Motion Sensor Fusion / PDR (Anchored Dead Reckoning)",
                "web_supported": True,
                "web_note": "Uses relative step/heading deltas strictly after a verified QR/BLE/Wi-Fi anchor; decays confidence over distance to prevent drift lies.",
                "server_ready": True,
                "requires_hardware": "Device accelerometer/gyroscope (with iOS motion permission prompt) + verified starting anchor",
                "accuracy_note": "Short-range relative tracking only; drifts without periodic re-anchoring.",
                "status": "ready_as_anchored_supplement",
            },
            {
                "id": "visual_slam",
                "name": "Full 6-DoF Visual SLAM / AR Localization",
                "web_supported": False,
                "web_note": "Persistent spatial relocalization is unavailable inside standard mobile web browsers on Vercel serverless.",
                "server_ready": False,
                "requires_hardware": "Native ARCore (Android) / ARKit (iOS) app + VPS / spatial anchor backend",
                "accuracy_note": "Sub-meter indoor tracking once native spatial map exists.",
                "status": "requires_native_ar_app",
            },
        ],
    }


def estimate_position_from_visual(
    image_bytes: bytes | None = None,
    data_url: str | None = None,
    building_id: int | None = None,
    static_root=None,
) -> dict | None:
    """
    Integrate real visual localization (QR exact match + ORB reference matching) directly into
    the unified Indoor Positioning pipeline. NEVER guesses or fabricates a match.
    """
    if not image_bytes and not data_url:
        return None
    from services.landmark_service import identify_landmark_from_image

    res = identify_landmark_from_image(
        image_bytes=image_bytes,
        data_url=data_url,
        building_id=building_id,
        static_root=static_root,
    )
    if not res or not res.get("ok") or not res.get("matched") or not res.get("landmark"):
        return None
    lm = res["landmark"]
    if lm.get("node_id") is None:
        return None
    score = float(res.get("confidence") or 0.0)
    confidence = _classify_confidence(score)
    return {
        "method": res.get("method") or "Visual Localization",
        "source_label": "Camera Landmark Identified",
        "building_id_override": lm.get("building_id"),
        "building_name_override": lm.get("building_name") or "",
        "floor_id": int(lm["floor_id"]),
        "floor_number": lm.get("floor_number"),
        "floor_label": lm.get("floor_label") or "",
        "estimated_x": float(lm.get("svg_x") or 0.0),
        "estimated_y": float(lm.get("svg_y") or 0.0),
        "node_id": int(lm["node_id"]),
        "label": lm.get("node_label") or lm.get("name") or "",
        "landmark_name": lm.get("name") or "",
        "snap_distance_units": 0.0,
        "estimated_accuracy_m": 1.0 if "QR" in str(res.get("method") or "") else 3.5,
        "confidence_score": round(score, 3),
        "position_confidence": confidence,
    }


def apply_pdr_motion_fusion(
    pdr_motion: dict | None,
    floors: list[dict],
    nodes: list[dict],
) -> dict | None:
    """
    Anchored Pedestrian Dead Reckoning (PDR) supplement.
    STRICT HONESTY CONTRACT:
      - Requires an explicit verified prior anchor (`anchor_floor_id`, `anchor_x`, `anchor_y`, `anchor_confidence`).
      - Never estimates a room or floor from motion sensors alone without a prior anchor.
      - Exponentially decays confidence with walked distance (`exp(-dist / 35 m)`) so drift is never hidden.
    """
    if not isinstance(pdr_motion, dict):
        return None
    try:
        anchor_floor_id = int(pdr_motion["anchor_floor_id"])
        anchor_x = float(pdr_motion["anchor_x"])
        anchor_y = float(pdr_motion["anchor_y"])
        anchor_conf = float(pdr_motion.get("anchor_confidence") or 0.0)
        steps = max(0, int(pdr_motion.get("steps") or 0))
        heading_deg = float(pdr_motion.get("heading_deg") or 0.0)
        stride_m = max(0.35, min(1.2, float(pdr_motion.get("stride_m") or 0.68)))
    except (KeyError, TypeError, ValueError):
        return None

    if steps == 0 or anchor_conf < APPROXIMATE_THRESHOLD:
        return None

    floor = next((f for f in floors if int(f["id"]) == anchor_floor_id), None)
    if not floor:
        return None
    scale = max(0.01, float(floor.get("scale_meters_per_unit") or 0.08))
    dist_m = steps * stride_m
    rad = math.radians(heading_deg)
    # SVG coordinates: +X east/right, -Y north/up
    est_x = anchor_x + (dist_m * math.sin(rad)) / scale
    est_y = anchor_y - (dist_m * math.cos(rad)) / scale
    w = float(floor.get("map_width") or 1000.0)
    h = float(floor.get("map_height") or 620.0)
    est_x = round(max(0.0, min(w, est_x)), 1)
    est_y = round(max(0.0, min(h, est_y)), 1)

    # Decay confidence realistically as PDR walks further from last verified anchor
    decayed_score = round(anchor_conf * math.exp(-dist_m / 35.0), 3)
    confidence = _classify_confidence(decayed_score)
    nearest_node, snap_px = _nearest_node_on_floor(nodes, anchor_floor_id, est_x, est_y)
    if not nearest_node:
        return None

    return {
        "method": "Anchored Motion Sensor Fusion (PDR)",
        "source_label": "Motion Estimate (Anchored)",
        "floor_id": anchor_floor_id,
        "floor_number": floor["floor_number"],
        "floor_label": floor["label"],
        "estimated_x": est_x,
        "estimated_y": est_y,
        "node_id": nearest_node["id"],
        "label": nearest_node["label"],
        "snap_distance_units": snap_px,
        "estimated_accuracy_m": round(max(1.5, dist_m * 0.25), 1),
        "pdr_distance_m": round(dist_m, 1),
        "confidence_score": decayed_score,
        "position_confidence": confidence,
    }


def resolve_indoor_position(
    building_id: int | None = None,
    latitude: float | None = None,
    longitude: float | None = None,
    accuracy_m: float | None = None,
    ble_beacons_obs: list[dict] | None = None,
    wifi_aps_obs: list[dict] | None = None,
    wifi_rtt_obs: list[dict] | None = None,
    visual_image_data: str | None = None,
    visual_static_root=None,
    pdr_motion: dict | None = None,
    include_demo: bool = False,
) -> dict:
    """
    Unified real indoor positioning resolver.
    Priority: Visual Anchor (QR/ORB) -> Wi-Fi RTT -> BLE Beacon Centroid -> Wi-Fi Fingerprinting (WKNN)
              -> Anchored PDR motion fusion (confidence-decayed).
    GPS is used strictly to identify the enclosing registered building (never indoor floor/room).
    """
    gps_eval = None
    matched_building = None
    nearby_buildings = []
    registered_count = 0
    place_label = ""

    if latitude is not None and longitude is not None:
        if -90.0 <= latitude <= 90.0 and -180.0 <= longitude <= 180.0:
            gps_eval = evaluate_outdoor_position(latitude, longitude, accuracy_m, include_demo=include_demo)
            matched_building = gps_eval.get("matched_building")
            nearby_buildings = list(gps_eval.get("nearby_buildings") or [])
            # Count total active registered buildings matching include_demo policy
            try:
                from models.building import list_buildings
                registered_count = len(list_buildings(include_archived=False, include_demo=include_demo))
            except Exception:
                registered_count = len(nearby_buildings)
            # Soft proximity hint when GPS accuracy margin overlaps building radius slightly (never faking a match kms away)
            if not matched_building and nearby_buildings and accuracy_m is not None:
                nearest = nearby_buildings[0]
                margin = min(max(float(accuracy_m), 0.0), 75.0)
                if nearest["distance_m"] <= float(nearest.get("radius_m") or 150.0) + margin:
                    matched_building = {**nearest, "matched_with_gps_margin": True}
            if building_id is None and matched_building:
                building_id = matched_building["building_id"]
            # Best-effort reverse geocode so UI shows exact detected area honestly
            try:
                from services.geo_service import reverse_geocode
                rev = reverse_geocode(latitude, longitude)
                if isinstance(rev, dict) and rev.get("ok") and rev.get("external_status") != "unavailable":
                    parts = [p for p in (rev.get("village") or rev.get("town_or_city") or rev.get("suburb"), rev.get("district"), rev.get("state")) if p]
                    place_label = ", ".join(dict.fromkeys(parts))
            except Exception:
                place_label = ""
    else:
        try:
            from models.building import list_buildings
            registered_count = len(list_buildings(include_archived=False, include_demo=include_demo))
        except Exception:
            registered_count = 0

    target_building = get_building(building_id) if building_id else None
    if not target_building:
        if not gps_eval:
            failure_reason = "gps_unavailable"
            msg = (
                "Could not read your location coordinates. Allow Location Services to detect your building automatically, "
                "or select a registered building below."
            )
        elif registered_count == 0:
            failure_reason = "no_buildings_registered"
            area_note = f" near {place_label}" if place_label else ""
            msg = (
                f"Your current location was detected{area_note}, but 0 live buildings are currently registered in CognitivePath. "
                "Register your building's coordinates, floor plans, navigation nodes, and BLE/Wi-Fi positioning beacons in Admin Studio to enable automatic indoor navigation."
            )
        elif nearby_buildings:
            failure_reason = "outside_building_radius"
            nearest = nearby_buildings[0]
            dist_txt = f"{nearest['distance_m'] / 1000:.2f} km" if nearest["distance_m"] >= 1000 else f"{int(round(nearest['distance_m']))} m"
            area_note = f" ({place_label})" if place_label else ""
            msg = (
                f"Your current location was detected{area_note}, outside all registered building radii. "
                f"Nearest registered building: {nearest['name']} ({dist_txt} away; detection radius {int(nearest.get('radius_m') or 150)} m)."
            )
        else:
            failure_reason = "outside_building_radius"
            msg = (
                "No registered building matched your current location. "
                "Verify the building's latitude, longitude, and detection radius in Admin Studio."
            )

        return {
            "ok": True,
            "indoor_identified": False,
            "auto_selected": False,
            "position_confidence": "unavailable",
            "confidence_score": 0.0,
            "failure_reason": failure_reason,
            "gps_status": "detected" if gps_eval else "unavailable",
            "gps_accuracy_m": round(float(accuracy_m), 1) if accuracy_m is not None else None,
            "place_label": place_label,
            "registered_building_count": registered_count,
            "nearby_buildings": nearby_buildings[:5],
            "method": "Unavailable",
            "source_label": "Indoor Location Unavailable",
            "matched_building": None,
            "building_id": None,
            "building_name": "",
            "has_ble_beacons_configured": False,
            "ble_beacon_count": 0,
            "has_wifi_fingerprints": False,
            "wifi_fingerprint_count": 0,
            "has_wifi_rtt": False,
            "qr_landmarks_available": 0,
            "gps_evaluated": bool(gps_eval),
            "hardware_requirements": HARDWARE_REQUIREMENTS,
            "message": msg,
        }

    floors, reg_ble, reg_wifi_fps, reg_rtt = _load_floor_infrastructure(target_building["id"])
    landmarks = list_landmarks(building_id=target_building["id"])
    qr_landmarks = [lm for lm in landmarks if lm.get("qr_code_value") and lm.get("node_id")]
    nodes, _ = get_building_graph(target_building["id"])

    # Try real positioning signals in order of geometric precision
    candidates = []
    if visual_image_data:
        r_vis = estimate_position_from_visual(
            data_url=visual_image_data,
            building_id=target_building["id"],
            static_root=visual_static_root,
        )
        if r_vis:
            candidates.append(r_vis)
    if wifi_rtt_obs and reg_rtt:
        r_rtt = estimate_position_from_wifi_rtt(wifi_rtt_obs, reg_rtt, nodes)
        if r_rtt:
            candidates.append(r_rtt)
    if ble_beacons_obs and reg_ble:
        r_ble = estimate_position_from_ble(ble_beacons_obs, reg_ble, nodes)
        if r_ble:
            candidates.append(r_ble)
    if wifi_aps_obs and reg_wifi_fps:
        r_wifi = estimate_position_from_wifi_fingerprints(wifi_aps_obs, reg_wifi_fps, nodes)
        if r_wifi:
            candidates.append(r_wifi)
    if not candidates and pdr_motion:
        r_pdr = apply_pdr_motion_fusion(pdr_motion, floors, nodes)
        if r_pdr:
            candidates.append(r_pdr)

    if candidates:
        candidates.sort(key=lambda c: c["confidence_score"], reverse=True)
        best = candidates[0]
        reliable = best["position_confidence"] in ("accurate", "approximate")
        return {
            "ok": True,
            "indoor_identified": reliable,
            "auto_selected": reliable,
            "building_id": target_building["id"],
            "building_name": target_building["name"],
            "matched_building": matched_building,
            "has_ble_beacons_configured": len(reg_ble) > 0,
            "ble_beacon_count": len(reg_ble),
            "has_wifi_fingerprints": len(reg_wifi_fps) > 0,
            "wifi_fingerprint_count": len(reg_wifi_fps),
            "has_wifi_rtt": len(reg_rtt) > 0,
            "qr_landmarks_available": len(qr_landmarks),
            "gps_evaluated": bool(gps_eval),
            **best,
            "message": (
                f"Position detected via {best['method']} ({best['position_confidence']}) "
                f"near {best['label']} on {best['floor_label']}."
                if reliable
                else (
                    f"Indoor signal detected via {best['method']}, but confidence ({best['confidence_score']:.0%}) "
                    "is too low to safely assign a starting room."
                )
            ),
        }

    # No matching indoor RF measurement available — explain honestly!
    infra_parts = []
    if reg_ble:
        infra_parts.append(f"{len(reg_ble)} BLE beacon(s)")
    if reg_wifi_fps:
        infra_parts.append(f"{len(reg_wifi_fps)} Wi-Fi fingerprint(s)")
    if reg_rtt:
        infra_parts.append(f"{len(reg_rtt)} Wi-Fi RTT AP(s)")

    if not infra_parts:
        msg = (
            f"Building detected: {target_building['name']}. "
            "Automatic floor and room positioning requires installed indoor positioning infrastructure "
            "(BLE beacons or Wi-Fi RTT/fingerprinting) configured for this building. "
            "Outdoor Location Services alone cannot determine your indoor floor or room."
        )
    else:
        msg = (
            f"{target_building['name']} has {', '.join(infra_parts)} configured, "
            "but no live indoor positioning signal was received from this device."
        )

    return {
        "ok": True,
        "indoor_identified": False,
        "auto_selected": False,
        "position_confidence": "unavailable",
        "confidence_score": 0.0,
        "failure_reason": "no_live_rf_signal" if infra_parts else "building_matched_no_indoor_infra",
        "gps_status": "detected" if gps_eval else "unavailable",
        "gps_accuracy_m": round(float(accuracy_m), 1) if accuracy_m is not None else None,
        "place_label": place_label,
        "registered_building_count": registered_count,
        "nearby_buildings": nearby_buildings[:5],
        "method": "Unavailable",
        "source_label": "Indoor Location Unavailable",
        "matched_building": matched_building,
        "building_id": target_building["id"],
        "building_name": target_building["name"],
        "has_ble_beacons_configured": len(reg_ble) > 0,
        "ble_beacon_count": len(reg_ble),
        "has_wifi_fingerprints": len(reg_wifi_fps) > 0,
        "wifi_fingerprint_count": len(reg_wifi_fps),
        "has_wifi_rtt": len(reg_rtt) > 0,
        "qr_landmarks_available": len(qr_landmarks),
        "gps_evaluated": bool(gps_eval),
        "hardware_requirements": HARDWARE_REQUIREMENTS,
        "message": msg,
    }
