import duckdb

con = duckdb.connect()
con.execute('INSTALL spatial; LOAD spatial; INSTALL httpfs; LOAD httpfs;')

bbox = (79.075, 21.155, 79.100, 21.175)
query = f"""
SELECT geometry 
FROM read_parquet('s3://overturemaps-us-west-2/release/latest/theme=buildings/type=building/*', filename=true, hive_partitioning=1) 
WHERE bbox.xmin BETWEEN {bbox[0]} AND {bbox[2]} 
  AND bbox.ymin BETWEEN {bbox[1]} AND {bbox[3]} 
LIMIT 5
"""

df = con.execute(query).fetch_df()
print(df)
