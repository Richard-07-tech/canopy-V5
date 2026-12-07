import {useEffect,useRef,useState} from 'react';
import {useMap,useMapEvents,Polyline,Circle} from 'react-leaflet';
import L from 'leaflet';
import type {AreaRequest} from '../clientApi';
import {UtilityButton} from './Uilora';
export type DrawMode='point'|'circle'|'polygon'|'freehand';
type Props={mode:DrawMode;onMode:(mode:DrawMode)=>void;onComplete:(request:AreaRequest)=>void;onClear:()=>void;disabled:boolean};
export default function AreaDrawing({mode,onMode,onComplete,onClear,disabled}:Props){
 const map=useMap();const [points,setPoints]=useState<L.LatLng[]>([]);const [cursor,setCursor]=useState<L.LatLng|null>(null);const [error,setError]=useState('');
 const refs=useRef({onComplete,onMode});refs.current={onComplete,onMode};
 const complete=(vertices:L.LatLng[])=>{
  if(vertices.length<3){setError('Add at least three points before finishing.');return;}
  const ring=vertices.map(p=>[p.lng,p.lat]);ring.push(ring[0]);
  onComplete({geometry:{type:'Polygon',coordinates:[ring]}});onMode('point');setPoints([]);
 };
 useEffect(()=>{setPoints([]);setCursor(null);setError('');},[mode]);
 useEffect(()=>{
  if(mode==='point')return;
  const container=map.getContainer();container.classList.add('drawing-active');
  const double=map.doubleClickZoom.enabled();map.doubleClickZoom.disable();
  const escape=(e:KeyboardEvent)=>{if(e.key==='Escape'){refs.current.onMode('point');} };window.addEventListener('keydown',escape);
  return()=>{container.classList.remove('drawing-active');if(double)map.doubleClickZoom.enable();window.removeEventListener('keydown',escape);};
 },[map,mode]);
 useMapEvents({click(e){
  if(mode==='polygon'){if(points.length>=1998){setError('Maximum vertices reached. Finish this polygon.');return;}setPoints(p=>[...p,e.latlng]);}
  if(mode==='circle'){
   if(!points.length)setPoints([e.latlng]);
   else{const radius=map.distance(points[0],e.latlng)/1000;if(radius<=0||radius>250){setError('Radius must be between 0 and 250 km. Choose a nearer edge.');return;}onComplete({lat:points[0].lat,lon:points[0].lng,radius_km:radius});onMode('point');}
  }
 },mousemove(e){if(mode==='polygon'||mode==='circle')setCursor(e.latlng);}});
 useEffect(()=>{
  if(mode!=='freehand')return;
  const el=map.getContainer();const dragging=map.dragging.enabled();const touch=map.touchZoom.enabled();map.dragging.disable();map.touchZoom.disable();
  let active=false;let vertices:L.Point[]=[];let line:L.Polyline|null=null;
  const toPoint=(e:PointerEvent)=>map.mouseEventToContainerPoint(e);
  const down=(e:PointerEvent)=>{if(e.button!==0||(e.target as HTMLElement).closest('button,a,input,.leaflet-control,.draw-toolbar'))return;e.preventDefault();active=true;vertices=[toPoint(e)];el.setPointerCapture(e.pointerId);line=L.polyline([map.containerPointToLatLng(vertices[0])],{color:'#d0e9a8',weight:2,interactive:false}).addTo(map);};
  const move=(e:PointerEvent)=>{if(!active)return;e.preventDefault();const p=toPoint(e);if(vertices[vertices.length-1].distanceTo(p)<3)return;if(vertices.length<5000)vertices.push(p);line?.addLatLng(map.containerPointToLatLng(p));};
  const up=(e:PointerEvent)=>{if(!active)return;active=false;line?.remove();line=null;if(el.hasPointerCapture(e.pointerId))el.releasePointerCapture(e.pointerId);
   const simple=L.LineUtil.simplify(vertices,1.5);
   if(simple.length<3){setError('Drag a larger closed area on the map.');return;}
   if(simple.length>1999){setError('Drawing is too detailed. Draw a simpler outline.');return;}
   const ring=simple.map(p=>{const ll=map.containerPointToLatLng(p);return [ll.lng,ll.lat];});ring.push(ring[0]);refs.current.onComplete({geometry:{type:'Polygon',coordinates:[ring]}});refs.current.onMode('point');
  };
  const cancel=()=>{active=false;line?.remove();line=null;};
  el.addEventListener('pointerdown',down);el.addEventListener('pointermove',move);el.addEventListener('pointerup',up);el.addEventListener('pointercancel',cancel);
  return()=>{cancel();el.removeEventListener('pointerdown',down);el.removeEventListener('pointermove',move);el.removeEventListener('pointerup',up);el.removeEventListener('pointercancel',cancel);if(dragging)map.dragging.enable();if(touch)map.touchZoom.enable();};
 },[map,mode]);
 return <>
  {points.length>0&&mode==='polygon'&&<Polyline positions={[...points,...(cursor?[cursor]:[])]} pathOptions={{color:'#d0e9a8',weight:2,dashArray:'5 4'}} interactive={false}/>}
  {points.length>0&&mode==='circle'&&<Circle center={points[0]} radius={cursor?map.distance(points[0],cursor):1} pathOptions={{color:'#d0e9a8',weight:2,fillOpacity:.12}} interactive={false}/>}
  <div ref={el=>{if(el){L.DomEvent.disableClickPropagation(el);L.DomEvent.disableScrollPropagation(el);}}} className="draw-toolbar" onClick={e=>e.stopPropagation()} onDoubleClick={e=>e.stopPropagation()} onPointerDown={e=>e.stopPropagation()}>
   <div className="draw-tools" role="group" aria-label="Map selection tools">{(['point','circle','polygon','freehand'] as DrawMode[]).map(m=><UtilityButton key={m} disabled={disabled&&m!=='point'} aria-pressed={mode===m} onClick={()=>onMode(m)}>{m==='point'?'Inspect':m==='circle'?'Circle':m==='polygon'?'Polygon':'Freehand'}</UtilityButton>)}<UtilityButton onClick={()=>{onMode('point');setPoints([]);onClear();}}>Clear</UtilityButton></div>
   {mode!=='point'&&<div className="drawing-guide"><p>{mode==='circle'?(points.length?'Click the circle edge.':'Click a centre, then click the edge.'):mode==='polygon'?`${points.length} points · Click corners, then Finish.`:'Press and drag around an area, then release.'}</p>{mode==='polygon'&&<><UtilityButton onClick={()=>complete(points)} disabled={points.length<3}>Finish polygon</UtilityButton><UtilityButton onClick={()=>setPoints(p=>p.slice(0,-1))} disabled={!points.length}>Undo</UtilityButton></>}<UtilityButton onClick={()=>onMode('point')}>Cancel</UtilityButton>{error&&<p role="alert">{error}</p>}</div>}
  </div>
 </>;
}
