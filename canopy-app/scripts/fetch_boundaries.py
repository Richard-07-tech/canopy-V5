"""Download GADM 4.1 India Admin-0 and Admin-1 GeoJSON boundaries into data_sample/boundaries/.

Source: https://geodata.ucdavis.edu/gadm/gadm4.1/json/
Licence note: GADM data are freely available for academic and other non-commercial use.
Redistribution or commercial use is not allowed without prior permission (see https://gadm.org/license.html).
"""
from __future__ import annotations

import urllib.request
from pathlib import Path

BASE_URL = "https://geodata.ucdavis.edu/gadm/gadm4.1/json"
FILES = ["gadm41_IND_0.json", "gadm41_IND_1.json"]

OUT_DIR = Path(__file__).resolve().parent.parent / "data_sample" / "boundaries"


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    print("Source: https://geodata.ucdavis.edu/gadm/gadm4.1/json/")
    print("Licence: GADM 4.1 — academic and non-commercial use only; no redistribution (https://gadm.org/license.html).\n")
    for fn in FILES:
        url = f"{BASE_URL}/{fn}"
        dst = OUT_DIR / fn
        if dst.exists() and dst.stat().st_size > 1000:
            print(f"[SKIP] Already exists: {dst} ({dst.stat().st_size / 1024:.1f} KB)")
            continue
        print(f"Downloading {url} -> {dst} ...")
        urllib.request.urlretrieve(url, dst)
        print(f"[OK] Saved {dst.name} ({dst.stat().st_size / 1024:.1f} KB)")


if __name__ == "__main__":
    main()
