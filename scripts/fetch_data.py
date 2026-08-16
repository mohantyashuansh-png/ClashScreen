"""
fetch_data.py — Run ONCE to download real building footprints from OpenStreetMap.
Uses a tight bounding box around the Indora-Dighori flyover corridor in Nagpur.

osmnx 2.x NOTE: bbox order changed to (left, bottom, right, top) = (west, south, east, north)
Old osmnx (<2.0): features_from_bbox(north, south, east, west, tags)
New osmnx (2.x):  features_from_bbox((west, south, east, north), tags)

Usage:
    python scripts/fetch_data.py

Output:
    data/nagpur_buildings.geojson
"""

import osmnx as ox
import geopandas as gpd
import os

import json
from shapely.geometry import LineString

# Dynamically calculate bounding box from alignment
with open("data/flyover_alignment.geojson", "r") as f:
    align_data = json.load(f)
coords = align_data["features"][0]["geometry"]["coordinates"]
line = LineString(coords)
bounds = line.bounds # (west, south, east, north)

WEST  = bounds[0] - 0.001
SOUTH = bounds[1] - 0.001
EAST  = bounds[2] + 0.001
NORTH = bounds[3] + 0.001

# osmnx 2.x bbox tuple: (left, bottom, right, top)
BBOX = (WEST, SOUTH, EAST, NORTH)

ox.settings.timeout = 180  # 3-minute timeout for slow connections

OUTPUT_PATH = os.path.join(os.path.dirname(__file__), "..", "data", "nagpur_buildings.geojson")

def main():
    print(f"Fetching buildings from OSM for bounding box:")
    print(f"  N={NORTH}, S={SOUTH}, E={EAST}, W={WEST}")
    print("This may take 30-90 seconds on first run (OSM API)...")

    tags = {"building": True}

    try:
        buildings = ox.features_from_bbox(
            bbox=BBOX,   # osmnx 2.x: (left=west, bottom=south, right=east, top=north)
            tags=tags,
        )
    except Exception as e:
        print(f"[ERROR] osmnx fetch failed: {e}")
        raise

    # Filter to polygon geometries only (buildings are polygons, not points/lines)
    buildings = buildings[buildings.geometry.type.isin(["Polygon", "MultiPolygon"])]

    # osmnx 2.x: reset_index() may produce MultiIndex columns — flatten them
    buildings = buildings.reset_index()

    # Flatten any MultiIndex columns to strings
    if hasattr(buildings.columns, "levels"):
        buildings.columns = ["_".join(str(c) for c in col).strip("_") if isinstance(col, tuple) else str(col)
                             for col in buildings.columns]

    # Find the OSM ID column — osmnx 2.x names it differently depending on feature type
    id_col = next((c for c in buildings.columns if "osmid" in c.lower() or c == "id"), None)
    if id_col and id_col != "osmid":
        buildings = buildings.rename(columns={id_col: "osmid"})
    elif id_col is None:
        buildings["osmid"] = buildings.index.astype(str)

    # Keep only what the clash engine needs
    keep_cols = ["osmid", "geometry"]
    # Add optional columns if present
    for col in ["name", "building"]:
        if col in buildings.columns:
            keep_cols.append(col)

    buildings = buildings[[c for c in keep_cols if c in buildings.columns]].copy()
    buildings["source"] = "OSM"
    buildings["last_updated"] = "unknown"   # OSM doesn't expose per-feature edit timestamps cleanly

    # Ensure output directory exists
    os.makedirs(os.path.dirname(OUTPUT_PATH), exist_ok=True)

    buildings.to_file(OUTPUT_PATH, driver="GeoJSON")
    print(f"\n[OK] Saved {len(buildings)} building polygons -> {OUTPUT_PATH}")
    print("   Open data/nagpur_buildings.geojson at geojson.io to visually verify.")

if __name__ == "__main__":
    main()
