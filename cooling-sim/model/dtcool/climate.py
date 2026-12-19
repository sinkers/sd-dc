"""Climate: hourly weather for one or more years, its metadata, design points from
the data, and a QA pass.

This is the interface real-data importers write to. An importer builds a
`Climate` (or writes a CSV `load()` reads) and fills `ClimateMeta`; the engine
never needs to know where the data came from.

`Climate`
    t_db, t_wb            hourly dry and wet bulb, C (always both; wet bulb is
                          derived from rh and pressure when a source gives rh)
    rh, pressure_kpa      optional hourly series, kept when the source has them
    time_utc              optional hourly timestamps (datetime, UTC). Without
                          them the series is taken as consecutive standard years
                          of 8,760 h starting 1 January 00:00 local.
    tz_offset_h           local standard time minus UTC, hours (months and days
                          are counted in local time)
    year_labels           one label per year segment ("2019", "synthetic", ...)
    meta                  `ClimateMeta`: source, licence, station or grid point,
                          lat/lon/elevation, years covered, gaps filled, notes

Multi-year: a series of N years (8,760 or 8,784 h each) splits with `years()`;
the engine runs each year and reports the spread (min / median / max).

`design_points()` computes 0.4 / 1 / 2 % dry bulb, the mean coincident wet bulb
at the 0.4 % dry bulb, 0.4 % wet bulb and the extremes from the data, and
`compare_design()` sets them against the design values a site file states.

`qa()` returns flags (code, severity, count, message): gaps, out-of-range values,
wet bulb above dry bulb, timestamp continuity, year length, and repeated-value
runs (an hourly series built from 3-hourly observations repeats each value in
aligned 3-hour blocks). Severity "error" stops a run; "warning" travels with
the result.

Loaders: `load()` reads CSV, gzipped or not (with or without a header; the plain
hour,dry bulb,wet bulb file is the minimal form); `synthclimate.generate()`
builds the reference sites' synthetic years. No network fetchers live here.
"""

from __future__ import annotations

import csv
import gzip
import math
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from statistics import median

from . import psychro

HOURS = 8760
LEAP_HOURS = 8784
MONTH_DAYS = [31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31]
MONTH_HOURS = [24 * d for d in MONTH_DAYS]

# Plausible bounds for screening, not physics limits.
DB_RANGE = (-60.0, 60.0)
WB_RANGE = (-60.0, 40.0)


@dataclass
class ClimateMeta:
    source: str = ""
    licence: str = ""
    station: str = ""            # station id or grid point name
    lat: float | None = None
    lon: float | None = None
    elevation_m: float | None = None
    years_covered: str = ""      # e.g. "2015-2024"
    gaps_filled: int = 0         # hours an importer filled, and how in notes
    notes: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {k: v for k, v in self.__dict__.items() if v not in (None, "", [], 0) or k == "gaps_filled"}


@dataclass
class Climate:
    t_db: list
    t_wb: list
    source: str = ""
    path: str = ""
    rh: list | None = None
    pressure_kpa: list | None = None
    time_utc: list | None = None
    tz_offset_h: float = 0.0
    year_labels: list[str] | None = None
    meta: ClimateMeta = field(default_factory=ClimateMeta)

    def __post_init__(self):
        if self.source and not self.meta.source:
            self.meta.source = self.source

    def __len__(self) -> int:
        return len(self.t_db)

    # ---- years

    def year_bounds(self) -> list[tuple[int, int]]:
        """(start, end) index of each year segment."""
        n = len(self)
        if self.time_utc:
            off = timedelta(hours=self.tz_offset_h)
            bounds, start = [], 0
            for i in range(1, n):
                if (self.time_utc[i] + off).year != (self.time_utc[i - 1] + off).year:
                    bounds.append((start, i))
                    start = i
            bounds.append((start, n))
            return bounds
        if n % HOURS == 0:
            return [(k, k + HOURS) for k in range(0, n, HOURS)]
        if n == LEAP_HOURS:
            return [(0, n)]
        raise ValueError(f"{self.path or 'climate'}: {n} hours is not whole years of 8,760 h; "
                         "give timestamps for leap years or partial years")

    def years(self) -> list["Climate"]:
        out = []
        for k, (a, b) in enumerate(self.year_bounds()):
            label = (self.year_labels[k] if self.year_labels and k < len(self.year_labels)
                     else (str((self.time_utc[a] + timedelta(hours=self.tz_offset_h)).year) if self.time_utc
                           else f"year {k + 1}"))
            out.append(Climate(self.t_db[a:b], self.t_wb[a:b], self.source, self.path,
                               self.rh[a:b] if self.rh else None,
                               self.pressure_kpa[a:b] if self.pressure_kpa else None,
                               self.time_utc[a:b] if self.time_utc else None, self.tz_offset_h, [label], self.meta))
        return out

    @property
    def label(self) -> str:
        return ", ".join(self.year_labels) if self.year_labels else "year 1"

    def local_index(self) -> list[tuple[int, int]]:
        """(month 0-11, day-of-year 0-365) of every hour, local time."""
        if self.time_utc:
            off = timedelta(hours=self.tz_offset_h)
            return [((t + off).month - 1, (t + off).timetuple().tm_yday - 1) for t in self.time_utc]
        out = []
        for a, b in self.year_bounds():
            days = list(MONTH_DAYS)
            if b - a == LEAP_HOURS:
                days[1] = 29
            for m, nd in enumerate(days):
                for _ in range(nd * 24):
                    out.append((m, (len(out) - a) // 24))
        return out


# ---- loading

def _col(header: list[str], *names: str) -> int | None:
    low = [h.strip().lower() for h in header]
    for n in names:
        if n in low:
            return low.index(n)
    return None


def _num(s: str):
    s = s.strip()
    if s == "" or s.lower() in ("nan", "na", "null"):
        return None
    return float(s)


def _time(s: str) -> datetime:
    t = datetime.fromisoformat(s.strip().replace("Z", "+00:00"))
    if t.tzinfo is None:
        t = t.replace(tzinfo=timezone.utc)
    return t.astimezone(timezone.utc)


def load(path, pressure_kpa: float | None = None, source: str = "", tz_offset_h: float = 0.0,
         meta: ClimateMeta | None = None) -> Climate:
    """Read a CSV climate file.

    Header columns are found by name: time_utc/timestamp/time (ISO 8601; naive
    times are UTC), t_db_c/db, t_wb_c/wb, rh (0-1), pressure_kpa, year. Without a
    header the columns are hour, dry bulb, wet bulb. Blank or NaN cells load as
    None and `qa()` flags them; a series with gaps does not run.
    """
    opener = gzip.open if str(path).endswith(".gz") else open
    with opener(path, "rt", newline="") as fh:
        rows = [r for r in csv.reader(fh) if r and any(c.strip() for c in r)]
    if not rows:
        raise ValueError(f"{path}: empty climate file")
    i_db, i_wb, i_rh, i_p, i_t, i_y = 1, 2, None, None, None, None
    try:
        float(rows[0][1])
    except (ValueError, IndexError):
        header, rows = rows[0], rows[1:]
        i_db = _col(header, "t_db_c", "t_db", "db", "dry_bulb")
        i_wb = _col(header, "t_wb_c", "t_wb", "wb", "wet_bulb")
        i_rh = _col(header, "rh", "relative_humidity")
        i_p = _col(header, "pressure_kpa")
        i_t = _col(header, "time_utc", "timestamp", "time")
        i_y = _col(header, "year")
        if i_db is None or (i_wb is None and i_rh is None):
            raise ValueError(f"{path}: header needs a dry bulb column and a wet bulb or rh column, got {header}")
    t_db, t_wb, rhs, ps, times, labels = [], [], [], [], [], []
    for r in rows:
        db = _num(r[i_db])
        rh = _num(r[i_rh]) if i_rh is not None else None
        p = _num(r[i_p]) if i_p is not None else pressure_kpa
        if i_wb is not None:
            wb = _num(r[i_wb])
        elif db is None or rh is None:
            wb = None
        else:
            if p is None:
                raise ValueError(f"{path}: relative humidity needs a pressure (site altitude) to give wet bulb")
            wb = psychro.wet_bulb(db, rh, p)
        t_db.append(db)
        t_wb.append(wb)
        rhs.append(rh)
        ps.append(p)
        if i_t is not None:
            times.append(_time(r[i_t]))
        if i_y is not None and (not labels or labels[-1] != r[i_y].strip()):
            labels.append(r[i_y].strip())
    m = meta or ClimateMeta(source=source)
    return Climate(t_db, t_wb, source=source or m.source, path=str(path),
                   rh=rhs if i_rh is not None else None,
                   pressure_kpa=ps if i_p is not None else None,
                   time_utc=times or None, tz_offset_h=tz_offset_h, year_labels=labels or None, meta=m)


def write(c: Climate, path) -> None:
    with open(path, "w") as fh:
        fh.write("hour,t_db_c,t_wb_c\n")
        for i, (db, wb) in enumerate(zip(c.t_db, c.t_wb), 1):
            fh.write(f"{i},{db},{wb}\n")


# ---- design points

def percentile_hour(values: list[float], fraction: float) -> float:
    """The value exceeded by `fraction` of the hours (0.004 = the 0.4 % hour)."""
    s = sorted(values, reverse=True)
    k = max(0, min(len(s) - 1, int(round(fraction * len(s))) - 1))
    return s[k]


def design_points(c: Climate) -> dict:
    """Design conditions from the data, per year where there are several (the
    median of the yearly values is reported, as ASHRAE does over its period)."""
    per = []
    for y in c.years() if len(c) > LEAP_HOURS else [c]:
        db, wb = y.t_db, y.t_wb
        d04 = percentile_hour(db, 0.004)
        hot = [w for d, w in zip(db, wb) if d >= d04]
        i_max = max(range(len(db)), key=lambda k: db[k])
        per.append({"db_0_4pct_c": d04, "db_1pct_c": percentile_hour(db, 0.01),
                    "db_2pct_c": percentile_hour(db, 0.02),
                    "mcwb_at_db_0_4pct_c": sum(hot) / len(hot),
                    "wb_0_4pct_c": percentile_hour(wb, 0.004),
                    "extreme_db_c": db[i_max], "wb_at_extreme_db_c": wb[i_max], "extreme_wb_c": max(wb)})
    out = {k: round(median(p[k] for p in per), 3) for k in per[0]}
    out["extreme_db_c"] = max(p["extreme_db_c"] for p in per)
    out["extreme_wb_c"] = max(p["extreme_wb_c"] for p in per)
    out["years"] = len(per)
    return out


def compare_design(c: Climate, design_db: float, design_wb: float, source: str = "") -> dict:
    dp = design_points(c)
    return {"stated": {"db_c": design_db, "wb_c": design_wb, "source": source},
            "from_data": dp,
            "db_minus_0_4pct_k": round(design_db - dp["db_0_4pct_c"], 3),
            "db_minus_extreme_k": round(design_db - dp["extreme_db_c"], 3),
            "wb_minus_mcwb_k": round(design_wb - dp["mcwb_at_db_0_4pct_c"], 3),
            "wb_minus_0_4pct_wb_k": round(design_wb - dp["wb_0_4pct_c"], 3),
            "hours_above_design_db": sum(1 for x in c.t_db if x is not None and x > design_db)}


# ---- QA

def _runs(db, wb) -> list[int]:
    runs, run = [], 1
    for i in range(1, len(db)):
        if db[i] == db[i - 1] and wb[i] == wb[i - 1]:
            run += 1
        else:
            runs.append(run)
            run = 1
    runs.append(run)
    return runs


def repeats(c: Climate) -> dict:
    db, wb = c.t_db, c.t_wb
    runs = _runs(db, wb)
    hist: dict[int, int] = {}
    for r in runs:
        if r > 1:
            hist[r] = hist.get(r, 0) + 1
    aligned = sum(1 for b in range(0, len(db) - 2, 3)
                  if db[b] == db[b + 1] == db[b + 2] and wb[b] == wb[b + 1] == wb[b + 2])
    db_aligned = sum(1 for b in range(0, len(db) - 2, 3) if db[b] == db[b + 1] == db[b + 2])
    k = runs.index(max(runs))
    return {"hours_equal_previous": sum(r - 1 for r in runs), "runs": sum(hist.values()),
            "run_length_counts": {str(k): v for k, v in sorted(hist.items())},
            "longest_run": max(runs), "longest_run_first_hour": sum(runs[:k]) + 1,
            "aligned_3h_identical": aligned, "aligned_3h_blocks": len(db) // 3,
            "db_hours_equal_previous": sum(1 for i in range(1, len(db)) if db[i] == db[i - 1]),
            "db_aligned_3h_identical": db_aligned}


def _flag(code, severity, count, message, hours=None) -> dict:
    f = {"code": code, "severity": severity, "count": count, "message": message}
    if hours:
        f["first_hours"] = hours[:10]
    return f


def qa(c: Climate) -> list[dict]:
    flags: list[dict] = []
    n = len(c)
    gaps = [i + 1 for i in range(n) if c.t_db[i] is None or c.t_wb[i] is None
            or (isinstance(c.t_db[i], float) and math.isnan(c.t_db[i]))]
    if gaps:
        flags.append(_flag("GAP", "error", len(gaps), f"{len(gaps)} hours have no dry or wet bulb; "
                           "an importer must fill them (and record it in meta.gaps_filled)", gaps))
    if c.time_utc:
        if len(c.time_utc) != n:
            flags.append(_flag("TIME_LENGTH", "error", abs(len(c.time_utc) - n), "timestamps and values differ in length"))
        steps = [i + 1 for i in range(1, len(c.time_utc)) if c.time_utc[i] - c.time_utc[i - 1] != timedelta(hours=1)]
        if steps:
            flags.append(_flag("TIME_STEP", "error", len(steps), "timestamps are not consecutive hours", steps))
    try:
        for a, b in c.year_bounds():
            if b - a not in (HOURS, LEAP_HOURS):
                flags.append(_flag("YEAR_LENGTH", "error", b - a, f"a year segment has {b - a} hours, not 8,760 or 8,784",
                                   [a + 1]))
    except ValueError as e:
        flags.append(_flag("YEAR_LENGTH", "error", n, str(e)))
    if gaps:
        return flags
    out = [i + 1 for i in range(n) if not (DB_RANGE[0] <= c.t_db[i] <= DB_RANGE[1]
                                           and WB_RANGE[0] <= c.t_wb[i] <= WB_RANGE[1])]
    if out:
        flags.append(_flag("OUT_OF_RANGE", "error", len(out),
                           f"values outside dry bulb {DB_RANGE} / wet bulb {WB_RANGE} C", out))
    inv = [i + 1 for i in range(n) if c.t_wb[i] > c.t_db[i] + 1e-9]
    if inv:
        flags.append(_flag("WB_GT_DB", "error", len(inv), f"{len(inv)} hours have wet bulb above dry bulb", inv))
    rp = repeats(c)
    if rp["db_aligned_3h_identical"] > 0.01 * rp["aligned_3h_blocks"]:
        flags.append(_flag("REPEAT_3H", "warning", rp["db_aligned_3h_identical"],
                           f"dry bulb repeats in {rp['db_aligned_3h_identical']} of {rp['aligned_3h_blocks']} aligned 3-hour "
                           "blocks: it looks like a 3-hourly series expanded to hourly. Peak hour, peak day and hours "
                           "above a threshold are affected; confirm provenance before quoting extremes."))
    if rp["longest_run"] >= 6:
        flags.append(_flag("REPEAT_RUN", "warning", rp["longest_run"],
                           f"the longest run of identical hours is {rp['longest_run']} h, from hour "
                           f"{rp['longest_run_first_hour']}", [rp["longest_run_first_hour"]]))
    return flags


def check(c: Climate, design_db: float | None = None, design_wb: float | None = None,
          design_source: str = "") -> dict:
    """The climate report that travels with a result: QA flags, repeats, design
    points from the data against the stated ones, and warnings as text."""
    flags = qa(c)
    out: dict = {"hours": len(c), "years": [y.label for y in c.years()] if not any(
        f["code"] == "YEAR_LENGTH" for f in flags) else [], "meta": c.meta.as_dict(), "qa": flags}
    if any(f["severity"] == "error" for f in flags):
        out["warnings"] = [f["message"] for f in flags]
        return out
    db, wb = c.t_db, c.t_wb
    i_max = max(range(len(db)), key=lambda k: db[k])
    runs = _runs(db, wb)
    in_run, i = [False] * len(db), 0
    for r in runs:
        if r > 1:
            for j in range(i, i + r):
                in_run[j] = True
        i += r
    out.update({
        "db_max_c": db[i_max], "db_max_hour": i_max + 1, "wb_at_db_max_c": wb[i_max],
        "db_min_c": min(db), "wb_max_c": max(wb),
        "db_0_4pct_c": percentile_hour(db, 0.004),
        "hours_above": {f"{t}C": sum(1 for x in db if x > t) for t in (30, 35, 40, 45)},
        "repeats": repeats(c),
        "design_points": design_points(c),
    })
    w = [f["message"] for f in flags]
    if design_db is not None:
        d = {"db_c": design_db, "wb_c": design_wb, "source": design_source, "climate_max_db_c": db[i_max],
             "db_is_climate_max": abs(design_db - db[i_max]) < 1e-9,
             "climate_max_in_repeated_run": in_run[i_max]}
        out["design"] = d
        out["design_vs_data"] = compare_design(c, design_db, design_wb if design_wb is not None else float("nan"),
                                               design_source)
        out["hours_above"]["design_db"] = out["design_vs_data"]["hours_above_design_db"]
        if d["db_is_climate_max"] and in_run[i_max]:
            w.append(f"design dry bulb {design_db} C is the climate file's own maximum, and that hour sits in "
                     "a run of repeated values; the design point inherits the file's provenance.")
        if design_db < db[i_max] - 1e-9:
            w.append(f"design dry bulb {design_db} C is below the climate data's maximum {db[i_max]} C: "
                     f"{out['hours_above']['design_db']} h are hotter than the sizing point.")
    out["warnings"] = w
    return out


def load_station(directory, station_id: str) -> Climate:
    """A climate written by tools/fetch_isd.py: <id>.csv.gz with its <id>.json metadata."""
    import json
    from pathlib import Path
    d = Path(directory)
    m = json.loads((d / f"{station_id}.json").read_text())
    meta = ClimateMeta(source=m["source"], licence=m["licence"], station=m["station"], lat=m["lat"], lon=m["lon"],
                       elevation_m=m["elevation_m"], years_covered=f"{m['years'][0]}-{m['years'][-1]}",
                       gaps_filled=m["gaps_filled_h"],
                       notes=[f"{m['name']} ({m['koppen']}, {m['zone']})",
                              f"gaps filled by linear interpolation: {m['gaps_filled_h']} h of {m['hours']}"])
    c = load(d / f"{station_id}.csv.gz", source=f"{m['source']}, {m['station']}", tz_offset_h=m["tz_offset_h"],
             meta=meta)
    c.station = m
    return c
