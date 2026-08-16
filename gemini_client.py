"""
gemini_client.py — Centralised Gemini API key rotation.

Usage:
    from gemini_client import call_gemini

    response_text = call_gemini(
        prompt="Describe this image",
        image_bytes=b"...",      # optional
        mime_type="image/jpeg",  # optional
        model="gemini-2.5-flash",
    )

If the primary key gets a 429 / ResourceExhausted, it automatically retries
with KEY_2, then KEY_3.  If all three are exhausted, raises the last error.
"""

import os
import time
import logging
from dotenv import load_dotenv

load_dotenv()

log = logging.getLogger(__name__)

# ── Key pool (primary + fallbacks) ────────────────────────────────────────────
def _load_keys() -> list[str]:
    keys = []
    for env in ("GEMINI_API_KEY", "GEMINI_API_KEY_2", "GEMINI_API_KEY_3"):
        v = os.environ.get(env, "").strip()
        if v:
            keys.append(v)
    return keys

KEYS = _load_keys()

# ── Import Gemini SDK ──────────────────────────────────────────────────────────
try:
    from google import genai as _genai
    from google.genai import types as _gtypes
    _HAS_GEMINI = True
except ImportError:
    _HAS_GEMINI = False
    log.warning("google-genai not installed — Gemini calls will fail")


def _is_rate_limit(exc: Exception) -> bool:
    """Return True if this exception is a 429 / quota error."""
    msg = str(exc).lower()
    return any(kw in msg for kw in ("429", "resource_exhausted", "quota", "rate limit", "resourceexhausted"))


def call_gemini(
    prompt: str,
    *,
    image_bytes: bytes | None = None,
    mime_type: str = "image/jpeg",
    model: str = "gemini-2.5-flash",
    retry_delay: float = 1.0,
) -> str:
    """
    Call Gemini with automatic key rotation on 429.

    Returns the response text as a string.
    Raises RuntimeError if all keys fail.
    """
    if not _HAS_GEMINI:
        raise RuntimeError("google-genai package not installed")
    if not KEYS:
        raise RuntimeError("No Gemini API keys configured in .env")

    last_exc: Exception | None = None

    for idx, key in enumerate(KEYS):
        key_label = f"KEY_{idx+1}" if idx > 0 else "PRIMARY_KEY"
        try:
            client = _genai.Client(api_key=key)

            # Build content parts
            parts: list = [prompt]
            if image_bytes is not None:
                parts = [
                    _gtypes.Part.from_bytes(data=image_bytes, mime_type=mime_type),
                    prompt,
                ]

            response = client.models.generate_content(
                model=model,
                contents=parts,
            )
            if idx > 0:
                log.info("gemini_client: succeeded with %s after %d key(s) failed", key_label, idx)
            return response.text

        except Exception as exc:
            last_exc = exc
            if _is_rate_limit(exc):
                log.warning(
                    "gemini_client: %s hit 429/quota (%s) — rotating to next key",
                    key_label, exc,
                )
                if retry_delay and idx < len(KEYS) - 1:
                    time.sleep(retry_delay)
                continue  # try next key
            else:
                # Non-rate-limit error → don't rotate, re-raise immediately
                raise

    raise RuntimeError(
        f"All {len(KEYS)} Gemini API key(s) exhausted (last error: {last_exc})"
    )
