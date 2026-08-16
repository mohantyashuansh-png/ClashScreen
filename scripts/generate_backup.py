"""
generate_backup.py — Run once after everything works to create offline demo backups.

Run AFTER confirming all live endpoints return correct data:
  python scripts/generate_backup.py

This saves:
  data/demo_backup_results.json  — cached clash check output
  data/demo_backup_parse.json    — cached document parse output

The FastAPI endpoints automatically fall back to these files if live calls fail.
"""

import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from clash_engine import run_clash_check
from risk_scoring import enrich_results, summary_stats

BASE_DIR = os.path.join(os.path.dirname(__file__), "..")
DATA_DIR = os.path.join(BASE_DIR, "data")

ALIGNMENT_PATH = os.path.join(DATA_DIR, "flyover_alignment.geojson")
BUILDINGS_PATH = os.path.join(DATA_DIR, "nagpur_buildings.geojson")
TEST_PDF_PATH  = os.path.join(BASE_DIR, "test_files", "sample_tender.pdf")


def backup_clash():
    print("Generating backup clash results...")
    raw = run_clash_check(ALIGNMENT_PATH, BUILDINGS_PATH, buffer_meters=15)
    enriched = enrich_results(raw)
    stats = summary_stats(enriched)
    payload = {
        "source": "cached-backup",
        "buffer_meters": 15,
        "summary": stats,
        "results": enriched,
    }
    out = os.path.join(DATA_DIR, "demo_backup_results.json")
    with open(out, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2)
    print(f"[OK] Saved -> {out}  ({len(enriched)} buildings, {stats['flagged']} flagged)")


def backup_parse():
    if not os.path.exists(TEST_PDF_PATH):
        print(f"[WARN] Sample PDF not found at {TEST_PDF_PATH} -- skipping parse backup.")
        print("   Run: python scripts/generate_sample_pdf.py  first.")
        return

    print("Generating backup document parse result...")
    try:
        from document_parser import parse_document
        result = parse_document(TEST_PDF_PATH)
        payload = {"source": "cached-backup", "filename": "sample_tender.pdf", **result}
        out = os.path.join(DATA_DIR, "demo_backup_parse.json")
        with open(out, "w", encoding="utf-8") as f:
            json.dump(payload, f, indent=2)
        print(f"[OK] Saved -> {out}")
    except Exception as e:
        print(f"[ERROR] Document parse failed: {e}")


if __name__ == "__main__":
    backup_clash()
    backup_parse()
    print("\n[DONE] Backup files created. Your demo is now offline-resilient.")
