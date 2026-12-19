"""Simulation 02: a training run, end to end, from the GPUs to the grid.

    UTIL ── MSB ── UPS-1 ── PS-1 ── TRAIN-1

A synchronous training job across a fleet of GPU racks (TRAIN-1) swings the
whole fleet's power once per iteration and drops it together at checkpoints,
failures and the end of the job. The rack power shelves (PS-1) convert AC to
the racks' DC busbar and may hold energy storage. The UPS (UPS-1) sits between
them and the site switchboard, and may smooth its own input from its battery.
The grid (UTIL) sees whatever is left.

Three places can smooth the swing, and the run measures each one's share:

    gpu      GPU power floor and ramp limits, set on the training job
    shelf    energy storage in the rack power shelves
    ups      battery-assisted input smoothing in the UPS

The run is repeated with the layers switched on one at a time, in that order,
so every grid figure (ramp, swing, oscillation) can be read before and after
each layer. A layer that is switched off in the settings adds nothing, and its
row in the comparison matches the one before it.

Steps are tens of milliseconds, so an iteration of a second or two is drawn as
a waveform, and windows run for minutes rather than a day.
"""

from __future__ import annotations

from ..components import REGISTRY, PriceSignal
from ..network import Network, interfaces_for
from ..params import field, resolve
from ..ripple import metrics

ID = "training-grid"
TITLE = "Training run to grid"
DESCRIPTION = ("A synchronous GPU training job, through rack power shelves with energy storage and a UPS, to "
               "the grid connection: the swing at each stage, and what each smoothing layer removes.")

ASSETS = [
    ("UTIL", "Grid connection", "utility_supply"),
    ("MSB", "Main switchboard", "switchboard"),
    ("UPS-1", "UPS", "ups"),
    ("PS-1", "Rack power shelves", "power_shelf"),
    ("TRAIN-1", "Training job", "gpu_rack"),
]
LINKS = [
    ("C-01", "cable", "UTIL.OUT", "MSB.IN"),
    ("C-02", "cable", "MSB.OUT", "UPS-1.IN"),
    ("C-03", "cable", "UPS-1.OUT", "PS-1.IN"),
    ("C-04", "busbar", "PS-1.OUT", "TRAIN-1.IN"),
]

# Eight GB300-class racks, about 1.1 MW at full power (a SuperPOD scalable unit is 1.2 MW), behind
# one 1250 kW UPS.
DEFAULTS = {
    "UTIL": {"capacity_kw": 2000},
    "UPS-1": {"rated_kw": 1250, "capacity_kwh": 150, "max_c_rate": 8, "soc_init_pct": 100, "recharge_pct": 5},
    "PS-1": {},
    "TRAIN-1": {},
}
START_H = 12.0              # runs are placed at noon; only the elapsed time matters

LAYERS = [
    ("none", "No smoothing"),
    ("gpu", "+ GPU floor and ramp limits"),
    ("shelf", "+ shelf energy storage"),
    ("ups", "+ UPS input smoothing"),
]

# Mitigation settings the scenarios share.
GPU_SMOOTH = {"floor_enabled": True, "floor_pct": 65, "ramp_up_enabled": True, "ramp_up_pct_s": 50,
              "ramp_down_enabled": True, "ramp_down_pct_s": 20}
SHELF_ES = {"storage_enabled": True}
UPS_SMOOTH = {"smoothing_enabled": True, "smoothing_ramp_up_pct_s": 2, "smoothing_ramp_down_pct_s": 2,
              "smoothing_soc_pct": 85}

SCENARIOS = [
    {"id": "steady", "label": "Steady training, 2 s iterations, no smoothing",
     "description": "Eight racks in lock-step. Every 2 s the fleet computes at 93 % of maximum for 1.5 s, waits on "
                    "the all-reduce at 45 %, then runs the optimizer at 60 %. Nothing smooths it, so the grid sees "
                    "a square wave of about 500 kW at 0.5 Hz.",
     "window_s": 60, "dt_ms": 20, "measure": [20, 60], "zoom": [20, 30],
     "params": {"TRAIN-1": {"start_s": 5, "init_s": 5}}},
    {"id": "steady-smoothed", "label": "Steady training, every smoothing layer on",
     "description": "The same job with a 65 % GPU power floor and ramp limits, energy storage in the power shelves and "
                    "the UPS smoothing its input from its battery at 2 %/s. The floor takes most of the swing and costs "
                    "burned energy; the shelf capacitors round off the edges; the UPS flattens what is left. Measured "
                    "from 1:00, once the UPS has followed the job's start.",
     "window_s": 120, "dt_ms": 20, "measure": [60, 120], "zoom": [80, 90],
     "params": {"TRAIN-1": {"start_s": 5, "init_s": 5, **GPU_SMOOTH}, "PS-1": SHELF_ES, "UPS-1": UPS_SMOOTH}},
    {"id": "lifecycle", "label": "Job lifecycle: start, checkpoints, failure, restart, end",
     "description": "Fifteen minutes. The job starts at 0:30, initialises for 30 s, then trains with a 20 s "
                    "checkpoint every 3 minutes. At 9:00 a GPU fails and the whole job drops to idle at once; it "
                    "restarts 60 s later. It ends at 14:00. Every smoothing layer is on: watch what each does to the "
                    "start, the checkpoints, the failure and the end, where the swing is far larger than one iteration.",
     "window_s": 900, "dt_ms": 100, "zoom": [535, 560],
     "params": {"TRAIN-1": {"start_s": 30, "init_s": 30, "ckpt_every_s": 180, "ckpt_s": 20, "fail_at_s": 540,
                            "restart_s": 60, "end_s": 840, **GPU_SMOOTH},
                "PS-1": SHELF_ES, "UPS-1": UPS_SMOOTH}},
    {"id": "failure", "label": "Failure mid-training, no smoothing",
     "description": "The job trains, then every GPU drops to idle at once when one fails, and the job restarts a minute "
                    "later. Without smoothing the grid sees the full 1 MW drop in one step, and the same rise on restart.",
     "window_s": 180, "dt_ms": 50, "zoom": [55, 70],
     "params": {"TRAIN-1": {"start_s": 5, "init_s": 10, "fail_at_s": 60, "restart_s": 60}}},
    {"id": "failure-smoothed", "label": "Failure mid-training, every layer on",
     "description": "The same failure with every layer on. The GPU ramp-down limit burns power so the fleet falls "
                    "at 20 % a second instead of at once; the shelves and the UPS stretch it further.",
     "window_s": 180, "dt_ms": 50, "zoom": [55, 70],
     "params": {"TRAIN-1": {"start_s": 5, "init_s": 10, "fail_at_s": 60, "restart_s": 60, **GPU_SMOOTH},
                "PS-1": SHELF_ES, "UPS-1": UPS_SMOOTH}},
    {"id": "long-iteration", "label": "Large model: 10 s iterations, 35 % exposed communication",
     "description": "A pipeline-parallel job with long iterations and a large exposed communication share. The swing "
                    "repeats at 0.1 Hz, slow enough that the shelf store runs out partway through each low phase. "
                    "Shelf storage and UPS smoothing on, no GPU floor.",
     "window_s": 120, "dt_ms": 50, "measure": [40, 120], "zoom": [40, 70],
     "params": {"TRAIN-1": {"start_s": 5, "init_s": 5, "iteration_s": 10, "compute_frac_pct": 60,
                            "optimizer_frac_pct": 5},
                "PS-1": SHELF_ES, "UPS-1": UPS_SMOOTH}},
    {"id": "desync", "label": "Racks 600 ms out of step, no smoothing",
     "description": "The same steady job, but the racks' iterations are spread over 600 ms, as stragglers and "
                    "uneven links would spread them. The fleet's swing gets smaller and its edges slower without any "
                    "smoothing at all. Lock-step (0 ms) is the worst case.",
     "window_s": 60, "dt_ms": 20, "measure": [20, 60], "zoom": [20, 30],
     "params": {"TRAIN-1": {"start_s": 5, "init_s": 5, "desync_ms": 600}}},
    {"id": "sag", "label": "Voltage sag during training, UPS without ride-through",
     "description": "A 150 ms dip to 70 % at 30 s. The UPS transfers to battery and stays there through a 20 s "
                    "resync, so for that time the grid sees nothing of the training load, then the walk-in brings it "
                    "back over 10 s. With input smoothing on, the UPS returns to its ramp limit after the walk-in.",
     "window_s": 90, "dt_ms": 20, "zoom": [28, 40], "sags": [{"t_s": 30, "residual_pct": 70, "duration_ms": 150}],
     "params": {"TRAIN-1": {"start_s": 5, "init_s": 5},
                "UPS-1": {"ride_through": False, "resync_s": 20, "walk_in_s": 10, **UPS_SMOOTH}}},
]

MAX_STEPS = 20000
MAX_SERIES = 1200           # buckets in the envelope series


def model(params: dict | None = None) -> dict:
    params = params or {}
    assets, interfaces = [], []
    for aid, name, kind in ASSETS:
        cls = REGISTRY[kind]
        assets.append({"id": aid, "name": name, "kind": kind, "domain": "electrical", "container": "SITE",
                       "attributes": {"simulation": dict(params.get(aid, {}))}})
        interfaces += interfaces_for(aid, cls)
    connections = [{"id": cid, "type": "cable", "from": a, "to": b, **({"medium": "dc_lv"} if t == "busbar" else {})}
                   for cid, t, a, b in LINKS]
    return {
        "meta": {"format": "IndustroML", "version": "0.1", "site_name": TITLE, "units": {"power": "kW"}},
        "containers": [{"id": "SITE", "name": TITLE, "type": "site"}],
        "assets": assets, "interfaces": interfaces, "connections": connections,
    }


def scenario(sid: str) -> dict:
    for s in SCENARIOS:
        if s["id"] == sid:
            return s
    raise KeyError(f"unknown scenario {sid!r}")


def merge_params(sc: dict, params: dict | None) -> dict:
    params = params or {}
    out = {aid: {**DEFAULTS.get(aid, {}), **sc.get("params", {}).get(aid, {}), **params.get(aid, {})}
           for aid, _, _ in ASSETS}
    out["PS-1"]["racks"] = out["TRAIN-1"].get("racks", REGISTRY["gpu_rack"].schema[1]["default"])
    return out


def timing(sc: dict) -> dict:
    return {"window_s": sc["window_s"], "dt_ms": sc["dt_ms"], "zoom": sc.get("zoom"),
            "measure": sc.get("measure", [0, sc["window_s"]]),
            "start_h": START_H, "sags": sc.get("sags", []), "outages": sc.get("outages", [])}


def describe() -> dict:
    comps = {}
    for aid, name, kind in ASSETS:
        cls = REGISTRY[kind]
        comps[aid] = {"name": name, "kind": kind, "role": cls.role, "label": cls.label,
                      "kind_proposed": getattr(cls, "kind_proposed", False), "schema": cls.schema}
    return {"id": ID, "title": TITLE, "description": DESCRIPTION, "model": model(), "assets": comps,
            "defaults": DEFAULTS, "layers": [{"id": k, "label": v} for k, v in LAYERS],
            "scenarios": [{"id": s["id"], "label": s["label"], "description": s["description"],
                           "params": merge_params(s, {}), **timing(s)} for s in SCENARIOS]}


def _layer_overrides(layer: str) -> dict:
    """Switch off every layer after `layer`, leaving the ones up to it as configured."""
    order = [k for k, _ in LAYERS]
    on = set(order[1:order.index(layer) + 1])
    over: dict = {}
    if "gpu" not in on:
        over["TRAIN-1"] = {"floor_enabled": False, "ramp_up_enabled": False, "ramp_down_enabled": False}
    if "shelf" not in on:
        over["PS-1"] = {"storage_enabled": False}
    if "ups" not in on:
        over["UPS-1"] = {"smoothing_enabled": False}
    return over


SIGNALS = {
    "demand_kw": lambda n: n["TRAIN-1"].comp.demand_kw,       # what the job asks for, before GPU smoothing
    "rack_kw": lambda n: n["TRAIN-1"].comp.kw,                # rack DC busbar
    "shelf_in_kw": lambda n: n["PS-1"].comp.input_kw,         # shelves' AC input = UPS output
    "store_pct": lambda n: n["PS-1"].comp.snapshot()["store_pct"],
    "ups_in_kw": lambda n: n["UPS-1"].comp.input_kw,
    "ups_batt_kw": lambda n: n["UPS-1"].comp.battery.last_kw,
    "ups_soc_pct": lambda n: n["UPS-1"].comp.battery.soc * 100,
    "grid_kw": lambda n: n["UTIL"].comp.import_kw,
}


def _run_once(params: dict, tm: dict, layer: str, record_all: bool) -> dict:
    sags = [{"t": START_H + s["t_s"] / 3600, "residual_pct": s["residual_pct"], "duration_ms": s["duration_ms"]}
            for s in tm["sags"]]
    outages = [[START_H + a / 3600, START_H + b / 3600] for a, b in tm["outages"]]
    net = Network(model(params), PriceSignal.flat(100), sags=sags, outages=outages,
                  overrides=_layer_overrides(layer))
    job, shelf = net.nodes["TRAIN-1"].comp, net.nodes["PS-1"].comp
    job.origin_h = START_H
    shelf.rack_max_kw = job.spec["max_kw"]
    keys = list(SIGNALS) if record_all else ["grid_kw"]
    cols: dict[str, list] = {k: [] for k in keys}
    states: list[str] = []

    def rec(n, _row):
        for k in keys:
            cols[k].append(SIGNALS[k](n.nodes))
        if record_all:
            states.append(job.state)

    net.run(hours=tm["window_s"] / 3600, dt_min=tm["dt_ms"] / 60000, start_h=START_H, keep_rows=False, on_step=rec)
    return {"net": net, "cols": cols, "states": states}


def _envelope(xs: list[float], n: int) -> list[list[float]]:
    """[[min, mean, max], ...] over n buckets: a narrow spike still shows as envelope height."""
    size = max(1, -(-len(xs) // n))
    out = []
    for i in range(0, len(xs), size):
        b = [v for v in xs[i:i + size] if v is not None]
        out.append([min(b), sum(b) / len(b), max(b)] if b else [None, None, None])
    return out


def simulate(scenario_id: str = "steady", params: dict | None = None, measurements=None, custom=None) -> dict:
    if custom is not None:
        raise ValueError("the scenario editor does not support this simulation yet")
    sc = scenario(scenario_id)
    p = merge_params(sc, params)
    tm = timing(sc)
    steps = round(tm["window_s"] * 1000 / tm["dt_ms"])
    if steps > MAX_STEPS:
        raise ValueError(f"{steps} steps is too many (limit {MAX_STEPS})")
    dt_s = tm["dt_ms"] / 1000

    runs = {}
    for layer, _ in LAYERS[:-1]:
        runs[layer] = _run_once(p, tm, layer, record_all=False)
    full = _run_once(p, tm, "ups", record_all=True)
    runs["ups"] = full
    net, cols = full["net"], full["cols"]
    job, shelf, ups, grid = (net.nodes[k].comp for k in ("TRAIN-1", "PS-1", "UPS-1", "UTIL"))

    # Grid figures per layer, and per stage for the configured run, over the
    # measurement window: steady training, without the job's start-up ramp,
    # for scenarios about the iteration swing; the whole run otherwise.
    m0, m1 = (max(0, min(len(cols["grid_kw"]), round(x / dt_s))) for x in tm["measure"])
    cut = lambda xs: xs[m0:m1]                                   # noqa: E731
    layers, spectra = [], {}
    for layer, label in LAYERS:
        m = metrics(cut(runs[layer]["cols"]["grid_kw"]), dt_s)
        spectra[layer] = m.pop("spectrum", [])
        m["swing_pct"] = m["swing_kw"] / job.max_kw * 100
        layers.append({"id": layer, "label": label, **m})
    stages = {}
    for key, label in (("demand_kw", "GPU demand"), ("rack_kw", "Rack DC busbar"), ("shelf_in_kw", "Shelf AC input"),
                       ("ups_in_kw", "UPS input"), ("grid_kw", "Grid")):
        m = metrics(cut(cols[key]), dt_s)
        m.pop("spectrum", None)
        stages[key] = {"label": label, **m}

    n = len(cols["grid_kw"])
    bucket_n = min(MAX_SERIES, n)
    size = max(1, -(-n // bucket_n))
    series = {"t_s": [i * size * dt_s for i in range(-(-n // size))]}
    for k in SIGNALS:
        series[k] = _envelope(cols[k], bucket_n)
    for layer, _ in LAYERS:
        series[f"grid_{layer}"] = _envelope(runs[layer]["cols"]["grid_kw"], bucket_n)
    series["state"] = [full["states"][i] for i in range(0, n, size)]

    zoom = None
    if tm["zoom"]:
        a, b = (max(0, min(n, round(x / dt_s))) for x in tm["zoom"])
        zoom = {"t_s": [i * dt_s for i in range(a, b)], **{k: cols[k][a:b] for k in SIGNALS},
                **{f"grid_{layer}": runs[layer]["cols"]["grid_kw"][a:b] for layer, _ in LAYERS}}

    compute_kw = job.max_kw * job.p["compute_pct"] / 100
    summary = {
        "racks": job.p["racks"], "rack": job.spec["label"], "fleet_max_kw": job.max_kw,
        "gpu_burn_kwh": job.burn_kwh,
        "gpu_throttled_kwh": job.throttled_kwh,
        # the ramp-up limit delays work: throttled energy at the compute level, as seconds of the job
        "gpu_delay_s": job.throttled_kwh / compute_kw * 3600 if compute_kw > 0 else 0.0,
        "energy_kwh": stages["grid_kw"]["energy_kwh"],
        "energy_unsmoothed_kwh": layers[0]["energy_kwh"],
        "shelf_loss_kwh": shelf.loss_kwh,
        "shelf_capacity_kj": shelf.capacity_kj,
        "shelf_empty_s": shelf.store_empty_s,
        "shelf_full_s": shelf.store_full_s,
        "ups_rated_kw": ups.p["rated_kw"],
        "ups_transfers": ups.transfers,
        "ups_on_battery_s": ups.on_battery_s,
        "ups_min_soc_pct": ups.min_soc_pct,
        "ups_batt_discharged_kwh": ups.battery.discharged_kwh,
        "ups_batt_charged_kwh": ups.battery.charged_kwh,
        "unserved_kwh": ups.unserved_kwh,
        "grid_peak_kw": grid.peak_import_kw,
        "grid_capacity_kw": grid.p["capacity_kw"],
    }
    return {
        "sim": ID,
        "scenario": {k: sc.get(k) for k in ("id", "label", "description")} | tm,
        "params": p,
        "summary": summary,
        "layers": layers,
        "spectra": spectra,
        "stages": stages,
        "series": series,
        "zoom": zoom,
    }


def export(out_dir) -> list:
    """Write describe() and every scenario's default run as JSON, for a static copy of the viewer."""
    import json
    from pathlib import Path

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
