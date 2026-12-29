import base64
import difflib
import os
import re
import shutil
from pathlib import Path

import cv2
import numpy as np

from models.landmark import list_landmarks
from models.navigation import get_setting

try:
    import pytesseract  # type: ignore

    PYTESSERACT_IMPORTED = True
except ImportError:
    pytesseract = None
    PYTESSERACT_IMPORTED = False


def _find_tesseract_binary() -> str | None:
    configured = get_setting("tesseract_cmd", "").strip()
    if configured and os.path.isfile(configured):
        return configured
    on_path = shutil.which("tesseract")
    if on_path:
        return on_path
    for candidate in (
        r"C:\Program Files\Tesseract-OCR\tesseract.exe",
        r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe",
        "/usr/bin/tesseract",
        "/usr/local/bin/tesseract",
    ):
        if os.path.isfile(candidate):
            return candidate
    return None


def get_cv_capabilities() -> dict:
    """Report honest, real-time computer vision & model availability."""
    tesseract_bin = _find_tesseract_binary()
    ocr_available = bool(PYTESSERACT_IMPORTED and tesseract_bin)
    model_path = get_setting("cv_model_path", "").strip()
    model_configured = bool(model_path and os.path.isfile(model_path))
    has_qr = hasattr(cv2, "QRCodeDetector")

    landmarks = list_landmarks()
    qr_count = sum(1 for lm in landmarks if lm.get("qr_code_value"))
    ref_img_count = sum(1 for lm in landmarks if lm.get("reference_image_path"))

    if not ocr_available and not model_configured:
        mode = "Prototype Mode (QR + ORB Reference Matching Active; OCR & Trained Model Optional)"
    elif ocr_available and not model_configured:
        mode = "OCR + QR + ORB Active (Trained Object-Detection Model Optional)"
    else:
        mode = "Full Recognition Pipeline Configured"

    return {
        "opencv_available": True,
        "opencv_version": getattr(cv2, "__version__", "unknown"),
        "qr_detector_available": has_qr,
        "pytesseract_installed": PYTESSERACT_IMPORTED,
        "tesseract_binary_found": bool(tesseract_bin),
        "ocr_available": ocr_available,
        "orb_feature_matching_available": True,
        "trained_model_path": model_path if model_configured else "",
        "trained_model_configured": model_configured,
        "registered_landmarks": len(landmarks),
        "qr_registered_landmarks": qr_count,
        "reference_image_landmarks": ref_img_count,
        "mode_label": mode,
        "setup_notes": [
            "QR Code detection uses OpenCV QRCodeDetector directly with zero extra setup.",
            "ORB visual feature matching activates for any landmark with an uploaded reference photo in Admin.",
            "For real text OCR on indoor signs: install Tesseract OCR on the OS and run `pip install pytesseract` (optional: set `tesseract_cmd` in Admin Settings).",
            "For custom trained sign/object detection: provide an ONNX/YOLO model path in Admin Settings (`cv_model_path`).",
        ],
    }


def _decode_image_bytes(image_bytes: bytes):
    arr = np.frombuffer(image_bytes, dtype=np.uint8)
    img = cv2.imdecode(arr, cv2.IMREAD_COLOR)
    return img


def _decode_data_url(data_url: str):
    if "," in data_url:
        data_url = data_url.split(",", 1)[1]
    raw = base64.b64decode(data_url)
    return _decode_image_bytes(raw)


def _compute_image_quality(img: np.ndarray) -> dict:
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    brightness = float(np.mean(gray))
    sharpness = float(cv2.Laplacian(gray, cv2.CV_64F).var())
    edges = cv2.Canny(gray, 80, 180)
    edge_density = float(np.count_nonzero(edges)) / float(edges.size)
    return {
        "width": int(img.shape[1]),
        "height": int(img.shape[0]),
        "brightness": round(brightness, 1),
        "sharpness_variance": round(sharpness, 1),
        "edge_density": round(edge_density, 4),
        "low_light": brightness < 55.0,
        "blurry": sharpness < 45.0,
    }


def _normalize_text(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (text or "").lower()).strip()


def _match_text_against_landmarks(ocr_text: str, landmarks: list[dict]):
    norm_ocr = _normalize_text(ocr_text)
    if not norm_ocr or len(norm_ocr) < 3:
        return None, 0.0

    best_lm = None
    best_score = 0.0
    for lm in landmarks:
        candidates = [lm.get("sign_text", ""), lm.get("name", "")]
        for cand in candidates:
            norm_c = _normalize_text(cand)
            if not norm_c:
                continue
            if norm_c in norm_ocr:
                score = 0.92
            else:
                ratio = difflib.SequenceMatcher(None, norm_c, norm_ocr).ratio()
                # Boost token overlap
                c_tokens = set(norm_c.split())
                o_tokens = set(norm_ocr.split())
                overlap = (len(c_tokens & o_tokens) / len(c_tokens)) if c_tokens else 0.0
                score = max(ratio, 0.85 * overlap)
            if score > best_score:
                best_score = score
                best_lm = lm
    return best_lm, round(float(best_score), 3)


def _match_orb_reference(img: np.ndarray, landmarks: list[dict], static_root: Path):
    """Real OpenCV ORB keypoint matching against admin-uploaded landmark reference photos."""
    ref_landmarks = [lm for lm in landmarks if lm.get("reference_image_path")]
    if not ref_landmarks:
        return None, 0.0, 0

    orb = cv2.ORB_create(nfeatures=800)
    gray_q = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    kp_q, des_q = orb.detectAndCompute(gray_q, None)
    if des_q is None or len(kp_q) < 12:
        return None, 0.0, 0

    matcher = cv2.BFMatcher(cv2.NORM_HAMMING)
    best_lm = None
    best_good = 0
    best_score = 0.0

    for lm in ref_landmarks:
        raw_ref = str(lm["reference_image_path"]).strip()
        ref_img = None
        if raw_ref.lower().startswith(("http://", "https://")):
            try:
                import requests as _req

                resp = _req.get(raw_ref, timeout=8)
                if resp.status_code == 200 and resp.content:
                    arr = np.frombuffer(resp.content, dtype=np.uint8)
                    ref_img = cv2.imdecode(arr, cv2.IMREAD_GRAYSCALE)
            except Exception:
                ref_img = None
        else:
            rel_path = raw_ref.lstrip("/").replace("/", os.sep)
            full_path = static_root / rel_path
            if full_path.is_file():
                ref_img = cv2.imread(str(full_path), cv2.IMREAD_GRAYSCALE)
        if ref_img is None:
            continue
        kp_r, des_r = orb.detectAndCompute(ref_img, None)
        if des_r is None or len(kp_r) < 12:
            continue
        raw_matches = matcher.knnMatch(des_r, des_q, k=2)
        good = []
        for pair in raw_matches:
            if len(pair) == 2:
                m, n = pair
                if m.distance < 0.75 * n.distance:
                    good.append(m)
        good_count = len(good)
        # Normalize conservatively: >= 24 good matches => high confidence
        score = min(0.95, good_count / 32.0)
        if good_count > best_good:
            best_good = good_count
            best_score = round(score, 3)
            best_lm = lm

    return best_lm, best_score, best_good


def identify_landmark_from_image(
    image_bytes: bytes | None = None,
    data_url: str | None = None,
    building_id: int | None = None,
    static_root: Path | None = None,
) -> dict:
    """
    Analyze a captured camera frame or uploaded image honestly:
      1. OpenCV QRCodeDetector match against registered `qr_code_value`
      2. Tesseract OCR text extraction & match (if installed)
      3. OpenCV ORB visual feature matching against uploaded reference images
    NEVER fabricates a recognition result.
    """
    img = None
    try:
        if image_bytes:
            img = _decode_image_bytes(image_bytes)
        elif data_url:
            img = _decode_data_url(data_url)
    except Exception as exc:
        return {"ok": False, "error": f"Could not decode image data: {exc}"}

    if img is None:
        return {"ok": False, "error": "Invalid or unreadable image frame."}

    quality = _compute_image_quality(img)
    landmarks = list_landmarks(building_id=building_id)
    default_thresh = float(get_setting("landmark_confidence_threshold", "0.65") or 0.65)
    caps = get_cv_capabilities()

    # 1. QR Code detection (real OpenCV decoding with low-light CLAHE retry)
    qr_text = ""
    if hasattr(cv2, "QRCodeDetector"):
        detector = cv2.QRCodeDetector()
        try:
            decoded, points, _ = detector.detectAndDecode(img)
            if decoded:
                qr_text = decoded.strip()
        except cv2.error:
            qr_text = ""
        if not qr_text:
            try:
                gray_qr = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
                enhanced_qr = cv2.createCLAHE(clipLimit=2.5, tileGridSize=(8, 8)).apply(gray_qr)
                decoded_enh, _pts, _ = detector.detectAndDecode(enhanced_qr)
                if decoded_enh:
                    qr_text = decoded_enh.strip()
            except cv2.error:
                qr_text = ""

    if qr_text:
        matched_lm = None
        # Check exact payload match against Supabase landmarks in the selected building first
        for lm in landmarks:
            stored = (lm.get("qr_code_value") or "").strip()
            if stored and stored == qr_text:
                matched_lm = lm
                break

        # If not found in the selected building, search across all buildings in Supabase
        if matched_lm is None and building_id is not None:
            for lm in list_landmarks(building_id=None):
                stored = (lm.get("qr_code_value") or "").strip()
                if stored and stored == qr_text:
                    matched_lm = lm
                    break

        if matched_lm is not None:
            confidence = 0.98
            threshold = float(matched_lm.get("confidence_threshold") or default_thresh)
            has_node = matched_lm.get("node_id") is not None
            confirmed = confidence >= threshold and has_node
            level_num = matched_lm.get("floor_number")
            floor_desc = (
                f"{matched_lm['floor_label']} (Level {level_num})"
                if level_num is not None
                else matched_lm["floor_label"]
            )
            block_desc = f", {matched_lm['block_name']}" if matched_lm.get("block_name") else ""
            if not has_node:
                msg = (
                    f"QR landmark '{matched_lm['name']}' matched ({matched_lm['building_name']}{block_desc}, {floor_desc}), "
                    "but it is not linked to a navigation node yet. Please select your starting point manually."
                )
            else:
                msg = (
                    f"QR landmark identified: {matched_lm['name']} — "
                    f"{matched_lm['building_name']}{block_desc}, {floor_desc}."
                )
            return {
                "ok": True,
                "matched": True,
                "position_confirmed": confirmed,
                "method": "OpenCV QR Code Detection",
                "source_label": "Camera Landmark Identified" if confirmed else "Indoor Location Unavailable",
                "confidence": confidence,
                "threshold": threshold,
                "detected_text": qr_text,
                "landmark": matched_lm,
                "quality": quality,
                "capabilities": caps,
                "message": msg,
            }
        return {
            "ok": True,
            "matched": False,
            "position_confirmed": False,
            "method": "OpenCV QR Code Detection",
            "source_label": "Indoor Location Unavailable",
            "confidence": 0.0,
            "detected_text": qr_text,
            "quality": quality,
            "capabilities": caps,
            "message": f"QR code '{qr_text}' was decoded, but it is not registered to any landmark.",
        }

    # 2. Tesseract OCR (only when installed & binary found)
    ocr_text = ""
    if caps["ocr_available"]:
        tesseract_bin = _find_tesseract_binary()
        if tesseract_bin:
            pytesseract.pytesseract.tesseract_cmd = tesseract_bin
        gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
        clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
        enhanced = clahe.apply(gray)
        _, thresh_img = cv2.threshold(enhanced, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
        try:
            ocr_text = pytesseract.image_to_string(thresh_img, config="--psm 6").strip()
        except Exception:
            ocr_text = ""

        if ocr_text:
            lm, score = _match_text_against_landmarks(ocr_text, landmarks)
            if lm:
                threshold = float(lm.get("confidence_threshold") or default_thresh)
                has_node = lm.get("node_id") is not None
                confirmed = score >= threshold and has_node
                return {
                    "ok": True,
                    "matched": confirmed,
                    "position_confirmed": confirmed,
                    "method": "Tesseract OCR Sign Recognition",
                    "source_label": "Camera Landmark Identified" if confirmed else "Indoor Location Unavailable",
                    "confidence": score,
                    "threshold": threshold,
                    "detected_text": ocr_text,
                    "landmark": lm if confirmed else None,
                    "candidate": lm,
                    "quality": quality,
                    "capabilities": caps,
                    "message": (
                        f"Sign recognized: {lm['name']} ({round(score * 100)}% match)."
                        if confirmed
                        else (
                            f"Sign '{lm['name']}' matched, but it is not linked to a navigation node yet."
                            if score >= threshold and not has_node
                            else f"Text detected ('{ocr_text[:60]}'), but best match ({lm['name']} at {round(score * 100)}%) is below the {round(threshold * 100)}% confidence threshold."
                        )
                    ),
                }

    # 3. ORB Visual Feature Matching (if landmarks have uploaded reference photos)
    if static_root is not None:
        lm, score, good_matches = _match_orb_reference(img, landmarks, static_root)
        if lm and good_matches >= 14:
            threshold = float(lm.get("confidence_threshold") or default_thresh)
            has_node = lm.get("node_id") is not None
            confirmed = score >= threshold and good_matches >= 20 and has_node
            return {
                "ok": True,
                "matched": confirmed,
                "position_confirmed": confirmed,
                "method": "OpenCV ORB Feature Matching",
                "source_label": "Camera Landmark Identified" if confirmed else "Indoor Location Unavailable",
                "confidence": score,
                "threshold": threshold,
                "good_keypoints": good_matches,
                "landmark": lm if confirmed else None,
                "candidate": lm,
                "quality": quality,
                "capabilities": caps,
                "message": (
                    f"Visual reference matched: {lm['name']} ({good_matches} ORB keypoints, {round(score * 100)}% confidence)."
                    if confirmed
                    else (
                        f"Visual match for {lm['name']}, but it is not linked to a navigation node yet."
                        if score >= threshold and good_matches >= 20 and not has_node
                        else f"Weak visual similarity to {lm['name']} ({good_matches} keypoints). Position not updated to avoid false localization."
                    )
                ),
            }

    # Honest non-match fallback
    hints = []
    if quality["low_light"]:
        hints.append("Lighting appears dim; try pointing at a well-lit sign.")
    if quality["blurry"]:
        hints.append("Frame appears slightly blurry; hold the camera steady.")
    if not caps["ocr_available"]:
        hints.append("Tesseract OCR is not installed in this environment, so plain text sign reading is in Prototype Mode.")
    if caps["reference_image_landmarks"] == 0:
        hints.append("No reference sign photos have been uploaded by Admin yet for ORB visual matching.")
    hints.append("You can scan a registered QR marker or select your starting location manually.")

    return {
        "ok": True,
        "matched": False,
        "position_confirmed": False,
        "method": "OpenCV Frame Analysis (No Match)",
        "source_label": "Indoor Location Unavailable",
        "confidence": 0.0,
        "detected_text": ocr_text,
        "quality": quality,
        "capabilities": caps,
        "message": "Indoor location not identified. Please select your starting location manually.",
        "hints": hints,
    }


def match_manual_sign_text(sign_text: str, building_id: int | None = None) -> dict:
    """Explicit helper when a user manually types text seen on a sign (never labeled as camera detection)."""
    landmarks = list_landmarks(building_id=building_id)
    lm, score = _match_text_against_landmarks(sign_text, landmarks)
    default_thresh = float(get_setting("landmark_confidence_threshold", "0.65") or 0.65)
    if lm and score >= max(0.55, default_thresh - 0.1):
        return {
            "ok": True,
            "matched": True,
            "source_label": "Manually Selected",
            "confidence": score,
            "landmark": lm,
            "message": f"Matched entered sign text to {lm['name']} ({lm['floor_label']}). Please confirm before updating.",
        }
    return {
        "ok": True,
        "matched": False,
        "source_label": "Indoor Location Unavailable",
        "confidence": score,
        "landmark": None,
        "message": "No registered landmark matched that sign text. Select Building → Floor → Starting Location manually.",
    }


def analyze_indoor_scene(
    image_bytes: bytes | None = None,
    data_url: str | None = None,
) -> dict:
    """
    Assistive OpenCV geometric scene analysis for doors, corridors, stairs, signs, and obstacles.
    STRICT HONESTY CONTRACT:
      - Uses classical OpenCV edge/line/contour geometry (NOT a trained YOLO/deep object detector).
      - Explicitly sets `is_localization: False` — scene description NEVER determines exact room/floor.
      - Provides calm, cautious spoken wording only when lighting/sharpness are adequate.
    """
    img = None
    try:
        if image_bytes:
            img = _decode_image_bytes(image_bytes)
        elif data_url:
            img = _decode_data_url(data_url)
    except Exception as exc:
        return {"ok": False, "error": f"Could not decode image data: {exc}"}

    if img is None:
        return {"ok": False, "error": "Invalid or unreadable image frame."}

    # Resize to deterministic analysis width for consistent Vercel serverless latency
    h0, w0 = img.shape[:2]
    if w0 > 640:
        scale = 640.0 / float(w0)
        img = cv2.resize(img, (640, max(1, int(round(h0 * scale)))), interpolation=cv2.INTER_AREA)

    h, w = img.shape[:2]
    quality = _compute_image_quality(img)
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    blurred = cv2.GaussianBlur(gray, (5, 5), 0)
    edges = cv2.Canny(blurred, 65, 165)

    # Check QR first (real exact decoder — separate from localization confirmation)
    qr_detected = ""
    if hasattr(cv2, "QRCodeDetector"):
        try:
            decoded, _, _ = cv2.QRCodeDetector().detectAndDecode(img)
            if decoded:
                qr_detected = decoded.strip()
        except cv2.error:
            qr_detected = ""

    # 1. Hough lines for doorway verticals & corridor perspective diagonals
    lines = cv2.HoughLinesP(
        edges,
        rho=1,
        theta=np.pi / 180.0,
        threshold=55,
        minLineLength=max(40, int(h * 0.16)),
        maxLineGap=14,
    )
    vertical_xs: list[float] = []
    diagonal_count = 0
    horizontal_bands: list[int] = []
    if lines is not None:
        # Handle both OpenCV 4.x shape (N, 1, 4) and OpenCV 5.x shape (N, 4)
        for ln in lines.reshape(-1, 4):
            x1, y1, x2, y2 = [float(v) for v in ln]
            dx = abs(x2 - x1)
            dy = abs(y2 - y1)
            if dx < 12 and dy > h * 0.25:
                vertical_xs.append((x1 + x2) / 2.0)
            elif dy < 12 and dx > w * 0.25:
                horizontal_bands.append(int((y1 + y2) / 2.0))
            elif dx > 15 and dy > 15:
                slope = dy / max(dx, 1.0)
                if 0.25 <= slope <= 2.4:
                    diagonal_count += 1

    # Detect doorway pair: two separated strong vertical lines framing central width
    vertical_xs.sort()
    has_door_pair = False
    if len(vertical_xs) >= 2:
        for i in range(len(vertical_xs)):
            for j in range(i + 1, len(vertical_xs)):
                gap = vertical_xs[j] - vertical_xs[i]
                if 0.18 * w <= gap <= 0.72 * w:
                    has_door_pair = True
                    break
            if has_door_pair:
                break

    # 2. Stacked horizontal edge clusters (staircase cue) using Sobel-Y projection
    sobel_y = np.abs(cv2.Sobel(blurred, cv2.CV_64F, 0, 1, ksize=3))
    mid_band = sobel_y[int(h * 0.25):int(h * 0.92), int(w * 0.15):int(w * 0.85)]
    row_energy = np.mean(mid_band, axis=1) if mid_band.size else np.array([])
    stair_peaks = 0
    if row_energy.size >= 20:
        thresh = float(np.mean(row_energy) + 1.15 * np.std(row_energy))
        in_peak = False
        for val in row_energy:
            if val > thresh and not in_peak:
                stair_peaks += 1
                in_peak = True
            elif val <= thresh * 0.8:
                in_peak = False
    possible_stairs = stair_peaks >= 5 and len(horizontal_bands) >= 4

    # 3. Near-field obstacle clutter in lower-center walkway region
    walk_roi = edges[int(h * 0.58):, int(w * 0.2):int(w * 0.8)]
    walk_density = float(np.count_nonzero(walk_roi)) / float(max(1, walk_roi.size))
    possible_obstacle = walk_density >= 0.11
    possible_corridor = diagonal_count >= 4 and walk_density < 0.085

    # 4. Wall sign rectangular high-contrast region candidate (upper 60% of frame)
    upper_edges = edges[:int(h * 0.6), :]
    contours, _ = cv2.findContours(upper_edges, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    sign_rects = 0
    for c in contours:
        area = cv2.contourArea(c)
        if area < (w * h * 0.012) or area > (w * h * 0.28):
            continue
        peri = cv2.arcLength(c, True)
        approx = cv2.approxPolyDP(c, 0.03 * peri, True)
        if len(approx) == 4:
            rx, ry, rw, rh = cv2.boundingRect(approx)
            aspect = rw / float(max(1, rh))
            if 1.1 <= aspect <= 4.5:
                sign_rects += 1

    cues: list[dict] = []
    spoken_parts: list[str] = []

    if quality["low_light"]:
        spoken_parts.append("Lighting is dim.")
    if quality["blurry"]:
        spoken_parts.append("The picture looks blurry. Hold steady and try again.")
    if qr_detected:
        cues.append({"type": "qr_code", "label": "QR marker visible", "confidence": 0.96, "value": qr_detected})
        spoken_parts.append("A QR marker is visible in front of you.")
    if not quality["blurry"]:
        if possible_stairs:
            cues.append({"type": "stairs_candidate", "label": "Possible stairs ahead", "confidence": 0.52})
            spoken_parts.append("Possible stairs ahead. Please pause and look carefully.")
        if has_door_pair:
            cues.append({"type": "door_candidate", "label": "Possible doorway frame", "confidence": 0.48})
            spoken_parts.append("Possible doorway frame ahead.")
        if possible_corridor:
            cues.append({"type": "corridor_candidate", "label": "Possible open corridor", "confidence": 0.46})
            spoken_parts.append("There may be an open walkway ahead.")
        if possible_obstacle:
            cues.append({"type": "obstacle_warning", "label": "Clutter or obstacle cue ahead", "confidence": 0.55})
            spoken_parts.append("Caution: objects detected in the lower center view.")
        if sign_rects > 0:
            cues.append({"type": "sign_candidate", "label": "Possible wall sign region", "confidence": 0.42})
            spoken_parts.append("There may be a sign on the wall.")

    if not spoken_parts:
        spoken_parts.append("I could not clearly identify doors, stairs, or signs here.")

    return {
        "ok": True,
        "is_localization": False,
        "analysis_method": "OpenCV Geometric Scene Analysis (Not a Trained Object Detector)",
        "object_detector_installed": False,
        "quality": quality,
        "cues": cues,
        "metrics": {
            "vertical_lines": len(vertical_xs),
            "horizontal_lines": len(horizontal_bands),
            "diagonal_lines": diagonal_count,
            "stair_edge_peaks": stair_peaks,
            "walkway_edge_density": round(walk_density, 4),
            "sign_rect_candidates": sign_rects,
        },
        "spoken_description": " ".join(spoken_parts),
        "honest_note": (
            "Heuristic OpenCV cue analysis assists awareness only. It does NOT determine your exact floor/room "
            "and does NOT replace trained object detection (YOLO/ONNX) or physical mobility aids."
        ),
    }
