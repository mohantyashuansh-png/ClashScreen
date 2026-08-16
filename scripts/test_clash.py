"""
test_clash.py — Standalone test for the clash engine + risk scoring.

Run: python scripts/test_clash.py
(with clashscreen-env activated and from the project root)

Expected output:
  - Realistic distance numbers (not all 0 or all 5000+)
  - At least a few buildings with overlap=True or small distances
  - Red/orange results sorted first
"""

import json
import os
import sys

# Allow importing from project root when run as a script
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from clash_engine import run_clash_check
from risk_scoring import enrich_results, summary_stats

ALIGNMENT_PATH = os.path.join(os.path.dirname(__file__), "..", "data", "flyover_alignment.geojson")
BUILDINGS_PATH = os.path.join(os.path.dirname(__file__), "..", "data", "nagpur_buildings.geojson")


def main():
    print("=" * 60)
    print("ClashScreen -- Standalone Clash Engine Test")
    print("=" * 60)

    if not os.path.exists(BUILDINGS_PATH):
        print(f"\n[ERROR] Buildings file not found: {BUILDINGS_PATH}")
        print("Run: python scripts/fetch_data.py\n")
        sys.exit(1)

    if not os.path.exists(ALIGNMENT_PATH):
        print(f"\n[ERROR] Alignment file not found: {ALIGNMENT_PATH}")
        sys.exit(1)

    print(f"\nAlignment:  {ALIGNMENT_PATH}")
    print(f"Buildings:  {BUILDINGS_PATH}")
    print("\nRunning clash check (buffer=15m)...")

    results = run_clash_check(ALIGNMENT_PATH, BUILDINGS_PATH, buffer_meters=15)
    enriched = enrich_results(results)
    stats = summary_stats(enriched)

    print("\n-- Summary " + "-" * 49)
    print(json.dumps(stats, indent=2))

    print("\n-- First 10 Results (highest risk first) " + "-" * 19)
    print(json.dumps(enriched[:10], indent=2))

    # Sanity checks
    print("\n-- Sanity Checks " + "-" * 43)
    all_zero = all(r["distance_m"] == 0 for r in enriched)
    all_huge = all(r["distance_m"] > 1000 for r in enriched)

    if all_zero:
        print("[WARN] All distances are 0. Check that CRS reprojection is working.")
    elif all_huge:
        print("[WARN] All distances > 1000m. Your alignment coordinates may not")
        print("   overlap with the building bounding box -- redraw the alignment.")
    else:
        print(f"[OK] Distance range: {min(r['distance_m'] for r in enriched):.1f}m "
              f"-- {max(r['distance_m'] for r in enriched):.1f}m  (looks realistic)")

    if stats["by_risk"]["red"] > 0 or stats["by_risk"]["orange"] > 0:
        print(f"[OK] Conflicts detected: {stats['by_risk']['red']} red, {stats['by_risk']['orange']} orange")
    else:
        print("[WARN] No red/orange conflicts found. If your alignment passes through the")
        print("   bounding box, try buffer_meters=30.")

    print("\nDone. If everything looks good, proceed to Phase 4 (FastAPI).")


if __name__ == "__main__":
    main()
