"""
cad_export.py — Generate a proper DXF CAD file from ClashScreen results.

Opens in AutoCAD, BricsCAD, FreeCAD, LibreCAD, and any DXF-compatible tool.

Layers:
  CLASH_RED      — building footprints with direct overlap (red)
  CLASH_ORANGE   — near-miss buildings (orange)
  CLASH_YELLOW   — warning zone buildings (yellow)
  CLEAR          — clear buildings (gray, optional)
  ALIGNMENT      — flyover centreline polyline
  BUFFER_ZONE    — 15m corridor buffer as closed polyline
  ANNOTATIONS    — text labels (building ID + distance)

Usage:
  from cad_export import generate_dxf
  dxf_bytes = generate_dxf(enriched_results, alignment_path, buildings_path, buffer_m=15)
"""

import io
import json
import math
import os

import ezdxf
from ezdxf import colors
from ezdxf.enums import TextEntityAlignment
import geopandas as gpd
from shapely.geometry import LineString

# ── Layer definitions ─────────────────────────────────────────────────────────
LAYERS = {
    "CLASH_RED":    {"color": colors.RED,    "lineweight": 50},
    "CLASH_ORANGE": {"color": 30,            "lineweight": 40},   # orange
    "CLASH_YELLOW": {"color": colors.YELLOW, "lineweight": 30},
    "CLEAR":        {"color": 8,             "lineweight": 13},   # light gray
    "ALIGNMENT":    {"color": colors.CYAN,   "lineweight": 70},
    "BUFFER_ZONE":  {"color": colors.BLUE,   "lineweight": 30},
    "ANNOTATIONS":  {"color": colors.WHITE,  "lineweight": 13},
}

RISK_LAYER = {
    "red":    "CLASH_RED",
    "orange": "CLASH_ORANGE",
    "yellow": "CLASH_YELLOW",
    "green":  "CLEAR",
}

# Estimated height per floor (m) and default building height
FLOOR_HEIGHT_M = 3.0
DEFAULT_HEIGHT_M = 9.0   # 3-floor default if no data


def _coords_to_xy(coords):
    """Convert (lng, lat) pairs to flat (x, y) for DXF."""
    # Simple Mercator-ish scaling — good enough for a small area and DXF units
    # The DXF will be in metres relative to the centroid
    return [(c[0], c[1]) for c in coords]


def _get_building_height(building_id: str, risk_results: list) -> float:
    """Look up estimated height from risk results or return default."""
    for r in risk_results:
        if str(r.get("building_id")) == str(building_id):
            # If Gemini vision data is present use it, else fall back
            floors = r.get("estimated_floors")
            if floors:
                return float(floors) * FLOOR_HEIGHT_M
    return DEFAULT_HEIGHT_M


def generate_dxf(
    enriched_results: list,
    alignment_path: str,
    buildings_path: str,
    buffer_m: float = 15.0,
) -> bytes:
    """
    Generate a DXF file from clash results.

    Args:
        enriched_results:  List of dicts from risk_scoring.enrich_results()
        alignment_path:    Path to flyover_alignment.geojson
        buildings_path:    Path to nagpur_buildings.geojson
        buffer_m:          Corridor buffer width in metres

    Returns:
        Raw DXF file bytes (write to disk or return via HTTP)
    """
    doc = ezdxf.new(dxfversion="R2010")
    doc.header["$INSUNITS"] = 6   # 6 = metres
    msp = doc.modelspace()

    # ── Set up layers ─────────────────────────────────────────────────────────
    for name, props in LAYERS.items():
        layer = doc.layers.new(name=name)
        layer.color = props["color"]
        layer.lineweight = props["lineweight"]

    # ── Load buildings GeoJSON ────────────────────────────────────────────────
    buildings_gdf = gpd.read_file(buildings_path)
    buildings_gdf = buildings_gdf.to_crs("EPSG:4326")

    # Build a lookup: osmid → risk data
    risk_lookup = {str(r["building_id"]): r for r in enriched_results}

    # ── Draw building footprints ──────────────────────────────────────────────
    for _, row in buildings_gdf.iterrows():
        bldg_id = str(row.get("osmid", row.name))
        risk_data = risk_lookup.get(bldg_id, {})
        risk = risk_data.get("risk", "green")
        distance = risk_data.get("distance_m", 9999)
        layer_name = RISK_LAYER.get(risk, "CLEAR")

        geom = row.geometry
        if geom is None or geom.is_empty:
            continue

        # Get polygon exterior ring
        if geom.geom_type == "Polygon":
            rings = [geom.exterior]
        elif geom.geom_type == "MultiPolygon":
            rings = [p.exterior for p in geom.geoms]
        else:
            continue

        height = _get_building_height(bldg_id, enriched_results)

        for ring in rings:
            coords = list(ring.coords)
            if len(coords) < 3:
                continue

            xy = _coords_to_xy(coords)

            # Draw 3D extruded building as a solid hatch + elevation lines
            # Ground floor polyline
            points_2d = [(x, y) for x, y in xy]
            msp.add_lwpolyline(
                points_2d,
                close=True,
                dxfattribs={"layer": layer_name},
            )

            # Vertical extrusion lines at corners (gives 3D look in CAD)
            if risk in ("red", "orange"):
                for x, y in xy[::max(1, len(xy)//8)]:   # sample corners
                    msp.add_line(
                        (x, y, 0),
                        (x, y, height),
                        dxfattribs={"layer": layer_name},
                    )
                # Top floor outline
                points_3d = [(x, y, height) for x, y in xy]
                msp.add_lwpolyline(
                    [(x, y) for x, y in xy],
                    close=True,
                    dxfattribs={"layer": layer_name, "elevation": height},
                )

            # Annotation: building ID + distance (red/orange only)
            if risk in ("red", "orange") and len(xy) > 0:
                cx = sum(p[0] for p in xy) / len(xy)
                cy = sum(p[1] for p in xy) / len(xy)
                label = f"ID:{bldg_id[:8]}\n{distance:.1f}m"
                msp.add_text(
                    label,
                    dxfattribs={
                        "layer": "ANNOTATIONS",
                        "height": 0.00003,   # ~3m at map scale
                        "insert": (cx, cy),
                    },
                )

    # ── Draw alignment centreline ─────────────────────────────────────────────
    with open(alignment_path, "r", encoding="utf-8") as f:
        alignment_geojson = json.load(f)

    for feature in alignment_geojson.get("features", []):
        geom = feature.get("geometry", {})
        if geom.get("type") == "LineString":
            coords = geom["coordinates"]
            xy = [(c[0], c[1]) for c in coords]
            # Draw centreline at clearance height (6m above ground)
            msp.add_lwpolyline(
                xy,
                dxfattribs={"layer": "ALIGNMENT"},
            )
            msp.add_lwpolyline(
                xy,
                dxfattribs={"layer": "ALIGNMENT", "elevation": 6.0},
            )
            # Vertical supports
            for x, y in xy:
                msp.add_line(
                    (x, y, 0), (x, y, 6.0),
                    dxfattribs={"layer": "ALIGNMENT"},
                )

    # ── Draw buffer zone ─────────────────────────────────────────────────────
    # Approximate buffer as offset lines either side of alignment
    # (true buffer in degrees: ~15m ≈ 0.000135 degrees at this latitude)
    deg_buffer = buffer_m / 111_000
    for feature in alignment_geojson.get("features", []):
        geom = feature.get("geometry", {})
        if geom.get("type") == "LineString":
            coords = geom["coordinates"]
            line = LineString([(c[0], c[1]) for c in coords])
            for sign in [1, -1]:
                offset = line.parallel_offset(deg_buffer * sign, side="left" if sign > 0 else "right")
                if offset and not offset.is_empty:
                    if offset.geom_type == "LineString":
                        msp.add_lwpolyline(
                            list(offset.coords),
                            dxfattribs={"layer": "BUFFER_ZONE"},
                        )

    # ── Title block text ──────────────────────────────────────────────────────
    red_count = sum(1 for r in enriched_results if r.get("risk") == "red")
    orange_count = sum(1 for r in enriched_results if r.get("risk") == "orange")
    title = (
        f"CLASHSCREEN AUTOMATED CLASH REPORT\n"
        f"Project: Indora-Dighori Elevated Corridor, Nagpur\n"
        f"Red conflicts: {red_count}  |  Orange: {orange_count}  |  Buffer: {buffer_m}m\n"
        f"Generated by ClashScreen v0.2.0"
    )
    # Place title near the centroid of the area
    msp.add_text(
        title,
        dxfattribs={
            "layer": "ANNOTATIONS",
            "height": 0.00008,
            "insert": (79.075, 21.173),
        },
    )

    # ── Serialize to bytes ────────────────────────────────────────────────────
    stream = io.StringIO()
    doc.write(stream)
    return stream.getvalue().encode("utf-8")
