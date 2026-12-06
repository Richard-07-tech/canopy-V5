import {useState} from 'react';
import type {AreaRequest,AreaStats,ConfidenceTier} from '../clientApi';
import {UtilityButton,GlassInput} from './Uilora';
import {downloadCSV,downloadJSON} from '../exports';

const num=(n:number|null|undefined,d=2)=>n==null?'Unavailable':n.toLocaleString(undefined,{maximumFractionDigits:d});

function AreaConfidence({tier}:{tier:ConfidenceTier}){
 const style=tier==='Higher confidence'
  ?{background:'var(--conf-high-bg)',color:'var(--conf-high-ink)',borderColor:'var(--conf-high-border)'}
  :tier==='Medium confidence'
  ?{background:'var(--conf-med-bg)',color:'var(--conf-med-ink)',borderColor:'var(--conf-med-border)'}
  :{background:'var(--conf-low-bg)',color:'var(--conf-low-ink)',borderColor:'var(--conf-low-border)'};
 return <span className="area-confidence" style={style}>{tier}</span>;
}

export default function AreaResults({data,loading,error,onAnalyse,onCancel,onExample}:{data:AreaStats|null;loading:boolean;error:string;onAnalyse:(r:AreaRequest)=>void;onCancel:()=>void;onExample:()=>void}){
 const [lat,setLat]=useState('11.45'),[lon,setLon]=useState('76.45'),[radius,setRadius]=useState('5');
 const scale=data?.typical_error_at_this_scale;
 const secondary: [string,string][] = data ? [
  ['Selected area',`${num(data.shape_area_km2)} km²`],
  ['Mapped coverage',`${num(data.mapped_tile_coverage_pct,1)}%`],
  ['Mean biomass',`${num(data.mean_agb_mg_ha)} Mg/ha`],
  ['Above-ground carbon',`${num(data.total_carbon_mt_c,4)} Mt C`],
  ['CO₂ equivalent',`${num(data.total_co2e_mt,4)} Mt CO₂e`],
 ] : [];
 return <section className="area-results" aria-label="Area analysis results" aria-busy={loading}>
  <div className="area-intro">
   <p className="area-kicker">Area analysis</p>
   <h3>Biomass within your outline</h3>
   <p>Choose Circle, Polygon or Freehand on the map. Only cells inside the shape contribute to the result.</p>
  </div>

  <div className="area-start">
   <UtilityButton className="area-sample" onClick={onExample} disabled={loading}>Try the 5 km sample circle</UtilityButton>
   <details className="area-circle">
    <summary>Circle by coordinates</summary>
    <form className="area-circle-form" onSubmit={e=>{e.preventDefault();onAnalyse({lat:Number(lat),lon:Number(lon),radius_km:Number(radius)});}}>
     <label>Latitude<GlassInput type="number" min="-85" max="85" step="any" required value={lat} onChange={e=>setLat(e.target.value)}/></label>
     <label>Longitude<GlassInput type="number" min="-180" max="180" step="any" required value={lon} onChange={e=>setLon(e.target.value)}/></label>
     <label>Radius (km)<GlassInput type="number" min="0.001" max="250" step="any" required value={radius} onChange={e=>setRadius(e.target.value)}/></label>
     <UtilityButton type="submit" disabled={loading}>Analyse circle</UtilityButton>
    </form>
   </details>
  </div>

  {loading&&<div className="area-status" role="status"><span className="area-pulse" aria-hidden="true"/><p>Reading tree-cover cells within your shape…</p><UtilityButton onClick={onCancel}>Cancel analysis</UtilityButton></div>}
  {error&&<p className="area-error" role="alert">{error}</p>}
  {!data&&!loading&&!error&&<p className="area-empty">Results will appear here once you draw a shape or analyse a circle.</p>}

  {data&&!loading&&<div className="area-result">
   <div className="area-result-head">
    <div>
     <p className="area-kicker">Estimate</p>
     <h4>Mapped tree cover in this shape</h4>
    </div>
    <AreaConfidence tier={data.confidence_tier}/>
   </div>
   <p className="area-estimate-label">{data.estimate_label}</p>

   <div className="area-primary">
    <span>Tree-cover area</span>
    <strong>{num(data.tree_cover_area_km2)} <small>km²</small></strong>
   </div>

   <dl className="area-metrics">{secondary.map(([k,v])=><div key={k}><dt>{k}</dt><dd>{v}</dd></div>)}</dl>

   <div className="area-detail">
    {scale&&<p><strong>Typical held-out error:</strong> ±{num(scale.rmse_mg_ha)} Mg/ha ({num(scale.rmse_pct,1)}% of mean). Scale: {scale.scale_used.replace(/_/g,' ')}. Region: {scale.region_used.replace(/_/g,' ')}.</p>}
    {scale?.low_n&&<p>Low sample count at this validation scale.</p>}
    <p>Predicted without local GEDI: {num(data.predicted_without_local_gedi_pct,1)}% of mapped area. Extrapolated: {num(data.extrapolated_coverage_pct,1)}%.</p>
    {data.steep_extrapolated_share!==null&&<p>Steep-slope share: {num(data.steep_extrapolated_share*100,1)}% of {data.slope_share_basis}.</p>}
   </div>

   {data.warnings.length>0&&<div className="area-warnings">{data.warnings.map(w=><p key={w}>{w}</p>)}</div>}

   <div className="area-caveats">
    <p className="area-level-caveat">{data.level_caveat}</p>
    <ul>{data.caveats.map(c=><li key={c}>{c}</li>)}</ul>
    <p className="area-method">{data.method}</p>
   </div>

   <div className="area-exports">
    <UtilityButton onClick={()=>downloadJSON('canopy-area-result.json',data)}>Export result</UtilityButton>
    <UtilityButton onClick={()=>downloadJSON('canopy-area.geojson',{type:'Feature',geometry:data.geometry,properties:{data_version:data.data_version,dev_sample:data.dev_sample,estimate_label:data.estimate_label}})}>Export shape</UtilityButton>
    <UtilityButton onClick={()=>downloadCSV('canopy-area.csv',Object.entries(data).map(([k,v])=>({metric:k,value:typeof v==='object'?JSON.stringify(v):String(v)})))}>Export CSV</UtilityButton>
   </div>
  </div>}
 </section>;
}
