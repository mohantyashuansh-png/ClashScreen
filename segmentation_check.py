"""
segmentation_check.py — Unregistered structure detection for ClashScreen.

Detects buildings visible in a satellite/overhead image and compares
against known OSM records to flag potentially unregistered structures.

Architecture:
  PRIMARY:  Gemini Vision (gemini-2.5-flash) — counts and describes structures
  FALLBACK: YOLOv8s building segmentation — triggered on Gemini 429/404

SCOPE HONESTY: For this demo, we use count comparison as the signal
(detected count vs. known record count). Full pixel-to-real-world coordinate
georeferencing of detected masks is a stated future extension, not claimed as done.
"""

import os
import json
import base64
from gemini_client import call_gemini as _call_gemini

# ── Gemini Vision (Primary) ───────────────────────────────────────────────────
try:
    from google import genai as google_genai
    import warnings
    warnings.filterwarnings("ignore", message=".*AFC.*")
    _has_gemini = True
except ImportError:
    _has_gemini = False

# ── YOLOv8s (Fallback) ───────────────────────────────────────────────────────
# Wrapped in try/except — ultralytics is not officially tested on Python 3.14
# and may fail to import due to PyTorch dependency. If so, we degrade gracefully
# to Gemini-only with a clear error message.
try:
    from ultralytics import YOLO as _YOLO
    _has_yolo = True
except ImportError:
    _has_yolo = False

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "")

# Cached YOLO model (loaded once on first fallback use)
_yolo_model = None


# ── Prompt ────────────────────────────────────────────────────────────────────
SEGMENT_PROMPT = """You are a satellite imagery analyst helping an infrastructure survey tool detect unregistered buildings.

Look at this overhead/satellite image and:
1. Count the distinct building structures you can see (rooftops visible from above)
2. Estimate how many look residential vs. commercial/industrial
3. Note any structures that look informal, temporary, or likely unregistered (no clear foundation, makeshift roofing, irregular shapes)

The current municipal database has {known_count} building records for this area.

Return ONLY a JSON object with exactly these fields — no explanation, no markdown:
{{
  "detected_structures": <integer — total buildings you can see>,
  "residential_estimate": <integer>,
  "commercial_estimate": <integer>,
  "informal_flags": <integer — structures that look informal/temporary>,
  "known_records": {known_count},
  "possible_unregistered": <max(0, detected_structures - known_records)>,
  "gemini_notes": "<one sentence about image quality and any notable observations>",
  "caveat": "Count comparison only — pixel-to-coordinate georeferencing of individual structures is a future extension."
}}
"""


def _encode_image(image_path: str) -> tuple[bytes, str]:
    """Read image file and return (bytes, mime_type)."""
    with open(image_path, "rb") as f:
        data = f.read()
    ext = os.path.splitext(image_path)[1].lower()
    mime = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png"}.get(ext, "image/jpeg")
    return data, mime


def _clean_json(raw: str) -> dict:
    """Extract JSON object from response text."""
    raw = raw.strip()
    lines = [l for l in raw.splitlines() if not l.strip().startswith("```")]
    raw = "\n".join(lines).strip()
    start, end = raw.find("{"), raw.rfind("}")
    if start != -1 and end > start:
        raw = raw[start : end + 1]
    return json.loads(raw)


def _detect_with_gemini(image_path: str, known_count: int) -> dict:
    """Use Gemini Vision to count buildings with auto key rotation."""
    img_bytes, mime_type = _encode_image(image_path)
    prompt = SEGMENT_PROMPT.format(known_count=known_count)
    raw = _call_gemini(prompt, image_bytes=img_bytes, mime_type=mime_type, model="gemini-2.5-flash")
    result = _clean_json(raw)
    result["_provider"] = "gemini-2.5-flash"
    return result


def _detect_with_yolo(image_path: str, known_count: int) -> dict:
    """
    Fallback: YOLOv8s building segmentation.
    Counts detected masks and compares to known_count.
    """
    global _yolo_model

    if not _has_yolo:
        raise RuntimeError(
            "ultralytics not installed or incompatible with current Python version. "
            "Gemini Vision primary path is required."
        )

    if _yolo_model is None:
        # Auto-downloads on first run from Ultralytics Hub (now local)
        model_path = os.path.join(os.path.dirname(__file__), "data", "models", "yolov8s-building-segmentation.pt")
        _yolo_model = _YOLO(model_path)

    results = _yolo_model.predict(image_path, conf=0.4, verbose=False)
    detected = len(results[0].masks.data) if results[0].masks is not None else 0
    possible_unregistered = max(0, detected - known_count)

    return {
        "detected_structures": detected,
        "residential_estimate": None,
        "commercial_estimate": None,
        "informal_flags": None,
        "known_records": known_count,
        "possible_unregistered": possible_unregistered,
        "gemini_notes": None,
        "caveat": "YOLOv8s fallback — count comparison only, no coordinate georeferencing.",
        "_provider": "yolov8s-fallback",
    }


def detect_unregistered_structures(
    satellite_image_path: str,
    known_building_polygons: list,
) -> dict:
    """
    Main entrypoint: analyze satellite image and compare detected count to known records.

    Args:
        satellite_image_path:    Path to a JPG/PNG overhead/satellite image
        known_building_polygons: List of Shapely polygons from OSM/municipal dataset
                                 (used for known_count only — no pixel alignment done)

    Returns:
        dict with: detected_structures, known_records, possible_unregistered,
                   gemini_notes, caveat, _provider
    """
    known_count = len(known_building_polygons)

    # ── Try Gemini Vision (auto key rotation) ───────────────────────────────────────
    try:
        return _detect_with_gemini(satellite_image_path, known_count)
    except Exception as e:
        print(f"[WARN] All Gemini keys failed ({type(e).__name__}). Falling back to YOLOv8s...")

    # ── Fallback: YOLOv8s ───────────────────────────────────────────────────────────────
    return _detect_with_yolo(satellite_image_path, known_count)
