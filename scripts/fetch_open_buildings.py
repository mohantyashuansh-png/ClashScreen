import duckdb
import boto3
from botocore import UNSIGNED
from botocore.config import Config
import geopandas as gpd

def fetch_open_buildings(west: float, south: float, east: float, north: float) -> gpd.GeoDataFrame:
    try:
        # Dynamically find the latest release folder on S3
        s3 = boto3.client("s3", region_name="us-west-2", config=Config(signature_version=UNSIGNED))
        resp = s3.list_objects_v2(Bucket="overturemaps-us-west-2", Prefix="release/", Delimiter="/")
        releases = sorted(p["Prefix"].split("/")[1] for p in resp.get("CommonPrefixes", []))
        if not releases:
            raise Exception("No release folders found in S3 bucket.")
            
        latest_release = releases[-1]
        print(f"Using latest Overture release: {latest_release}")
        
        con = duckdb.connect()
        con.execute("INSTALL spatial; LOAD spatial; INSTALL httpfs; LOAD httpfs;")
        con.execute("SET s3_region='us-west-2';")
        
        # Pad bbox
        pad = 0.001
        bbox = (west-pad, south-pad, east+pad, north+pad)
        
        query = f"""
        SELECT id, geometry
        FROM read_parquet(
            's3://overturemaps-us-west-2/release/{latest_release}/theme=buildings/type=building/*',
            filename=true, hive_partitioning=1
        )
        WHERE bbox.xmin BETWEEN {bbox[0]} AND {bbox[2]}
          AND bbox.ymin BETWEEN {bbox[1]} AND {bbox[3]}
        """
        
        df = con.execute(query).fetch_df()
        if len(df) == 0:
            return gpd.GeoDataFrame(columns=["id", "geometry"], geometry="geometry", crs="EPSG:4326")
            
        from shapely import wkb
        df['geometry'] = df['geometry'].apply(lambda x: wkb.loads(bytes(x)))
        return gpd.GeoDataFrame(df, geometry='geometry', crs="EPSG:4326")
        
    except Exception as e:
        print(f"Failed to fetch Overture Maps via direct S3: {e}")
        return gpd.GeoDataFrame(columns=["id", "geometry"], geometry="geometry", crs="EPSG:4326")

if __name__ == "__main__":
    print("Testing dynamic S3 fetch...")
    gdf = fetch_open_buildings(79.075, 21.155, 79.100, 21.175)
    print(f"Found {len(gdf)} Overture buildings.")
