"""
location_analyzer.py — Fetch buildings for ANY city/location from OSM and run clash check.

Used by the /api/analyze-location endpoint.
"""

import json
import tempfile
import os
import hashlib

import osmnx as ox
import geopandas as gpd

from clash_engine import run_clash_check
from risk_scoring import enrich_results, summary_stats
from scripts.fetch_open_buildings import fetch_open_buildings

ox.settings.timeout = 120


def fetch_buildings_for_bbox(west: float, south: float, east: float, north: float) -> gpd.GeoDataFrame:
    """Fetch building polygons from OSM for a bounding box."""
    bbox = (west, south, east, north)
    buildings = ox.features_from_bbox(bbox=bbox, tags={"building": True})
    buildings = buildings[buildings.geometry.type.isin(["Polygon", "MultiPolygon"])]
    buildings = buildings.reset_index()

    # Flatten MultiIndex columns (osmnx 2.x)
    if hasattr(buildings.columns, "levels"):
        buildings.columns = [
            "_".join(str(c) for c in col).strip("_") if isinstance(col, tuple) else str(col)
            for col in buildings.columns
        ]

    # Ensure osmid column
    id_col = next((c for c in buildings.columns if "osmid" in c.lower() or c == "id"), None)
    if id_col and id_col != "osmid":
        buildings = buildings.rename(columns={id_col: "osmid"})
    elif id_col is None:
        buildings["osmid"] = buildings.index.astype(str)

    keep = ["osmid", "geometry"] + [c for c in ["name", "building"] if c in buildings.columns]
    buildings = buildings[keep].copy()
    return buildings.to_crs("EPSG:4326")


def fetch_buildings_for_place(place_name: str, buffer_dist_m: float = 1500) -> gpd.GeoDataFrame:
    """Fetch building polygons from OSM for a named place (city/area)."""
    gdf = ox.features_from_place(place_name, tags={"building": True})
    gdf = gdf[gdf.geometry.type.isin(["Polygon", "MultiPolygon"])].reset_index()

    if hasattr(gdf.columns, "levels"):
        gdf.columns = [
            "_".join(str(c) for c in col).strip("_") if isinstance(col, tuple) else str(col)
            for col in gdf.columns
        ]

    id_col = next((c for c in gdf.columns if "osmid" in c.lower() or c == "id"), None)
    if id_col and id_col != "osmid":
        gdf = gdf.rename(columns={id_col: "osmid"})
    elif id_col is None:
        gdf["osmid"] = gdf.index.astype(str)

    keep = ["osmid", "geometry"] + [c for c in ["name", "building"] if c in gdf.columns]
    return gdf[keep].copy().to_crs("EPSG:4326")


def alignment_from_waypoints(waypoints: list) -> dict:
    """Convert [[lng, lat], ...] list to a GeoJSON FeatureCollection."""
    return {
        "type": "FeatureCollection",
        "features": [{
            "type": "Feature",
            "geometry": {"type": "LineString", "coordinates": waypoints},
            "properties": {"name": "user-defined corridor"},
        }]
    }


def analyze_location(
    waypoints: list,
    buffer_m: float = 15.0,
    place_name: str = None,
    bbox: dict = None,
) -> dict:
    """
    Full pipeline: fetch OSM buildings → run clash check → return results.

    Args:
        waypoints:   [[lng, lat], ...] corridor centreline
        buffer_m:    corridor buffer in metres
        place_name:  OSM place name string (e.g. "Bandra, Mumbai")
        bbox:        {"west":..., "south":..., "east":..., "north":...}

    Returns:
        dict with keys: results, summary, buildings_count, alignment, bbox
    """
    # ── Build alignment GeoJSON ────────────────────────────────────────────────
    alignment_geojson = alignment_from_waypoints(waypoints)

    # Auto-compute bbox from waypoints if neither bbox nor place_name given
    lngs = [p[0] for p in waypoints]
    lats = [p[1] for p in waypoints]
    padding = 0.005   # ~500m padding around corridor
    auto_bbox = {
        "west":  min(lngs) - padding,
        "south": min(lats) - padding,
        "east":  max(lngs) + padding,
        "north": max(lats) + padding,
    }

    # ── Fetch buildings ────────────────────────────────────────────────────────
    if place_name:
        buildings_gdf = fetch_buildings_for_place(place_name)
        bounds = buildings_gdf.total_bounds # [minx, miny, maxx, maxy]
        auto_bbox = {"west": bounds[0], "south": bounds[1], "east": bounds[2], "north": bounds[3]}
    elif bbox:
        buildings_gdf = fetch_buildings_for_bbox(**bbox)
        auto_bbox = bbox
    else:
        buildings_gdf = fetch_buildings_for_bbox(**auto_bbox)

    # ── Fetch Overture Ground Truth & Diff ─────────────────────────────────────
    print("Fetching Overture Maps ground truth...")
    overture_gdf = fetch_open_buildings(
        auto_bbox["west"], auto_bbox["south"], auto_bbox["east"], auto_bbox["north"]
    )
    
    unregistered_out = []
    if not overture_gdf.empty and not buildings_gdf.empty:
        # Reproject to metric (UTM zone 43N for central India, good enough for rough 5m buffer)
        osm_proj = buildings_gdf.to_crs("EPSG:32643")
        overture_proj = overture_gdf.to_crs("EPSG:32643")
        
        # Buffer OSM buildings by 5m to account for slight misalignment
        osm_proj['geometry'] = osm_proj.buffer(5)
        
        # Spatial join to find Overture buildings that DO NOT intersect any buffered OSM building
        joined = gpd.sjoin(overture_proj, osm_proj, how="left", predicate="intersects")
        unreg_proj = joined[joined["index_right"].isna()].copy()
        
        # Reproject back to lat/lng
        unreg_gdf = unreg_proj.to_crs("EPSG:4326").drop_duplicates(subset=["id"])
        print(f"Found {len(unreg_gdf)} totally unregistered structures in Overture Maps vs OSM.")
        
        for _, row in unreg_gdf.iterrows():
            geom = row.geometry
            if geom is None or geom.is_empty:
                continue
            coords = list(geom.exterior.coords) if geom.geom_type == "Polygon" else list(list(geom.geoms)[0].exterior.coords)
            unregistered_out.append({
                "id": str(row.get("id", "unreg")),
                "coordinates": [[c[0], c[1]] for c in coords],
            })

    # ── Write temp files ───────────────────────────────────────────────────────
    tmp_dir = tempfile.mkdtemp()
    alignment_path  = os.path.join(tmp_dir, "alignment.geojson")
    buildings_path  = os.path.join(tmp_dir, "buildings.geojson")

    with open(alignment_path, "w") as f:
        json.dump(alignment_geojson, f)

    buildings_gdf.to_file(buildings_path, driver="GeoJSON")

    # ── Run clash check ────────────────────────────────────────────────────────
    raw     = run_clash_check(alignment_path, buildings_path, buffer_meters=buffer_m)
    enriched = enrich_results(raw)
    stats   = summary_stats(enriched)

    # ── Build scene-data style buildings list ──────────────────────────────────
    risk_lookup = {str(r["building_id"]): r for r in enriched}
    buildings_out = []
    for _, row in buildings_gdf.iterrows():
        bldg_id = str(row.get("osmid", row.name))
        rd = risk_lookup.get(bldg_id, {})
        geom = row.geometry
        if geom is None or geom.is_empty:
            continue
        coords = list(geom.exterior.coords) if geom.geom_type == "Polygon" else list(list(geom.geoms)[0].exterior.coords)
        buildings_out.append({
            "osmid":       bldg_id,
            "coordinates": [[c[0], c[1]] for c in coords],
            "height_m":    float(rd.get("estimated_floors") or 3) * 3.0,
            "risk":        rd.get("risk", "green"),
            "distance_m":  round(rd.get("distance_m", 9999.0), 2),
        })

    # Compute actual bbox from buildings
    all_lngs = [c[0] for b in buildings_out for c in b["coordinates"]]
    all_lats = [c[1] for b in buildings_out for c in b["coordinates"]]
    result_bbox = [min(all_lngs), min(all_lats), max(all_lngs), max(all_lats)] if all_lngs else list(auto_bbox.values())

    # Centre of alignment for map camera
    centre_lng = sum(lngs) / len(lngs)
    centre_lat = sum(lats) / len(lats)

    return {
        "summary":   stats,
        "results":   enriched,
        "buildings": buildings_out,
        "unregistered_buildings": unregistered_out,
        "alignment": waypoints,
        "buffer_m":  buffer_m,
        "bbox":      result_bbox,
        "centre":    [centre_lng, centre_lat],
        "place_name": place_name or f"Custom ({centre_lat:.4f}°N, {centre_lng:.4f}°E)",
        "buildings_fetched": len(buildings_gdf),
    }
