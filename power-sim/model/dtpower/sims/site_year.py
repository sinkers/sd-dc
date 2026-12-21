"""Simulation 03: a 40 MW GB300 site for a year on the Tasmanian grid.

Top-down. The site is four Schneider Electric RD110 blocks (reference-sites/rd110-40mw): 192 GB300 NVL72 racks
behind 48 Galaxy VXL 1 MW UPS, on an 110/11 kV connection. It is run for the twelve months of recorded TAS1 spot
prices at 5 minutes, and against recorded Tasmanian frequency.

Three questions, three timescales:

    year       5-minute energy balance for a year: what the site pays at TAS1 prices, and what each price
               response saves and costs (GPU power cap, pausing training, UPS peak shaving)
    frequency  each of the largest recorded frequency events at the data's own resolution: what the UPS
               batteries could do as fast frequency response, and how much battery that takes
    swing      the training job's own sub-second swing at site scale, from the training-grid simulation run for
               one UPS cell (4 racks on one 1 MW UPS) and multiplied by 48; exact while the racks are in lock-step

The average power of training comes from the TrainingJob component itself (one iteration integrated exactly), so
the year model and the sub-second model share their physics. Everything that is an assumption is a setting, with
its basis in the field help.
"""

from __future__ import annotations

import csv
import gzip
import math
import random
from functools import lru_cache
from pathlib import Path

from ..components.training_job import RACKS, TrainingJob
from ..components.ups import LOSS as UPS_LOSS
from ..components.power_shelf import _fit_loss
from ..params import field, resolve

ID = "site-40mw"
TITLE = "40 MW site, a year on the Tasmanian grid"
DESCRIPTION = ("Four RD110 blocks, 192 GB300 NVL72 racks, run for a year at recorded TAS1 spot prices and against "
               "recorded Tasmanian frequency: energy cost, price response, fast frequency response from the UPS "
               "batteries, and the training job's swing at site scale.")

DATA = Path(__file__).resolve().parents[1] / "data" / "tas"
INTERVAL_H = 5 / 60
YEAR_DAYS = 365
FLAT_PARAMS = True       # settings are site-level, not per asset (the CLI's --set KEY=VALUE)

SITE = {
    "blocks": 4, "ai_racks": 192, "gpus": 13824, "ups_units": 48, "ups_kw": 1000.0,
    "support_racks": 172,
    "source": "reference-sites/rd110-40mw: four Schneider Electric RD110 blocks laid out by dcforge "
              "(racks.json); UPS and transformer ratings from the RD110 one-line",
}
# Defaults for the settings below; a site profile replaces them (see _site_profile)
DEFAULTS = {"rack": "gb300-nvl72-142", "racks": 192, "support_kw": 1514, "mech_pct": 10, "ffr_mw": 20,
            "battery_min": 5}
EXTRA_SCENARIOS: list = []
MECH_PROFILES: dict = {}     # climate id -> {"label", "source", "pct": [12 months][24 local hours], "max_pct"}
MECH_SERIES: dict = {}       # climate id -> {"label", "source", "hours": {"YYYY-MM-DD HH" local: [t_db_c, mech_pct]}}


def _site_profile() -> None:
    """Another site: DTPOWER_SITE names a live site graph whose "profile" carries a "site_year" block
    ({"site": {...}, "defaults": {...}, "title", "description", "scenarios"}). The site file may be private."""
    import json
    import os
    global SITE, TITLE, DESCRIPTION, ID
    f = os.environ.get("DTPOWER_SITE")
    if not f:
        return
    prof = json.loads(Path(f).read_text()).get("profile", {}).get("site_year")
    if not prof:
        return
    SITE = prof["site"]
    DEFAULTS.update(prof.get("defaults", {}))
    TITLE = prof.get("title", TITLE)
    DESCRIPTION = prof.get("description", DESCRIPTION)
    ID = prof.get("id", ID)
    EXTRA_SCENARIOS.extend(prof.get("scenarios", []))
    mp = prof.get("mech_profiles")
    if mp:
        MECH_PROFILES.update(json.loads((Path(f).parent / mp).read_text()) if isinstance(mp, str) else mp)
    ms = prof.get("mech_series")
    if ms:
        MECH_SERIES.update(json.loads((Path(f).parent / ms).read_text()) if isinstance(ms, str) else ms)


_site_profile()
_RACK_MAX = max(400, 2 * DEFAULTS["racks"])

SCHEMA = [
    # IT
    field("rack", "Rack type", kind="select", default=DEFAULTS["rack"],
          options=[{"value": k, "label": v["label"]} for k, v in RACKS.items() if v["gpus"] == 72]),
    field("racks", "NVL72 racks", default=DEFAULTS["racks"], unit="racks", min=8, max=_RACK_MAX, step=8,
          help=DEFAULTS.get("racks_help", "192 = four RD110 blocks of 48 AI racks")),
    field("support_kw", "Network, storage and management racks", default=DEFAULTS["support_kw"], unit="kW", min=0,
          max=max(6000, 3 * DEFAULTS["support_kw"]), step=10,
          help="172 racks at 8.8 kW typical (dcforge, NVIDIA DGX SuperPOD GB300 RA); 3,599 kW at design"),
    field("gpu_floor", "GPU power floor and ramp limits", kind="toggle", default=True,
          help="The training-grid GPU smoothing settings: 65 % floor, 50 %/s up, 20 %/s down. Raises average "
               "training power from 81.8 % to 91.3 % of rack maximum"),
    field("failures_per_day", "Job interruptions", default=6.5, unit="per day", min=0, max=50, step=0.5,
          help="Llama 3 pre-training: 419 unexpected interruptions in 54 days on 16,384 GPUs (Meta, The Llama 3 "
               "Herd of Models, 2024), scaled to 13,824 GPUs. GB300 rates are not published"),
    field("restart_min", "Restart time after an interruption", default=15, unit="min", min=1, max=120, step=1,
          help="Racks idle while the job restarts and reloads its checkpoint. Assumption"),
    # facility
    field("mech_pct", "Cooling and mechanical load", default=DEFAULTS["mech_pct"], unit="% of IT", min=0, max=50, step=1,
          help="Liquid-cooled with free cooling most of the year in a cool climate. Assumption; RD110 provides "
               "2 x 2,500 kVA mechanical transformers per block"),
    *([field("climate", "Cooling load from the weather", kind="select", default=DEFAULTS.get("climate", "flat"),
             options=[{"value": "flat", "label": "Flat: the setting above"}]
             + [{"value": k, "label": v["label"]} for k, v in MECH_SERIES.items()]
             + [{"value": k, "label": v["label"]} for k, v in MECH_PROFILES.items()],
             help="An hourly cooling-plant model (dtcool) run on recorded weather: either the weather of the very "
                  "hour being priced (a recorded year), or a station's typical years as the mean by month and hour "
                  "of day. % of IT. Replaces the flat setting above when chosen")]
      if MECH_PROFILES or MECH_SERIES else []),
    field("ups_mode", "UPS operating mode", kind="select", default="double-conversion",
          options=[{"value": "double-conversion", "label": "Double conversion"},
                   {"value": "eco", "label": "Eco / eConversion (no AI load smoothing)"}],
          help="Galaxy VXL AI load smoothing is incompatible with eConversion (Schneider, see "
               "docs/research/galaxy-vxl-modbus.md)"),
    field("tx_loss_pct", "Transformer and cable losses", default=1.2, unit="% of load", min=0, max=5, step=0.1,
          help="11/0.4 kV and 110/11 kV transformers and cables together. Assumption"),
    # price response
    field("cap_price", "GPU power cap: price trigger", default=300, unit="$/MWh", min=0, max=20000, step=10),
    field("cap_pct", "GPU power cap", default=70, unit="% of rack max", min=30, max=100, step=1),
    field("pause_price", "Pause training: price trigger", default=1000, unit="$/MWh", min=0, max=20000, step=50),
    field("gpu_hour_value", "Value of a GPU-hour", default=3.0, unit="$/GPU-h", min=0, max=20, step=0.25,
          help="What an hour of lost training is worth. Assumption: set to your own rental or internal rate"),
    field("battery_min", "UPS battery autonomy at rated load", default=DEFAULTS["battery_min"], unit="min", min=1, max=30, step=1,
          help="Per 1 MW Galaxy VXL. Assumption; RD110 battery autonomy is not on the one-line"),
    field("shave_price", "UPS peak shaving: price trigger", default=300, unit="$/MWh", min=0, max=20000, step=10,
          help="Galaxy VXL Peak Shaving over Modbus: registers 57380 enable, 57381 grid-draw cap, 57382 minimum "
               "charge"),
    field("shave_min_soc", "Peak shaving minimum charge", default=60, unit="% SoC", min=20, max=95, step=5,
          help="Register 57382. Keeps ride-through for an outage during a shaving period"),
    field("recharge_pct", "UPS recharge rate", default=5, unit="% of rating", min=1, max=20, step=1),
    # frequency
    field("ffr_enabled", "UPS fast frequency response", kind="toggle", default=True,
          help="Galaxy VXL DER/FFR over Modbus: register 57430 participation, 57432 ramp-in. One-directional: "
               "the UPS can carry its own load from battery, so the most it can offer is the site's IT load"),
    field("ffr_trigger_hz", "FFR trigger", default=49.85, unit="Hz", min=49.0, max=49.95, step=0.01,
          help="Bottom of the normal operating frequency band"),
    field("ffr_full_hz", "FFR full response at", default=49.5, unit="Hz", min=48.0, max=49.9, step=0.05),
    field("ffr_ramp_s", "FFR ramp-in", default=0.5, unit="s", min=0.1, max=10, step=0.1),
    field("ffr_mw", "FFR offered", default=DEFAULTS["ffr_mw"], unit="MW", min=0, max=max(40, 2 * DEFAULTS["ffr_mw"]), step=1),
]

SCENARIOS = [
    {"id": "base", "label": "Base: train flat out, GPU floor on, double conversion",
     "description": "The site trains around the clock with the GPU power floor that tames its swing. Each price "
                    "response is run against the same year and compared with doing nothing.",
     "params": {}},
    {"id": "no-floor", "label": "No GPU power floor",
     "description": "The same year without the GPU floor: about 10 % less energy, and the full iteration swing "
                    "reaches the grid.",
     "params": {"gpu_floor": False}},
    {"id": "eco", "label": "UPS in eco mode",
     "description": "eConversion saves UPS losses but rules out the UPS's AI load smoothing; the GPU floor has to "
                    "do all the smoothing.",
     "params": {"ups_mode": "eco"}},
    {"id": "aggressive", "label": "Aggressive price response",
     "description": "Cap the GPUs from $150/MWh and pause from $500/MWh, with GPU-hours valued at $2.",
     "params": {"cap_price": 150, "pause_price": 500, "gpu_hour_value": 2.0}},
] + EXTRA_SCENARIOS


def describe() -> dict:
    return {"id": ID, "title": TITLE, "description": DESCRIPTION, "site": SITE, "schema": SCHEMA,
            "scenarios": [{"id": s["id"], "label": s["label"], "description": s["description"],
                           "params": resolve(SCHEMA, s["params"])} for s in SCENARIOS],
            "data": provenance()}


# ── data ───────────────────────────────────────────────────────────────────


def provenance() -> dict:
    import json
    f = DATA / "provenance.json"
    return json.loads(f.read_text()) if f.exists() else {}


@lru_cache(maxsize=1)
def prices() -> tuple[list[str], list[float], list[float]]:
    t, rrp, dem = [], [], []
    with gzip.open(DATA / "price_5min.csv.gz", "rt") as fh:
        for row in csv.DictReader(fh):
            t.append(row["interval_end_aest"])
            rrp.append(float(row["rrp"]))
            dem.append(float(row["demand_mw"]) if row.get("demand_mw") else float("nan"))
    # the latest 365 days the file holds
    from datetime import datetime, timedelta
    fmt = "%Y-%m-%d %H:%M"
    cut = (datetime.strptime(t[-1], fmt) - timedelta(days=YEAR_DAYS)).strftime(fmt)
    i0 = next(i for i, x in enumerate(t) if x > cut)
    return t[i0:], rrp[i0:], dem[i0:]


def _num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


@lru_cache(maxsize=1)
def freq_minutes() -> dict:
    """Per-minute frequency summary, if the dataset has one: {t, min, max, mean}."""
    f = DATA / "freq_1min.csv.gz"
    if not f.exists():
        return {}
    out = {"t": [], "min": [], "max": [], "mean": []}
    with gzip.open(f, "rt") as fh:
        rd = csv.DictReader(fh)
        cols = rd.fieldnames or []
        tcol = cols[0]
        pick = {k: next((c for c in cols[1:] if k in c.lower()), None) for k in ("min", "max", "mean")}
        cut = prices()[0][0][:16]
        for row in rd:
            if row[tcol] < cut:
                continue
            vals = {k: _num(row[c]) if c else None for k, c in pick.items()}
            if vals["mean"] is None and vals["min"] is None:
                continue
            out["t"].append(row[tcol])
            for k in ("min", "max", "mean"):
                out[k].append(vals[k])
    return out


@lru_cache(maxsize=1)
def freq_events() -> list[dict]:
    """The recorded events at full resolution: [{name, t: [s from start], hz: [...]}]."""
    d = DATA / "freq_events"
    if not d.exists():
        return []
    out = []
    for f in sorted(d.glob("event_*.csv*")):
        op = gzip.open if f.suffix == ".gz" else open
        with op(f, "rt") as fh:
            rd = csv.reader(fh)
            head = next(rd)
            hz_col = next((i for i, c in enumerate(head) if "hz" in c.lower() or "freq" in c.lower()), len(head) - 1)
            rows = [r for r in rd if len(r) > hz_col and _num(r[hz_col]) is not None]
        if len(rows) < 3:
            continue
        times = [r[0] for r in rows]
        hz = [float(r[hz_col]) for r in rows]
        secs = _seconds(times)
        out.append({"name": f.name.split(".")[0], "start": times[0], "t": secs, "hz": hz})
    return out


def _seconds(times: list[str]) -> list[float]:
    """Seconds from the first timestamp; falls back to the sample index."""
    from datetime import datetime
    fmts = ("%Y-%m-%d %H:%M:%S.%f", "%Y-%m-%d %H:%M:%S", "%Y/%m/%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S",
            "%Y-%m-%dT%H:%M:%S.%f")
    for fmt in fmts:
        try:
            t0 = datetime.strptime(times[0], fmt)
            return [(datetime.strptime(x, fmt) - t0).total_seconds() for x in times]
        except ValueError:
            continue
    try:
        v = [float(x) for x in times]
        return [x - v[0] for x in v]
    except ValueError:
        return [float(i) for i in range(len(times))]


# ── the IT load ─────────────────────────────────────────────────────────────


@lru_cache(maxsize=8)
def training_fraction(rack: str, floor: bool) -> float:
    """Average power of steady training as a fraction of rack maximum, from the TrainingJob component, with
    its default iteration (2 s: 75 % compute at 93 %, communication at 45 %, optimizer at 60 %)."""
    sm = {"floor_enabled": floor, "ramp_up_enabled": floor, "ramp_down_enabled": floor}
    j = TrainingJob({"rack": rack, "racks": 1, "start_s": 0, "init_s": 0, **sm})
    j.origin_h = 0.0
    dt_s, span_s = 0.05, 120.0
    n = round(span_s / dt_s)
    e = sum(j.step(i * dt_s / 3600, dt_s / 3600, 0.0) for i in range(n))
    return e / n / j.max_kw


def interruptions(n: int, per_day: float, restart_min: float, seed: int = 7) -> list[float]:
    """Fraction of each interval the job is down (idle), from Poisson interruptions with a fixed seed."""
    rng = random.Random(seed)
    down = [0.0] * n
    rate = per_day / (24 * 60 / 5)                   # per interval
    t = 0.0
    while True:
        t += rng.expovariate(rate) if rate > 0 else float("inf")
        if t >= n:
            break
        left = restart_min / 5
        i, frac = int(t), t - int(t)
        while left > 1e-9 and i < n:
            take = min(1 - frac, left)
            down[i] = min(1.0, down[i] + take)
            left -= take
            i, frac = i + 1, 0.0
    return down


# ── the year ────────────────────────────────────────────────────────────────


def _losses(p: dict, it_kw: float) -> tuple[float, float, float]:
    """(shelf loss, UPS loss, transformer loss) in kW at an IT load, per the components' loss curves."""
    racks = p["racks"]
    shelf_rated = racks * 8 * 33.0
    k = _fit_loss(92, 97.5, 96.5)
    x = min(1.0, it_kw * 0.9 / shelf_rated) if shelf_rated else 0     # support racks have their own PSUs: 90 % via shelves
    shelf = shelf_rated * (k[0] + k[1] * x + k[2] * x * x)
    ups_rated = SITE["ups_units"] * SITE["ups_kw"]
    k0, k1, k2 = UPS_LOSS[p["ups_mode"]]
    y = (it_kw + shelf) / ups_rated
    ups = ups_rated * (k0 + k1 * y + k2 * y * y)
    tx = (it_kw + shelf + ups) * p["tx_loss_pct"] / 100
    return shelf, ups, tx


def _mech_pct(p: dict, t: str | None = None) -> float:
    """Cooling as % of IT: the flat setting, or the chosen climate's month-and-hour mean at time t
    ("YYYY-MM-DD HH:MM", local); with no time, the climate's annual mean."""
    ser = MECH_SERIES.get(p.get("climate", "flat"))
    if ser:
        if t is not None and (h := ser["hours"].get(t[:13])):
            return h[1]
        return _series_mean(p["climate"])
    prof = MECH_PROFILES.get(p.get("climate", "flat"))
    if not prof:
        return p["mech_pct"]
    if t is None:
        cells = [x for row in prof["pct"] for x in row if x is not None]
        return sum(cells) / len(cells)
    return prof["pct"][int(t[5:7]) - 1][int(t[11:13]) % 24]


@lru_cache(maxsize=None)
def _series_mean(cid: str) -> float:
    v = [h[1] for h in MECH_SERIES[cid]["hours"].values()]
    return sum(v) / len(v)


def weather(p: dict, times: list[str], rrp: list[float], demand: list[float], it_kw: float) -> dict | None:
    """Recorded ambient over the price year, by day, lined up with the day's mean price: from the chosen
    recorded-weather climate, or the first one the site has. None when the site has none."""
    cid = p.get("climate") if p.get("climate") in MECH_SERIES else next(iter(MECH_SERIES), None)
    if not cid:
        return None
    H = MECH_SERIES[cid]["hours"]
    days: dict = {}
    for t, price, dem in zip(times, rrp, demand):
        d = days.setdefault(t[:10], {"t": [], "m": [], "p": [], "d": []})
        d["p"].append(price)
        if dem == dem:
            d["d"].append(dem)
        if (h := H.get(t[:13])):
            d["t"].append(h[0])
            d["m"].append(h[1])
    daily = [{"day": k, "t_min": min(v["t"]), "t_max": max(v["t"]), "t_mean": sum(v["t"]) / len(v["t"]),
              "mech_pct": sum(v["m"]) / len(v["m"]), "price": sum(v["p"]) / len(v["p"]),
              "cooling_mw": sum(v["m"]) / len(v["m"]) * it_kw / 100 / 1000,
              "demand_mw": sum(v["d"]) / len(v["d"]) if v["d"] else None}
             for k, v in days.items() if v["t"]]

    def corr(a, b):
        n = len(a)
        ma, mb = sum(a) / n, sum(b) / n
        sa = math.sqrt(sum((x - ma) ** 2 for x in a))
        sb = math.sqrt(sum((y - mb) ** 2 for y in b))
        return sum((x - ma) * (y - mb) for x, y in zip(a, b)) / (sa * sb) if sa and sb else 0.0

    hot = max(daily, key=lambda d: d["t_max"]) if daily else None
    return {"id": cid, "label": MECH_SERIES[cid]["label"], "source": MECH_SERIES[cid]["source"],
            "used_for_cooling": cid == p.get("climate"), "days": len(daily), "days_in_year": len(days),
            "daily": daily, "hottest": hot,
            "corr_temp_price": corr([d["t_mean"] for d in daily], [d["price"] for d in daily]) if len(daily) > 2 else None,
            "corr_temp_demand": (corr([d["t_mean"] for d in daily if d["demand_mw"] is not None],
                                      [d["demand_mw"] for d in daily if d["demand_mw"] is not None])
                                 if sum(d["demand_mw"] is not None for d in daily) > 2 else None)}


def _grid_kw(p: dict, it_kw: float, t: str | None = None) -> float:
    shelf, ups, tx = _losses(p, it_kw)
    return it_kw + shelf + ups + tx + it_kw * _mech_pct(p, t) / 100


STRATEGIES = [
    ("flat", "Train flat out"),
    ("cap", "Cap GPUs when the price is high"),
    ("pause", "Pause training when the price is very high"),
    ("shave", "UPS battery peak shaving"),
    ("combined", "Cap, pause and shave together"),
]


def run_year(p: dict) -> dict:
    times, rrp, demand = prices()
    n = len(rrp)
    spec = RACKS[p["rack"]]
    racks = p["racks"]
    max_kw, idle_kw = racks * spec["max_kw"], racks * spec["idle_kw"]
    frac = training_fraction(p["rack"], p["gpu_floor"])
    train_kw = max_kw * frac
    cap_kw = min(train_kw, max_kw * p["cap_pct"] / 100)
    # throughput at a cap: linear in power above idle (conservative; real GPUs lose less than this)
    cap_tput = (cap_kw - idle_kw) / (train_kw - idle_kw) if train_kw > idle_kw else 1.0
    down = interruptions(n, p["failures_per_day"], p["restart_min"])
    gpus = racks * spec["gpus"]

    ups_rated = SITE["ups_units"] * SITE["ups_kw"]
    batt_kwh = ups_rated * p["battery_min"] / 60
    floor_kwh = batt_kwh * p["shave_min_soc"] / 100
    rech_kw = ups_rated * p["recharge_pct"] / 100

    out = {}
    monthly_keys = sorted({t[:7] for t in times})
    for sid, label in STRATEGIES:
        cost = energy = work = 0.0
        soc = batt_kwh
        shaved = charged = 0.0
        cap_n = pause_n = shave_n = 0
        month = {m: {"cost": 0.0, "mwh": 0.0} for m in monthly_keys}
        daily_mw, daily_cost = {}, {}
        for i in range(n):
            price = rrp[i]
            up = 1 - down[i]
            gpu, tput = train_kw, 1.0
            if sid in ("pause", "combined") and price >= p["pause_price"]:
                gpu, tput = idle_kw, 0.0
                pause_n += 1
            elif sid in ("cap", "combined") and price >= p["cap_price"]:
                gpu, tput = cap_kw, cap_tput
                cap_n += 1
            gpu = gpu * up + idle_kw * (1 - up)
            work += tput * up
            it = gpu + p["support_kw"]
            g = _grid_kw(p, it, times[i])
            if sid in ("shave", "combined"):
                if price >= p["shave_price"] and soc > floor_kwh + 1e-6:
                    # carry the UPS load from battery, down to the minimum charge
                    kw = min(it, (soc - floor_kwh) / INTERVAL_H)
                    soc -= kw * INTERVAL_H
                    shaved += kw * INTERVAL_H
                    g -= kw
                    shave_n += 1
                elif soc < batt_kwh - 1e-6 and price < p["shave_price"]:
                    kw = min(rech_kw, (batt_kwh - soc) / INTERVAL_H)
                    soc += kw * INTERVAL_H * 0.95
                    charged += kw * INTERVAL_H
                    g += kw
            e_mwh = g * INTERVAL_H / 1000
            c = e_mwh * price
            energy += e_mwh
            cost += c
            mk = times[i][:7]
            month[mk]["cost"] += c
            month[mk]["mwh"] += e_mwh
            dk = times[i][:10]
            daily_mw.setdefault(dk, []).append(g / 1000)
            daily_cost[dk] = daily_cost.get(dk, 0.0) + c
        lost_gpu_h = (n - work) * INTERVAL_H * gpus
        out[sid] = {
            "label": label, "energy_mwh": energy, "cost": cost, "avg_price": cost / energy if energy else 0,
            "work_fraction": work / n, "lost_gpu_h": lost_gpu_h,
            "cap_intervals": cap_n, "pause_intervals": pause_n, "shave_intervals": shave_n,
            "shaved_mwh": shaved / 1000, "recharged_mwh": charged / 1000,
            "battery_cycles": shaved / (batt_kwh - floor_kwh) if batt_kwh > floor_kwh else 0,
            "monthly": [{"month": m, **v} for m, v in month.items()],
            "daily": [{"day": d, "mw": sum(v) / len(v), "cost": daily_cost[d]} for d, v in daily_mw.items()],
        }
    base = out["flat"]
    for sid, r in out.items():
        r["saving"] = base["cost"] - r["cost"]
        r["value_lost"] = (r["lost_gpu_h"] - base["lost_gpu_h"]) * p["gpu_hour_value"]
        r["net"] = r["saving"] - r["value_lost"]
    return {
        "strategies": out,
        "it": {"max_kw": max_kw, "idle_kw": idle_kw, "train_kw": train_kw, "train_frac": frac, "cap_kw": cap_kw,
               "cap_throughput": cap_tput, "support_kw": p["support_kw"], "gpus": gpus,
               "down_fraction": sum(down) / n},
        "losses_at_training": dict(zip(("shelf_kw", "ups_kw", "tx_kw"), _losses(p, train_kw + p["support_kw"]))),
        "grid_at_training_kw": _grid_kw(p, train_kw + p["support_kw"]),
        "mech_pct_mean": _mech_pct(p),
        "climate": (MECH_SERIES.get(p.get("climate", "flat")) or MECH_PROFILES.get(p.get("climate", "flat"))
                    or {}).get("source", "flat setting"),
        "weather": weather(p, times, rrp, demand, train_kw + p["support_kw"]),
        "battery": {"kwh": batt_kwh, "floor_kwh": floor_kwh, "recharge_kw": rech_kw},
        "prices": price_stats(times, rrp, demand),
    }


def price_stats(times, rrp, demand) -> dict:
    n = len(rrp)
    srt = sorted(rrp)
    pct = lambda q: srt[min(n - 1, int(q / 100 * n))]           # noqa: E731
    duration = [{"pct": i / 2, "price": srt[min(n - 1, int((1 - i / 200) * n))]} for i in range(0, 201)]
    months = {}
    for t, v in zip(times, rrp):
        months.setdefault(t[:7], []).append(v)
    top = sorted(range(n), key=lambda i: -rrp[i])[:20]
    return {
        "first": times[0], "last": times[-1], "intervals": n,
        "mean": sum(rrp) / n, "p5": pct(5), "p50": pct(50), "p95": pct(95), "p99": pct(99), "max": srt[-1],
        "min": srt[0],
        "above_300": sum(v >= 300 for v in rrp), "above_1000": sum(v >= 1000 for v in rrp),
        "negative": sum(v < 0 for v in rrp),
        "monthly_mean": [{"month": m, "mean": sum(v) / len(v)} for m, v in months.items()],
        "duration": duration,
        "top": [{"t": times[i], "rrp": rrp[i]} for i in top],
        "demand_mean_mw": sum(d for d in demand if d == d) / max(1, sum(1 for d in demand if d == d)),
    }


# ── frequency ───────────────────────────────────────────────────────────────


def ffr_response(p: dict, t: list[float], hz: list[float], it_kw: float, batt_kwh: float) -> dict:
    """The UPS batteries carrying part of the IT load in proportion to the frequency dip, ramped in."""
    if not p["ffr_enabled"]:
        return {"mw": [0.0] * len(t), "peak_mw": 0.0, "energy_kwh": 0.0, "battery_pct": 0.0}
    cap_mw = min(p["ffr_mw"], it_kw / 1000)
    lo, hi = p["ffr_full_hz"], p["ffr_trigger_hz"]
    mw, cur, e = [], 0.0, 0.0
    for i, f in enumerate(hz):
        dt = t[i] - t[i - 1] if i else 0.0
        want = 0.0 if f >= hi else cap_mw * min(1.0, (hi - f) / max(1e-6, hi - lo))
        step = cap_mw * dt / p["ffr_ramp_s"] if dt > 0 else cap_mw
        cur = min(want, cur + step) if want > cur else want
        mw.append(cur)
        e += cur * 1000 * dt / 3600
    return {"mw": mw, "peak_mw": max(mw) if mw else 0.0, "energy_kwh": e,
            "battery_pct": e / batt_kwh * 100 if batt_kwh else 0.0}


def run_frequency(p: dict, grid_kw: float, it_kw: float, batt_kwh: float) -> dict:
    fm = freq_minutes()
    year = {}
    if fm.get("t"):
        mins = [v for v in fm["min"] if v is not None]
        maxs = [v for v in fm["max"] if v is not None]
        year = {
            "first": fm["t"][0], "last": fm["t"][-1], "minutes": len(fm["t"]),
            "below_trigger_min": sum(v < p["ffr_trigger_hz"] for v in mins),
            "below_49_5_min": sum(v < 49.5 for v in mins),
            "above_50_15_min": sum(v > 50.15 for v in maxs),
            "lowest_hz": min(mins) if mins else None, "highest_hz": max(maxs) if maxs else None,
        }
        # per-day minimum, for a chart
        days = {}
        for t, lo, hi in zip(fm["t"], fm["min"], fm["max"]):
            d = days.setdefault(t[:10], [99.0, 0.0])
            if lo is not None:
                d[0] = min(d[0], lo)
            if hi is not None:
                d[1] = max(d[1], hi)
        year["daily"] = [{"day": k, "min": v[0], "max": v[1]} for k, v in days.items()]
    events = []
    for ev in freq_events():
        r = ffr_response(p, ev["t"], ev["hz"], it_kw, batt_kwh)
        stride = max(1, len(ev["t"]) // 600)
        events.append({
            "name": ev["name"], "start": ev["start"], "min_hz": min(ev["hz"]), "max_hz": max(ev["hz"]),
            "below_trigger_s": sum((ev["t"][i] - ev["t"][i - 1]) for i in range(1, len(ev["t"]))
                                   if ev["hz"][i] < p["ffr_trigger_hz"]),
            "peak_mw": r["peak_mw"], "energy_kwh": r["energy_kwh"], "battery_pct": r["battery_pct"],
            "t": ev["t"][::stride], "hz": ev["hz"][::stride],
            "grid_mw": [grid_kw / 1000 - x for x in r["mw"][::stride]],
            "ffr_mw": r["mw"][::stride],
        })
    events.sort(key=lambda e: e["min_hz"])
    return {"year": year, "events": events, "grid_mw": grid_kw / 1000}


# ── sub-second swing at site scale ──────────────────────────────────────────

CELL_RACKS = max(1, round(SITE["ai_racks"] / SITE["ups_units"]))   # RD110: 192 racks on 48 UPS, four per UPS


@lru_cache(maxsize=4)
def site_swing(rack: str, racks: int, battery_min: float) -> dict:
    from . import training_grid as tg
    scale = racks / CELL_RACKS
    cell = {"TRAIN-1": {"rack": rack, "racks": CELL_RACKS},
            "UPS-1": {"rated_kw": SITE["ups_kw"], "capacity_kwh": SITE["ups_kw"] * battery_min / 60},
            "UTIL": {"capacity_kw": max(2000, 2 * SITE["ups_kw"])}}
    rows = []
    for sid in ("steady", "steady-smoothed", "lifecycle", "failure-smoothed"):
        r = tg.simulate(sid, cell)
        rows.append({"scenario": sid, "label": tg.scenario(sid)["label"],
                     "layers": [{"id": L["id"], "label": L["label"],
                                 "swing_mw": L["swing_kw"] * scale / 1000,
                                 "ramp_up_mw_s": L["ramp_up_kw_s"] * scale / 1000,
                                 "ramp_down_mw_s": L["ramp_down_kw_s"] * scale / 1000,
                                 "peak_mw": L["peak_kw"] * scale / 1000,
                                 "osc_hz": L.get("osc_hz"), "osc_mw": (L.get("osc_kw") or 0) * scale / 1000}
                                for L in r["layers"]]})
    return {"cell_racks": CELL_RACKS, "scale": scale, "rows": rows,
            "note": f"One UPS cell ({CELL_RACKS} racks, one {SITE['ups_kw'] / 1000:g} MW UPS) from the training-grid "
                    "simulation, multiplied by "
                    f"{scale:g}. Exact while every rack is in lock-step; out-of-step racks would swing less."}


# ── entry point ─────────────────────────────────────────────────────────────


def scenario(sid: str) -> dict:
    for s in SCENARIOS:
        if s["id"] == sid:
            return s
    raise KeyError(f"unknown scenario {sid!r}")


def simulate(scenario_id: str = "base", params: dict | None = None, measurements=None, custom=None) -> dict:
    if custom is not None:
        raise ValueError("the scenario editor does not support this simulation")
    sc = scenario(scenario_id)
    p = resolve(SCHEMA, {**sc["params"], **(params or {})})
    year = run_year(p)
    it_kw = year["it"]["train_kw"] + p["support_kw"]
    freq = run_frequency(p, year["grid_at_training_kw"], it_kw, year["battery"]["kwh"])
    swing = site_swing(p["rack"], p["racks"], p["battery_min"])
    S = year["strategies"]
    steady = {r["scenario"]: r["layers"] for r in swing["rows"]}
    summary = {
        "grid_mw_training": year["grid_at_training_kw"] / 1000,
        "energy_gwh": S["flat"]["energy_mwh"] / 1000, "cost": S["flat"]["cost"],
        "avg_price_paid": S["flat"]["avg_price"], "price_mean": year["prices"]["mean"],
        "net_by_response": {k: v["net"] for k, v in S.items() if k != "flat"},
        "swing_mw_unsmoothed": steady["steady"][0]["swing_mw"],
        "swing_mw_all_layers": steady["steady-smoothed"][-1]["swing_mw"],
        "freq_minutes_below_trigger": freq["year"].get("below_trigger_min"),
        "deepest_event_hz": freq["events"][0]["min_hz"] if freq["events"] else None,
    }
    return {"sim": ID, "scenario": {k: sc[k] for k in ("id", "label", "description")}, "params": p,
            "summary": summary, "site": SITE, "year": year, "frequency": freq, "swing": swing,
            "data": provenance()}


def export(out_dir) -> list:
    import json

    from ..server import tidy
    out = Path(out_dir)
    (out / "runs").mkdir(parents=True, exist_ok=True)
    (out / "describe.json").write_text(json.dumps(tidy(describe()), separators=(",", ":")))
    written = []
    for sc in SCENARIOS:
        f = out / "runs" / f"{sc['id']}.json"
        f.write_text(json.dumps(tidy(simulate(sc["id"])), separators=(",", ":")))
        written.append(f)
    return written
