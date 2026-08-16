import geopandas as gpd
from scripts.fetch_open_buildings import fetch_open_buildings
import os

def cache_nagpur_buildings():
    print("Downloading Overture Maps for Nagpur...")
    # Wide box covering the whole alignment
    # [[79.0760,21.1720],[79.0790,21.1690],[79.0820,21.1660],[79.0850,21.1620],[79.0880,21.1570]]
    # Let's pad it nicely
    bbox = (79.070, 21.150, 79.095, 21.175)
    
    gdf = fetch_open_buildings(bbox[0], bbox[1], bbox[2], bbox[3])
    
    out_path = os.path.join(os.path.dirname(__file__), "..", "data", "overture_nagpur.geojson")
    gdf.to_file(out_path, driver="GeoJSON")
    print(f"Saved {len(gdf)} buildings to {out_path}")

if __name__ == "__main__":
    cache_nagpur_buildings()
