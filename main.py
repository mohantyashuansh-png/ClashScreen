"""
main.py — FastAPI entrypoint for ClashScreen.

Endpoints:
  GET  /                       → Health check
  POST /api/run-clash-check    → Run full clash + risk pipeline
  POST /api/parse-document     → Upload PDF → extract structured alignment params

Demo resilience: Both data endpoints fall back to pre-cached JSON files
if the live computation fails (e.g., during hackathon on bad WiFi).
The fallback is logged to the console so you know it happened.
"""

import os
import json
import shutil
from dotenv import load_dotenv

load_dotenv()

from fastapi import FastAPI, UploadFile, File, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import Response

from clash_engine import run_clash_check
from risk_scoring import enrich_results, summary_stats
from document_parser import parse_document
from depth_check import flag_height_mismatch
from segmentation_check import detect_unregistered_structures
from cad_export import generate_dxf
from location_analyzer import analyze_location
from db import init_db, save_clash_run, save_document, save_vision_check, list_clash_runs, list_documents, list_vision_checks, get_document, get_clash_run, get_stats
import geopandas as gpd
from typing import Optional, List
from pydantic import BaseModel

# ── Paths ─────────────────────────────────────────────────────────────────────
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE_DIR, "data")
TEST_FILES_DIR = os.path.join(BASE_DIR, "test_files")

ALIGNMENT_PATH = os.path.join(DATA_DIR, "flyover_alignment.geojson")
BUILDINGS_PATH = os.path.join(DATA_DIR, "nagpur_buildings.geojson")
BACKUP_CLASH_PATH  = os.path.join(DATA_DIR, "demo_backup_results.json")
BACKUP_PARSE_PATH  = os.path.join(DATA_DIR, "demo_backup_parse.json")
BACKUP_HEIGHT_PATH = os.path.join(DATA_DIR, "demo_backup_height.json")
BACKUP_SEGMENT_PATH = os.path.join(DATA_DIR, "demo_backup_segment.json")

os.makedirs(TEST_FILES_DIR, exist_ok=True)

FRONTEND_DIR = os.path.join(BASE_DIR, "frontend")
os.makedirs(FRONTEND_DIR, exist_ok=True)

# ── App ───────────────────────────────────────────────────────────────────────
app = FastAPI(
    title="ClashScreen API",
    description=(
        "Pre-survey infrastructure clash triage layer. "
        "Flags likely building–alignment conflicts early, with risk and confidence scores. "
        "Powered by Shapely geometry + Gemini document parsing."
    ),
    version="0.1.0",
)

# Allow frontend dev server (any origin) to call this API without CORS errors.
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

# Serve the 3D viewer frontend at /app/index.html
app.mount("/app", StaticFiles(directory=FRONTEND_DIR, html=True), name="frontend")

# Initialise DB on startup
init_db()


# ── Helpers ───────────────────────────────────────────────────────────────────

def _load_backup(path: str) -> dict | None:
    """Load a backup JSON file, return None if it doesn't exist."""
    if os.path.exists(path):
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    return None


# ── Endpoints ─────────────────────────────────────────────────────────────────

@app.get("/", tags=["health"])
def health():
    return {
        "status": "ClashScreen backend running",
        "version": "0.4.0",
        "endpoints": [
            "/api/run-clash-check",
            "/api/parse-document",
            "/api/verify-height",
            "/api/detect-unregistered",
            "/api/scene-data",
            "/api/export-dxf",
            "/api/analyze-location",
        ],
        "viewer": "http://localhost:8000/app/index.html",
    }


@app.post("/api/run-clash-check", tags=["clash"])
def clash_check(buffer_meters: float = 15.0):
    """
    Run a full clash check between the stored flyover alignment and building footprints.

    - `buffer_meters`: corridor half-width + safety margin in metres (default: 15)

    Returns:
        - `summary`: headline stats (total, flagged by risk level)
        - `results`: per-building list sorted by risk (red → green)
    """
    try:
        import geopandas as gpd
        import os
        import pandas as pd

        if not os.path.exists(ALIGNMENT_PATH):
            raise FileNotFoundError(f"Alignment file not found: {ALIGNMENT_PATH}")
        if not os.path.exists(BUILDINGS_PATH):
            raise FileNotFoundError(f"Buildings file not found: {BUILDINGS_PATH}")

        
        # 1. Load Official OSM Buildings
        osm_gdf = gpd.read_file(BUILDINGS_PATH)
        osm_gdf["is_unregistered"] = False
        
        # 2. Load Overture Cache
        cache_path = os.path.join(os.path.dirname(__file__), "data", "overture_nagpur.geojson")
        if os.path.exists(cache_path) and os.path.getsize(cache_path) > 1000:
            overture_gdf = gpd.read_file(cache_path)
            
            # Reproject to metric to do a fast spatial diff to find ONLY unregistered buildings
            osm_proj = osm_gdf.to_crs("EPSG:32643")
            overture_proj = overture_gdf.to_crs("EPSG:32643")
            
            # FAST CROP: Only diff buildings within 1km of the flyover to save massive time
            alignment_gdf = gpd.read_file(ALIGNMENT_PATH).to_crs("EPSG:32643")
            search_area = alignment_gdf.geometry.buffer(1000).unary_union
            overture_proj = overture_proj[overture_proj.intersects(search_area)]
            
            # Buffer official buildings by 5m to account for slight misalignment
            osm_proj['geometry'] = osm_proj.buffer(5)
            
            # Spatial join to drop Overture buildings that overlap official OSM
            joined = gpd.sjoin(overture_proj, osm_proj, how="left", predicate="intersects")
            unreg_proj = joined[joined["index_right"].isna()].copy()
            
            unreg_gdf = unreg_proj.to_crs("EPSG:4326").drop_duplicates(subset=["id"])
            unreg_gdf["is_unregistered"] = True
            
            # Match columns and merge
            # Keep only geometry, id/osmid, is_unregistered
            unreg_gdf = unreg_gdf[["geometry", "id", "is_unregistered"]].rename(columns={"id": "osmid"})
            osm_clean = osm_gdf[["geometry", "osmid", "is_unregistered"]] if "osmid" in osm_gdf.columns else osm_gdf[["geometry", "id", "is_unregistered"]].rename(columns={"id": "osmid"})
            
            combined_gdf = pd.concat([osm_clean, unreg_gdf], ignore_index=True)
            combined_gdf = gpd.GeoDataFrame(combined_gdf, geometry="geometry", crs="EPSG:4326")
        else:
            combined_gdf = osm_gdf

        raw_results = run_clash_check(ALIGNMENT_PATH, buildings_gdf=combined_gdf, buffer_meters=buffer_meters)
        enriched = enrich_results(raw_results)
        stats = summary_stats(enriched)

        # Separate out the unregistered buildings to pass back as legacy structure list for drawing
        # (Though we will draw them using the clash loop now in frontend, keeping this prevents breaks)
        unreg_structures = []
        if "combined_gdf" in locals() and "is_unregistered" in combined_gdf.columns:
            unreg_only = combined_gdf[combined_gdf["is_unregistered"]]
            # We don't strictly need to return coordinates if we draw from clash results, but let's keep it safe.

        # Persist to DB
        try:
            save_clash_run(
                location_name="Indora-Dighori Flyover, Nagpur",
                buffer_m=buffer_meters,
                stats=stats,
                results=enriched,
            )
        except Exception as db_err:
            print(f"[DB WARN] Could not save clash run: {db_err}")

        return {
            "source": "live",
            "buffer_meters": buffer_meters,
            "summary": stats,
            "results": enriched,
            "structures": [] # No longer needed, frontend will render from results
        }

    except Exception as e:
        # ── Demo fallback ────────────────────────────────────────────────────────────────────
        print(f"[FALLBACK] Live clash check failed: {e}. Serving backup JSON.")
        backup = _load_backup(BACKUP_CLASH_PATH)
        if backup:
            return {**backup, "source": "cached-backup"}
        raise HTTPException(
            status_code=500,
            detail=(
                f"Live clash check failed and no backup file found. Error: {e}. "
                f"Run scripts/generate_backup.py to create the backup file."
            ),
        )


@app.post("/api/parse-document", tags=["document"])
async def parse_doc(file: UploadFile = File(...)):
    """
    Upload a PDF tender/project document and extract structured alignment parameters.

    Returns:
        - `alignment_points`: list of [lat, lng] coordinate pairs found in the document
        - `width_m`: corridor width in metres (or null)
        - `height_clearance_m`: minimum clearance height in metres (or null)
        - `structure_type`: type of structure described
        - `notes`: brief summary of what was and wasn't found
        - `_provider`: which AI model answered ("gemini" or "claude-fallback")
    """
    if not file.filename or not file.filename.lower().endswith(".pdf"):
        raise HTTPException(status_code=400, detail="Only PDF files are accepted.")

    temp_path = os.path.join(TEST_FILES_DIR, file.filename)
    try:
        with open(temp_path, "wb") as buffer:
            shutil.copyfileobj(file.file, buffer)

        result = parse_document(temp_path)

        # Persist to DB
        try:
            raw_chars = len(open(temp_path, 'rb').read())
            save_document(
                filename=file.filename,
                raw_chars=raw_chars,
                parsed=result,
                provider=result.get("_provider", "unknown"),
            )
        except Exception as db_err:
            print(f"[DB WARN] Could not save document: {db_err}")

        return {"source": "live", "filename": file.filename, **result}

    except Exception as e:
        # ── Demo fallback ────────────────────────────────────────────────────────────────────
        print(f"[FALLBACK] Document parsing failed: {e}. Serving backup JSON.")
        backup = _load_backup(BACKUP_PARSE_PATH)
        if backup:
            return {**backup, "source": "cached-backup"}
        raise HTTPException(
            status_code=500,
            detail=(
                f"Document parsing failed and no backup found. Error: {e}. "
                f"Run scripts/generate_backup.py to create the backup file."
            ),
        )


@app.post("/api/verify-height", tags=["vision"])
async def verify_height(
    file: UploadFile = File(...),
    recorded_height_m: float = 10.0,
):
    """
    Upload a street-level building photo and check if the recorded height looks stale.

    - `recorded_height_m`: height currently in municipal records (metres, default: 10)

    Returns:
        - `estimated_floors`: Gemini's floor count estimate (null if ONNX fallback)
        - `estimated_height_m`: estimated height in metres (COARSE SIGNAL, not certified)
        - `recorded_height_m`: the value you submitted
        - `likely_mismatch`: true if estimate differs from record by >3m
        - `confidence_adjustment`: "low" if mismatch, else "unchanged"
        - `reasoning`: brief explanation from the model
        - `_provider`: "gemini-2.5-flash" or "depth-anything-v2-onnx-fallback"
    """
    if not file.filename:
        raise HTTPException(status_code=400, detail="No file provided.")

    temp_path = os.path.join(TEST_FILES_DIR, file.filename)
    try:
        with open(temp_path, "wb") as buffer:
            shutil.copyfileobj(file.file, buffer)

        result = flag_height_mismatch(temp_path, recorded_height_m)

        # Persist to DB
        try:
            save_vision_check(
                check_type="height",
                image_filename=file.filename,
                result=result,
                provider=result.get("_provider", "unknown"),
            )
        except Exception as db_err:
            print(f"[DB WARN] Could not save vision check: {db_err}")

        return {"source": "live", "filename": file.filename, **result}

    except Exception as e:
        print(f"[FALLBACK] Height check failed: {e}. Serving backup JSON.")
        backup = _load_backup(BACKUP_HEIGHT_PATH)
        if backup:
            return {**backup, "source": "cached-backup"}
        raise HTTPException(
            status_code=500,
            detail=f"Height check failed and no backup found. Error: {e}",
        )


@app.post("/api/detect-unregistered", tags=["vision"])
async def detect_unregistered(file: UploadFile = File(...)):
    """
    Upload a satellite/overhead image and detect possibly unregistered structures.

    Compares AI-detected building count against the stored OSM records (172 buildings)
    to estimate how many structures may not appear in the database.

    NOTE: This is a coarse count-comparison signal. Pixel-to-coordinate georeferencing
    of individual structures is a stated future extension.

    Returns:
        - `detected_structures`: number of buildings visible in the image
        - `known_records`: count from OSM database (172)
        - `possible_unregistered`: max(0, detected - known)
        - `gemini_notes`: image quality observations and notable findings
        - `_provider`: "gemini-2.5-flash" or "yolov8s-fallback"
    """
    if not file.filename:
        raise HTTPException(status_code=400, detail="No file provided.")

    temp_path = os.path.join(TEST_FILES_DIR, file.filename)
    try:
        with open(temp_path, "wb") as buffer:
            shutil.copyfileobj(file.file, buffer)

        buildings = gpd.read_file(BUILDINGS_PATH)
        result = detect_unregistered_structures(temp_path, list(buildings.geometry))
        return {"source": "live", "filename": file.filename, **result}

    except Exception as e:
        print(f"[FALLBACK] Segmentation check failed: {e}. Serving backup JSON.")
        backup = _load_backup(BACKUP_SEGMENT_PATH)
        if backup:
            return {**backup, "source": "cached-backup"}
        raise HTTPException(
            status_code=500,
            detail=f"Segmentation check failed and no backup found. Error: {e}",
        )


@app.api_route("/api/scene-data", methods=["GET", "POST"], tags=["3d-viewer"])
def scene_data(buffer_meters: float = 15.0):
    """
    Return all data needed by the 3D viewer in a single call.

    Combines clash results with building GeoJSON coordinates so the frontend
    can render extruded, risk-colored buildings without a second API call.

    Returns:
        - `buildings`: list of {osmid, coordinates, height_m, risk, distance_m}
        - `alignment`: list of [lng, lat] for the flyover centreline
        - `buffer_m`: corridor buffer width
        - `bbox`: [west, south, east, north] for camera framing
        - `stats`: summary stats (total, flagged, by_risk)
    """
    try:
        import geopandas as gpd
        import pandas as pd
        import json
        import os

        if not os.path.exists(ALIGNMENT_PATH) or not os.path.exists(BUILDINGS_PATH):
            raise FileNotFoundError("GeoJSON data files not found.")

        # 1. Load Official OSM Buildings
        osm_gdf = gpd.read_file(BUILDINGS_PATH)
        osm_gdf["is_unregistered"] = False
        
        # 2. Load Overture Cache
        cache_path = os.path.join(os.path.dirname(__file__), "data", "overture_nagpur.geojson")
        if os.path.exists(cache_path) and os.path.getsize(cache_path) > 1000:
            overture_gdf = gpd.read_file(cache_path)
            
            # Reproject to metric to do a fast spatial diff to find ONLY unregistered buildings
            osm_proj = osm_gdf.to_crs("EPSG:32643")
            overture_proj = overture_gdf.to_crs("EPSG:32643")
            
            # FAST CROP: Only diff buildings within 1km of the flyover to save massive time
            alignment_gdf = gpd.read_file(ALIGNMENT_PATH).to_crs("EPSG:32643")
            search_area = alignment_gdf.geometry.buffer(1000).unary_union
            overture_proj = overture_proj[overture_proj.intersects(search_area)]
            
            # Buffer official buildings by 5m to account for slight misalignment
            osm_proj['geometry'] = osm_proj.buffer(5)
            
            # Spatial join to drop Overture buildings that overlap official OSM
            joined = gpd.sjoin(overture_proj, osm_proj, how="left", predicate="intersects")
            unreg_proj = joined[joined["index_right"].isna()].copy()
            
            unreg_gdf = unreg_proj.to_crs("EPSG:4326").drop_duplicates(subset=["id"])
            unreg_gdf["is_unregistered"] = True
            
            # Match columns and merge
            # Keep only geometry, id/osmid, is_unregistered
            unreg_gdf = unreg_gdf[["geometry", "id", "is_unregistered"]].rename(columns={"id": "osmid"})
            osm_clean = osm_gdf[["geometry", "osmid", "is_unregistered"]] if "osmid" in osm_gdf.columns else osm_gdf[["geometry", "id", "is_unregistered"]].rename(columns={"id": "osmid"})
            
            combined_gdf = pd.concat([osm_clean, unreg_gdf], ignore_index=True)
            combined_gdf = gpd.GeoDataFrame(combined_gdf, geometry="geometry", crs="EPSG:4326")
        else:
            combined_gdf = osm_gdf
            combined_gdf = combined_gdf.to_crs("EPSG:4326")
            
        raw_results = run_clash_check(ALIGNMENT_PATH, buildings_gdf=combined_gdf, buffer_meters=buffer_meters)
        enriched    = enrich_results(raw_results)
        stats       = summary_stats(enriched)

        # Build fast lookup: building_id → risk data
        risk_lookup = {str(r["building_id"]): r for r in enriched}

        # Use the combined dataset
        buildings_gdf = combined_gdf.to_crs("EPSG:4326")

        buildings_out = []
        for _, row in buildings_gdf.iterrows():
            bldg_id = str(row.get("osmid", row.name))
            rd = risk_lookup.get(bldg_id, {})
            risk = rd.get("risk", "green")
            distance = rd.get("distance_m", 9999.0)

            geom = row.geometry
            if geom is None or geom.is_empty:
                continue

            if geom.geom_type == "Polygon":
                coords = list(geom.exterior.coords)
            elif geom.geom_type == "MultiPolygon":
                coords = list(list(geom.geoms)[0].exterior.coords)
            else:
                continue

            # Estimated height: 3m × floors (from Phase 8 data if available)
            floors = rd.get("estimated_floors") or 3
            height_m = float(floors) * 3.0

            buildings_out.append({
                "osmid":           bldg_id,
                "coordinates":     [[c[0], c[1]] for c in coords],
                "height_m":        height_m,
                "risk":            risk,
                "distance_m":      round(distance, 2),
                "is_unregistered": row.get("is_unregistered", False)
            })

        # Extract alignment coordinates
        with open(ALIGNMENT_PATH, "r", encoding="utf-8") as f:
            alignment_geojson = json.load(f)

        alignment_coords = []
        for feature in alignment_geojson.get("features", []):
            g = feature.get("geometry", {})
            if g.get("type") == "LineString":
                alignment_coords = [[c[0], c[1]] for c in g["coordinates"]]
                break

        # Build GeoJSON FeatureCollection for buildings (for mini-map fill-extrusion)
        features = []
        for b in buildings_out:
            features.append({
                "type": "Feature",
                "properties": {
                    "osmid":      b["osmid"],
                    "risk":       b["risk"],
                    "distance_m": b["distance_m"],
                    "height":     b["height_m"],
                },
                "geometry": {
                    "type": "Polygon",
                    "coordinates": [b["coordinates"]],
                },
            })
        buildings_geojson = {"type": "FeatureCollection", "features": features}

        # Compute centre of the scene
        if buildings_out:
            all_lngs = [c[0] for b in buildings_out for c in b["coordinates"]]
            all_lats = [c[1] for b in buildings_out for c in b["coordinates"]]
            centre = [
                (min(all_lngs) + max(all_lngs)) / 2,
                (min(all_lats) + max(all_lats)) / 2,
            ]
        else:
            centre = [79.0825, 21.164]

        # Buffer polygon in WGS84 for corridor overlay
        alignment_gdf = gpd.read_file(ALIGNMENT_PATH).to_crs("EPSG:32643")
        buffer_union = alignment_gdf.geometry.buffer(buffer_meters).unary_union
        buffer_wgs84 = gpd.GeoSeries([buffer_union], crs="EPSG:32643").to_crs("EPSG:4326")[0]
        buffer_polygon_geojson = json.loads(gpd.GeoSeries([buffer_wgs84]).to_json())

        # Alignment as GeoJSON LineString
        alignment_geojson = {
            "type": "Feature",
            "geometry": {
                "type": "LineString",
                "coordinates": alignment_coords,
            },
            "properties": {},
        }

        # Compute bbox for camera framing
        if buildings_out:
            all_lngs2 = [c[0] for b in buildings_out for c in b["coordinates"]]
            all_lats2 = [c[1] for b in buildings_out for c in b["coordinates"]]
            bbox = [min(all_lngs2), min(all_lats2), max(all_lngs2), max(all_lats2)]
        else:
            bbox = [79.075, 21.155, 79.090, 21.173]

        return {
            "buildings":           buildings_out,            # legacy list
            "buildings_geojson":   buildings_geojson,        # GeoJSON FeatureCollection for mini-map
            "alignment":           alignment_coords,          # legacy list
            "alignment_geojson":   alignment_geojson,         # GeoJSON Feature for mini-map
            "buffer_polygon":      buffer_polygon_geojson,    # corridor buffer GeoJSON
            "centre":              centre,                    # [lng, lat]
            "buffer_m":            buffer_meters,
            "bbox":                bbox,
            "stats":               stats,
        }

    except Exception as e:
        print(f"[FALLBACK] scene-data failed: {e}. Serving cached clash backup.")
        backup = _load_backup(BACKUP_CLASH_PATH)
        if backup:
            return {
                "buildings":         backup.get("results", []),
                "buildings_geojson": {"type": "FeatureCollection", "features": []},
                "alignment":         [],
                "alignment_geojson": {"type": "Feature", "geometry": {"type": "LineString", "coordinates": []}, "properties": {}},
                "buffer_polygon":    None,
                "centre":            [79.0825, 21.164],
                "buffer_m":          buffer_meters,
                "bbox":              [79.075, 21.155, 79.090, 21.173],
                "stats":             backup.get("summary", {}),
            }
        raise HTTPException(status_code=500, detail=f"Scene data failed: {e}")


@app.get("/api/export-dxf", tags=["cad"])
def export_dxf(buffer_meters: float = 15.0):
    """
    Generate and download a DXF CAD file of the clash results.

    The file contains:
      - Building footprints extruded and colored by risk (red/orange/yellow/gray layers)
      - Flyover alignment centreline (cyan)
      - 15m buffer corridor (blue)
      - Text annotations for red/orange buildings

    Opens in AutoCAD, BricsCAD, FreeCAD, LibreCAD.
    """
    try:
        raw_results = run_clash_check(ALIGNMENT_PATH, BUILDINGS_PATH, buffer_meters=buffer_meters)
        enriched    = enrich_results(raw_results)
        dxf_bytes   = generate_dxf(enriched, ALIGNMENT_PATH, BUILDINGS_PATH, buffer_m=buffer_meters)

        return Response(
            content=dxf_bytes,
            media_type="application/dxf",
            headers={
                "Content-Disposition": "attachment; filename=clashscreen_report.dxf",
                "Content-Type": "application/dxf",
            },
        )

    except Exception as e:
        raise HTTPException(status_code=500, detail=f"DXF export failed: {e}")


# ── Pydantic model for analyze-location request ───────────────────────────────
class LocationRequest(BaseModel):
    waypoints:  List[List[float]]           # [[lng, lat], ...]  min 2 points
    buffer_m:   float = 15.0
    place_name: Optional[str] = None       # e.g. "Bandra West, Mumbai"


@app.post("/api/analyze-location", tags=["analysis"])
def analyze_location_endpoint(req: LocationRequest):
    """
    Fetch live OSM buildings for ANY location and run clash detection.

    The client provides:
    - `waypoints`: list of [lng, lat] pairs defining the infrastructure corridor
    - `buffer_m`: corridor buffer distance in metres (default 15)
    - `place_name`: optional OSM place name (restricts building fetch to that area)

    If `place_name` is omitted, buildings are fetched from the auto-computed
    bounding box around the waypoints (±500m padding).

    Returns the same schema as /api/scene-data so the 3D viewer can render it.

    ⚠️ This call hits the OSM Overpass API — allow 15–60 seconds for large areas.
    """
    if len(req.waypoints) < 2:
        raise HTTPException(
            status_code=422,
            detail="At least 2 waypoints required to define a corridor."
        )

    try:
        result = analyze_location(
            waypoints=req.waypoints,
            buffer_m=req.buffer_m,
            place_name=req.place_name or None,
        )
        return result

    except Exception as e:
        raise HTTPException(
            status_code=500,
            detail=f"Location analysis failed: {str(e)}"
        )


# ── History / DB endpoints ────────────────────────────────────────────────────

@app.get("/api/history", tags=["history"])
def history_summary():
    """Returns recent history from all three tables for the Documents panel."""
    return {
        "documents":     list_documents(limit=20),
        "clash_runs":    list_clash_runs(limit=20),
        "vision_checks": list_vision_checks(limit=20),
        "db_stats":      get_stats(),
    }


@app.get("/api/history/document/{doc_id}", tags=["history"])
def history_document(doc_id: int):
    """Retrieve full parsed result for a specific document by ID."""
    doc = get_document(doc_id)
    if not doc:
        raise HTTPException(status_code=404, detail=f"Document {doc_id} not found")
    return doc


@app.get("/api/history/clash/{run_id}", tags=["history"])
def history_clash(run_id: int):
    """Retrieve full clash results for a specific run by ID."""
    run = get_clash_run(run_id)
    if not run:
        raise HTTPException(status_code=404, detail=f"Clash run {run_id} not found")
    return run

class ScanMapRequest(BaseModel):
    bbox: dict

@app.post("/api/scan-map", tags=["vision"])
def scan_map(req: ScanMapRequest):
    """
    Takes the current map bounding box and queries Overture Maps (AWS S3)
    dynamically to find structures missing from the official OSM records.
    """
    import geopandas as gpd
    from location_analyzer import fetch_buildings_for_bbox
    from scripts.fetch_open_buildings import fetch_open_buildings
    
    try:
        print(f"--- OVERTURE MAPS SCAN INITIATED ---")
        
        # 1. Fetch OSM buildings for the bbox
        osm_gdf = fetch_buildings_for_bbox(**req.bbox)
        
        # 2. Fetch Overture Maps Ground Truth from Cache
        import os
        cache_path = os.path.join(os.path.dirname(__file__), "data", "overture_nagpur.geojson")
        
        if not os.path.exists(cache_path) or os.path.getsize(cache_path) < 1000:
            return {"structures": [], "error": "Cache is still downloading from S3. Please wait 15 minutes and try again."}
            
        print("[MODEL] Loading Overture Maps from blazing-fast local cache...")
        overture_gdf = gpd.read_file(cache_path)
        
        # Filter cache by bbox
        overture_gdf = overture_gdf.cx[req.bbox["west"]:req.bbox["east"], req.bbox["south"]:req.bbox["north"]]
        
        structures = []
        if not overture_gdf.empty and not osm_gdf.empty:
            # Reproject to metric for 5m buffer diffing
            osm_proj = osm_gdf.to_crs("EPSG:32643")
            overture_proj = overture_gdf.to_crs("EPSG:32643")
            
            osm_proj['geometry'] = osm_proj.buffer(5)
            
            # Spatial join
            joined = gpd.sjoin(overture_proj, osm_proj, how="left", predicate="intersects")
            unreg_proj = joined[joined["index_right"].isna()].copy()
            
            # Reproject back
            unreg_gdf = unreg_proj.to_crs("EPSG:4326").drop_duplicates(subset=["id"])
            print(f"[RESULT] Found {len(unreg_gdf)} totally unregistered structures in Overture Maps vs OSM.")
            
            for _, row in unreg_gdf.iterrows():
                geom = row.geometry
                if geom is None or geom.is_empty:
                    continue
                coords = list(geom.exterior.coords) if geom.geom_type == "Polygon" else list(list(geom.geoms)[0].exterior.coords)
                structures.append({
                    "id": str(row.get("id", "unreg")),
                    "coordinates": [[c[0], c[1]] for c in coords],
                })
                
        return {"structures": structures}
        
    except Exception as e:
        print(f"Overture Maps diffing failed: {e}")
        raise HTTPException(status_code=500, detail=str(e))
