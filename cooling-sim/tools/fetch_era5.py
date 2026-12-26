"""Fetch hourly reanalysis weather (ERA5 via the Open-Meteo archive API) and write a dtcool climate file.

    python3 tools/fetch_era5.py --id <id> --lat <deg> --lon <deg> --start 2025-01-01 --end 2026-12-20 \
        [--name "..."] [--tz 10] [--elevation 4] [--dir <folder>]

Use it for periods a weather station's NOAA ISD-Lite record does not cover yet (the open-data mirror lags by
months). Writes <dir>/<id>.csv.gz (time_utc, t_db_c, t_wb_c, rh) and <id>.json in the same form as
tools/fetch_isd.py, so dtcool.climate.load_station reads it. Wet bulb is derived from dry bulb and relative
humidity with dtcool's psychrometrics at the station pressure, the same way as the ISD files.

Source: Open-Meteo Historical Weather API (https://open-meteo.com/en/docs/historical-weather-api), ERA5 and
ERA5-Land reanalysis (Copernicus Climate Change Service), CC BY 4.0. The last few days are filled by Open-Meteo
from forecast models until ERA5 catches up (about 5 days behind). Reanalysis is a gridded model of the weather,
not a station reading: compare it with the station where both exist before relying on extremes.
"""

from __future__ import annotations

import argparse
import gzip
import json
import sys
import urllib.parse
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT / "model"))
from dtcool import psychro  # noqa: E402

API = "https://archive-api.open-meteo.com/v1/archive"


def main() -> int:
    a = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    a.add_argument("--id", required=True)
    a.add_argument("--lat", type=float, required=True)
    a.add_argument("--lon", type=float, required=True)
    a.add_argument("--start", required=True, help="YYYY-MM-DD (UTC)")
    a.add_argument("--end", required=True, help="YYYY-MM-DD (UTC)")
    a.add_argument("--name", default=None)
    a.add_argument("--tz", type=float, default=0.0, help="local standard time offset from UTC, hours")
    a.add_argument("--elevation", type=float, default=None, help="m; default: the reanalysis cell's")
    a.add_argument("--koppen", default="")
    a.add_argument("--zone", default="")
    a.add_argument("--dir", default=str(ROOT / "climates"))
    o = a.parse_args()

    q = urllib.parse.urlencode({"latitude": o.lat, "longitude": o.lon, "start_date": o.start, "end_date": o.end,
                                "hourly": "temperature_2m,relative_humidity_2m", "timezone": "GMT"})
    with urllib.request.urlopen(f"{API}?{q}", timeout=180) as r:
        d = json.load(r)
    h = d["hourly"]
    elev = o.elevation if o.elevation is not None else float(d.get("elevation") or 0.0)
    p_kpa = psychro.pressure_kpa(elev)
    rows, filled, last = [], 0, None
    for t, tdb, rh in zip(h["time"], h["temperature_2m"], h["relative_humidity_2m"]):
        if tdb is None or rh is None:
            if last is None:
                continue
            tdb, rh = last
            filled += 1
        last = (tdb, rh)
        r = max(0.01, min(1.0, rh / 100))
        twb = min(round(psychro.wet_bulb(tdb, r, p_kpa), 2), tdb)
        rows.append(f"{t}Z,{tdb},{twb},{round(r, 3)}")
    out = Path(o.dir)
    out.mkdir(parents=True, exist_ok=True)
    with gzip.open(out / f"{o.id}.csv.gz", "wt") as fh:
        fh.write("time_utc,t_db_c,t_wb_c,rh\n" + "\n".join(rows) + "\n")
    meta = {"id": o.id, "name": o.name or o.id, "station": f"ERA5 cell {d['latitude']:.3f}, {d['longitude']:.3f}",
            "lat": d["latitude"], "lon": d["longitude"], "elevation_m": elev, "tz_offset_h": o.tz,
            "koppen": o.koppen, "zone": o.zone, "years": [int(o.start[:4]), int(o.end[:4])],
            "first_utc": rows[0].split(",")[0], "last_utc": rows[-1].split(",")[0],
            "source": "ERA5 reanalysis via the Open-Meteo Historical Weather API",
            "licence": "CC BY 4.0 (Copernicus Climate Change Service; Open-Meteo)",
            "gaps_filled_h": filled, "hours": len(rows), "pressure_kpa": round(p_kpa, 3)}
    (out / f"{o.id}.json").write_text(json.dumps(meta, indent=1) + "\n")
    print(f"{o.id}: {len(rows)} h  {meta['first_utc']} to {meta['last_utc']}  filled {filled} h")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
