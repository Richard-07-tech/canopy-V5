/**
 * Single typed API client for the Canopy India v6 FastAPI Biomass backend.
 */

const RAW_BASE_URL = import.meta.env.VITE_API_BASE_URL;
export const API_BASE_URL =
  (RAW_BASE_URL ? String(RAW_BASE_URL).trim().replace(/\/+$/, "") : "") || "http://127.0.0.1:8011";

// ─── Error Types ──────────────────────────────────────────────────────────────

export class NetworkError extends Error {
  constructor() {
    super(`Cannot reach backend at ${API_BASE_URL} — check that the local API server is running.`);
    this.name = "NetworkError";
  }
}

export class OutsideIndiaError extends Error {
  warnings: string[];
  constructor(message: string, warnings: string[] = []) {
    super(message);
    this.name = "OutsideIndiaError";
    this.warnings = warnings;
  }
}

export class OutsideCoverageError extends Error {
  state?: string;
  warnings: string[];
  constructor(message: string, state?: string, warnings: string[] = []) {
    super(message);
    this.name = "OutsideCoverageError";
    this.state = state;
    this.warnings = warnings;
  }
}

export class NonForestError extends Error {
  gridCellLat?: number;
  gridCellLon?: number;
  distanceToCellM?: number;
  regionLabel?: string;
  state?: string;
  warnings: string[];

  constructor(detail: {
    message: string;
    grid_cell_lat?: number;
    grid_cell_lon?: number;
    distance_to_cell_m?: number;
    region_label?: string;
    state?: string;
    warnings?: string[];
  }) {
    super(detail.message);
    this.name = "NonForestError";
    this.gridCellLat = detail.grid_cell_lat;
    this.gridCellLon = detail.grid_cell_lon;
    this.distanceToCellM = detail.distance_to_cell_m;
    this.regionLabel = detail.region_label;
    this.state = detail.state;
    this.warnings = detail.warnings ?? [];
  }
}

export class BackendNotReadyError extends Error {
  constructor(detail: string) {
    super(detail || "Backend data not ready.");
    this.name = "BackendNotReadyError";
  }
}

// ─── Response Types ───────────────────────────────────────────────────────────

export type ConfidenceTier = "Higher confidence" | "Medium confidence" | "Lower confidence";
export type TrainingDataStatus = "local_gedi" | "predicted_without_local_gedi";
export type ExtrapolationFlag = "WITHIN_TRAINING_RANGE" | "EXTRAPOLATED" | "STRONGLY_EXTRAPOLATED" | null;

export interface StudyRegion {
  min_lat: number;
  max_lat: number;
  min_lon: number;
  max_lon: number;
}

export interface RegionMeta {
  region: string;
  label: string;
  model_type: string;
  loto_r2: number;
  loto_rmse: number;
  cv_1deg_r2: number;
  cv_1deg_rmse: number;
  confidence_tier: ConfidenceTier;
  confidence_explanation: string;
}

export interface RegionSummaryRow {
  name: string;
  label: string;
  model_type: string;
  loto_r2: number;
  loto_rmse: number;
  cv_1deg_rmse: number;
  confidence_label: ConfidenceTier;
  tiles: number;
  gedi_tiles: number;
  features_only_tiles: number;
  has_local_gedi: boolean;
  local_gedi_coverage: string;
}

export interface HealthResponse {
  dev_sample?: boolean;
  boundaries_loaded?: boolean;
  sample_tiles?:string[];
  status: string;
  data_version?: string;
  mode: string;
  model_version: string;
  cog_path?: string;
  cog_found?: boolean;
  tile_count?: number;
  states_loaded?: number;
  study_region: StudyRegion;
  grid_resolution_m: number;
  covered_tiles?: number;
  tree_cover_area_km2?: number;
  forest_area_km2?: number;
  total_carbon_mt_c?: number;
  total_co2e_mt?: number;
  mean_tree_cover_agb_mg_ha?: number;
  mean_forest_agb_mg_ha: number;
  total_cells?: number;
  forest_cells?: number;
  mean_forest_canopy_density_pct?: number | null;
  mean_forest_ndvi_canopy_proxy?: number | null;
  regions?: Record<string, RegionMeta>;
}

export interface AgbScaleError {
  rmse: number;
  pct: number;
  n: number;
  low_n: boolean;
}

export interface AgbErrorByScale {
  cell_250m?: AgbScaleError;
  block_1km?: AgbScaleError;
  block_0p25deg?: AgbScaleError;
  tile_1deg?: AgbScaleError;
}

export interface MetaScaleError {
  rmse_mg_ha: number;
  rmse_pct: number;
  bias_mg_ha: number;
  n_units: number;
  low_n: boolean;
}

export type MetaScaleMap = Record<string, MetaScaleError>;

export interface AgbResponse {
  data_version?: string;
  agb_mg_ha: number;
  carbon_t_ha: number;
  co2e_t_ha: number;
  typical_error_mg_ha: number;
  error_by_scale?: AgbErrorByScale;
  model_spread_mg_ha: number | null;
  region: string;
  region_label: string;
  tile_id: string;
  model_type: string;
  state: string;
  state_status: "COMPLETE" | "PARTIAL" | "UNCOVERED";
  confidence_tier: ConfidenceTier;
  confidence_explanation: string;
  loto_r2: number | null;
  loto_rmse: number | null;
  cv_1deg_rmse: number | null;
  training_data: TrainingDataStatus;
  extrapolation_flag: ExtrapolationFlag;
  slope_deg: number | null;
  level_note?: string;
  warnings: string[];
  caveats: string[];
  grid_cell_lat: number;
  grid_cell_lon: number;
  distance_to_cell_m: number;
}

export interface StateRow {
  state: string;
  state_area_km2: number;
  tree_cover_area_km2: number;
  forest_area_km2: number;
  mean_agb_mg_ha: number;
  total_carbon_mt_c: number;
  total_co2e_mt: number;
  coverage_pct: number;
  status: "COMPLETE" | "PARTIAL" | "UNCOVERED";
  partial: boolean;
}

export interface StatesResponse {
  data_version?: string;
  boundary_source: string;
  total_states: number;
  summary: {
    forest_area_km2?: number;
    total_carbon_mt_c?: number;
    total_co2e_mt?: number;
    agb_mean?: number;
  };
  states: StateRow[];
}

export interface ReferenceComparisonRow {
  n_tiles: number;
  our_mean_agb_mg_ha: number | null;
  gedi_unfiltered_mean_agb_mg_ha: number | null;
  esa_cci_2020_mean_agb_mg_ha: number | null;
  ratio_our_to_gedi_unfiltered: number | null;
  ratio_gedi_unfiltered_to_esa: number | null;
  ratio_our_to_esa: number | null;
  pearson_r_vs_esa: number | null;
}

export interface ReferenceComparison {
  data_version: string;
  reference_product: string;
  overall: ReferenceComparisonRow;
  by_region: Record<string, ReferenceComparisonRow>;
}

export interface KnownBiasItem {
  id: string;
  summary: string;
}

export interface MetaResponse {
  data_version: string;
  sources: { name: string; role: string }[];
  methods: string;
  limitations: string[];
  regions: RegionSummaryRow[];
  confidence_rules: {
    base_r2_cutoffs: Record<string, string>;
    caps: Record<string, string>;
  };
  units: Record<string, string>;
  caveats: string[];
  error_basis?: string;
  how_to_read?: string;
  error_by_scale?: {
    overall: MetaScaleMap;
    by_region: Record<string, MetaScaleMap>;
  };
  reference_comparison?: ReferenceComparison;
  level_caveat?: string;
  known_biases?: KnownBiasItem[];
}

export interface RegionsResponse {
  data_version: string;
  total_regions: number;
  regions: RegionSummaryRow[];
}

export interface StatsResponse {
  data_version: string;
  bbox: [number, number, number, number];
  bbox_area_km2: number;
  tree_cover_area_km2: number;
  mean_agb_mg_ha: number;
  total_carbon_mt_c: number;
  total_co2e_mt: number;
  mapped_tile_coverage_pct: number;
  predicted_without_local_gedi_pct: number;
  typical_error_at_this_scale?: {
    scale_used: string;
    region_used: string;
    rmse_mg_ha: number | null;
    rmse_pct: number | null;
    basis: string;
    low_n: boolean;
  };
  bias_not_removed_by_averaging?: boolean;
  level_caveat?: string;
  steep_extrapolated_share?: number;
  caveats: string[];
}

// ─── Fetch Helpers ────────────────────────────────────────────────────────────

async function handleResponse<T>(res: Response): Promise<T> {
  if (res.ok) return res.json() as Promise<T>;

  let body: any = null;
  try {
    body = await res.json();
  } catch {
    body = null;
  }

  const detail = body?.detail;
  const msg = typeof detail === "string" ? detail : detail?.message || res.statusText;
  const warnings: string[] = Array.isArray(detail?.warnings) ? detail.warnings : [];

  if (res.status === 400) {
    throw new OutsideIndiaError(msg, warnings);
  }
  if (res.status === 404) {
    throw new OutsideCoverageError(msg, detail?.state, warnings);
  }
  if (res.status === 422) {
    if (detail && typeof detail === "object") {
      throw new NonForestError(detail);
    }
    throw new NonForestError({ message: msg });
  }
  if (res.status === 503) {
    throw new BackendNotReadyError(msg);
  }

  throw new Error(`API error ${res.status}: ${msg}`);
}

async function apiGet<T>(path: string, signal?: AbortSignal): Promise<T> {
  const fullUrl = `${API_BASE_URL}${path}`;
  let res: Response;
  const controller = new AbortController();
  const abort = () => controller.abort();
  signal?.addEventListener("abort", abort, { once: true });
  if (signal?.aborted) controller.abort();
  const timeout = setTimeout(abort, 12000);
  try {
    res = await fetch(fullUrl, { signal: controller.signal });
  } catch {
    if (signal?.aborted) throw new DOMException("Request cancelled", "AbortError");
    throw new NetworkError();
  } finally {
    clearTimeout(timeout);
    signal?.removeEventListener("abort", abort);
  }
  return handleResponse<T>(res);
}

// ─── Public API ───────────────────────────────────────────────────────────────

export function fetchHealth(): Promise<HealthResponse> {
  return apiGet<HealthResponse>("/health");
}

export function fetchAgb(lat: number, lon: number, signal?: AbortSignal): Promise<AgbResponse> {
  const params = new URLSearchParams({ lat: String(lat), lon: String(lon) });
  return apiGet<AgbResponse>(`/agb?${params}`, signal);
}

export function fetchStates(): Promise<StatesResponse> {
  return apiGet<StatesResponse>("/states");
}

export function fetchCoverageGeoJson(): Promise<any> {
  return apiGet<any>("/coverage");
}

export function fetchStatesGeoJson(): Promise<any> {
  return apiGet<any>("/states/geojson");
}

export function fetchMeta(): Promise<MetaResponse> {
  return apiGet<MetaResponse>("/meta");
}

export function fetchRegions(): Promise<RegionsResponse> {
  return apiGet<RegionsResponse>("/regions");
}

export function fetchStats(bbox: [number, number, number, number]): Promise<StatsResponse> {
  return apiGet<StatsResponse>(`/stats?bbox=${bbox.join(",")}`);
}

export function getBiomassTileUrl(): string {
  return `${API_BASE_URL}/tiles/{z}/{x}/{y}.png`;
}

export type AreaGeometry = {type:'Polygon'; coordinates:number[][][]} | {type:'MultiPolygon';coordinates:number[][][][]};
export type AreaRequest = {geometry:AreaGeometry} | {lat:number;lon:number;radius_km:number};
export interface AreaStats extends Omit<StatsResponse,'bbox_area_km2'|'mean_agb_mg_ha'|'steep_extrapolated_share'> {
  geometry:AreaGeometry; dev_sample:boolean; shape_area_km2:number; mapped_area_km2:number;
  covered_fraction:number; mean_agb_mg_ha:number|null; warnings:string[]; method:string;
  estimate_label:string; confidence_tier:ConfidenceTier; extrapolated_coverage_pct:number;
  steep_extrapolated_share:number|null; slope_share_basis:string;
}
export async function fetchAreaStats(request:AreaRequest,signal:AbortSignal):Promise<AreaStats>{
 const controller=new AbortController();const cancel=()=>controller.abort();
 signal.addEventListener('abort',cancel,{once:true});if(signal.aborted)cancel();
 const timeout=setTimeout(cancel,60000);
 try{
  const circle='radius_km' in request;
  const res=await fetch(`${API_BASE_URL}/stats/${circle?'circle':'polygon'}`,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(circle?request:request.geometry),signal:controller.signal});
  if(!res.ok){const body=await res.json().catch(()=>null);throw new Error(body?.detail?.message||`Area request failed (${res.status}).`);}
  return await res.json();
 }catch(error){if(signal.aborted)throw new DOMException('Cancelled','AbortError');if(controller.signal.aborted)throw new Error('Area analysis timed out. Try a smaller drawing.');if(error instanceof TypeError)throw new NetworkError();throw error;}
 finally{clearTimeout(timeout);signal.removeEventListener('abort',cancel);}
}
