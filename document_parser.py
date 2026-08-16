"""
document_parser.py — PDF -> structured GeoJSON parameters via Gemini (primary) / Claude (fallback).

Architecture:
  1. pdfplumber extracts raw text from the PDF
  2. Gemini 2.0 Flash parses it into structured JSON  (uses google-genai SDK)
  3. If Gemini returns 429 (quota) or any API error, falls back to Claude Sonnet
  4. Both models given the same strict prompt — explicitly told NOT to invent coordinates.

SDK note: uses google-genai (new SDK), NOT the deprecated google-generativeai package.
"""

import os
import json
import pdfplumber
from gemini_client import call_gemini as _call_gemini

# ── Gemini (Primary) — new google-genai SDK ─────────────────────────────────
try:
    from google import genai as google_genai
    from google.genai import errors as genai_errors
    _has_gemini = True
except ImportError:
    _has_gemini = False

# ── Anthropic / Claude (Fallback) ────────────────────────────────────────────
try:
    import anthropic as _anthropic
    _has_anthropic = True
except ImportError:
    _has_anthropic = False

# Load .env file if present
try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

GEMINI_API_KEY   = os.environ.get("GEMINI_API_KEY", "")
ANTHROPIC_API_KEY = os.environ.get("ANTHROPIC_API_KEY", "")


# ── Prompt ────────────────────────────────────────────────────────────────────
EXTRACTION_PROMPT_TEMPLATE = """You are extracting structured infrastructure alignment data from a government tender or project document.

From the text below, extract ALL of the following if present:
- Alignment coordinates or waypoints (lat/lng pairs, WGS84 if identifiable)
- Road or corridor width in metres
- Minimum vertical clearance / underclearance in metres
- Structure type (e.g., flyover, underpass, elevated road)
- Any chainage points or chainages mentioned (as notes)

Return ONLY a single valid JSON object with EXACTLY this structure — no explanation, no markdown, no code fences:

{{
  "alignment_points": [[lat, lng], [lat, lng], ...],
  "width_m": <number or null>,
  "height_clearance_m": <number or null>,
  "structure_type": "<string or null>",
  "notes": "<brief string summarising what you found and what was absent>"
}}

CRITICAL RULES:
1. If you cannot find real coordinates in the text, return alignment_points as an empty list []. DO NOT invent or estimate coordinates.
2. All numbers must be plain numbers, not strings.
3. Return ONLY the JSON object. No other text before or after it.

DOCUMENT TEXT:
{text}
"""


def extract_text_from_pdf(pdf_path: str) -> str:
    """Extract all text from a PDF using pdfplumber."""
    text = ""
    with pdfplumber.open(pdf_path) as pdf:
        for page in pdf.pages:
            page_text = page.extract_text()
            if page_text:
                text += page_text + "\n"
    return text.strip()


def _clean_json_response(raw: str) -> str:
    """
    Extract the outermost JSON object from a model response.
    Handles markdown code fences and any surrounding preamble text.
    """
    raw = raw.strip()

    # Strip markdown fences line by line (most reliable approach)
    lines = raw.splitlines()
    cleaned_lines = []
    for line in lines:
        stripped = line.strip()
        if stripped.startswith("```"):
            continue  # drop fence lines entirely
        cleaned_lines.append(line)
    raw = "\n".join(cleaned_lines).strip()

    # Extract outermost JSON object: from first { to last }
    start = raw.find("{")
    end = raw.rfind("}")
    if start != -1 and end != -1 and end > start:
        return raw[start : end + 1]

    return raw


def _normalize_alignment_points(result: dict) -> dict:
    """
    Normalize alignment_points to [[lat, lng]] format.
    Gemini sometimes returns [{latitude: x, longitude: y}] or [{lat: x, lng: y}].
    The clash engine needs plain [[lat, lng]] arrays.
    """
    pts = result.get("alignment_points", [])
    if not pts or not isinstance(pts, list):
        return result
    # If already [[lat, lng]] format, leave as-is
    if isinstance(pts[0], (list, tuple)):
        return result
    # Convert from dict format
    normalized = []
    for pt in pts:
        if isinstance(pt, dict):
            lat = pt.get("latitude") or pt.get("lat")
            lng = pt.get("longitude") or pt.get("lng") or pt.get("lon")
            if lat is not None and lng is not None:
                normalized.append([float(lat), float(lng)])
        elif isinstance(pt, (list, tuple)) and len(pt) >= 2:
            normalized.append([float(pt[0]), float(pt[1])])
    result["alignment_points"] = normalized
    return result


def _parse_with_gemini(text: str) -> dict:
    """Call Gemini 2.5 Flash."""
    prompt = EXTRACTION_PROMPT_TEMPLATE.format(text=text[:8000])
    raw = _call_gemini(prompt)
    cleaned = _clean_json_response(raw)
    result = json.loads(cleaned)
    return _normalize_alignment_points(result)


def _parse_with_claude(text: str) -> dict:
    """Fallback: Claude Sonnet via Anthropic API."""
    if not _has_anthropic:
        raise RuntimeError("anthropic package not installed.")
    if not ANTHROPIC_API_KEY:
        raise RuntimeError("ANTHROPIC_API_KEY not set -- cannot use Claude fallback.")

    client = _anthropic.Anthropic(api_key=ANTHROPIC_API_KEY)
    prompt = EXTRACTION_PROMPT_TEMPLATE.format(text=text[:8000])
    response = client.messages.create(
        model="claude-sonnet-4-5",
        max_tokens=1000,
        messages=[{"role": "user", "content": prompt}],
    )
    raw = response.content[0].text
    cleaned = _clean_json_response(raw)
    result = json.loads(cleaned)
    return _normalize_alignment_points(result)


def parse_alignment_from_text(raw_text: str) -> dict:
    """
    Try Gemini (with 3-key rotation) first; fall back to Claude on total failure.
    """
    # ── Try Gemini (auto key rotation inside call_gemini) ───────────────────────
    try:
        result = _parse_with_gemini(raw_text)
        result["_provider"] = "gemini-2.5-flash"
        return result
    except Exception as e:
        print(f"[WARN] All Gemini keys failed ({type(e).__name__}). Trying Claude fallback...")

    # ── Fallback: Claude ──────────────────────────────────────────────────────
    try:
        result = _parse_with_claude(raw_text)
        result["_provider"] = "claude-fallback"
        return result
    except Exception as e:
        raise RuntimeError(f"Both Gemini and Claude failed. Claude error: {e}") from e


def parse_document(pdf_path: str) -> dict:
    """
    Main entrypoint: PDF path -> structured alignment parameters.
    """
    raw_text = extract_text_from_pdf(pdf_path)

    if not raw_text:
        return {
            "error": "No extractable text found — document may be a scanned image PDF. OCR required.",
            "alignment_points": [],
            "width_m": None,
            "height_clearance_m": None,
            "notes": "Text extraction returned empty.",
        }

    return parse_alignment_from_text(raw_text)
