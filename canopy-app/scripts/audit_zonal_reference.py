"""Independent centre-in-polygon audit, preserving the supplied golden file.
The supplied reference rounds window lengths and can omit a valid final row/column.
This audit reads a floor/ceil enclosing window and checks centres explicitly.
"""
import json,math
from pathlib import Path
import rasterio
from rasterio.windows import Window,from_bounds
from shapely.geometry import shape,Point
from shapely.prepared import prep
import numpy as np
ROOT=Path(__file__).resolve().parents[1]
results={}
with rasterio.open(ROOT/'data_sample/canopy_sample_cog.tif') as src:
 for file in sorted((ROOT/'data_sample/sample_shapes').glob('*.geojson')):
  geom=shape(json.loads(file.read_text())['features'][0]['geometry']);pg=prep(geom)
  w=from_bounds(*geom.bounds,src.transform);c,r=math.floor(w.col_off),math.floor(w.row_off)
  win=Window(c,r,math.ceil(w.col_off+w.width)-c,math.ceil(w.row_off+w.height)-r)
  data=src.read(1,window=win);tr=src.window_transform(win);area=weighted=0.;count=0
  for ri,ci in zip(*np.where(np.isfinite(data)&(data>0))):
   lon,lat=tr @ (float(ci)+.5,float(ri)+.5)
   if pg.contains(Point(lon,lat)):
    ar=abs(tr.a*tr.e)*111.132*111.320*math.cos(math.radians(lat));area+=ar;weighted+=ar*float(data[ri,ci]);count+=1
  results[file.name]={'tree_cover_area_km2':area,'mean_agb_mg_ha':weighted/area if area else None,'total_carbon_mt_c':weighted*.47*100/1e6,'tree_cover_pixels':count}
(ROOT/'docs/audited_zonal_results.json').write_text(json.dumps({'method':'Independent native pixel-centre enumeration, floor/ceil enclosing read; supplied golden retained unchanged','shapes':results},indent=2))
print(json.dumps(results,indent=2))
