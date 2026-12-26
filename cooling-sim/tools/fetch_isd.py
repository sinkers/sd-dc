"""Fetch hourly weather from NOAA ISD-Lite and write dtcool climate files.

    python3 tools/fetch_isd.py                 # every station in climates/stations.json
    python3 tools/fetch_isd.py singapore perth # some of them
    python3 tools/fetch_isd.py --dir <folder>  # another stations.json and output folder (e.g. a private one)

For each station: download the ISD-Lite files covering its local years (UTC
files either side, so a local year is whole), parse dry bulb, dew point and
sea-level pressure, put them on an hourly UTC grid, fill gaps by linear
interpolation, derive relative humidity and wet bulb (station pressure from
the elevation, standard atmosphere), and write climates/<id>.csv.gz with
time_utc, t_db_c, t_wb_c, rh plus climates/<id>.json (metadata, gaps filled,
longest gap). Downloads are cached in climates/.cache (not committed).

ISD-Lite: https://www.ncei.noaa.gov/pub/data/noaa/isd-lite/, mirrored on the NOAA open data
bucket noaa-isd-pds (fields: year month
day hour, air temperature, dew point and sea-level pressure in tenths, -9999 =
missing). NOAA ISD is a US Government work in the public domain.
"""

from __future__ import annotations

import gzip
import json
import sys
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT / "model"))
from dtcool import psychro  # noqa: E402

CLIM = ROOT / "climates"
CACHE = CLIM / ".cache"
BASE = "https://noaa-isd-pds.s3.amazonaws.com/isd-lite/data"   # NOAA open data mirror of isd-lite/
HISTORY = "https://www.ncei.noaa.gov/pub/data/noaa/isd-history.csv"
MAX_GAP_H = 6          # gaps up to this are ordinary; longer ones are counted and listed


def fetch(url: str, dest: Path) -> Path | None:
    if dest.exists():
        return dest
    dest.parent.mkdir(parents=True, exist_ok=True)
    try:
        with urllib.request.urlopen(url, timeout=60) as r:
            body = r.read()
        if url.endswith(".gz") and body[:2] != b"\x1f\x8b":
            raise ValueError("not a gzip file")
        dest.write_bytes(body)
    except Exception as e:  # a year the station has no file for
        print(f"  {url}: {e}", file=sys.stderr)
        return None
    return dest


def station_meta(usaf: str, wban: str) -> dict:
    p = fetch(HISTORY, CACHE / "isd-history.csv")
    import csv
    with open(p, newline="") as fh:
        for r in csv.DictReader(fh):
            if r["USAF"] == usaf and r["WBAN"] == wban:
                return {"name": r["STATION NAME"], "country": r["CTRY"], "lat": float(r["LAT"]),
                        "lon": float(r["LON"]), "elevation_m": float(r["ELEV(M)"])}
    raise LookupError(f"station {usaf}-{wban} not in isd-history")


def read_isd(path: Path) -> dict:
    out = {}
    with gzip.open(path, "rt") as fh:
        for line in fh:
            f = line.split()
            if len(f) < 5:
                continue
            t = datetime(int(f[0]), int(f[1]), int(f[2]), int(f[3]), tzinfo=timezone.utc)
            db, dp = int(f[4]), int(f[5])
            if db == -9999 or dp == -9999:
                continue
            out[t] = (db / 10.0, dp / 10.0)
    return out


def build(st: dict, years: list[int]) -> tuple[list, dict]:
    off = timedelta(hours=st["tz_offset_h"])
    start = datetime(years[0], 1, 1, tzinfo=timezone.utc) - off
    end = datetime(years[-1] + 1, 1, 1, tzinfo=timezone.utc) - off
    # observations are on the UTC hour: a half-hour zone starts at the first whole UTC hour of its year
    up = lambda t: t if t.minute == 0 else t.replace(minute=0) + timedelta(hours=1)  # noqa: E731
    start, end = up(start), up(end)
    obs = {}
    for y in range(years[0] - 1, years[-1] + 2):
        p = fetch(f"{BASE}/{y}/{st['usaf']}-{st['wban']}-{y}.gz", CACHE / f"{st['usaf']}-{st['wban']}-{y}.gz")
        if p:
            obs.update(read_isd(p))
    hours = []
    t = start
    while t < end:
        hours.append(t)
        t += timedelta(hours=1)
    have = [h in obs for h in hours]
    if not any(have):
        raise ValueError(f"{st['id']}: no observations")
    db = [obs[h][0] if h in obs else None for h in hours]
    dp = [obs[h][1] if h in obs else None for h in hours]
    filled, gaps = 0, []
    i, n = 0, len(hours)
    while i < n:
        if db[i] is not None:
            i += 1
            continue
        j = i
        while j < n and db[j] is None:
            j += 1
        a = i - 1 if i > 0 else None
        b = j if j < n else None
        for k in range(i, j):
            for s in (db, dp):
                if a is None:
                    s[k] = s[b]
                elif b is None:
                    s[k] = s[a]
                else:
                    w = (k - a) / (b - a)
                    s[k] = s[a] + w * (s[b] - s[a])
        filled += j - i
        if j - i > MAX_GAP_H:
            gaps.append({"from_utc": hours[i].isoformat(), "hours": j - i})
        i = j
    p_kpa = psychro.pressure_kpa(st["elevation_m"])
    rows = []
    for h, t_db, t_dp in zip(hours, db, dp):
        t_dp = min(t_dp, t_db)
        rh = min(1.0, psychro.p_ws(t_dp) / psychro.p_ws(t_db))
        t_db = round(t_db, 1)
        t_wb = min(round(psychro.wet_bulb(t_db, rh, p_kpa), 2), t_db)   # rounding must not lift wb over db
        rows.append((h.strftime("%Y-%m-%dT%H:%MZ"), t_db, t_wb, round(rh, 3)))
    meta = {"gaps_filled_h": filled, "observed_h": sum(have), "hours": n,
            "gaps_over_%dh" % MAX_GAP_H: gaps, "pressure_kpa": round(p_kpa, 3)}
    return rows, meta


def main(argv: list[str]) -> int:
    global CLIM
    if argv[:1] == ["--dir"]:
        CLIM, argv = Path(argv[1]).resolve(), argv[2:]
    cfg = json.loads((CLIM / "stations.json").read_text())
    years = cfg["years"]
    for st in cfg["stations"]:
        if argv and st["id"] not in argv:
            continue
        st = {**st, **station_meta(st["usaf"], st["wban"])}
        rows, m = build(st, years)
        with gzip.open(CLIM / f"{st['id']}.csv.gz", "wt", newline="") as fh:
            fh.write("time_utc,t_db_c,t_wb_c,rh\n")
            for r in rows:
                fh.write(",".join(str(x) for x in r) + "\n")
        meta = {"id": st["id"], "name": st["name"], "station": f"{st['usaf']}-{st['wban']} {st['name']}",
                "country": st["country"], "lat": st["lat"], "lon": st["lon"], "elevation_m": st["elevation_m"],
                "tz_offset_h": st["tz_offset_h"], "koppen": st["koppen"], "zone": st["zone"],
                "years": years, "source": "NOAA ISD-Lite hourly observations",
                "licence": "public domain (US Government work)", **m}
        (CLIM / f"{st['id']}.json").write_text(json.dumps(meta, indent=1) + "\n")
        print(f"{st['id']:10s} {len(rows):6d} h  filled {m['gaps_filled_h']:5d} h  long gaps "
              f"{len(m['gaps_over_%dh' % MAX_GAP_H])}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
