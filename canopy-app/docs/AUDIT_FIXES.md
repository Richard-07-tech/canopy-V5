# Audit Fixes Log (`AUDIT_FIXES.md`)

All fixes applied during the final audit on branch `integrated-ui`. **Zero scientific values, model parameters, colour scales, or confidence rules were changed.**

| # | File(s) | What Changed | Why |
| :--- | :--- | :--- | :--- |
| 1 | `canopy-app/backend/api/main.py` | Changed `/health` field `"cog_path"` from `str(CFG.cog_path)` to `CFG.cog_path.name` (`"india_combined_biomass_mosaic_v6_cog.tif"`). | Prevent leaking the server's local filesystem path (`C:\Users\...`) in a public health endpoint (A3 security audit). |
| 2 | `canopy-app/backend/api/main.py` | Added `enforce_request_size_limit` HTTP middleware capping `POST`/`PUT`/`PATCH` request bodies at `CANOPY_MAX_REQUEST_BYTES` (default `1,048,576` bytes = 1 MiB) and returning structured HTTP `413` (`payload_too_large`). | Audit probe `huge_3mb_body` showed a 3 MB padded GeoJSON body was accepted with HTTP `200`; 1 MiB safely allows any valid 2,000-vertex GeoJSON while preventing memory-exhaustion payloads. |
| 3 | `canopy-app/backend/api/zonal.py` | Replaced `trans * (int(c), int(r))` with `trans @ (int(c), int(r))` on line 101. | Eliminates `PendingDeprecationWarning` under `affine 3.0.1` with identical coordinates. |
| 4 | 13 inherited root/`india/` files (`13` updated) | Replaced hardcoded Earth Engine project ID with placeholder `your-gee-project-id`. | Complies with Hard Rule 4 (no personal GEE project IDs in committed files). |
| 5 | `canopy-app/docs/API.md` | Updated `/health` example `"cog_path"` to `"india_combined_biomass_mosaic_v6_cog.tif"`. | Matches Fix 1 so documentation stays consistent with the live API. |
