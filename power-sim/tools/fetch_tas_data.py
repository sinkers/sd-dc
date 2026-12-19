#!/usr/bin/env python3
"""Fetch and rebuild the Tasmanian (NEM region TAS1) price and frequency dataset.

Standard library only. Every output is rebuilt from public AEMO files.

Usage
-----
    python3 power-sim/tools/fetch_tas_data.py --raw-dir /tmp/tasdata/raw
    python3 power-sim/tools/fetch_tas_data.py --raw-dir /tmp/tasdata/raw \\
        --start 2025-12-01 --end 2026-12-19

    --raw-dir   Where raw AEMO downloads are cached (about 1.3 GB). Keep it
                outside the repository. Files already present are reused,
                except the price file for the current month, which is
                downloaded again.
    --start     First day (AEST) to include. Default 2025-12-01.
    --end       Exclusive end day (AEST). Default: today in AEST, so the
                dataset ends at 00:00 AEST today.
    --out-dir   Output directory. Default: power-sim/model/dtpower/data/tas
                next to this script.
    --offline   Use only files already in --raw-dir; do not download.
    --reuse-parse  Reuse the parsed 4-second TAS1 series cached in
                --raw-dir/derived by an earlier run (skips the slow parse).

Time base
---------
All timestamps are NEM market time: AEST, UTC+10, no daylight saving. AEMO
publishes every timestamp below in this time base.

Sources
-------
1. Spot price and demand: AEMO aggregated price and demand files, one per
   month, https://aemo.com.au/aemo/data/nem/priceanddemand/
   PRICE_AND_DEMAND_YYYYMM_TAS1.csv. SETTLEMENTDATE is the end of the
   5-minute dispatch interval.
2. Frequency: table FPP.REGION_FREQ_MEASURE (Frequency Performance Payments),
   4-second regional frequency deviation from 50 Hz, REGIONID = TAS1.
   - NEMweb /Reports/ARCHIVE/FPPRUN/PUBLIC_FPP_RUN_YYYYMMDD.zip: one file per
     day, holding the 288 five-minute FPP run files (about 13 months kept).
   - NEMweb /Reports/CURRENT/FPPRUN/: the 5-minute run files of the last two
     days, for days not yet in the archive.
   - MMSDM monthly archive, table FPP_REGION_FREQ_MEASURE: for days before
     the first day the NEMweb archive holds.
3. Market price cap: MMSDM table MARKET_PRICE_THRESHOLDS (VOLL column).

Outputs (in --out-dir)
----------------------
    price_5min.csv.gz     interval_end_aest, rrp, demand_mw
    freq_1min.csv.gz      minute_start_aest, f_min_hz, f_max_hz, f_mean_hz,
                          n_good, n_not_good
    freq_events/          the 20 largest excursions, 4-second samples from
                          10 min before to 10 min after; index.csv lists them
    provenance.json       sources, coverage, gaps, resolution, statistics
"""

from __future__ import annotations

import argparse
import array
import bisect
import csv
import datetime as dt
import gzip
import io
import json
import math
import os
import re
import shutil
import sys
import time
import urllib.parse
import urllib.request
import zipfile
from collections import Counter, defaultdict

UA = "Mozilla/5.0"
REGION = "TAS1"
NEMWEB = "https://nemweb.com.au"
PRICE_URL = "https://aemo.com.au/aemo/data/nem/priceanddemand/PRICE_AND_DEMAND_{ym}_TAS1.csv"
ARCHIVE_FPPRUN = NEMWEB + "/Reports/ARCHIVE/FPPRUN/"
CURRENT_FPPRUN = NEMWEB + "/Reports/CURRENT/FPPRUN/"
MMSDM_DATA = NEMWEB + "/Data_Archive/Wholesale_Electricity/MMSDM/{y}/MMSDM_{y}_{m:02d}/MMSDM_Historical_Data_SQLLoader/DATA/"
FOS_URL = ("https://www.aemc.gov.au/australias-energy-market/market-legislation/"
           "electricity-guidelines-and-standards/frequency-0")

STEP_S = 4                      # FPP frequency sample period
NOM_HZ = 50.0
NOFB = 0.15                     # normal operating frequency band, +/- Hz
NOFEB = 0.25                    # normal operating frequency excursion band
N_EVENTS = 20
EVENT_PAD_S = 600               # 10 minutes either side
MERGE_GAP_S = 60                # runs outside the NOFB this close are one excursion
TS = "%Y-%m-%d %H:%M:%S"
AEMO_TS = "%Y/%m/%d %H:%M:%S"


# --------------------------------------------------------------------- fetch

def log(msg: str) -> None:
    print(msg, file=sys.stderr, flush=True)


def http_get(url: str, tries: int = 4) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    for k in range(tries):
        try:
            with urllib.request.urlopen(req, timeout=300) as r:
                return r.read()
        except Exception as e:  # noqa: BLE001 - retry any network failure
            if k == tries - 1:
                raise
            log(f"  retry {k + 1} {url}: {e}")
            time.sleep(2 * (k + 1))
    raise RuntimeError("unreachable")


def download(url: str, path: str, offline: bool, force: bool = False) -> str:
    if os.path.exists(path) and os.path.getsize(path) > 0 and not force:
        return path
    if offline:
        raise FileNotFoundError(f"offline and missing: {path}")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    log(f"  get {url}")
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    tmp = path + ".part"
    with urllib.request.urlopen(req, timeout=600) as r, open(tmp, "wb") as f:
        shutil.copyfileobj(r, f, 1 << 20)
    os.replace(tmp, path)
    return path


def listing(url: str, cache: str, offline: bool) -> list[str]:
    """File names in a NEMweb directory listing (cached as text)."""
    if not offline:
        os.makedirs(os.path.dirname(cache), exist_ok=True)
        with open(cache, "wb") as f:
            f.write(http_get(url))
    with open(cache, encoding="utf-8", errors="replace") as f:
        text = f.read()
    names = re.findall(r'HREF="[^"]*/([^"/]+)"', text, flags=re.I)
    return [urllib.parse.unquote(n) for n in names]


# --------------------------------------------------------------------- price

def months(start: dt.date, end_excl: dt.date) -> list[str]:
    """YYYYMM of every month holding an interval end in (start, end_excl]."""
    out, y, m = [], start.year, start.month
    last = end_excl if end_excl.day > 1 else end_excl - dt.timedelta(days=1)
    while (y, m) <= (last.year, last.month):
        out.append(f"{y}{m:02d}")
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    # the interval ending 00:00 on the 1st lives in the previous month's file
    return out


def fetch_prices(raw: str, start: dt.datetime, end: dt.datetime, offline: bool):
    rows: dict[dt.datetime, tuple[float, float]] = {}
    urls = []
    today_ym = (dt.datetime.now(dt.timezone.utc).replace(tzinfo=None) + dt.timedelta(hours=10)).strftime("%Y%m")
    for ym in months(start.date(), end.date()):
        url = PRICE_URL.format(ym=ym)
        urls.append(url)
        path = os.path.join(raw, "price", f"PRICE_AND_DEMAND_{ym}_TAS1.csv")
        download(url, path, offline, force=(ym >= today_ym and not offline))
        with open(path, newline="", encoding="utf-8-sig") as f:
            for r in csv.DictReader(f):
                if r.get("REGION") != REGION:
                    continue
                t = dt.datetime.strptime(r["SETTLEMENTDATE"], AEMO_TS)
                if start < t <= end:
                    rows[t] = (float(r["RRP"]), float(r["TOTALDEMAND"]))
    return dict(sorted(rows.items())), urls


# ----------------------------------------------------------------- frequency

class FreqStore:
    """4-second TAS1 samples on a fixed grid from start (inclusive) to end."""

    def __init__(self, start: dt.datetime, end: dt.datetime):
        self.start, self.end = start, end
        self.n = int((end - start).total_seconds()) // STEP_S
        nan = float("nan")
        self.dev = array.array("d", [nan]) * self.n
        self.fm = array.array("d", [nan]) * self.n
        self.q = array.array("b", [-9]) * self.n          # -9 = no row
        self.ver = array.array("l", [-1]) * self.n
        self.lc = array.array("q", [0]) * self.n
        self.unaligned = 0
        self.rows = 0
        self.dupes = 0

    def add(self, p: list[str], col: dict[str, int]) -> None:
        if p[col["REGIONID"]] != REGION:
            return
        t = dt.datetime.strptime(p[col["MEASUREMENT_DATETIME"]].strip('"'), AEMO_TS)
        off = (t - self.start).total_seconds()
        if off < 0 or t >= self.end:
            return
        i, rem = divmod(int(off), STEP_S)
        if rem:
            self.unaligned += 1
            return
        self.rows += 1
        ver = int(p[col["VERSIONNO"]])
        # LASTCHANGED is absent from files published before about February 2026
        lci = col.get("LASTCHANGED")
        lcs = p[lci].strip('"') if lci is not None and lci < len(p) else ""
        lc = int(dt.datetime.strptime(lcs, AEMO_TS).timestamp()) if lcs else 0
        if self.ver[i] >= 0:
            self.dupes += 1
            if (ver, lc) < (self.ver[i], self.lc[i]):
                return
        self.ver[i], self.lc[i] = ver, lc

        def num(name):
            v = p[col[name]] if col.get(name) is not None and col[name] < len(p) else ""
            return float(v) if v else float("nan")
        self.dev[i] = num("FREQ_DEVIATION_HZ")
        qi = col["HZ_QUALITY_FLAG"]
        self.q[i] = int(p[qi]) if qi < len(p) and p[qi] else -8
        self.fm[i] = num("FREQ_MEASURE_HZ")

    def feed_csv(self, stream) -> None:
        col = None
        for line in io.TextIOWrapper(stream, encoding="ascii", errors="replace"):
            if line.startswith("I,FPP,REGION_FREQ_MEASURE,"):
                hdr = line.rstrip("\r\n").split(",")
                col = {name: k for k, name in enumerate(hdr) if k >= 4}
            elif line.startswith("D,FPP,REGION_FREQ_MEASURE,") and ",TAS1," in line:
                self.add(line.rstrip("\r\n").split(","), col)

    def feed_zip(self, zf: zipfile.ZipFile) -> None:
        for name in zf.namelist():
            low = name.lower()
            if low.endswith(".zip"):
                with zipfile.ZipFile(io.BytesIO(zf.read(name))) as inner:
                    self.feed_zip(inner)
            elif low.endswith(".csv"):
                with zf.open(name) as s:
                    self.feed_csv(s)

    def time(self, i: int) -> dt.datetime:
        return self.start + dt.timedelta(seconds=i * STEP_S)

    def good(self, i: int) -> bool:
        return self.q[i] == 1 and not math.isnan(self.dev[i])


def fetch_frequency(raw: str, start: dt.datetime, end: dt.datetime, offline: bool):
    store = FreqStore(start, end)
    sources: dict[str, list[str]] = defaultdict(list)
    # FPP run files are named by interval end; the archive day D holds the
    # intervals ending D 00:05 .. D+1 00:00, i.e. samples D 00:00:04 .. D+1 00:00:00.
    need = []
    # The sample at exactly `start` sits in the previous day's file and is not fetched.
    d = start.date()
    while dt.datetime.combine(d, dt.time()) < end:
        need.append(d)
        d += dt.timedelta(days=1)

    arch = listing(ARCHIVE_FPPRUN, os.path.join(raw, "listings", "archive_fpprun.html"), offline)
    arch_days = {}
    for n in arch:
        m = re.fullmatch(r"PUBLIC_FPP_RUN_(\d{8})\.zip", n, flags=re.I)
        if m:
            arch_days[dt.datetime.strptime(m.group(1), "%Y%m%d").date()] = n
    first_arch = min(arch_days) if arch_days else None
    last_arch = max(arch_days) if arch_days else None

    cur_need, mmsdm_need = set(), set()
    for d in need:
        if d in arch_days:
            name = arch_days[d]
            url = ARCHIVE_FPPRUN + name
            path = download(url, os.path.join(raw, "fpprun_archive", name), offline)
            sources["nemweb_archive_fpprun"].append(url)
            with zipfile.ZipFile(path) as zf:
                store.feed_zip(zf)
        elif last_arch and d > last_arch:
            cur_need.add(d)
        else:
            mmsdm_need.add((d.year, d.month))

    if cur_need:
        cur = listing(CURRENT_FPPRUN, os.path.join(raw, "listings", "current_fpprun.html"), offline)
        for n in sorted(cur):
            m = re.fullmatch(r"PUBLIC_FPP_RUN_(\d{12})_\d+\.zip", n, flags=re.I)
            if not m:
                continue
            iend = dt.datetime.strptime(m.group(1), "%Y%m%d%H%M")
            if (iend - dt.timedelta(minutes=5)).date() not in cur_need:
                continue
            url = CURRENT_FPPRUN + n
            path = download(url, os.path.join(raw, "fpprun_current", n), offline)
            sources["nemweb_current_fpprun"].append(url)
            with zipfile.ZipFile(path) as zf:
                store.feed_zip(zf)

    for (y, m) in sorted(mmsdm_need):
        base = MMSDM_DATA.format(y=y, m=m)
        names = listing(base, os.path.join(raw, "listings", f"mmsdm_{y}{m:02d}.html"), offline)
        hits = sorted(n for n in names if re.search(r"#FPP_REGION_FREQ_MEASURE#FILE\d+#", n))
        if not hits:
            log(f"  no MMSDM FPP_REGION_FREQ_MEASURE file for {y}-{m:02d}")
        for n in hits:
            url = base + urllib.parse.quote(n)
            path = download(url, os.path.join(raw, "mmsdm", n), offline)
            sources["mmsdm_fpp_region_freq_measure"].append(url)
            with zipfile.ZipFile(path) as zf:
                store.feed_zip(zf)

    meta = {"first_archive_day": str(first_arch), "last_archive_day": str(last_arch),
            "current_days": sorted(str(d) for d in cur_need),
            "mmsdm_months": [f"{y}-{m:02d}" for (y, m) in sorted(mmsdm_need)]}
    return store, dict(sources), meta


def fetch_price_cap(raw: str, end: dt.datetime, offline: bool):
    """MARKET_PRICE_THRESHOLDS rows from the newest MMSDM month available."""
    y, m = end.year, end.month
    for _ in range(4):
        base = MMSDM_DATA.format(y=y, m=m)
        try:
            names = listing(base, os.path.join(raw, "listings", f"mmsdm_{y}{m:02d}.html"), offline)
        except Exception:  # noqa: BLE001 - month not published yet
            names = []
        hits = [n for n in names if "#MARKET_PRICE_THRESHOLDS#" in n]
        if hits:
            url = base + urllib.parse.quote(hits[0])
            path = download(url, os.path.join(raw, "mpt", hits[0]), offline)
            out = []
            with zipfile.ZipFile(path) as zf:
                for name in zf.namelist():
                    for line in io.TextIOWrapper(zf.open(name), encoding="ascii"):
                        if line.startswith("D,MARKET_CONFIG,MARKET_PRICE_THRESHOLDS"):
                            p = next(csv.reader([line]))
                            out.append((dt.datetime.strptime(p[4], AEMO_TS), int(p[5]),
                                        float(p[6]), float(p[7])))
            # latest version per effective date
            best = {}
            for eff, ver, voll, floor in out:
                if eff not in best or ver > best[eff][0]:
                    best[eff] = (ver, voll, floor)
            return sorted((eff, v[1], v[2]) for eff, v in best.items()), url
        y, m = (y - 1, 12) if m == 1 else (y, m - 1)
    raise RuntimeError("MARKET_PRICE_THRESHOLDS not found in recent MMSDM months")


# ----------------------------------------------------------------- analysis

def pct(sorted_vals: list[float], p: float) -> float:
    """Percentile with linear interpolation (equal-duration samples)."""
    if not sorted_vals:
        return float("nan")
    k = (len(sorted_vals) - 1) * p / 100.0
    lo, hi = math.floor(k), math.ceil(k)
    return sorted_vals[lo] + (sorted_vals[hi] - sorted_vals[lo]) * (k - lo)


def price_stats(prices, caps):
    ts = list(prices)
    rrp = [prices[t][0] for t in ts]
    dem = [prices[t][1] for t in ts]
    s = sorted(rrp)
    cap_eff = [c[0] for c in caps]

    def cap_at(t):
        i = bisect.bisect_left(cap_eff, t) - 1     # effective from 00:00 → intervals ending after it
        return caps[max(i, 0)][1]

    at_cap = [t for t, v in zip(ts, rrp) if v >= cap_at(t) - 1e-6]
    floor = caps[-1][2]
    monthly = defaultdict(list)
    monthly_dem = defaultdict(list)
    for t, v, d in zip(ts, rrp, dem):
        key = (t - dt.timedelta(minutes=5)).strftime("%Y-%m")   # month of interval start
        monthly[key].append(v)
        monthly_dem[key].append(d)
    exp = len(ts)
    return {
        "intervals": exp,
        "mean_rrp": sum(rrp) / exp,
        "demand_weighted_mean_rrp": sum(a * b for a, b in zip(rrp, dem)) / sum(dem),
        "min_rrp": s[0], "max_rrp": s[-1],
        "max_rrp_interval_end": str(ts[rrp.index(s[-1])]),
        "percentiles": {f"p{p}": pct(s, p) for p in (1, 5, 10, 25, 50, 75, 90, 95, 99, 99.9)},
        "intervals_gt_300": sum(v > 300 for v in rrp),
        "intervals_gt_1000": sum(v > 1000 for v in rrp),
        "intervals_gt_5000": sum(v > 5000 for v in rrp),
        "intervals_at_cap": len(at_cap),
        "intervals_at_cap_list": [str(t) for t in at_cap],
        "intervals_lt_0": sum(v < 0 for v in rrp),
        "intervals_le_0": sum(v <= 0 for v in rrp),
        "intervals_at_floor": sum(v <= floor + 1e-6 for v in rrp),
        "mean_demand_mw": sum(dem) / exp,
        "min_demand_mw": min(dem), "max_demand_mw": max(dem),
        "monthly": {k: {"intervals": len(v), "mean_rrp": sum(v) / len(v),
                        "max_rrp": max(v), "min_rrp": min(v),
                        "intervals_lt_0": sum(x < 0 for x in v),
                        "intervals_gt_300": sum(x > 300 for x in v),
                        "mean_demand_mw": sum(monthly_dem[k]) / len(v)}
                    for k, v in sorted(monthly.items())},
        "market_price_cap": [{"effective_from": str(e), "mpc": v, "floor": f} for e, v, f in caps
                             if e >= dt.datetime(2024, 7, 1)],
    }


def price_gaps(prices, start, end):
    gaps = []
    t = start + dt.timedelta(minutes=5)
    missing_start = None
    while t <= end:
        if t not in prices:
            missing_start = missing_start or t
        elif missing_start:
            gaps.append([str(missing_start), str(t - dt.timedelta(minutes=5))])
            missing_start = None
        t += dt.timedelta(minutes=5)
    if missing_start:
        gaps.append([str(missing_start), str(end)])
    return gaps


def freq_gaps(store: FreqStore):
    """Runs of samples without a good-quality value, longer than 1 minute."""
    gaps, i, n = [], 0, store.n
    while i < n:
        if store.good(i):
            i += 1
            continue
        j = i
        while j < n and not store.good(j):
            j += 1
        if (j - i) * STEP_S > 60:
            kinds = Counter(store.q[k] for k in range(i, j))
            gaps.append({"from": store.time(i).strftime(TS), "to": store.time(j - 1).strftime(TS),
                         "samples": j - i, "flags": {str(k): v for k, v in kinds.items()}})
        i = j
    return gaps


def write_freq_1min(store: FreqStore, path: str):
    per_min = 60 // STEP_S
    nmin = store.n // per_min
    with gzip.open(path, "wt", newline="", compresslevel=9) as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(["minute_start_aest", "f_min_hz", "f_max_hz", "f_mean_hz", "n_good", "n_not_good"])
        for mi in range(nmin):
            vals = []
            for i in range(mi * per_min, (mi + 1) * per_min):
                if store.good(i):
                    vals.append(store.dev[i])
            t = store.time(mi * per_min).strftime("%Y-%m-%d %H:%M")
            if vals:
                w.writerow([t, f"{NOM_HZ + min(vals):.3f}", f"{NOM_HZ + max(vals):.3f}",
                            f"{NOM_HZ + sum(vals) / len(vals):.4f}", len(vals), per_min - len(vals)])
            else:
                w.writerow([t, "", "", "", 0, per_min])


def find_excursions(store: FreqStore):
    """Excursions outside the NOFB (|f-50| > 0.15 Hz) from good samples only."""
    runs = []
    i, n = 0, store.n
    while i < n:
        if store.good(i) and abs(store.dev[i]) > NOFB + 1e-9:
            j = i
            while j < n and store.good(j) and abs(store.dev[j]) > NOFB + 1e-9:
                j += 1
            runs.append([i, j - 1])
            i = j
        else:
            i += 1
    merged = []
    for r in runs:
        if merged and (r[0] - merged[-1][1]) * STEP_S <= MERGE_GAP_S:
            merged[-1][1] = r[1]
        else:
            merged.append(list(r))
    out = []
    for a, b in merged:
        idx = [k for k in range(a, b + 1) if store.good(k)]
        outside = [k for k in idx if abs(store.dev[k]) > NOFB + 1e-9]
        pk = max(idx, key=lambda k: abs(store.dev[k]))
        out.append({"first": a, "last": b, "peak_i": pk, "peak_dev": store.dev[pk],
                    "outside_s": len(outside) * STEP_S,
                    "outside_nofeb_s": sum(abs(store.dev[k]) > NOFEB + 1e-9 for k in idx) * STEP_S,
                    "span_s": (b - a + 1) * STEP_S,
                    "outside_samples": len(outside)})
    return out


def write_events(store: FreqStore, excursions, ev_dir: str):
    if os.path.isdir(ev_dir):
        shutil.rmtree(ev_dir)
    os.makedirs(ev_dir)
    pad = EVENT_PAD_S // STEP_S
    ranked = sorted(excursions, key=lambda e: (-abs(e["peak_dev"]), -e["outside_s"]))
    chosen, windows = [], []
    for e in ranked:
        lo, hi = e["first"] - pad, e["last"] + pad
        if any(not (hi < a or lo > b) for a, b in windows):
            continue                      # already inside a chosen event's window
        windows.append((lo, hi))
        chosen.append(e)
        if len(chosen) == N_EVENTS:
            break
    index = []
    for rank, e in enumerate(chosen, 1):
        lo, hi = max(0, e["first"] - pad), min(store.n - 1, e["last"] + pad)
        t_peak = store.time(e["peak_i"])
        name = f"event_{rank:02d}_{t_peak.strftime('%Y%m%dT%H%M%S')}.csv"
        with open(os.path.join(ev_dir, name), "w", newline="") as f:
            w = csv.writer(f, lineterminator="\n")
            w.writerow(["measurement_aest", "f_hz", "freq_deviation_hz", "hz_quality_flag",
                        "freq_measure_hz"])
            for k in range(lo, hi + 1):
                g = store.good(k)
                w.writerow([store.time(k).strftime(TS),
                            f"{NOM_HZ + store.dev[k]:.3f}" if g else "",
                            f"{store.dev[k]:.3f}" if g else "",   # bad-quality rows carry 0.000
                            store.q[k] if store.q[k] != -9 else "",
                            f"{store.fm[k]:.6f}" if not math.isnan(store.fm[k]) else ""])
        # neighbours of the peak: a lone sample with good neighbours near 50 Hz is a likely SCADA spike
        nb = [store.dev[k] for k in (e["peak_i"] - 1, e["peak_i"] + 1)
              if 0 <= k < store.n and store.good(k)]
        # A peak with no other good sample outside the NOFB within 12 s either side
        # is flagged: it may be a single-sample SCADA artefact or a very fast event.
        near = [k for k in range(e["peak_i"] - 3, e["peak_i"] + 4)
                if k != e["peak_i"] and 0 <= k < store.n and store.good(k)
                and abs(store.dev[k]) > NOFB + 1e-9]
        bad_in = sum(1 for k in range(lo, hi + 1) if store.q[k] != 1)
        index.append({
            "peak_isolated": int(not near),
            "not_good_samples_in_window": bad_in,
            "rank": rank, "file": name,
            "peak_aest": t_peak.strftime(TS),
            "peak_f_hz": round(NOM_HZ + e["peak_dev"], 3),
            "peak_deviation_hz": round(e["peak_dev"], 3),
            "direction": "under" if e["peak_dev"] < 0 else "over",
            "first_outside_nofb_aest": store.time(e["first"]).strftime(TS),
            "last_outside_nofb_aest": store.time(e["last"]).strftime(TS),
            "time_outside_nofb_s": e["outside_s"],
            "time_outside_nofeb_s": e["outside_nofeb_s"],
            "samples_outside_nofb": e["outside_samples"],
            "neighbour_deviation_hz": [round(x, 3) for x in nb],
        })
    with open(os.path.join(ev_dir, "index.csv"), "w", newline="") as f:
        cols = ["rank", "file", "peak_aest", "peak_f_hz", "peak_deviation_hz", "direction",
                "first_outside_nofb_aest", "last_outside_nofb_aest", "time_outside_nofb_s",
                "time_outside_nofeb_s", "samples_outside_nofb", "peak_isolated",
                "not_good_samples_in_window"]
        w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore", lineterminator="\n")
        w.writeheader()
        w.writerows(index)
    return index


def freq_stats(store: FreqStore, excursions):
    good = [store.dev[i] for i in range(store.n) if store.good(i)]
    ng = len(good)
    s = sorted(good)
    mean = sum(good) / ng
    sd = math.sqrt(sum((x - mean) ** 2 for x in good) / ng)
    flags = Counter(store.q)
    monthly = defaultdict(lambda: [0, 0, 0])
    for i in range(store.n):
        if store.good(i):
            k = store.time(i).strftime("%Y-%m")
            monthly[k][0] += 1
            monthly[k][1] += abs(store.dev[i]) > NOFB + 1e-9
            monthly[k][2] += abs(store.dev[i]) > NOFEB + 1e-9
    # NOFB 30-day rule: worst rolling 30-day share outside the NOFB, daily steps
    day_n = defaultdict(lambda: [0, 0])
    for i in range(store.n):
        if store.good(i):
            d = store.time(i).date()
            day_n[d][0] += 1
            day_n[d][1] += abs(store.dev[i]) > NOFB + 1e-9
    days = sorted(day_n)
    worst30 = (0.0, None)
    for j in range(29, len(days)):
        win = days[j - 29:j + 1]
        tot = sum(day_n[d][0] for d in win)
        out = sum(day_n[d][1] for d in win)
        if tot and out / tot > worst30[0]:
            worst30 = (out / tot, f"{win[0]}..{win[-1]}")
    longest = max(excursions, key=lambda e: e["outside_s"]) if excursions else None
    def band(lo, hi):
        return sum(1 for x in good if not (lo - 1e-9 <= NOM_HZ + x <= hi + 1e-9))
    return {
        "samples_expected": store.n,
        "samples_good": ng,
        "flag_counts": {{-9: "no_row", 0: "bad", 1: "good", 2: "suspect", -1: "late_not_used",
                         -8: "blank"}.get(k, str(k)): v for k, v in sorted(flags.items())},
        "duplicate_rows_resolved": store.dupes,
        "unaligned_rows_dropped": store.unaligned,
        "mean_hz": NOM_HZ + mean, "std_hz": sd,
        "min_hz": NOM_HZ + s[0], "max_hz": NOM_HZ + s[-1],
        "min_at": store.time(next(i for i in range(store.n) if store.good(i) and store.dev[i] == s[0])).strftime(TS),
        "max_at": store.time(next(i for i in range(store.n) if store.good(i) and store.dev[i] == s[-1])).strftime(TS),
        "percentiles_hz": {f"p{p}": NOM_HZ + pct(s, p) for p in (0.01, 0.1, 1, 5, 50, 95, 99, 99.9, 99.99)},
        "share_outside_pfcb_49.985_50.015": band(49.985, 50.015) / ng,
        "share_outside_nofb_49.85_50.15": band(49.85, 50.15) / ng,
        "share_outside_nofeb_49.75_50.25": band(49.75, 50.25) / ng,
        "share_outside_49.5_50.5": band(49.5, 50.5) / ng,
        "share_outside_49.0_51.0": band(49.0, 51.0) / ng,
        "samples_outside_nofb": band(49.85, 50.15),
        "samples_outside_nofeb": band(49.75, 50.25),
        "samples_outside_49.5_50.5": band(49.5, 50.5),
        "samples_outside_49.0_51.0": band(49.0, 51.0),
        "samples_outside_48.0_52.0": band(48.0, 52.0),
        "hours_outside_nofb": band(49.85, 50.15) * STEP_S / 3600,
        "under_nofb_samples": sum(1 for x in good if x < -NOFB - 1e-9),
        "over_nofb_samples": sum(1 for x in good if x > NOFB + 1e-9),
        "worst_rolling_30day_share_outside_nofb": {"share": worst30[0], "window": worst30[1]},
        "excursions_outside_nofb": len(excursions),
        "excursions_longer_than_5min": sum(e["span_s"] > 300 for e in excursions),
        "longest_excursion": None if not longest else {
            "first": store.time(longest["first"]).strftime(TS),
            "last": store.time(longest["last"]).strftime(TS),
            "outside_s": longest["outside_s"], "peak_hz": NOM_HZ + longest["peak_dev"]},
        "monthly": {k: {"samples_good": v[0], "share_outside_nofb": v[1] / v[0],
                        "share_outside_nofeb": v[2] / v[0]} for k, v in sorted(monthly.items())},
    }


# ---------------------------------------------------------------------- main

def main(argv=None) -> int:
    here = os.path.dirname(os.path.abspath(__file__))
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--raw-dir", required=True)
    ap.add_argument("--start", default="2025-12-01")
    ap.add_argument("--end", default=None)
    ap.add_argument("--out-dir", default=os.path.join(here, "..", "model", "dtpower", "data", "tas"))
    ap.add_argument("--offline", action="store_true")
    ap.add_argument("--reuse-parse", action="store_true",
                    help="reuse the parsed 4-second series cached in RAW_DIR/derived")
    a = ap.parse_args(argv)

    start = dt.datetime.strptime(a.start, "%Y-%m-%d")
    if a.end:
        end = dt.datetime.strptime(a.end, "%Y-%m-%d")
    else:
        now_aest = dt.datetime.now(dt.timezone.utc).replace(tzinfo=None) + dt.timedelta(hours=10)
        end = dt.datetime.combine(now_aest.date(), dt.time())
    raw, out = os.path.abspath(a.raw_dir), os.path.abspath(a.out_dir)
    os.makedirs(out, exist_ok=True)
    fetched = dt.datetime.now(dt.timezone.utc).replace(tzinfo=None).replace(microsecond=0).isoformat() + "Z"

    log("price")
    prices, price_urls = fetch_prices(raw, start, end, a.offline)
    with gzip.open(os.path.join(out, "price_5min.csv.gz"), "wt", newline="", compresslevel=9) as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(["interval_end_aest", "rrp", "demand_mw"])
        for t, (rrp, dem) in prices.items():
            w.writerow([t.strftime("%Y-%m-%d %H:%M"), f"{rrp:g}", f"{dem:g}"])
    caps, cap_url = fetch_price_cap(raw, end, a.offline)

    log("frequency")
    cache = os.path.join(raw, "derived", f"tas1_4s_{start:%Y%m%d}_{end:%Y%m%d}")
    if a.reuse_parse and os.path.exists(cache + ".json"):
        store = FreqStore(start, end)
        for name, arr in (("dev", store.dev), ("fm", store.fm), ("q", store.q)):
            with open(f"{cache}.{name}", "rb") as f:
                del arr[:]
                arr.fromfile(f, store.n)
        with open(cache + ".json") as f:
            c = json.load(f)
        fsources, fmeta, store.dupes = c["sources"], c["meta"], c["dupes"]
    else:
        store, fsources, fmeta = fetch_frequency(raw, start, end, a.offline)
        os.makedirs(os.path.dirname(cache), exist_ok=True)
        for name, arr in (("dev", store.dev), ("fm", store.fm), ("q", store.q)):
            with open(f"{cache}.{name}", "wb") as f:
                arr.tofile(f)
        with open(cache + ".json", "w") as f:
            json.dump({"sources": fsources, "meta": fmeta, "dupes": store.dupes}, f)
    write_freq_1min(store, os.path.join(out, "freq_1min.csv.gz"))
    exc = find_excursions(store)
    events = write_events(store, exc, os.path.join(out, "freq_events"))

    log("statistics")
    good_idx = [i for i in range(store.n) if store.good(i)]
    prov = {
        "dataset": "NEM region TAS1 spot price and system frequency",
        "fetched_utc": fetched,
        "fetch_script": "power-sim/tools/fetch_tas_data.py",
        "time_base": "NEM market time, AEST (UTC+10), no daylight saving, for every timestamp",
        "period": {"start_aest": start.strftime(TS), "end_aest": end.strftime(TS),
                   "note": "price: intervals ending in (start, end]; frequency: samples in [start, end)"},
        "price": {
            "file": "price_5min.csv.gz",
            "columns": {"interval_end_aest": "end of 5-minute dispatch interval (AEMO SETTLEMENTDATE)",
                        "rrp": "regional reference price, AUD/MWh", "demand_mw": "TOTALDEMAND, MW"},
            "resolution": "5 minutes",
            "source": "AEMO aggregated price and demand data, monthly CSV",
            "source_urls": price_urls,
            "first_interval_end": str(next(iter(prices))), "last_interval_end": str(list(prices)[-1]),
            "intervals": len(prices),
            "intervals_expected": int((end - start).total_seconds() // 300),
            "gaps": price_gaps(prices, start, end),
            "market_price_threshold_source": cap_url,
        },
        "frequency": {
            "files": ["freq_1min.csv.gz", "freq_events/"],
            "source_table": "FPP.REGION_FREQ_MEASURE (MMS Data Model, Frequency Performance Payments)",
            "source_definition": ("FREQ_DEVIATION_HZ: 4 second frequency deviation in Hz for that region; "
                                  "HZ_QUALITY_FLAG: 0 bad, 1 good, 2 suspect, -1 not used in FPP calculation; "
                                  "FREQ_MEASURE_HZ: calculated 4 second Frequency Measure (MMS Data Model "
                                  "report, table FPP_REGION_FREQ_MEASURE)"),
            "sign_convention": ("f_hz = 50 + FREQ_DEVIATION_HZ. Inferred, not stated in the data model: "
                                "FREQ_MEASURE_HZ carries the opposite sign (raise requirement)."),
            "region": REGION,
            "resolution": "4 seconds, values quantised to 0.001 Hz; SCADA samples, not averages",
            "sources": fsources,
            "source_routing": fmeta,
            "first_good_sample": store.time(good_idx[0]).strftime(TS),
            "last_good_sample": store.time(good_idx[-1]).strftime(TS),
            "samples_expected": store.n,
            "samples_good": len(good_idx),
            "gaps_over_1min": freq_gaps(store),
            "quality_rule": ("Only samples with HZ_QUALITY_FLAG == 1 (good) are used in freq_1min statistics, "
                             "excursions, events and all frequency statistics. In this period the source holds "
                             "only flags 1 and 0 (no 2 = suspect, no -1). Flag-0 rows carry FREQ_DEVIATION_HZ = "
                             "0.000, a placeholder, and are excluded; they are counted in n_not_good together "
                             "with missing rows. Flag-0 samples cluster at the onset of fast transients, so "
                             "good-only extremes understate true nadirs and peaks."),
            "freq_1min": "minute_start_aest = minute holding samples hh:mm:00..hh:mm:56; statistics use good-quality samples only",
            "events": {"rule": ("excursions = runs of good samples with |f-50| > 0.15 Hz, runs within 60 s merged; "
                                "ranked by peak |f-50| then by time outside 49.85-50.15 Hz; an excursion inside the "
                                "+/-10 min window of a higher-ranked one is not listed separately"),
                       "window": "10 minutes before the first and after the last sample outside the NOFB",
                       "list": events},
        },
        "standards": {
            "frequency_operating_standard": "AEMC Reliability Panel, Frequency operating standard, effective 9 October 2023",
            "url": FOS_URL,
        },
        "statistics": {"price": price_stats(prices, caps), "frequency": freq_stats(store, exc)},
    }
    with open(os.path.join(out, "provenance.json"), "w") as f:
        json.dump(prov, f, indent=1, default=str)
        f.write("\n")
    log(f"done: {len(prices)} price intervals, {len(good_idx)} good frequency samples, "
        f"{len(exc)} excursions outside the NOFB")
    return 0


if __name__ == "__main__":
    sys.exit(main())
