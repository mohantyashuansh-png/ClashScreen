"""
risk_scoring.py — Risk and confidence scoring for ClashScreen.

Deliberately NOT a trained ML model. These are explicit, justifiable rules
that can be stated out loud to a judge or a municipal commissioner:
  - Risk is based on measured geometric distance vs. defined thresholds.
  - Confidence is based on data source metadata quality.

This makes the system auditable and its outputs explainable, which matters
more than model accuracy for a triage tool used in a public-infrastructure context.
"""


# ── Risk Thresholds ─────────────────────────────────────────────────────────
# These match the corridor design specs:
#   Red:    building footprint overlaps the corridor → direct physical conflict
#   Orange: within 5 m of corridor edge → inside structural safety margin
#   Yellow: within 15 m → near the buffer edge, needs monitoring
#   Green:  beyond 15 m → clear in available data (not "safe" — just "clear")
# ─────────────────────────────────────────────────────────────────────────────

RISK_THRESHOLDS = {
    "red": 0,        # overlap == True (distance effectively 0 or inside)
    "orange": 5,     # distance_m < 5
    "yellow": 15,    # distance_m < 15
}

RISK_ORDER = {"red": 0, "orange": 1, "yellow": 2, "green": 3}
CONF_ORDER = {"low": 0, "medium": 1, "high": 2}


def score_risk(distance_m: float, overlap: bool) -> str:
    """
    Classify risk level based on distance from the corridor boundary.

    Args:
        distance_m: Distance from building edge to corridor boundary (metres).
                    A distance of 0 means the building is inside the corridor.
        overlap:    True if the building footprint intersects the corridor polygon.

    Returns:
        One of: "red", "orange", "yellow", "green"
    """
    if overlap:
        return "red"
    elif distance_m < RISK_THRESHOLDS["orange"]:
        return "orange"
    elif distance_m < RISK_THRESHOLDS["yellow"]:
        return "yellow"
    else:
        return "green"


def score_confidence(source: str, last_updated: str) -> str:
    """
    Classify data confidence based on source quality and freshness.

    This is honest about what we don't know. OSM data doesn't expose
    per-feature edit timestamps cleanly, so we flag it as "medium" rather
    than claiming high confidence with stale or unknown-age data.

    Args:
        source:       Data source identifier (e.g., "OSM", "Municipal GIS")
        last_updated: ISO date string or "unknown"

    Returns:
        One of: "high", "medium", "low"
    """
    source_lower = source.lower() if source else ""
    updated_unknown = (not last_updated) or last_updated.strip().lower() in ("unknown", "none", "")

    if source_lower == "osm" and updated_unknown:
        # Honest: OSM data freshness is genuinely uncertain.
        # We can't claim high confidence when we don't know how recent the record is.
        return "medium"
    elif updated_unknown:
        return "low"
    elif "municipal" in source_lower or "survey" in source_lower:
        return "high"
    else:
        return "medium"


def enrich_results(clash_results: list[dict]) -> list[dict]:
    """
    Add risk + confidence scores to each clash result, then sort:
      Primary sort:   Risk level (red → green, highest risk first)
      Secondary sort: Confidence (low → high, least certain first within same risk)

    The combined sort order ensures surveyors see:
      1. High-risk, low-confidence records first → most urgent for field check
      2. High-risk, high-confidence records next → confirmed conflicts
      3. Low-risk, low-confidence records next → uncertainty worth checking

    Args:
        clash_results: Output from clash_engine.run_clash_check()

    Returns:
        Same list with 'risk' and 'confidence' keys added, sorted.
    """
    for r in clash_results:
        r["risk"] = score_risk(r["distance_m"], r["overlap"])
        r["confidence"] = score_confidence(r["source"], r["last_updated"])

    clash_results.sort(
        key=lambda r: (
            RISK_ORDER[r["risk"]],
            CONF_ORDER[r["confidence"]],
        )
    )

    return clash_results


def summary_stats(clash_results: list[dict]) -> dict:
    """
    Generate a summary for the report header.

    Returns:
        dict with counts per risk level and overall stats.
    """
    total = len(clash_results)
    counts = {"red": 0, "orange": 0, "yellow": 0, "green": 0}
    conf_counts = {"high": 0, "medium": 0, "low": 0}
    unreg_counts = {"red": 0, "orange": 0, "yellow": 0, "green": 0}

    for r in clash_results:
        if r.get("is_unregistered"):
            unreg_counts[r["risk"]] += 1
        else:
            counts[r["risk"]] += 1
            conf_counts[r["confidence"]] += 1

    flagged = counts["red"] + counts["orange"] + counts["yellow"]
    unreg_flagged = unreg_counts["red"] + unreg_counts["orange"] + unreg_counts["yellow"]
    
    return {
        "total_structures": total,
        "flagged": flagged,
        "clear": counts["green"],
        "by_risk": counts,
        "by_confidence": conf_counts,
        "unreg_by_risk": unreg_counts,
        "recommendation": (
            f"{flagged} official structures flagged. "
            f"WARNING: {unreg_flagged} UNREGISTERED structures also flagged for collision."
        ),
    }
