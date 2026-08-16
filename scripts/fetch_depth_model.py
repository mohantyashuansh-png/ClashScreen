"""
fetch_depth_model.py — One-shot script to pre-download Depth-Anything-V2-Small ONNX model.

Run this ONCE before the hackathon to cache the model locally so
the fallback path in depth_check.py works offline.

Output: data/models/depth_anything_v2_small.onnx

Usage:
    python scripts/fetch_depth_model.py
"""

import os
import shutil

try:
    from huggingface_hub import hf_hub_download
except ImportError:
    print("[ERROR] huggingface_hub not installed. Run: pip install huggingface_hub")
    raise

OUTPUT_DIR = os.path.join(os.path.dirname(__file__), "..", "data", "models")
OUTPUT_PATH = os.path.join(OUTPUT_DIR, "depth_anything_v2_small.onnx")


def main():
    os.makedirs(OUTPUT_DIR, exist_ok=True)

    if os.path.exists(OUTPUT_PATH):
        size_mb = os.path.getsize(OUTPUT_PATH) / (1024 * 1024)
        print(f"[OK] Model already exists at {OUTPUT_PATH} ({size_mb:.1f} MB)")
        return

    print("Downloading Depth-Anything-V2-Small ONNX model from HuggingFace...")
    print("(~25 MB download, takes ~30 seconds on slow connections)")

    cached_path = hf_hub_download(
        repo_id="onnx-community/depth-anything-v2-small",
        filename="onnx/model_int8.onnx",
    )

    shutil.copy2(cached_path, OUTPUT_PATH)
    size_mb = os.path.getsize(OUTPUT_PATH) / (1024 * 1024)
    print(f"[OK] Saved -> {OUTPUT_PATH} ({size_mb:.1f} MB)")
    print("Depth-Anything-V2-Small ONNX model is ready for offline use.")


if __name__ == "__main__":
    main()
