import AreaDrawing, {type DrawMode} from './components/AreaDrawing';
import AreaResults from './components/AreaResults';
import {fetchAreaStats,type AreaRequest,type AreaStats,type AreaGeometry} from './clientApi';
import { AppleGlassNav, Brand, GlassInput, UtilityButton } from './components/Uilora';
import { useState, useEffect, useCallback, useRef } from "react";
import { MapContainer, TileLayer, GeoJSON, CircleMarker, Popup, useMapEvents, useMap } from "react-leaflet";
import type L from "leaflet";
import {
  API_BASE_URL,
  fetchHealth,
  fetchAgb,
  fetchStates,
  fetchCoverageGeoJson,
  fetchStatesGeoJson,
  fetchMeta,
  getBiomassTileUrl,
  NetworkError,
  OutsideIndiaError,
  OutsideCoverageError,
  NonForestError,
  BackendNotReadyError,
  type ConfidenceTier,
  type HealthResponse,
  type AgbResponse,
  type StateRow,
  type MetaResponse,
} from "./clientApi";
import { readPublishedData } from "./publishedData";
import { downloadCSV, downloadJSON } from "./exports";

// ─── Types ────────────────────────────────────────────────────────────────────

interface LayerState {
  biomass: boolean;
  coverage: boolean;
  states: boolean;
  satellite: boolean;
}

type SelectionError =
  | { type: "outside-india"; message: string; warnings: string[] }
  | { type: "outside-coverage"; message: string; state?: string; warnings: string[] }
  | { type: "non-forest"; message: string; state?: string; regionLabel?: string; warnings: string[] }
  | { type: "backend-not-ready"; message: string }
  | { type: "network"; message: string };

type SideTab = "inspector" | "states" | "methods" | "area";
type ThemeMode = "light" | "dark";

const INDIA_CENTER: [number, number] = [22.0, 80.0];
const INDIA_ZOOM = 5;

const QUICK_JUMPS: { label: string; lat: number; lon: number; zoom: number }[] = [
  { label: "All India", lat: 22.0, lon: 80.0, zoom: 5 },
  { label: "South India", lat: 14.5, lon: 78.5, zoom: 7 },
  { label: "Western Ghats", lat: 11.45, lon: 76.55, zoom: 8 },
  { label: "North-East", lat: 25.6, lon: 93.6, zoom: 7 },
  { label: "Western Himalaya", lat: 30.15, lon: 78.6, zoom: 8 },
  { label: "Moist Deciduous", lat: 20.5, lon: 84.0, zoom: 7 },
  { label: "Dry Deciduous", lat: 21.8, lon: 78.5, zoom: 7 },
];

// ─── Consistent 1.5px Stroke Icons (No Emoji) ─────────────────────────────────

function IconLayers({ className = "h-4 w-4" }: { className?: string }) {
  return (
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" className={className} aria-hidden="true">
      <polygon points="12 2 2 7 12 12 22 7 12 2" />
      <polyline points="2 12 12 17 22 12" />
      <polyline points="2 17 12 22 22 17" />
    </svg>
  );
}

function IconSun({ className = "h-4 w-4" }: { className?: string }) {
  return (
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" className={className} aria-hidden="true">
      <circle cx="12" cy="12" r="4" />
      <path d="M12 2v2M12 20v2M4.93 4.93l1.41 1.41M17.66 17.66l1.41 1.41M2 12h2M20 12h2M4.93 19.07l1.41-1.41M17.66 6.34l1.41-1.41" />
    </svg>
  );
}

function IconMoon({ className = "h-4 w-4" }: { className?: string }) {
  return (
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" className={className} aria-hidden="true">
      <path d="M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79z" />
    </svg>
  );
}

function IconAlert({ className = "h-3.5 w-3.5 shrink-0" }: { className?: string }) {
  return (
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" className={className} aria-hidden="true">
      <path d="M10.29 3.86 1.82 18a2 2 0 0 0 1.71 3h16.94a2 2 0 0 0 1.71-3L13.71 3.86a2 2 0 0 0-3.42 0z" />
      <line x1="12" y1="9" x2="12" y2="13" />
      <line x1="12" y1="17" x2="12.01" y2="17" />
    </svg>
  );
}

function IconCrosshair({ className = "h-4 w-4" }: { className?: string }) {
  return (
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" className={className} aria-hidden="true">
      <circle cx="12" cy="12" r="8" />
      <line x1="12" y1="2" x2="12" y2="6" />
      <line x1="12" y1="18" x2="12" y2="22" />
      <line x1="2" y1="12" x2="6" y2="12" />
      <line x1="18" y1="12" x2="22" y2="12" />
    </svg>
  );
}

function IconSearch({ className = "h-3.5 w-3.5" }: { className?: string }) {
  return (
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" className={className} aria-hidden="true">
      <circle cx="11" cy="11" r="7" />
      <line x1="21" y1="21" x2="16.65" y2="16.65" />
    </svg>
  );
}

// ─── Subcomponents ────────────────────────────────────────────────────────────

function ConfidenceBadge({ tier, r2 }: { tier: ConfidenceTier; r2?: number | null }) {
  const style =
    tier === "Higher confidence"
      ? { background: "var(--conf-high-bg)", color: "var(--conf-high-ink)", borderColor: "var(--conf-high-border)" }
      : tier === "Medium confidence"
      ? { background: "var(--conf-med-bg)", color: "var(--conf-med-ink)", borderColor: "var(--conf-med-border)" }
      : { background: "var(--conf-low-bg)", color: "var(--conf-low-ink)", borderColor: "var(--conf-low-border)" };

  return (
    <span
      className="inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-[11px] font-medium whitespace-nowrap"
      style={style}
    >
      <span>{tier}</span>
      {r2 != null && <span className="font-mono-num opacity-80">R² {r2.toFixed(2)}</span>}
    </span>
  );
}

function MapClickHandler({ onSelect }: { onSelect: (lat: number, lon: number) => void }) {
  useMapEvents({
    click(e) {
      onSelect(e.latlng.lat, e.latlng.lng);
    },
  });
  return null;
}

function MapFlyController({ target }: { target: { lat: number; lon: number; zoom: number; seq: number } | null }) {
  const map = useMap();
  useEffect(() => {
    if (!target) return;
    map.flyTo([target.lat, target.lon], target.zoom, { duration: 0.65, animate: !window.matchMedia("(prefers-reduced-motion: reduce)").matches });
  }, [map, target]);
  return null;
}

// Keep the country view quiet, then hand over to the familiar OSM map once the
// reader zooms in far enough that city and town names are useful.
const ATLAS_DETAIL_ZOOM = 7;
function AtlasBase({ theme }: { theme: ThemeMode }) {
  const map = useMap();
  const [zoom, setZoom] = useState(map.getZoom());
  useMapEvents({ zoomend: () => setZoom(map.getZoom()) });
  const className = theme === "light" ? "canopy-atlas-light" : "canopy-atlas-dark";
  const perf = { updateWhenZooming: false } as const;

  if (zoom < ATLAS_DETAIL_ZOOM) {
    return (
      <TileLayer
        key={`atlas-overview-${theme}`}
        attribution='&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors, <a href="https://www.hotosm.org/">HOT</a>'
        className={className}
        url="https://{s}.tile.openstreetmap.fr/hot/{z}/{x}/{y}.png"
        subdomains={["a", "b", "c"]}
        maxNativeZoom={16}
        {...perf}
      />
    );
  }

  return (
    <TileLayer
      key={`atlas-detail-${theme}`}
      attribution='&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors'
      className={className}
      url="https://tile.openstreetmap.org/{z}/{x}/{y}.png"
      maxNativeZoom={16}
      {...perf}
    />
  );
}

function AutoOpenMarker({
  position,
  children,
}: {
  position: [number, number];
  children: React.ReactNode;
}) {
  const markerRef = useRef<L.CircleMarker | null>(null);
  useEffect(() => {
    if (markerRef.current) {
      markerRef.current.openPopup();
    }
  }, [position]);

  return (
    <CircleMarker
      ref={markerRef}
      center={position}
      radius={7}
      pathOptions={{
        color: "#ffffff",
        fillColor: "#215a3f",
        fillOpacity: 1,
        weight: 2.5,
      }}
    >
      <Popup
        maxWidth={290}
        minWidth={220}
        autoPanPaddingTopLeft={[48, 56]}
        autoPanPaddingBottomRight={[20, 74]}
      >
        {children}
      </Popup>
    </CircleMarker>
  );
}

// ─── Main App ─────────────────────────────────────────────────────────────────

export default function App() {
  const [theme, setTheme] = useState<ThemeMode>(() => {
    if (typeof window !== "undefined") {
      let saved: string | null = null;
      try { saved = window.localStorage.getItem("canopy-theme"); } catch { /* private storage */ }
      if (saved === "light" || saved === "dark") return saved;
    }
    return "dark";
  });

  const [drawMode,setDrawMode]=useState<DrawMode>('point');
  const [areaData,setAreaData]=useState<AreaStats|null>(null);
  const [areaShape,setAreaShape]=useState<AreaGeometry|null>(null);
  const [areaLoading,setAreaLoading]=useState(false);
  const [areaError,setAreaError]=useState('');
  const areaAbort=useRef<AbortController|null>(null);
  const areaSeq=useRef(0);
  const drawingFinishedAt=useRef(0);
  const cancelArea=()=>{areaSeq.current++;areaAbort.current?.abort();setAreaLoading(false);};
  const clearArea=()=>{cancelArea();setAreaData(null);setAreaShape(null);setAreaError('');};
  const analyseArea=async(request:AreaRequest)=>{
    drawingFinishedAt.current=Date.now();
    areaAbort.current?.abort();const controller=new AbortController();areaAbort.current=controller;const seq=++areaSeq.current;
    setAreaLoading(true);setAreaError('');setAreaData(null);setSideTab('area');setAreaShape('geometry' in request?request.geometry:null);
    try{const data=await fetchAreaStats(request,controller.signal);if(seq!==areaSeq.current)return;setAreaData(data);setAreaShape(data.geometry);}
    catch(error){if(seq!==areaSeq.current||controller.signal.aborted)return;setAreaError(error instanceof Error?error.message:'Area analysis failed.');}
    finally{if(seq===areaSeq.current)setAreaLoading(false);}
  };
  useEffect(()=>()=>{areaSeq.current++;areaAbort.current?.abort();},[]);
  const [sideTab, setSideTab] = useState<SideTab>("inspector");
  const [layersOpen, setLayersOpen] = useState(false);
  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [backendErr, setBackendErr] = useState<string | null>(null);
  const [retry, setRetry] = useState(0);
  const [publishedStates, setPublishedStates] = useState(false);
  const [statesError, setStatesError] = useState(false);
  const [coverageFilter, setCoverageFilter] = useState('ALL');
  const [stateSort, setStateSort] = useState('area');
  const [latitude, setLatitude] = useState('');
  const [longitude, setLongitude] = useState('');
  const [coordinateError, setCoordinateError] = useState('');
  const [rasterError, setRasterError] = useState(false);
  const [meta, setMeta] = useState<MetaResponse | null>(null);
  const [scaleRegion, setScaleRegion] = useState<string>("overall");
  const querySequence = useRef(0);
  const pointAbort = useRef<AbortController | null>(null);
  const liveRaster = health?.mode === "india_v6";

  const [layers, setLayers] = useState<LayerState>({
    biomass: true,
    coverage: true,
    states: true,
    satellite: false,
  });

  const [coverageGeo, setCoverageGeo] = useState<any>(null);
  const [statesGeo, setStatesGeo] = useState<any>(null);
  const [statesList, setStatesList] = useState<StateRow[]>([]);
  const [stateFilter, setStateFilter] = useState("");

  const [clickedPos, setClickedPos] = useState<[number, number] | null>(null);
  const [loadingAgb, setLoadingAgb] = useState(false);
  const [agbData, setAgbData] = useState<AgbResponse | null>(null);
  const [agbError, setAgbError] = useState<SelectionError | null>(null);
  const [flyTarget, setFlyTarget] = useState<{ lat: number; lon: number; zoom: number; seq: number } | null>(null);

  // Apply theme attribute
  useEffect(() => {
    document.documentElement.setAttribute("data-theme", theme);
    try { window.localStorage.setItem("canopy-theme", theme); } catch { /* private storage */ }
  }, [theme]);

  // Initial API fetches
  useEffect(() => {
    let active = true;
    setBackendErr(null); setHealth(null); setRasterError(false);
    fetchHealth()
      .then((h) => {
        if (active) {
          setHealth(h);
          setBackendErr(null);
        }
      })
      .catch((err) => {
        if (active) setBackendErr(err instanceof Error ? err.message : "Backend unreachable");
      });

    fetchStates()
      .then((res) => {
        if (!res.states.length) throw new Error('No live state records');
        if (active) { setStatesList(res.states); setPublishedStates(false); setStatesError(false); }
      })
      .catch(async () => {
        try { const rows = await readPublishedData('states'); if (active) { setStatesList(rows); setPublishedStates(true); setStatesError(false); } }
        catch { if (active) setStatesError(true); }
      });

    fetchCoverageGeoJson()
      .then((geo) => {
        if (active) setCoverageGeo(geo);
      })
      .catch(async () => { try { const geo = await readPublishedData('coverage'); if(active) setCoverageGeo(geo); } catch { /* layer remains unavailable */ } });

    fetchStatesGeoJson()
      .then((geo) => {
        if (active) setStatesGeo(geo);
      })
      .catch(async () => { try { const geo = await readPublishedData('states-geo'); if(active) setStatesGeo(geo); } catch { /* layer remains unavailable */ } });

    fetchMeta()
      .then((m) => {
        if (active) setMeta(m);
      })
      .catch(() => {
        if (active) setMeta(null);
      });

    return () => {
      active = false;
    };
  }, [retry]);

  useEffect(() => () => { querySequence.current++; pointAbort.current?.abort(); }, []);
  useEffect(() => { const dismiss = (e: KeyboardEvent) => { if (e.key === 'Escape') setLayersOpen(false); }; window.addEventListener('keydown', dismiss); return () => window.removeEventListener('keydown', dismiss); }, []);

  const handleMapClick = useCallback(async (lat: number, lon: number) => {
    const sequence = ++querySequence.current;
    pointAbort.current?.abort();
    const controller = new AbortController(); pointAbort.current = controller;
    setLatitude(lat.toFixed(5)); setLongitude(lon.toFixed(5)); setCoordinateError('');
    setClickedPos([lat, lon]);
    setSideTab("inspector");
    setLoadingAgb(true);
    setAgbData(null);
    setAgbError(null);

    try {
      const res = await fetchAgb(lat, lon, controller.signal);
      if (sequence !== querySequence.current) return;
      setAgbData(res);
    } catch (err) {
      if (sequence !== querySequence.current) return;
      if (err instanceof OutsideIndiaError) {
        setAgbError({ type: "outside-india", message: err.message, warnings: err.warnings });
      } else if (err instanceof OutsideCoverageError) {
        setAgbError({ type: "outside-coverage", message: err.message, state: err.state, warnings: err.warnings });
      } else if (err instanceof NonForestError) {
        setAgbError({
          type: "non-forest",
          message: err.message,
          state: err.state,
          regionLabel: err.regionLabel,
          warnings: err.warnings,
        });
      } else if (err instanceof BackendNotReadyError) {
        setAgbError({ type: "backend-not-ready", message: err.message });
      } else if (err instanceof NetworkError) {
        setAgbError({ type: "network", message: err.message });
      } else {
        setAgbError({ type: "network", message: err instanceof Error ? err.message : "Unexpected error" });
      }
    } finally {
      if (sequence === querySequence.current) setLoadingAgb(false);
    }
  }, []);

  const filteredStates = statesList.filter(s => s.state.toLowerCase().includes(stateFilter.trim().toLowerCase()) && (coverageFilter === 'ALL' || s.status === coverageFilter)).sort((a,b) => stateSort === 'name' ? a.state.localeCompare(b.state) : stateSort === 'carbon' ? b.total_carbon_mt_c-a.total_carbon_mt_c : (b.tree_cover_area_km2 ?? b.forest_area_km2)-(a.tree_cover_area_km2 ?? a.forest_area_km2));

  const dataVersionLabel = health?.data_version ? health.data_version.toUpperCase() : "V6";

  return (
    <div
      className="canopy-workspace flex h-screen w-screen flex-col overflow-hidden"
      style={{ background: "var(--bg)", color: "var(--ink)" }}
    >
      <a
        href="#inspector-panel"
        className="sr-only focus:not-sr-only focus:fixed focus:top-2 focus:left-2 focus:z-[1000] focus:rounded focus:px-3 focus:py-1.5 focus:text-xs"
        style={{ background: "var(--accent)", color: "var(--accent-ink)" }}
      >
        Skip to inspector panel
      </a>

      {/* Top Navigation Bar */}
      <header
        className="workspace-header flex h-13 shrink-0 items-center justify-between gap-3 border-b px-3.5 sm:px-5"
        style={{ background: "var(--surface)", borderColor: "var(--border)" }}
      >
        <div><Brand/></div>
        <AppleGlassNav activeTab="Analysis" items={[{name:'Project',href:'#home'},{name:'Analysis',href:'#analysis'},{name:'About us',href:'#about'}]}/>

        <div className="flex shrink-0 items-center gap-1.5 sm:gap-2">
          <span
            className="hidden items-center gap-1.5 rounded-full border px-2.5 py-1 text-[11px] font-medium md:inline-flex"
            style={{
              background: health ? "var(--conf-high-bg)" : "var(--err-bg)",
              color: health ? "var(--conf-high-ink)" : "var(--err-ink)",
              borderColor: health ? "var(--conf-high-border)" : "var(--err-border)",
            }}
          >
            <span className="h-1.5 w-1.5 rounded-full bg-current" aria-hidden="true" />
            {liveRaster ? "Analysis ready" : health ? "Raster unavailable" : backendErr ? "API offline" : "Connecting"}
          </span>

          <UtilityButton
            type="button"
            onClick={() => setTheme((t) => (t === "light" ? "dark" : "light"))}
            className="ui-press inline-flex h-8 items-center gap-1.5 rounded-md border px-2.5 text-xs font-medium"
            style={{
              background: "var(--surface)",
              borderColor: "var(--border-strong)",
              color: "var(--ink-secondary)",
            }}
            aria-label={`Switch to ${theme === "light" ? "dark" : "light"} mode`}
            title={`Switch to ${theme === "light" ? "dark" : "light"} mode`}
          >
            {theme === "light" ? <IconMoon className="h-3.5 w-3.5" /> : <IconSun className="h-3.5 w-3.5" />}
            <span className="hidden sm:inline">{theme === "light" ? "Dark" : "Light"}</span>
          </UtilityButton>

          <UtilityButton
            type="button"
            onClick={() => { location.hash = "about"; }}
            className="ui-press h-8 rounded-md border px-2.5 text-xs font-medium"
            style={{
              background: "var(--surface)",
              borderColor: "var(--border-strong)",
              color: "var(--ink-secondary)",
            }}
          >
            About us
          </UtilityButton>
        </div>
      </header>

      <nav aria-label="Workspace region selector" className="workspace-toolbar">
        <div className="workspace-context"><span className="context-dot"/> INDIA FOREST ATLAS <span className="toolbar-divider">/</span> <span>Biomass & carbon</span></div>
        <label className="region-select">Explore region<select aria-label="Explore region" defaultValue="All India" onChange={e=>{const q=QUICK_JUMPS.find(x=>x.label===e.target.value)!;setFlyTarget({...q,seq:Date.now()});}}>{QUICK_JUMPS.map(q=><option key={q.label}>{q.label}</option>)}</select></label>
      </nav>
      {!liveRaster && <div className="connection-notice" role="status"><span>{backendErr ? `Cannot reach backend at ${API_BASE_URL} — check that the local API server is running.` : health ? `Backend at ${API_BASE_URL} is not serving the v6 India raster.` : `Connecting to the analysis service at ${API_BASE_URL}…`}</span><UtilityButton onClick={()=>setRetry(v=>v+1)}>Reconnect ↻</UtilityButton></div>}
      {health?.dev_sample&&<div className="sample-notice" role="status">Development sample · {health.tile_count} tiles available. Draw near Western Ghats to try area analysis. State summaries describe the full published V6 coverage, not this sample.</div>}
      {rasterError && liveRaster && <div className="connection-notice" role="status">Some biomass tiles could not load. Point queries remain available.<UtilityButton onClick={()=>{setRasterError(false);setRetry(v=>v+1);}}>Retry</UtilityButton></div>}
      {/* Main Split Workspace */}
      <div className="workspace-split flex min-h-0 flex-1 flex-col overflow-y-auto lg:flex-row lg:overflow-hidden">
        {/* Map Canvas */}
        <main className="workspace-map relative h-[52vh] min-h-[340px] shrink-0 lg:h-auto lg:min-h-0 lg:flex-1">
          <h1 className="sr-only">Canopy India Forest Biomass and Carbon Atlas</h1>
          <MapContainer
            center={INDIA_CENTER}
            zoom={INDIA_ZOOM}
            minZoom={4}
            maxZoom={14}
            className="h-full w-full"
            preferCanvas={true}
          >
            {/* Quiet OSM overview; classic OSM place names appear from zoom 7. */}
            {layers.satellite ? (
              <TileLayer
                key="satellite-base"
                attribution="Tiles &copy; Esri"
                url="https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}"
              />
            ) : (
              <AtlasBase theme={theme} />
            )}

            {/* Biomass v6 COG Raster Tiles (Default ON) */}
            {layers.biomass && liveRaster && (
              <TileLayer url={getBiomassTileUrl()} opacity={0.78} maxNativeZoom={12} zIndex={20} eventHandlers={{tileerror:()=>setRasterError(true)}} />
            )}

            {/* GADM 4.1 State Boundaries (PARTIAL states greyed/dashed) */}
            {layers.states && statesGeo && (
              <GeoJSON
                key={`states-${theme}-${layers.satellite}`}
                data={statesGeo}
                style={(feature) => {
                  const stStatus = feature?.properties?.status;
                  const isPartial = stStatus === "PARTIAL";
                  const isUncovered = stStatus === "UNCOVERED";
                  return {
                    color: isPartial
                      ? "#9ca3af"
                      : layers.satellite || theme === "dark"
                      ? "#bdd4bb"
                      : "#456956",
                    weight: isPartial ? 1.1 : 0.85,
                    dashArray: isPartial ? "5 4" : undefined,
                    opacity: layers.satellite ? 0.6 : 0.55,
                    fillColor: isPartial ? "#6b7280" : isUncovered ? "#4b5563" : "transparent",
                    fillOpacity: isPartial ? 0.14 : isUncovered ? 0.06 : 0,
                  };
                }}
                onEachFeature={(feature, layer) => {
                  const name = feature?.properties?.state;
                  const status = feature?.properties?.status;
                  const cov = feature?.properties?.coverage_pct;
                  if (name && status === "PARTIAL") {
                    layer.bindTooltip(`${name} — PARTIAL (${cov ?? 0}%, within covered area only)`, {
                      sticky: true,
                      direction: "top",
                    });
                  }
                }}
                interactive={false}
              />
            )}

            {/* Covered 1x1° Tile Footprints (GEDI-trained vs Predicted without local GEDI vs Extrapolated) */}
            {layers.coverage && coverageGeo && (
              <GeoJSON
                key={`coverage-footprints-${theme}`}
                data={coverageGeo}
                style={(feature) => {
                  const exportType = feature?.properties?.export_type;
                  const extrap = feature?.properties?.extrapolation_flag;
                  if (extrap === "EXTRAPOLATED" || extrap === "STRONGLY_EXTRAPOLATED") {
                    return {
                      color: "#e8833a",
                      weight: 1.5,
                      dashArray: "4 3",
                      opacity: 0.9,
                      fillColor: "#e8833a",
                      fillOpacity: 0.12,
                    };
                  }
                  if (exportType === "features_only") {
                    return {
                      color: "#4ea8de",
                      weight: 1.2,
                      dashArray: "4 3",
                      opacity: 0.8,
                      fillColor: "#4ea8de",
                      fillOpacity: 0.08,
                    };
                  }
                  return {
                    color: theme === "dark" ? "#bad792" : "#55794a",
                    weight: 1.1,
                    opacity: 0.72,
                    fillColor: "#95bd83",
                    fillOpacity: 0.05,
                  };
                }}
                interactive={false}
              />
            )}

            {drawMode==='point'&&<MapClickHandler onSelect={(lat,lon)=>{if(Date.now()-drawingFinishedAt.current>400)handleMapClick(lat,lon);}} />}
            <AreaDrawing mode={drawMode} onMode={mode=>{setDrawMode(mode);if(mode!=='point'){clearArea();setClickedPos(null);setSideTab('area');setLayersOpen(false);}}} onComplete={analyseArea} onClear={clearArea} disabled={!liveRaster}/>
            {areaShape&&<GeoJSON key={JSON.stringify(areaShape)} data={areaShape} interactive={false} style={{color:'#e3f5bc',weight:2.5,fillColor:'#b4d68b',fillOpacity:.1}}/>}
            <MapFlyController target={flyTarget} />

            {/* Active Clicked Point + Popup */}
            {clickedPos && (
              <AutoOpenMarker position={clickedPos}>
                <div className="text-xs" style={{ color: "var(--ink)" }}>
                  {loadingAgb && (
                    <div className="space-y-2 py-1">
                      <div className="skeleton-bar h-3.5 w-32" />
                      <div className="skeleton-bar h-6 w-44" />
                      <div className="skeleton-bar h-3 w-48" />
                    </div>
                  )}

                  {agbData && (
                    <div className="space-y-2">
                      {/* Compact readout on narrow phones so the map never clips; full readout is right below */}
                      <div className="pr-5 sm:hidden">
                        <div className="text-[12px] font-semibold leading-tight">{agbData.state}</div>
                        <div className="font-mono-num mt-0.5 text-[12px] font-semibold">
                          {agbData.agb_mg_ha} Mg/ha{" "}
                          <span className="font-sans text-[11px] font-normal" style={{ color: "var(--ink-muted)" }}>
                            (±{agbData.typical_error_mg_ha})
                          </span>
                        </div>
                      </div>

                      <div className="hidden space-y-2 sm:block">
                      <div className="flex flex-wrap items-start justify-between gap-2 pr-5">
                        <div>
                          <div className="text-[13px] font-semibold leading-snug">{agbData.state}</div>
                          <div className="text-[11px]" style={{ color: "var(--ink-muted)" }}>
                            {agbData.region_label} · {agbData.tile_id}
                          </div>
                        </div>
                        <ConfidenceBadge tier={agbData.confidence_tier} r2={agbData.loto_r2} />
                      </div>

                      <div
                        className="rounded-md border px-2.5 py-2"
                        style={{ background: "var(--surface-subtle)", borderColor: "var(--border)" }}
                      >
                        <div className="flex items-baseline justify-between gap-2">
                          <span className="font-mono-num text-lg font-semibold leading-none">
                            {agbData.agb_mg_ha} <span className="text-[11px] font-normal">Mg/ha</span>
                          </span>
                          <span className="font-mono-num text-[11px]" style={{ color: "var(--ink-secondary)" }}>
                            {agbData.carbon_t_ha} t C · {agbData.co2e_t_ha} t CO₂e/ha
                          </span>
                        </div>
                        <p className="mt-1 text-[11px] font-medium" style={{ color: "var(--ink-secondary)" }}>
                          Typical error about ± {agbData.typical_error_mg_ha} Mg/ha (held-out tiles)
                        </p>
                        {agbData.error_by_scale?.block_1km && agbData.error_by_scale?.block_0p25deg && agbData.error_by_scale?.tile_1deg && (
                          <p className="mt-1 text-[10px] leading-snug" style={{ color: "var(--ink-muted)" }}>
                            Averaged over ~1 km: ± {agbData.error_by_scale.block_1km.rmse} Mg/ha; ~28 km: ±{" "}
                            {agbData.error_by_scale.block_0p25deg.rmse}; ~110 km tile: ±{" "}
                            {agbData.error_by_scale.tile_1deg.rmse}
                            {agbData.error_by_scale.tile_1deg.low_n ? " (few tiles)" : ""} (vs GEDI, held-out tiles).
                          </p>
                        )}
                        {agbData.model_spread_mg_ha != null && (
                          <p className="mt-0.5 text-[10px]" style={{ color: "var(--ink-muted)" }}>
                            Model spread across trees: ± {agbData.model_spread_mg_ha} Mg/ha
                          </p>
                        )}
                        <p className="mt-1 text-[10px] leading-snug" style={{ color: "var(--ink-muted)" }}>
                          {agbData.level_note ?? "Level note: not available"}
                        </p>
                      </div>

                      <p className="text-[11px] leading-snug" style={{ color: "var(--ink-muted)" }}>
                        {agbData.confidence_explanation}
                      </p>

                      {/* Training-data provenance & extrapolation badge */}
                      <div
                        className="rounded border px-2 py-1 text-[10px] leading-snug"
                        style={{ background: "var(--surface-subtle)", borderColor: "var(--border)", color: "var(--ink-secondary)" }}
                      >
                        <span className="font-semibold">Training data: </span>
                        {agbData.training_data === "local_gedi"
                          ? "Local GEDI LiDAR shots in this tile"
                          : "Predicted without local GEDI (nearby-region model)"}
                        {agbData.extrapolation_flag && (
                          <span className="ml-1 font-mono-num font-semibold">
                            · {agbData.extrapolation_flag}
                          </span>
                        )}
                      </div>

                      {agbData.warnings.length > 0 && (
                        <div
                          className="space-y-1 rounded-md border px-2.5 py-2 text-[11px]"
                          style={{
                            background: "var(--warn-bg)",
                            color: "var(--warn-ink)",
                            borderColor: "var(--warn-border)",
                          }}
                        >
                          {agbData.warnings.map((w, i) => (
                            <div key={i} className="flex items-start gap-1.5">
                              <IconAlert className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                              <span>{w}</span>
                            </div>
                          ))}
                        </div>
                      )}

                      {agbData.caveats && agbData.caveats.length > 0 && (
                        <ul className="list-disc space-y-0.5 pl-4 text-[10px] leading-snug" style={{ color: "var(--ink-muted)" }}>
                          {agbData.caveats.map((c, i) => (
                            <li key={i}>{c}</li>
                          ))}
                        </ul>
                      )}
                      </div>
                    </div>
                  )}

                  {agbError && (
                    <div
                      className="space-y-1 rounded-md border px-2.5 py-2 text-[11px]"
                      style={{
                        background: "var(--err-bg)",
                        color: "var(--err-ink)",
                        borderColor: "var(--err-border)",
                      }}
                    >
                      <div className="flex items-center gap-1.5 font-semibold">
                        <IconAlert className="h-3.5 w-3.5 shrink-0" />
                        <span>
                          {agbError.type === "outside-india"
                            ? "Outside India"
                            : agbError.type === "outside-coverage"
                            ? `Outside covered tiles${agbError.state ? ` (${agbError.state})` : ""}`
                            : agbError.type === "non-forest"
                            ? "No tree cover here"
                            : "Unable to sample point"}
                        </span>
                      </div>
                      <p className="leading-snug">{agbError.message}</p>
                    </div>
                  )}
                </div>
              </AutoOpenMarker>
            )}
          </MapContainer>

          {/* Floating Layer Drawer Trigger + Panel (clean on desktop & 390px phone) */}
          <div className="pointer-events-auto absolute top-3 right-3 z-[400] flex flex-col items-end gap-2">
            <UtilityButton
              type="button"
              onClick={() => setLayersOpen((o) => !o)}
              aria-expanded={layersOpen}
              aria-controls="map-layers-popover"
              className="ui-press inline-flex items-center gap-2 rounded-lg border px-3 py-1.5 text-xs font-medium"
              style={{
                background: "var(--surface)",
                borderColor: "var(--border-strong)",
                color: "var(--ink)",
                boxShadow: "var(--shadow-float)",
              }}
            >
              <IconLayers className="h-3.5 w-3.5" />
              <span>Layers &amp; Regions</span>
            </UtilityButton>

            {layersOpen && (
              <div
                id="map-layers-popover"
                className="popover-enter w-60 rounded-lg border p-3 text-xs"
                style={{
                  background: "var(--surface)",
                  borderColor: "var(--border-strong)",
                  color: "var(--ink)",
                  boxShadow: "var(--shadow-float)",
                }}
              >
                <div className="mb-2 text-[11px] font-semibold" style={{ color: "var(--ink-secondary)" }}>
                  Map layers
                </div>
                <div className="space-y-1.5">
                  {(
                    [
                      ["biomass", "Biomass v6 tiles"],
                      ["coverage", "Mapped tile footprints"],
                      ["states", "State boundaries"],
                      ["satellite", "Satellite base map"],
                    ] as [keyof LayerState, string][]
                  ).map(([key, label]) => (
                    <label
                      key={key}
                      className="flex cursor-pointer items-center justify-between rounded px-1.5 py-1 hover:bg-black/5"
                    >
                      <span>{label}</span>
                      <input
                        type="checkbox"
                        checked={layers[key] && !(key === "biomass" && !liveRaster)}
                        disabled={(key==='biomass' && !liveRaster) || (key==='states' && !statesGeo) || (key==='coverage' && !coverageGeo)}
                        onChange={() => setLayers((prev) => ({ ...prev, [key]: !prev[key] }))}
                        className="h-3.5 w-3.5 accent-[var(--accent)]"
                      />
                    </label>
                  ))}
                </div>

                <div
                  className="mt-3 border-t pt-2.5 text-[11px] font-semibold"
                  style={{ borderColor: "var(--border)", color: "var(--ink-secondary)" }}
                >
                  Jump to region
                </div>
                <div className="mt-1.5 grid grid-cols-2 gap-1.5">
                  {QUICK_JUMPS.map((q) => (
                    <UtilityButton
                      key={q.label}
                      type="button"
                      onClick={() => {
                        if (q.label === "All India") {
                          setClickedPos(null);
                        }
                        setFlyTarget({ lat: q.lat, lon: q.lon, zoom: q.zoom, seq: Date.now() });
                        setLayersOpen(false);
                      }}
                      className="ui-press rounded-md border px-2 py-1 text-left text-[11px] font-medium"
                      style={{
                        background: "var(--surface-subtle)",
                        borderColor: "var(--border)",
                        color: "var(--ink)",
                      }}
                    >
                      {q.label}
                    </UtilityButton>
                  ))}
                </div>
              </div>
            )}
          </div>

          {/* Floating Biomass Colour Scale Legend */}
          <div
            className="pointer-events-auto absolute bottom-3 left-3 z-[400] w-52 rounded-lg border px-3 py-2.5 sm:w-56"
            style={{
              background: "var(--surface)",
              borderColor: "var(--border-strong)",
              boxShadow: "var(--shadow-float)",
            }}
          >
            <div className="mb-1.5 flex items-baseline justify-between">
              <span className="text-[11px] font-semibold" style={{ color: "var(--ink)" }}>
                {liveRaster ? "Above-ground biomass" : "Biomass layer unavailable"}
              </span>
              <span className="font-mono-num text-[10px]" style={{ color: "var(--ink-muted)" }}>
                Mg/ha
              </span>
            </div>
            <div
              className="mb-1.5 h-2.5 w-full rounded-sm"
              style={{
                background: "linear-gradient(to right, #2d5868, #3b827d, #6ea37b, #b9ba65, #d9823b)",
              }}
            />
            <div
              className="font-mono-num flex justify-between text-[10px]"
              style={{ color: "var(--ink-muted)" }}
            >
              <span>0</span>
              <span>60</span>
              <span>125</span>
              <span>190</span>
              <span>250+</span>
            </div>
            <div className="mt-2 space-y-1 border-t pt-1.5 text-[10px]" style={{ borderColor: "var(--border)", color: "var(--ink-muted)" }}>
              <div className="flex items-center gap-1.5"><span className="inline-block h-2 w-3 rounded-[2px] border" style={{ borderColor: "#78b468", background: "rgba(149,189,131,0.2)" }} /> GEDI-trained tile</div>
              <div className="flex items-center gap-1.5"><span className="inline-block h-2 w-3 rounded-[2px] border border-dashed" style={{ borderColor: "#4ea8de", background: "rgba(78,168,222,0.18)" }} /> Predicted (no local GEDI)</div>
              <div className="flex items-center gap-1.5"><span className="inline-block h-2 w-3 rounded-[2px] border border-dashed" style={{ borderColor: "#e8833a", background: "rgba(232,131,58,0.22)" }} /> Extrapolated tile</div>
              <div className="flex items-center gap-1.5"><span className="inline-block h-2 w-3 rounded-[2px] border border-dashed" style={{ borderColor: "#9ca3af", background: "rgba(107,114,128,0.22)" }} /> Partial state (covered area only)</div>
            </div>
          </div>
        </main>

        {/* Right Side Panel (Inspector + States) */}
        <aside
          id="inspector-panel"
          aria-label="Biomass inspector and state summaries"
          className="flex w-full shrink-0 flex-col border-t lg:w-[410px] lg:border-t-0 lg:border-l"
          style={{ background: "var(--surface)", borderColor: "var(--border)" }}
        >
          <div className="inspector-heading"><p>THE ANALYSIS WORKSPACE</p><h2>Understand a place.</h2><span>Select a forest cell or enter coordinates below.</span></div>
          <form className="coordinate-form" onSubmit={e=>{e.preventDefault();const lat=Number(latitude),lon=Number(longitude);if(!latitude.trim()||!longitude.trim()||!Number.isFinite(lat)||!Number.isFinite(lon)||lat < -90||lat > 90||lon < -180||lon > 180){setCoordinateError('Enter latitude −90 to 90 and longitude −180 to 180.');return;}handleMapClick(lat,lon);setFlyTarget({lat,lon,zoom:9,seq:Date.now()});}}>
            <label>Latitude<GlassInput aria-label="Latitude" inputMode="decimal" value={latitude} placeholder="11.09760" onChange={e=>setLatitude(e.target.value)} /></label>
            <label>Longitude<GlassInput aria-label="Longitude" inputMode="decimal" value={longitude} placeholder="76.16480" onChange={e=>setLongitude(e.target.value)} /></label>
            <UtilityButton className="inspect-button" type="submit" aria-label="Inspect coordinates"><IconCrosshair/> Inspect</UtilityButton>
            {coordinateError && <p className="coordinate-error" role="alert">{coordinateError}</p>}
          </form>
          {/* Tabs */}
          <div
            role="tablist"
            aria-label="Panel view"
            className="grid shrink-0 grid-cols-4 border-b px-3 pt-2"
            style={{ background: "var(--surface-subtle)", borderColor: "var(--border)" }}
          >
            <UtilityButton role="tab" aria-selected={sideTab==='area'} onClick={()=>setSideTab('area')} className="area-tab" style={{color:sideTab==='area'?'var(--accent)':'var(--ink-muted)',borderColor:sideTab==='area'?'var(--accent)':'transparent'}}>Area</UtilityButton>
            <UtilityButton
              role="tab"
              type="button"
              aria-selected={sideTab === "inspector"}
              onClick={() => setSideTab("inspector")}
              className="ui-press border-b-2 pb-2.5 text-xs font-semibold"
              style={{
                borderColor: sideTab === "inspector" ? "var(--accent)" : "transparent",
                color: sideTab === "inspector" ? "var(--accent)" : "var(--ink-muted)",
              }}
            >
              Inspector
            </UtilityButton>
            <UtilityButton
              role="tab"
              type="button"
              aria-selected={sideTab === "states"}
              onClick={() => setSideTab("states")}
              className="ui-press border-b-2 pb-2.5 text-xs font-semibold"
              style={{
                borderColor: sideTab === "states" ? "var(--accent)" : "transparent",
                color: sideTab === "states" ? "var(--accent)" : "var(--ink-muted)",
              }}
            >
              States ({statesList.length})
            </UtilityButton>
            <UtilityButton
              role="tab"
              type="button"
              aria-selected={sideTab === "methods"}
              onClick={() => setSideTab("methods")}
              className="ui-press border-b-2 pb-2.5 text-xs font-semibold"
              style={{
                borderColor: sideTab === "methods" ? "var(--accent)" : "transparent",
                color: sideTab === "methods" ? "var(--accent)" : "var(--ink-muted)",
              }}
            >
              Methods
            </UtilityButton>
          </div>

          {/* Scrollable Panel Content */}
          <div className="min-h-0 flex-1 overflow-y-auto p-4" aria-live="polite">
            {sideTab === "area" ? <AreaResults data={areaData} loading={areaLoading} error={areaError} onAnalyse={analyseArea} onCancel={cancelArea} onExample={()=>{setDrawMode('point');setFlyTarget({lat:11.45,lon:76.45,zoom:11,seq:Date.now()});analyseArea({lat:11.45,lon:76.45,radius_km:5});}}/> : sideTab === "inspector" ? (
              <div className="space-y-4">
                {!clickedPos && (
                  <div
                    className="rounded-lg border p-4 text-xs leading-relaxed"
                    style={{ background: "var(--surface-subtle)", borderColor: "var(--border)" }}
                  >
                    <div className="mb-1.5 flex items-center gap-2 text-[13px] font-semibold">
                      <IconCrosshair className="h-4 w-4 text-[var(--accent)]" />
                      <span>Click any mapped cell on the map</span>
                    </div>
                    <p style={{ color: "var(--ink-secondary)" }}>
                      Inspect 250 m above-ground biomass, carbon, CO₂e, typical held-out error, regional validation
                      confidence, and steep-slope or partial-coverage warnings.
                    </p>
                    <div className="mt-3 flex flex-wrap gap-1.5">
                      {[
                        { name: "Kerala (Western Ghats)", lat: 11.0976, lon: 76.1648 },
                        { name: "Malnad (South India GEDI)", lat: 13.35, lon: 75.45 },
                        { name: "Odisha", lat: 20.5928, lon: 83.2143 },
                        { name: "Uttarakhand (Steep >30°)", lat: 29.8679, lon: 78.853 },
                      ].map((sample) => (
                        <UtilityButton
                          key={sample.name}
                          type="button"
                          onClick={() => {
                            handleMapClick(sample.lat, sample.lon);
                            setFlyTarget({ lat: sample.lat, lon: sample.lon, zoom: 8, seq: Date.now() });
                          }}
                          className="ui-press rounded-md border px-2 py-1 text-[11px] font-medium"
                          style={{
                            background: "var(--surface)",
                            borderColor: "var(--border-strong)",
                            color: "var(--ink-secondary)",
                          }}
                        >
                          Try {sample.name}
                        </UtilityButton>
                      ))}
                    </div>
                  </div>
                )}

                {loadingAgb && (
                  <div className="space-y-3 py-2" aria-label="Loading biomass data">
                    <div className="skeleton-bar h-5 w-40" />
                    <div className="skeleton-bar h-20 w-full" />
                    <div className="grid grid-cols-2 gap-2.5">
                      <div className="skeleton-bar h-16 w-full" />
                      <div className="skeleton-bar h-16 w-full" />
                    </div>
                  </div>
                )}

                {agbData && (
                  <div className="space-y-4">
                    <div className="result-actions"><span>POINT ANALYSIS</span><UtilityButton onClick={()=>downloadJSON('canopy-point-analysis.json',{...agbData,requested_lat:clickedPos?.[0],requested_lon:clickedPos?.[1]})}>Export result ↓</UtilityButton></div>
                    {/* Location & Confidence Header */}
                    <div className="space-y-1.5">
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <h2 className="text-lg font-semibold tracking-[-0.015em]">{agbData.state}</h2>
                        <ConfidenceBadge tier={agbData.confidence_tier} r2={agbData.loto_r2} />
                      </div>
                      <p className="text-xs" style={{ color: "var(--ink-muted)" }}>
                        {agbData.region_label} · Tile <span className="font-mono-num">{agbData.tile_id}</span> ·{" "}
                        <span className="font-mono-num">
                          {agbData.grid_cell_lat.toFixed(4)}°N, {agbData.grid_cell_lon.toFixed(4)}°E
                        </span>
                      </p>
                      <p className="text-xs leading-snug" style={{ color: "var(--ink-secondary)" }}>
                        {agbData.confidence_explanation}
                      </p>
                    </div>

                    {/* Primary Biomass Metric Block (no nested cards) */}
                    <div
                      className="rounded-lg border p-4"
                      style={{ background: "var(--surface-subtle)", borderColor: "var(--border)" }}
                    >
                      <div className="text-xs font-medium" style={{ color: "var(--ink-muted)" }}>
                        Above-ground biomass
                      </div>
                      <div className="mt-1 flex items-baseline gap-2">
                        <span className="font-mono-num text-[28px] font-semibold leading-none tracking-[-0.02em]">
                          {agbData.agb_mg_ha}
                        </span>
                        <span className="text-xs font-medium" style={{ color: "var(--ink-secondary)" }}>
                          Mg/ha
                        </span>
                      </div>
                      <p className="mt-2 text-xs font-medium" style={{ color: "var(--ink)" }}>
                        Typical error about ± {agbData.typical_error_mg_ha} Mg/ha for one 250 m cell.
                      </p>
                      {agbData.error_by_scale?.block_1km && agbData.error_by_scale?.block_0p25deg && agbData.error_by_scale?.tile_1deg && (
                        <p className="mt-1 text-[11px] leading-snug" style={{ color: "var(--ink-secondary)" }}>
                          Averaged over about 1 km: ± {agbData.error_by_scale.block_1km.rmse} Mg/ha; over about 28 km: ±{" "}
                          {agbData.error_by_scale.block_0p25deg.rmse} Mg/ha; over a ~110 km tile: ±{" "}
                          {agbData.error_by_scale.tile_1deg.rmse} Mg/ha
                          {agbData.error_by_scale.tile_1deg.low_n ? " (few tiles)" : ""} (vs GEDI, held-out tiles).
                        </p>
                      )}
                      {agbData.model_spread_mg_ha != null && (
                        <p className="mt-0.5 text-[11px]" style={{ color: "var(--ink-muted)" }}>
                          Model spread across trees: ± {agbData.model_spread_mg_ha} Mg/ha (not true field error)
                        </p>
                      )}
                      <p className="mt-1.5 text-[11px] leading-snug" style={{ color: "var(--ink-muted)" }}>
                        {agbData.level_note ?? "Level note: not available"}
                      </p>

                      <div
                        className="mt-3.5 grid grid-cols-2 gap-3 border-t pt-3"
                        style={{ borderColor: "var(--border)" }}
                      >
                        <div>
                          <div className="text-[11px]" style={{ color: "var(--ink-muted)" }}>
                            Carbon density
                          </div>
                          <div className="font-mono-num mt-0.5 text-base font-semibold">
                            {agbData.carbon_t_ha}{" "}
                            <span className="text-[11px] font-normal" style={{ color: "var(--ink-muted)" }}>
                              t C/ha
                            </span>
                          </div>
                        </div>
                        <div>
                          <div className="text-[11px]" style={{ color: "var(--ink-muted)" }}>
                            CO₂ equivalent
                          </div>
                          <div className="font-mono-num mt-0.5 text-base font-semibold">
                            {agbData.co2e_t_ha}{" "}
                            <span className="text-[11px] font-normal" style={{ color: "var(--ink-muted)" }}>
                              t/ha
                            </span>
                          </div>
                        </div>
                      </div>
                    </div>

                    {/* Warnings */}
                    {agbData.warnings.length > 0 && (
                      <div
                        className="space-y-1.5 rounded-lg border p-3 text-xs"
                        style={{
                          background: "var(--warn-bg)",
                          color: "var(--warn-ink)",
                          borderColor: "var(--warn-border)",
                        }}
                      >
                        <div className="flex items-center gap-1.5 font-semibold">
                          <IconAlert className="h-4 w-4 shrink-0" />
                          <span>Interpretation warnings</span>
                        </div>
                        {agbData.warnings.map((w, i) => (
                          <p key={i} className="leading-snug">
                            {w}
                          </p>
                        ))}
                      </div>
                    )}

                    {/* Technical Metadata List */}
                    <dl
                      className="divide-y divide-[var(--border)] rounded-lg border text-xs"
                      style={{ borderColor: "var(--border)" }}
                    >
                      <div className="flex justify-between px-3 py-2">
                        <dt style={{ color: "var(--ink-muted)" }}>Regional model</dt>
                        <dd className="font-mono-num font-medium">{agbData.model_type}</dd>
                      </div>
                      <div className="flex justify-between px-3 py-2">
                        <dt style={{ color: "var(--ink-muted)" }}>Held-out LOTO R²</dt>
                        <dd className="font-mono-num font-medium">
                          {agbData.loto_r2 != null ? agbData.loto_r2.toFixed(4) : "—"}
                        </dd>
                      </div>
                      <div className="flex justify-between px-3 py-2">
                        <dt style={{ color: "var(--ink-muted)" }}>1° block CV RMSE</dt>
                        <dd className="font-mono-num font-medium">
                          {agbData.typical_error_mg_ha} Mg/ha
                        </dd>
                      </div>
                      <div className="flex justify-between px-3 py-2">
                        <dt style={{ color: "var(--ink-muted)" }}>Training data</dt>
                        <dd className="font-medium text-right">
                          {agbData.training_data === "local_gedi"
                            ? "Local GEDI"
                            : "Predicted without local GEDI"}
                        </dd>
                      </div>
                      {agbData.extrapolation_flag && (
                        <div className="flex justify-between px-3 py-2">
                          <dt style={{ color: "var(--ink-muted)" }}>Extrapolation flag</dt>
                          <dd className="font-mono-num font-medium">{agbData.extrapolation_flag}</dd>
                        </div>
                      )}
                      {agbData.slope_deg != null && (
                        <div className="flex justify-between px-3 py-2">
                          <dt style={{ color: "var(--ink-muted)" }}>Terrain slope</dt>
                          <dd className="font-mono-num font-medium">{agbData.slope_deg}°</dd>
                        </div>
                      )}
                    </dl>

                    {/* Caveats */}
                    {agbData.caveats && agbData.caveats.length > 0 && (
                      <div
                        className="space-y-1 rounded-lg border p-3 text-[11px]"
                        style={{ background: "var(--surface-subtle)", borderColor: "var(--border)", color: "var(--ink-muted)" }}
                      >
                        <div className="font-semibold" style={{ color: "var(--ink-secondary)" }}>
                          Caveats
                        </div>
                        <ul className="list-disc space-y-0.5 pl-4 leading-snug">
                          {agbData.caveats.map((c, i) => (
                            <li key={i}>{c}</li>
                          ))}
                        </ul>
                      </div>
                    )}
                  </div>
                )}

                {agbError && (
                  <div
                    className="space-y-1.5 rounded-lg border p-3.5 text-xs"
                    style={{
                      background: "var(--err-bg)",
                      color: "var(--err-ink)",
                      borderColor: "var(--err-border)",
                    }}
                  >
                    <div className="flex items-center gap-1.5 text-[13px] font-semibold">
                      <IconAlert className="h-4 w-4 shrink-0" />
                      <span>
                        {agbError.type === "outside-india"
                          ? "Outside India"
                          : agbError.type === "outside-coverage"
                          ? `Outside covered tiles${agbError.state ? ` (${agbError.state})` : ""}`
                          : agbError.type === "non-forest"
                          ? "No tree cover at this cell"
                          : "Unable to sample coordinate"}
                      </span>
                    </div>
                    <p className="leading-relaxed">{agbError.message}</p>
                    <p className="pt-1 text-[11px] opacity-85">
                      {agbError.type === 'network' || agbError.type === 'backend-not-ready' ? 'Start the existing FastAPI service with the V6 raster loaded, then reconnect. No estimate has been substituted.' : 'Enable mapped tile footprints in Layers & Regions to find available coverage.'}
                    </p>
                  </div>
                )}
              </div>
            ) : sideTab === "states" ? (
              /* States Table Tab */
              <div className="space-y-3">
                <p className="area-estimate-label">GEDI-calibrated, upper-range estimate; not field-verified. Totals describe mapped tree cover only, including plantations. Roots and soil carbon are excluded. {meta?.level_caveat}</p>
                <div className="state-controls"><select aria-label="Filter state coverage" value={coverageFilter} onChange={e=>setCoverageFilter(e.target.value)}><option value="ALL">All coverage</option><option value="COMPLETE">Complete label</option><option value="PARTIAL">Partial</option><option value="UNCOVERED">Uncovered</option></select><select aria-label="Sort states" value={stateSort} onChange={e=>setStateSort(e.target.value)}><option value="area">Tree-cover area ↓</option><option value="carbon">Carbon stock ↓</option><option value="name">State A–Z</option></select><UtilityButton disabled={!filteredStates.length} onClick={()=>downloadCSV('canopy-state-analysis.csv',filteredStates.map(row=>({...row,data_version:dataVersionLabel,estimate_label:'GEDI-calibrated, upper-range estimate; not field-verified',coverage_note:'Totals are within mapped tree-cover area only',level_caveat:meta?.level_caveat||'GEDI-calibrated upper-range levels; independent references read lower; not field-verified.'})))}>Export CSV ↓</UtilityButton></div>
                <div className="relative">
                  <span
                    className="pointer-events-none absolute top-1/2 left-2.5 -translate-y-1/2"
                    style={{ color: "var(--ink-muted)" }}
                  >
                    <IconSearch />
                  </span>
                  <input
                    type="search"
                    value={stateFilter}
                    onChange={(e) => setStateFilter(e.target.value)}
                    placeholder="Filter states or UTs..."
                    aria-label="Filter states or union territories"
                    className="w-full rounded-md border py-1.5 pr-3 pl-8 text-xs"
                    style={{
                      background: "var(--surface-subtle)",
                      borderColor: "var(--border-strong)",
                      color: "var(--ink)",
                    }}
                  />
                </div>

                <p className="text-[11px] leading-snug" style={{ color: "var(--ink-muted)" }}>
                  {publishedStates ? "Published V6 snapshot (API offline)" : `Live ${dataVersionLabel} state records`} · {filteredStates.length} states/UTs.{" "}
                  <strong>Note:</strong> Tree-cover area counts all ESA WorldCover tree cover, which can include plantations, orchards, and tree crops—not only natural forests.{" "}
                  <span className="italic">Carbon totals: GEDI-calibrated, upper-range estimate; not field-verified.</span>
                </p>

                {statesError && <p role="alert" className="coordinate-error">State data could not load. Use Reconnect to retry.</p>}
                {!filteredStates.length && !statesError && <p className="state-empty">No matching state records. Try another name or coverage filter.</p>}
                <div className="overflow-x-auto rounded-lg border" style={{ borderColor: "var(--border)" }}>
                  <table className="w-full border-collapse text-left text-[11px]">
                    <thead
                      style={{
                        background: "var(--surface-subtle)",
                        color: "var(--ink-secondary)",
                      }}
                    >
                      <tr className="border-b" style={{ borderColor: "var(--border)" }}>
                        <th className="px-2.5 py-2 font-semibold">State</th>
                        <th className="px-2 py-2 text-right font-semibold">Tree-cover area (km²)</th>
                        <th className="px-2 py-2 text-right font-semibold">Carbon Mt C</th>
                        <th className="px-2 py-2 text-right font-semibold">Cov</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-[var(--border)]">
                      {filteredStates.map((st, recordIndex) => {
                        const isPartial = st.partial;
                        const areaVal = st.tree_cover_area_km2 ?? st.forest_area_km2;
                        return (
                          <tr
                            key={`${st.state}-${recordIndex}`}
                            style={{
                              color: isPartial ? "var(--ink-partial)" : "var(--ink)",
                              background: isPartial ? "var(--surface-subtle)" : "var(--surface)",
                              opacity: isPartial ? 0.84 : 1,
                            }}
                          >
                            <td className="px-2.5 py-2">
                              <div className="font-medium leading-tight">{st.state}</div>
                              {st.status === "PARTIAL" && (
                                <div className="mt-0.5 text-[10px] italic">within covered area only</div>
                              )}
                              {st.status === "UNCOVERED" && (
                                <div className="mt-0.5 text-[10px] italic">not covered</div>
                              )}
                              {st.status === "COMPLETE" && (
                                <div
                                  className="mt-0.5 text-[10px] font-medium"
                                  style={{ color: "var(--conf-high-ink)" }}
                                >
                                  complete (source label)
                                </div>
                              )}
                            </td>
                            <td className="font-mono-num px-2 py-2 text-right">
                              {areaVal > 0 ? Math.round(areaVal).toLocaleString() : "—"}
                            </td>
                            <td className="font-mono-num px-2 py-2 text-right">
                              {st.total_carbon_mt_c > 0 ? st.total_carbon_mt_c.toFixed(1) : "—"}
                            </td>
                            <td className="font-mono-num px-2 py-2 text-right">{st.coverage_pct.toFixed(1)}%</td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
              </div>
            ) : (
              /* Methods & Limitations Tab (from GET /meta) */
              <div className="space-y-4 text-xs">
                {!meta ? (
                  <p style={{ color: "var(--ink-muted)" }}>
                    Methods metadata not available yet (connect to backend at {API_BASE_URL}).
                  </p>
                ) : (
                  <>
                    <div
                      className="rounded-lg border p-3.5 leading-relaxed"
                      style={{ background: "var(--surface-subtle)", borderColor: "var(--border)" }}
                    >
                      <div className="mb-1 text-[13px] font-semibold">
                        Methods (Data {meta.data_version.toUpperCase()})
                      </div>
                      <p style={{ color: "var(--ink-secondary)" }}>{meta.methods}</p>
                    </div>

                    {/* Level Caveat & Known Biases */}
                    <div
                      className="rounded-lg border p-3 text-[11px] leading-relaxed"
                      style={{ background: "var(--warn-bg)", borderColor: "var(--warn-border)", color: "var(--warn-ink)" }}
                    >
                      <div className="mb-1 font-semibold">Calibration &amp; Level Caveat</div>
                      <p>{meta.level_caveat ?? "Not available"}</p>
                    </div>

                    {meta.known_biases && meta.known_biases.length > 0 && (
                      <div className="space-y-1.5">
                        <div className="font-semibold" style={{ color: "var(--ink-secondary)" }}>
                          Known biases
                        </div>
                        <ul
                          className="list-disc space-y-1 pl-4 text-[11px] leading-snug"
                          style={{ color: "var(--ink-muted)" }}
                        >
                          {meta.known_biases.map((b) => (
                            <li key={b.id}>{b.summary}</li>
                          ))}
                        </ul>
                      </div>
                    )}

                    {/* How our map compares with independent data (ESA CCI 2020) */}
                    {meta.reference_comparison && (
                      <div className="space-y-1.5">
                        <div className="font-semibold" style={{ color: "var(--ink-secondary)" }}>
                          How our map compares with independent data
                        </div>
                        <div className="overflow-x-auto rounded-lg border" style={{ borderColor: "var(--border)" }}>
                          <table className="w-full border-collapse text-left text-[10px]">
                            <thead style={{ background: "var(--surface-subtle)", color: "var(--ink-secondary)" }}>
                              <tr className="border-b" style={{ borderColor: "var(--border)" }}>
                                <th className="px-2 py-1.5">Region</th>
                                <th className="px-1.5 py-1.5 text-right">Our</th>
                                <th className="px-1.5 py-1.5 text-right">GEDI</th>
                                <th className="px-1.5 py-1.5 text-right">ESA CCI</th>
                                <th className="px-1.5 py-1.5 text-right">Our/ESA</th>
                                <th className="px-1.5 py-1.5 text-right">Tiles</th>
                              </tr>
                            </thead>
                            <tbody className="divide-y divide-[var(--border)]">
                              {meta.regions.map((rg) => {
                                const rc = meta.reference_comparison?.by_region?.[rg.name];
                                if (!rc) return null;
                                return (
                                  <tr key={rg.name}>
                                    <td className="px-2 py-1 font-medium">{rg.label}</td>
                                    <td className="font-mono-num px-1.5 py-1 text-right">{rc.our_mean_agb_mg_ha?.toFixed(1) ?? "—"}</td>
                                    <td className="font-mono-num px-1.5 py-1 text-right">{rc.gedi_unfiltered_mean_agb_mg_ha?.toFixed(1) ?? "—"}</td>
                                    <td className="font-mono-num px-1.5 py-1 text-right">{rc.esa_cci_2020_mean_agb_mg_ha?.toFixed(1) ?? "—"}</td>
                                    <td className="font-mono-num px-1.5 py-1 text-right">{rc.ratio_our_to_esa != null ? `${rc.ratio_our_to_esa.toFixed(2)}×` : "—"}</td>
                                    <td className="font-mono-num px-1.5 py-1 text-right">{rc.n_tiles}</td>
                                  </tr>
                                );
                              })}
                              <tr style={{ background: "var(--surface-subtle)" }} className="font-semibold">
                                <td className="px-2 py-1.5">All 7 regions</td>
                                <td className="font-mono-num px-1.5 py-1.5 text-right">{meta.reference_comparison.overall.our_mean_agb_mg_ha?.toFixed(1) ?? "—"}</td>
                                <td className="font-mono-num px-1.5 py-1.5 text-right">{meta.reference_comparison.overall.gedi_unfiltered_mean_agb_mg_ha?.toFixed(1) ?? "—"}</td>
                                <td className="font-mono-num px-1.5 py-1.5 text-right">{meta.reference_comparison.overall.esa_cci_2020_mean_agb_mg_ha?.toFixed(1) ?? "—"}</td>
                                <td className="font-mono-num px-1.5 py-1.5 text-right">{meta.reference_comparison.overall.ratio_our_to_esa != null ? `${meta.reference_comparison.overall.ratio_our_to_esa.toFixed(2)}×` : "—"}</td>
                                <td className="font-mono-num px-1.5 py-1.5 text-right">{meta.reference_comparison.overall.n_tiles}</td>
                              </tr>
                            </tbody>
                          </table>
                        </div>
                        <p className="text-[10px] leading-snug" style={{ color: "var(--ink-muted)" }}>
                          Tile-mean correlation with ESA CCI 2020:{" "}
                          <strong className="font-mono-num">
                            r = {meta.reference_comparison.overall.pearson_r_vs_esa?.toFixed(2) ?? "not available"}
                          </strong>
                          . Pattern agrees; absolute level is GEDI-calibrated and likely upper-range.
                        </p>
                      </div>
                    )}

                    {meta.error_by_scale && (
                      <div className="space-y-1.5">
                        <div className="flex items-center justify-between gap-2">
                          <span className="font-semibold" style={{ color: "var(--ink-secondary)" }}>
                            How error shrinks with area
                          </span>
                          <select
                            aria-label="Select region for error by scale"
                            value={scaleRegion}
                            onChange={(e) => setScaleRegion(e.target.value)}
                            className="rounded border px-1.5 py-0.5 text-[10px]"
                            style={{ background: "var(--surface-subtle)", borderColor: "var(--border-strong)", color: "var(--ink)" }}
                          >
                            <option value="overall">All 7 regions (pooled)</option>
                            {meta.regions.map((rg) => (
                              <option key={rg.name} value={rg.name}>
                                {rg.label}
                              </option>
                            ))}
                          </select>
                        </div>
                        <div className="overflow-x-auto rounded-lg border" style={{ borderColor: "var(--border)" }}>
                          <table className="w-full border-collapse text-left text-[10px]">
                            <thead style={{ background: "var(--surface-subtle)", color: "var(--ink-secondary)" }}>
                              <tr className="border-b" style={{ borderColor: "var(--border)" }}>
                                <th className="px-2 py-1.5">Spatial scale</th>
                                <th className="px-2 py-1.5 text-right">RMSE (Mg/ha)</th>
                                <th className="px-2 py-1.5 text-right">% of mean</th>
                                <th className="px-2 py-1.5 text-right">Units</th>
                              </tr>
                            </thead>
                            <tbody className="divide-y divide-[var(--border)]">
                              {(
                                [
                                  ["cell_250m", "250 m cell"],
                                  ["block_1km", "~1 km (4×4 cells)"],
                                  ["block_0p25deg", "~28 km (0.25° block)"],
                                  ["tile_1deg", "~110 km (1° tile)"],
                                ] as const
                              ).map(([sk, label]) => {
                                const pool =
                                  scaleRegion === "overall"
                                    ? meta.error_by_scale?.overall
                                    : meta.error_by_scale?.by_region?.[scaleRegion];
                                const row = pool?.[sk];
                                return (
                                  <tr key={sk}>
                                    <td className="px-2 py-1.5 font-medium">
                                      {label}
                                      {row?.low_n && (
                                        <span className="ml-1 text-[9px] italic" style={{ color: "var(--warn-ink)" }}>
                                          (few tiles)
                                        </span>
                                      )}
                                    </td>
                                    <td className="font-mono-num px-2 py-1.5 text-right">
                                      {row ? `± ${row.rmse_mg_ha}` : "—"}
                                    </td>
                                    <td className="font-mono-num px-2 py-1.5 text-right">
                                      {row ? `${row.rmse_pct}%` : "—"}
                                    </td>
                                    <td className="font-mono-num px-2 py-1.5 text-right">
                                      {row ? row.n_units.toLocaleString() : "—"}
                                    </td>
                                  </tr>
                                );
                              })}
                            </tbody>
                          </table>
                        </div>
                        {meta.how_to_read && (
                          <p className="text-[10px] leading-snug" style={{ color: "var(--ink-muted)" }}>
                            {meta.how_to_read}
                          </p>
                        )}
                      </div>
                    )}

                    <div className="space-y-1.5">
                      <div className="font-semibold" style={{ color: "var(--ink-secondary)" }}>
                        Limitations
                      </div>
                      <ul
                        className="list-disc space-y-1 pl-4 text-[11px] leading-snug"
                        style={{ color: "var(--ink-muted)" }}
                      >
                        {meta.limitations.map((lim, i) => (
                          <li key={i}>{lim}</li>
                        ))}
                      </ul>
                    </div>

                    <div className="space-y-1.5">
                      <div className="font-semibold" style={{ color: "var(--ink-secondary)" }}>
                        Regional Models ({meta.regions.length})
                      </div>
                      <div className="overflow-x-auto rounded-lg border" style={{ borderColor: "var(--border)" }}>
                        <table className="w-full border-collapse text-left text-[10px]">
                          <thead style={{ background: "var(--surface-subtle)", color: "var(--ink-secondary)" }}>
                            <tr className="border-b" style={{ borderColor: "var(--border)" }}>
                              <th className="px-2 py-1.5">Region</th>
                              <th className="px-2 py-1.5 text-right">LOTO R²</th>
                              <th className="px-2 py-1.5 text-right">RMSE</th>
                              <th className="px-2 py-1.5 text-right">Tiles</th>
                            </tr>
                          </thead>
                          <tbody className="divide-y divide-[var(--border)]">
                            {meta.regions.map((rg) => (
                              <tr key={rg.name}>
                                <td className="px-2 py-1.5">
                                  <div className="font-medium">{rg.label}</div>
                                  <div className="text-[9px]" style={{ color: "var(--ink-muted)" }}>
                                    {rg.model_type} · {rg.local_gedi_coverage}
                                  </div>
                                </td>
                                <td className="font-mono-num px-2 py-1.5 text-right">{rg.loto_r2.toFixed(2)}</td>
                                <td className="font-mono-num px-2 py-1.5 text-right">{rg.loto_rmse.toFixed(1)}</td>
                                <td className="font-mono-num px-2 py-1.5 text-right">{rg.tiles}</td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </div>
                    </div>

                    <div className="space-y-1.5">
                      <div className="font-semibold" style={{ color: "var(--ink-secondary)" }}>
                        Data Sources
                      </div>
                      <dl className="divide-y divide-[var(--border)] rounded-lg border text-[11px]" style={{ borderColor: "var(--border)" }}>
                        {meta.sources.map((s) => (
                          <div key={s.name} className="px-2.5 py-1.5">
                            <dt className="font-semibold">{s.name}</dt>
                            <dd style={{ color: "var(--ink-muted)" }}>{s.role}</dd>
                          </div>
                        ))}
                      </dl>
                    </div>
                  </>
                )}
              </div>
            )}
          </div>

          {/* Persistent Methods Note */}
          <footer
            className="shrink-0 border-t px-4 py-2.5 text-[11px] leading-snug"
            style={{
              background: "var(--surface-subtle)",
              borderColor: "var(--border)",
              color: "var(--ink-muted)",
            }}
          >
            <strong style={{ color: "var(--ink-secondary)" }}>Methods:</strong> Above-ground biomass estimated from
            GEDI + Sentinel-1/2 + terrain and climate with regional models; not field-measured; counts all tree cover (may include
            plantations); partial coverage of India.
          </footer>
        </aside>
      </div>
    </div>
  );
}
