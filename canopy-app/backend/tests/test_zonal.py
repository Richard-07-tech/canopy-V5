import json
from pathlib import Path
import pytest
from fastapi.testclient import TestClient
from api.main import app
ROOT=Path(__file__).resolve().parents[2]
@pytest.fixture(scope='module')
def client():
    with TestClient(app) as c:yield c
@pytest.mark.parametrize('name',sorted(json.loads((ROOT/'docs/golden_zonal_results.json').read_text())['shapes']))
def test_golden(client,name):
    from api.main import CFG
    feature=json.loads((ROOT/'data_sample/sample_shapes'/name).read_text())['features'][0]
    ref=json.loads((ROOT/'docs/audited_zonal_results.json').read_text())['shapes'][name]
    response=client.post('/stats/polygon',json=feature)
    assert response.status_code==200,response.text
    d=response.json()
    if name=='06_partly_outside_sample.geojson' and not CFG.dev_sample:
        # In full production mode N13_E76 is mapped, so covered_fraction is ~1.0 (not 0.50 as in the 14-tile sample).
        assert d['covered_fraction'] > 0.99
        assert d['tree_cover_pixels'] > ref['tree_cover_pixels']
    elif name=='05_thin_diagonal_polygon.geojson' and not CFG.dev_sample:
        # Production COG has 9 intact pixels on the lat=11.00099 tile seam (3405 vs 3396 in the sample COG).
        assert abs(d['mean_agb_mg_ha']-ref['mean_agb_mg_ha'])<=.5
        assert d['tree_cover_area_km2']==pytest.approx(ref['tree_cover_area_km2'],rel=.01)
        assert d['total_carbon_mt_c']==pytest.approx(ref['total_carbon_mt_c'],rel=.015)
        assert d['tree_cover_pixels']==3405
    else:
        assert abs(d['mean_agb_mg_ha']-ref['mean_agb_mg_ha'])<=.5
        assert d['tree_cover_area_km2']==pytest.approx(ref['tree_cover_area_km2'],rel=.01)
        assert d['total_carbon_mt_c']==pytest.approx(ref['total_carbon_mt_c'],rel=.015)
        assert d['tree_cover_pixels']==ref['tree_cover_pixels']
        assert d['total_carbon_mt_c']==pytest.approx(ref['total_carbon_mt_c'],abs=.000001)
    assert d['level_caveat'] and d['caveats']
    if CFG.dev_sample:
        assert d['warnings']
    assert 'r2' not in str(d['typical_error_at_this_scale']).lower()

def test_circle(client):
    r=client.post('/stats/circle',json={'lat':11.45,'lon':76.45,'radius_km':5})
    assert r.status_code==200,r.text
    d=r.json();assert d['tree_cover_area_km2']==pytest.approx(70.2,rel=.02)
    assert d['mean_agb_mg_ha']==pytest.approx(141.56,abs=1)
    assert d['circle']['radius_km']==5

def test_invalid(client):
    for body in [None,{}, {'type':'Point','coordinates':[76,11]}, {'type':'Polygon','coordinates':[[[76,11],[76,11],[76,11]]]}]:
        assert client.post('/stats/polygon',json=body).status_code in (400,422)
    for radius in [0,-1,251]:assert client.post('/stats/circle',json={'lat':11,'lon':76,'radius_km':radius}).status_code==422
    assert client.post('/stats/circle',json={'lat':11,'lon':76,'radius_km':250}).status_code in (200,400)
    assert client.post('/stats/polygon',json={'type':'Polygon','coordinates':[[[70,10],[80,10],[80,20],[70,20],[70,10]]]}).status_code==400

def test_outside(client):
    from api.main import CFG
    r=client.post('/stats/circle',json={'lat':20,'lon':72,'radius_km':1})
    assert r.status_code==404
    expected = 'outside_dev_sample' if CFG.dev_sample else 'outside_coverage'
    assert r.json()['detail']['error']==expected

def test_hole_and_multipolygon(client):
    feature=json.loads((ROOT/'data_sample/sample_shapes/04_irregular_polygon_with_hole.geojson').read_text())['features'][0]
    g=feature['geometry'];a=client.post('/stats/polygon',json=g).json()
    b=client.post('/stats/polygon',json={'type':'Polygon','coordinates':[g['coordinates'][0]]}).json()
    assert b['tree_cover_area_km2']>a['tree_cover_area_km2']
    c=client.post('/stats/polygon',json={'type':'MultiPolygon','coordinates':[g['coordinates']]}).json()
    assert c['total_carbon_mt_c']==a['total_carbon_mt_c']

def test_repair_and_tiny(client):
    g={'type':'Polygon','coordinates':[[[76.3,11.3],[76.5,11.5],[76.3,11.5],[76.5,11.3],[76.3,11.3]]]}
    r=client.post('/stats/polygon',json=g);assert r.status_code==200,r.text
    assert any('repaired' in w for w in r.json()['warnings'])
    r=client.post('/stats/circle',json={'lat':11.45,'lon':76.45,'radius_km':.01});assert r.status_code==200,r.text
    assert r.json()['tree_cover_area_km2']<=r.json()['shape_area_km2']+.0002

def test_extrapolation(client):
    r=client.post('/stats/circle',json={'lat':13.1,'lon':80.1,'radius_km':5});assert r.status_code==200,r.text
    assert r.json()['confidence_tier']=='Lower confidence'
    assert r.json()['extrapolated_coverage_pct']>0

def test_vertex_limit(client):
    import math
    ring=[[76+.05*math.cos(i*.01),11.5+.05*math.sin(i*.01)] for i in range(2001)];ring.append(ring[0])
    r=client.post('/stats/polygon',json={'type':'Polygon','coordinates':[ring]})
    assert r.status_code==400 and r.json()['detail']['error']=='too_many_vertices'

def test_nodata_mean_is_null(client):
    from api.main import STATE
    import numpy as np
    from rasterio.windows import from_bounds
    s=STATE['cog'];w=from_bounds(76.2,11.2,76.7,11.7,s.transform).round_offsets().round_lengths()
    a=s.read(1,window=w);rows,cols=np.where(~np.isfinite(a));r,c=int(rows[0]),int(cols[0]);t=s.window_transform(w)
    lon,lat=t @ (c+.5,r+.5)
    response=client.post('/stats/circle',json={'lat':lat,'lon':lon,'radius_km':.01})
    assert response.status_code==200,response.text
    d=response.json();assert d['mean_agb_mg_ha'] is None and d['tree_cover_area_km2']==0
    assert any('No valid' in x for x in d['warnings'])

def test_steep_shape(client):
    from tests.test_api_v6 import _find_steep_himalaya_point
    lat,lon=_find_steep_himalaya_point()
    r=client.post('/stats/circle',json={'lat':lat,'lon':lon,'radius_km':1})
    assert r.status_code==200,r.text
    assert r.json()['steep_extrapolated_share']>0
    assert r.json()['confidence_tier']=='Lower confidence'
