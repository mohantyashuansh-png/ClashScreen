"""
depth_check.py — Height-freshness check for ClashScreen.

Estimates whether a building's recorded height is plausibly stale
by analyzing a street-level photo.

Architecture:
  PRIMARY:  Gemini Vision (gemini-2.5-flash) — richer reasoning, no local model needed
  FALLBACK: Depth-Anything-V2-Small (ONNX) via onnxruntime — triggered on Gemini 429/404

IMPORTANT: Both paths return a COARSE STALENESS SIGNAL, not a certified measurement.
State this explicitly in the pitch: "A lightweight flag telling surveyors where
to look first — not a replacement for actual height measurement."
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

# ── ONNX Depth-Anything (Fallback) ───────────────────────────────────────────
try:
    import onnxruntime as ort
    import cv2
    import numpy as np
    _has_onnx = True
except ImportError:
    _has_onnx = False

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "")
ONNX_MODEL_PATH = os.path.join(os.path.dirname(__file__), "data", "models", "depth_anything_v2_small.onnx")

# Cached ONNX session (loaded once on first fallback use)
_onnx_session = None


# ── Prompt ────────────────────────────────────────────────────────────────────
HEIGHT_CHECK_PROMPT = """You are a civil engineering assistant analyzing a building photograph for an infrastructure survey tool.

Look at the building in this image and estimate:
1. How many above-ground floors does it have?
2. What is your best estimate of the total building height in metres? (assume ~3m per floor as a rough guide)
3. The recorded height in municipal records is {recorded_height_m} metres. Does the building in the photo look significantly taller or shorter than that?

Return ONLY a JSON object with exactly these fields — no explanation, no markdown:
{{
  "estimated_floors": <integer>,
  "estimated_height_m": <number>,
  "recorded_height_m": {recorded_height_m},
  "likely_mismatch": <true if your estimate differs from recorded by more than 3m, else false>,
  "confidence_adjustment": <"low" if likely_mismatch is true, else "unchanged">,
  "reasoning": "<one sentence explaining your estimate>"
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


def _check_with_gemini(image_path: str, recorded_height_m: float) -> dict:
    """Use Gemini Vision to estimate building height with auto key rotation."""
    img_bytes, mime_type = _encode_image(image_path)
    prompt = HEIGHT_CHECK_PROMPT.format(recorded_height_m=recorded_height_m)
    raw = _call_gemini(prompt, image_bytes=img_bytes, mime_type=mime_type, model="gemini-2.5-flash")
    result = _clean_json(raw)
    result["_provider"] = "gemini-2.5-flash"
    return result


def _check_with_onnx(image_path: str, recorded_height_m: float) -> dict:
    """
    Fallback: Depth-Anything-V2-Small ONNX inference.
    Returns a RELATIVE depth signal, not metric height.
    """
    global _onnx_session

    if not _has_onnx:
        raise RuntimeError("onnxruntime or opencv not installed.")
    if not os.path.exists(ONNX_MODEL_PATH):
        raise RuntimeError(
            f"ONNX model not found at {ONNX_MODEL_PATH}. "
            "Run: python scripts/fetch_depth_model.py"
        )

    if _onnx_session is None:
        # Force CPU-only: cuDNN9 (cudnn64_9.dll) is required for CUDA provider
        # but is not installed by default on Windows. CPU inference is fast enough
        # for a single image fallback (~1-2s), and Gemini Vision handles the
        # primary path. TensorRT/CUDA providers are left out intentionally.
        _onnx_session = ort.InferenceSession(
            ONNX_MODEL_PATH,
            providers=["CPUExecutionProvider"],
        )

    img = cv2.imread(image_path)
    if img is None:
        raise ValueError(f"Could not read image: {image_path}")

    img = cv2.resize(img, (518, 518))
    img = img.astype(np.float32) / 255.0
    img = np.transpose(img, (2, 0, 1))[np.newaxis, :]

    input_name = _onnx_session.get_inputs()[0].name
    depth_map = _onnx_session.run(None, {input_name: img})[0]
    depth_range = float(depth_map.max() - depth_map.min())

    # Heuristic: calibrate against known reference (~3m ground floor door)
    reference_m = 3.0
    estimated_relative_height = depth_range * reference_m
    mismatch = abs(estimated_relative_height - recorded_height_m) > 3.0

    return {
        "estimated_floors": None,   # ONNX can't estimate floors
        "estimated_height_m": round(estimated_relative_height, 1),
        "recorded_height_m": recorded_height_m,
        "likely_mismatch": bool(mismatch),
        "confidence_adjustment": "low" if mismatch else "unchanged",
        "reasoning": "Relative depth signal from Depth-Anything-V2-Small ONNX model. Not a certified metric measurement.",
        "_provider": "depth-anything-v2-onnx-fallback",
    }


def flag_height_mismatch(image_path: str, recorded_height_m: float = 10.0) -> dict:
    """
    Main entrypoint: analyze a building photo and flag if the recorded height looks stale.

    Args:
        image_path:         Path to a JPG/PNG street-level building photo
        recorded_height_m:  The height currently in municipal records (metres)

    Returns:
        dict with: estimated_floors, estimated_height_m, recorded_height_m,
                   likely_mismatch (bool), confidence_adjustment, reasoning, _provider
    """
    # ── Try Gemini Vision (auto key rotation) ───────────────────────────────────────
    try:
        return _check_with_gemini(image_path, recorded_height_m)
    except Exception as e:
        print(f"[WARN] All Gemini keys failed ({type(e).__name__}). Falling back to ONNX depth model...")

    # ── Fallback: ONNX ────────────────────────────────────────────────────────
    return _check_with_onnx(image_path, recorded_height_m)
