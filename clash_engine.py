"""
clash_engine.py — Core geometry logic for ClashScreen.

Deterministic geometry, not ML. We measure distances and intersections
between the proposed infrastructure alignment and existing building footprints.
All calculations happen in EPSG:32643 (UTM Zone 43N) — the correct metric
CRS for Nagpur, Maharashtra — so distances are real metres, not degrees.
"""

import geopandas as gpd
from shapely.geometry import shape
import os


def load_and_prepare(alignment_path: str, buildings_path: str):
    """
    Load alignment + buildings GeoJSON and reproject both to EPSG:32643.
    Returns: (alignment GeoDataFrame, buildings GeoDataFrame) in metric CRS.
    """
    alignment = gpd.read_file(alignment_path)
    buildings = gpd.read_file(buildings_path)

    # Input files are in WGS84 (EPSG:4326 — lat/lng degrees).
    # We MUST reproject to a metric CRS before doing any buffer/distance ops.
    # EPSG:32643 = WGS84 / UTM Zone 43N — correct zone for Nagpur (78–84° E).
    alignment = alignment.to_crs(epsg=32643)
    buildings = buildings.to_crs(epsg=32643)

    return alignment, buildings


def run_clash_check(
    alignment_path: str,
    buildings_path: str,
    buffer_meters: float = 15.0,
) -> list[dict]:
    """
    Run the full clash check between an alignment and building footprints.

    Args:
        alignment_path:  Path to the flyover/road alignment GeoJSON (LineString)
        buildings_path:  Path to building footprints GeoJSON (Polygon/MultiPolygon)
        buffer_meters:   Corridor half-width + safety margin in metres.
                         Default 15 m = half of 12 m road + 9 m safety margin.

    Returns:
        List of dicts, one per building, with:
          building_id, distance_m, overlap, source, last_updated
    """
    alignment, buildings = load_and_prepare(alignment_path, buildings_path)

    if alignment.empty:
        raise ValueError(f"Alignment file is empty or has no valid geometries: {alignment_path}")
    if buildings.empty:
        raise ValueError(f"Buildings file is empty or has no valid geometries: {buildings_path}")

    # Buffer the alignment corridor.
    # buffer() on a LineString creates a polygon zone of 'buffer_meters' on each side.
    buffered_alignment = alignment.geometry.buffer(buffer_meters)

    results = []
    for _, building in buildings.iterrows():
        b_geom = building.geometry

        if b_geom is None or b_geom.is_empty:
            continue

        # Minimum distance from building to the alignment corridor boundary.
        # A distance of 0 means the building is INSIDE the buffer zone.
        min_dist = float(buffered_alignment.distance(b_geom).min())

        # True if the building footprint overlaps with (or is inside) the corridor.
        overlaps = bool(buffered_alignment.intersects(b_geom).any())

        # Intersection area: how much of this building is inside the corridor (m²).
        # For overlapping buildings this is the actual overlap area — key for triage.
        # For clear buildings this is 0.
        intersection_area = 0.0
        if overlaps:
            try:
                intersection_area = float(
                    buffered_alignment.geometry.intersection(b_geom).area.sum()
                )
            except Exception:
                intersection_area = 0.0

        results.append({
            "building_id":          str(building.get("osmid", "unknown")),
            "distance_m":           round(min_dist, 2),
            "overlap":              overlaps,
            "overlap_area_m2":      round(intersection_area, 1),
            "source":               str(building.get("source", "OSM")),
            "last_updated":         str(building.get("last_updated", "unknown")),
        })

    return results
