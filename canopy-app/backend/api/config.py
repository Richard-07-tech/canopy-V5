"""Centralized configuration for the Canopy India v6 API.

Default mode is PRODUCTION (CANOPY_DEV_SAMPLE=0 / unset), loading full India v6
data from CANOPY_INDIA_DIR (defaults to ../../india relative to backend/).
Set CANOPY_DEV_SAMPLE=1 to run against the 14-tile developer sample in ../data_sample.
All paths and CORS origins can be overridden via environment variables.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import os
from pathlib import Path

# backend/api/config.py -> backend/ -> canopy_merged/ (or canopy-app/) -> repo root
BACKEND_DIR = Path(__file__).resolve().parent.parent
APP_ROOT = BACKEND_DIR.parent
WORKSPACE_ROOT = APP_ROOT.parent
DEFAULT_INDIA_DIR = WORKSPACE_ROOT / "india"
DEFAULT_SAMPLE_DIR = APP_ROOT / "data_sample"

ALL_REGIONS = [
    "western_ghats",
    "moist_deciduous",
    "dry_deciduous",
    "northern_western_ghats",
    "north_east",
    "himalaya_west",
    "south_india",
]

REGION_LABELS = {
    "western_ghats": "Western Ghats (South)",
    "moist_deciduous": "Moist Deciduous (East)",
    "dry_deciduous": "Dry Deciduous (Central)",
    "northern_western_ghats": "Northern Western Ghats",
    "north_east": "North-East India",
    "himalaya_west": "Western Himalaya",
    "south_india": "South India",
}

DEFAULT_CORS_ORIGINS = [
    "http://localhost:5179",
    "http://127.0.0.1:5179",
    "http://localhost:5173",
    "http://127.0.0.1:5173",
    "http://localhost:3000",
    "http://127.0.0.1:3000",
    "http://localhost:8080",
    "http://127.0.0.1:8080",
]


def _parse_cors_origins(raw: str | None) -> list[str]:
    if not raw:
        return list(DEFAULT_CORS_ORIGINS)
    origins = [o.strip() for o in raw.split(",") if o.strip()]
    return origins or list(DEFAULT_CORS_ORIGINS)


def _env_flag(name: str, default: str = "0") -> bool:
    return os.environ.get(name, default).strip().lower() in ("1", "true", "yes")


@dataclass(frozen=True)
class CanopyConfig:
    data_version: str
    india_dir: Path
    cog_path: Path
    state_csv_path: Path
    adm0_path: Path
    adm1_path: Path
    v5_validation_report_path: Path
    v6_report_path: Path
    south_tile_flags_path: Path
    error_by_scale_path: Path
    esa_cci_crosscheck_path: Path
    gap_diagnosis_path: Path
    himalaya_features_dir: Path
    sample_tiles_path: Path
    region_tile_index_paths: dict[str, Path] = field(default_factory=dict)
    cors_origins: list[str] = field(default_factory=lambda: list(DEFAULT_CORS_ORIGINS))
    stats_max_bbox_deg_area: float = 25.0
    batch_max_points: int = 100
    strict_startup: bool = True
    dev_sample: bool = False
    allow_no_boundaries: bool = False
    spatial_index: bool = True

    def required_files(self) -> dict[str, Path]:
        req = {
            "cog_path": self.cog_path,
            "state_csv_path": self.state_csv_path,
            "v5_validation_report_path": self.v5_validation_report_path,
            "v6_report_path": self.v6_report_path,
            "south_tile_flags_path": self.south_tile_flags_path,
            "error_by_scale_path": self.error_by_scale_path,
            "esa_cci_crosscheck_path": self.esa_cci_crosscheck_path,
            "gap_diagnosis_path": self.gap_diagnosis_path,
        }
        if not self.allow_no_boundaries:
            req["adm0_path"] = self.adm0_path
            req["adm1_path"] = self.adm1_path
        if self.dev_sample:
            req["sample_tiles_path"] = self.sample_tiles_path
        for reg, path in self.region_tile_index_paths.items():
            req[f"tile_index:{reg}"] = path
        return req


def load_config() -> CanopyConfig:
    dev_sample = _env_flag("CANOPY_DEV_SAMPLE", "0")

    if dev_sample:
        data_dir = Path(
            os.environ.get("CANOPY_DATA_DIR", str(DEFAULT_SAMPLE_DIR))
        ).resolve()
        tile_index_paths = {
            reg: data_dir / "tile_indices" / f"{reg}_tile_index.csv"
            for reg in ALL_REGIONS
        }
        default_cog = data_dir / "canopy_sample_cog.tif"
        default_state_csv = data_dir / "india_state_biomass_v6.csv"
        default_adm0 = data_dir / "boundaries" / "gadm41_IND_0.json"
        default_adm1 = data_dir / "boundaries" / "gadm41_IND_1.json"
        default_v5_val = data_dir / "v5_validation_report.json"
        default_v6_rep = data_dir / "v6_pipeline_report.json"
        default_flags = data_dir / "tile_flags_v6.csv"
        default_ebs = data_dir / "error_by_scale_v7.json"
        default_esa = data_dir / "esa_cci_crosscheck_v9.json"
        default_gap = data_dir / "gap_diagnosis_v10.json"
        default_him = data_dir / "himalaya_slope"
        default_sample_tiles = data_dir / "sample_tiles.json"
    else:
        data_dir = Path(
            os.environ.get("CANOPY_INDIA_DIR", str(DEFAULT_INDIA_DIR))
        ).resolve()
        region_roots = {
            "western_ghats": data_dir,
            "moist_deciduous": data_dir / "moist_deciduous",
            "dry_deciduous": data_dir / "dry_deciduous",
            "northern_western_ghats": data_dir / "northern_western_ghats",
            "north_east": data_dir / "north_east",
            "himalaya_west": data_dir / "himalaya_west",
            "south_india": data_dir / "south_india",
        }
        tile_index_paths = {reg: root / "tile_index.csv" for reg, root in region_roots.items()}
        default_cog = data_dir / "outputs" / "india_combined_biomass_mosaic_v6_cog.tif"
        default_state_csv = data_dir / "outputs" / "india_state_biomass_v6.csv"
        default_adm0 = data_dir / "boundaries" / "gadm41_IND_0.json"
        default_adm1 = data_dir / "boundaries" / "gadm41_IND_1.json"
        default_v5_val = data_dir / "v5_validation_report.json"
        default_v6_rep = data_dir / "south_india" / "outputs" / "v6_pipeline_report.json"
        default_flags = data_dir / "south_india" / "tile_flags_v6.csv"
        default_ebs = data_dir / "outputs" / "error_by_scale_v7.json"
        default_esa = data_dir / "outputs" / "esa_cci_crosscheck_v9.json"
        default_gap = data_dir / "outputs" / "gap_diagnosis_v10.json"
        default_him = data_dir / "himalaya_west" / "tiles" / "features"
        default_sample_tiles = DEFAULT_SAMPLE_DIR / "sample_tiles.json"

    return CanopyConfig(
        data_version=os.environ.get("CANOPY_DATA_VERSION", "v6"),
        india_dir=data_dir,
        cog_path=Path(os.environ.get("CANOPY_COG_PATH", str(default_cog))),
        state_csv_path=Path(os.environ.get("CANOPY_STATE_CSV_PATH", str(default_state_csv))),
        adm0_path=Path(os.environ.get("CANOPY_ADM0_PATH", str(default_adm0))),
        adm1_path=Path(os.environ.get("CANOPY_ADM1_PATH", str(default_adm1))),
        v5_validation_report_path=Path(
            os.environ.get("CANOPY_V5_VALIDATION_REPORT_PATH", str(default_v5_val))
        ),
        v6_report_path=Path(os.environ.get("CANOPY_V6_REPORT_PATH", str(default_v6_rep))),
        south_tile_flags_path=Path(
            os.environ.get("CANOPY_SOUTH_TILE_FLAGS_PATH", str(default_flags))
        ),
        error_by_scale_path=Path(
            os.environ.get("CANOPY_ERROR_BY_SCALE_PATH", str(default_ebs))
        ),
        esa_cci_crosscheck_path=Path(
            os.environ.get("CANOPY_ESA_CCI_PATH", str(default_esa))
        ),
        gap_diagnosis_path=Path(
            os.environ.get("CANOPY_GAP_DIAGNOSIS_PATH", str(default_gap))
        ),
        himalaya_features_dir=Path(
            os.environ.get("CANOPY_HIMALAYA_FEATURES_DIR", str(default_him))
        ),
        sample_tiles_path=Path(
            os.environ.get("CANOPY_SAMPLE_TILES_PATH", str(default_sample_tiles))
        ),
        region_tile_index_paths=tile_index_paths,
        cors_origins=_parse_cors_origins(os.environ.get("CANOPY_CORS_ORIGINS")),
        stats_max_bbox_deg_area=float(os.environ.get("CANOPY_STATS_MAX_BBOX_DEG_AREA", "25.0")),
        batch_max_points=int(os.environ.get("CANOPY_BATCH_MAX_POINTS", "100")),
        strict_startup=_env_flag("CANOPY_STRICT_STARTUP", "true"),
        dev_sample=dev_sample,
        allow_no_boundaries=_env_flag("CANOPY_ALLOW_NO_BOUNDARIES", "0"),
        spatial_index=_env_flag("CANOPY_SPATIAL_INDEX", "1"),
    )
