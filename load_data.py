import ee

ee.Initialize(project="project-c7612198-0a88-4823-8cc")

# Southern Western Ghats box: [West, South, East, North]
region = ee.Geometry.Rectangle([75.0, 8.0, 77.8, 13.0])
start, end = "2019-01-01", "2023-12-31"

s2   = ee.ImageCollection("COPERNICUS/S2_SR_HARMONIZED").filterBounds(region).filterDate(start, end)
csp  = ee.ImageCollection("GOOGLE/CLOUD_SCORE_PLUS/V1/S2_HARMONIZED").filterBounds(region).filterDate(start, end)
s1   = ee.ImageCollection("COPERNICUS/S1_GRD").filterBounds(region).filterDate(start, end)
dem  = ee.Image("NASA/NASADEM_HGT/001")
lc   = ee.ImageCollection("ESA/WorldCover/v200").first()
rain = ee.ImageCollection("UCSB-CHG/CHIRPS/DAILY").filterBounds(region).filterDate(start, end)
gedi = ee.ImageCollection("LARSE/GEDI/GEDI04_A_002_MONTHLY").filterBounds(region).filterDate(start, end)

print("S2 images:", s2.size().getInfo())
print("Cloud Score+ images:", csp.size().getInfo())
print("S1 images:", s1.size().getInfo())
print("Rain days:", rain.size().getInfo())
print("GEDI months:", gedi.size().getInfo())
print("Land cover bands:", lc.bandNames().getInfo())
print("DEM bands:", dem.bandNames().getInfo())