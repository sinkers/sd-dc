#!/usr/bin/env python3
"""Thermal runs for a layout: twin estimate, CFD registration, status, air-load placement (TOOLKIT.md section 12).

    python3 tools/thermal.py twin out/<x>/layout.json [--compare]      # headless digital twin -> twin-estimate run
    python3 tools/thermal.py register-cfd out/<x>/layout.json <case>   # solved CFD case -> cfd-run run
    python3 tools/thermal.py status out/<x>/layout.json [--write]      # print / attach layout.thermal
    python3 tools/thermal.py optimise out/<x>/layout.json [--w-air 1 --w-cable 1] [--sweep] [--out F]

The twin is the public sd-dc digital-twin package (`digital-twin/rom/dthall`, needs numpy): it is run in a
`uv run --with numpy` child so this repo needs nothing installed. It never touches the deployed twin. Nothing here
launches cloud compute; CFD runs are registered after someone runs the case (commands in out/<x>/cfd/status.json).
"""

import argparse
import datetime
import glob
import json
import os
import re
import subprocess
import sys
from pathlib import Path
import pathlib as _pl  # noqa: E402
import sys as _sys  # noqa: E402
_sys.path.insert(0, str(_pl.Path(__file__).resolve().parent))  # tools/ (the refarch package)
from refarch import paths  # noqa: E402

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))
from refarch import thermal as T  # noqa: E402

SDDC = Path(os.environ.get("SDDC") or paths.CODE_ROOT.parent)   # the sd-dc checkout (digital-twin/rom)
ROM = SDDC / "digital-twin" / "rom"


def rel(p):
    return os.path.relpath(p, ROOT)


def load(lp):
    return json.loads(Path(lp).read_text())


def cfg_for(layout):
    sys.path.insert(0, str(HERE))
    import to_cfd
    return to_cfd.config_for(layout, paths.cat("rules", "thermal.yaml"))


def registry(lp):
    p = Path(lp).resolve().parent / "cfd" / "status.json"
    st = json.loads(p.read_text()) if p.exists() else {"schema": "sd-dc/thermal-runs@0.1", "runs": []}
    return p, st


def ensure_case(lp):
    """Run to_cfd if the case/preset is missing or was written for other inputs."""
    import to_cfd
    layout = load(lp)
    h = T.input_hash(T.air_inputs(layout, cfg_for(layout)))
    p, st = registry(lp)
    if (st.get("case") or {}).get("input_hash") != h:
        to_cfd.main([str(lp)])
        p, st = registry(lp)
    return st


def now():
    return datetime.datetime.now().isoformat(timespec="seconds")


def git_sha(path):
    try:
        return subprocess.run(["git", "-C", str(path), "rev-parse", "--short", "HEAD"], capture_output=True,
                              text=True).stdout.strip() or None
    except OSError:
        return None


# ------------------------------------------------------------------------------------------------------- twin

WORKER = r'''
import json, sys
import numpy as np
from dthall import topology, model
from dthall.model import Inputs
from dthall.constants import to_celsius
hall_dir = sys.argv[1]
spec = topology.from_hall_dir(hall_dir)
cfg = json.load(open(hall_dir + "/hall.json"))
fw = cfg["fanwall"]
cap = fw["nameplate_kgs"] / fw["duty_kgs"] if fw.get("duty_kgs") else 1.0
m = model.HallModel(spec)
rmap = cfg.get("rack_map") or {}
out = {"params": spec.notes.get("params") or "packaged params_calibrated.json", "scenarios": {}}
base = Inputs.design(spec)
scen = [("design", [])] + [("N-1 " + n, [n]) for n in spec.module_names]
for name, off in scen:
    inp = base.with_units_off(spec, off) if off else base
    if off:
        n = len(spec.modules)
        inp.airflow_fraction = np.where(inp.unit_on, min(n / (n - len(off)), cap), 0.0)
    st, ob = m.steady_state(inp)
    verdict = m.verdict(ob)
    racks = {}
    for i, r in enumerate(spec.racks):
        rid = rmap.get(r.name)
        racks[r.name] = {"rack": rid, "kw": float(ob.rack_kw[i]), "inlet_c": float(to_celsius(ob.rack_inlet_k[i])),
                         "inlet_peak_c": float(to_celsius(ob.rack_inlet_peak_k[i])),
                         "recirc": float(ob.rack_recirc_fraction[i])}
    out["scenarios"][name] = {"verdict": verdict, "converged": bool(ob.extras["converged"]),
                              "max_derivative": ob.extras["max_derivative_k_per_s"],
                              "it_kw": ob.it_load_kw, "cooling_kw": ob.cooling_kw,
                              "saturated": [spec.module_names[k] for k, s in enumerate(ob.module_saturated) if s],
                              "racks": racks}
print(json.dumps(out))
'''


def run_twin_hall(hall_dir):
    env = dict(os.environ, PYTHONPATH=str(ROM))
    r = subprocess.run(["uv", "run", "--no-project", "--quiet", "--with", "numpy", "python3", "-c", WORKER, str(hall_dir)],
                       capture_output=True, text=True, env=env, cwd=str(ROOT))
    if r.returncode != 0:
        raise SystemExit("twin run failed:\n" + r.stderr[-3000:])
    return json.loads(r.stdout.strip().splitlines()[-1])


def twin_run(lp, compare=False, record=True):
    lp = Path(lp).resolve()
    st = ensure_case(lp)
    layout = load(lp)
    cfg = cfg_for(layout)
    inputs = T.air_inputs(layout, cfg)
    h = T.input_hash(inputs)
    limits = T.rack_limits(layout, cfg)
    per_rack, scen_sum, worst = {}, {}, {}
    cmp_rows = []
    zonal = T.evaluate(layout, inputs, cfg, limits) if compare else None
    for pod in st["case"]["pods"]:
        res = run_twin_hall(ROOT / pod["twin_dir"])
        for name, s in res["scenarios"].items():
            live = [x for x in s["racks"].values() if x["rack"] and x["kw"] > 0]
            key = f"{pod['pod']} {name}"
            scen_sum[key] = {"verdict": s["verdict"][0], "detail": s["verdict"][1], "converged": s["converged"],
                             "max_inlet_c": round(max(x["inlet_c"] for x in live), 2),
                             "max_inlet_peak_c": round(max(x["inlet_peak_c"] for x in live), 2),
                             "saturated": s["saturated"],
                             "over_limit": sorted(x["rack"] for x in live if x["inlet_peak_c"] > limits[x["rack"]][0])}
            for x in live:
                if name == "design":
                    per_rack[x["rack"]] = {"inlet_c": round(x["inlet_c"], 3), "inlet_peak_c": round(x["inlet_peak_c"], 3),
                                           "recirc": round(x["recirc"], 4)}
                w = worst.setdefault(x["rack"], {"inlet_peak_c": -1e9})
                if x["inlet_peak_c"] > w["inlet_peak_c"]:
                    worst[x["rack"]] = {"inlet_peak_c": round(x["inlet_peak_c"], 3), "scenario": name}
                if zonal:
                    zs = zonal["scenarios"].get(key)
                    if zs:
                        z = next(r for r in zs["racks"] if r["rack"] == x["rack"])
                        cmp_rows.append((abs(z["inlet_c"] - x["inlet_c"]), abs(z["inlet_peak_c"] - x["inlet_peak_c"])))
        params = res["params"]
    for rid, w in worst.items():
        if rid in per_rack:
            per_rack[rid]["worst_n1_peak_c"] = w["inlet_peak_c"]
            per_rack[rid]["worst_scenario"] = w["scenario"]
    design = {k: v for k, v in scen_sum.items() if k.endswith(" design")}
    hot = sorted(r for r, v in per_rack.items() if limits[r][0] - v["inlet_peak_c"] < cfg["hot_margin_k"])
    run = {"id": "twin-" + datetime.datetime.now().strftime("%Y%m%dT%H%M%S"), "kind": "twin-estimate", "date": now(),
           "input_hash": h, "tool": f"sd-dc digital-twin dthall @ {git_sha(SDDC)} HallModel.steady_state (headless)",
           "calibration": cfg["calibration"], "params": params,
           "max_inlet_c": max(v["max_inlet_c"] for v in design.values()),
           "max_inlet_peak_c": max(v["max_inlet_peak_c"] for v in design.values()),
           "verdict": "/".join(sorted({v["verdict"] for v in design.values()})),
           "worst_n1_peak_c": max(v["max_inlet_peak_c"] for v in scen_sum.values()),
           "hot_spots": hot, "scenarios": scen_sum, "per_rack": per_rack,
           "note": "reduced-order model, calibrated on another hall; an estimate, not CFD"}
    if cmp_rows:
        run["zonal_vs_twin_k"] = {"max_abs_inlet": round(max(a for a, _ in cmp_rows), 4),
                                  "max_abs_peak": round(max(b for _, b in cmp_rows), 4), "n": len(cmp_rows)}
    if record:
        p, st = registry(lp)
        st["runs"].append(run)
        p.write_text(json.dumps(st, indent=1) + "\n")
        attach_write(lp)
    return run


# -------------------------------------------------------------------------------------------------------- CFD

def _dat_series(path):
    t, v = [], []
    for line in open(path, errors="replace"):
        if line.startswith("#") or not line.strip():
            continue
        bits = line.split()
        try:
            t.append(float(bits[0]))
            v.append(float(bits[1]))
        except (ValueError, IndexError):
            continue
    return t, v


def register_cfd(lp, case):
    lp, case = Path(lp).resolve(), Path(case).resolve()
    layout = load(lp)
    cfg = cfg_for(layout)
    h_now = T.input_hash(T.air_inputs(layout, cfg))
    geo = json.loads((case / "system" / "cfd_export_params.json").read_text())
    par = {}
    for line in (case / "system" / os.environ.get("DCFORGE_CFD_PARAMS_FILE", "caseParameters")).read_text().splitlines():
        b = line.split("#")[0].split()
        if len(b) >= 2:
            par[b[0]] = b[1]
    avg_from = float(par.get("averageFrom", 0))
    tags = geo["racks"]["template"]
    pp = case / "postProcessing"
    per_rack, missing = {}, []
    for tag, rid in tags.items():
        if not rid or rid.startswith("spare"):
            continue
        vals = {}
        for kind in ("inletT", "inletTmax"):
            fs = sorted(glob.glob(str(pp / f"r{tag}_{kind}" / "*" / "surfaceFieldValue.dat")))
            series = [_dat_series(f) for f in fs]
            t = [a for s in series for a in s[0]]
            v = [b for s in series for b in s[1]]
            win = [b for a, b in zip(t, v) if a >= avg_from] or v[-50:]
            vals[kind] = (sum(win) / len(win) - T.KELVIN) if win else None
        if vals.get("inletT") is None:
            missing.append(rid)
            continue
        per_rack[rid] = {"inlet_c": round(vals["inletT"], 3), "inlet_peak_c": round(vals.get("inletTmax") or vals["inletT"], 3),
                         "tag": tag}
    log = next((case / f for f in ("log.buoyantPimpleFoam", "log.buoyantSimpleFoam") if (case / f).exists()), None)
    solver_version, end_time = None, None
    if log:
        txt = log.read_text(errors="replace")
        m = re.search(r"Version:\s*(\S+)", txt) or re.search(r"OpenFOAM-(\S+)", txt)
        solver_version = m.group(1) if m else None
        ts = re.findall(r"^Time = (\S+)", txt, re.M)
        end_time = ts[-1] if ts else None
    cells = None
    cm = case / "log.checkMesh"
    if cm.exists():
        m = re.search(r"cells:\s+(\d+)", cm.read_text(errors="replace"))
        cells = int(m.group(1)) if m else None
    limits = T.rack_limits(layout, cfg)
    run_hash = geo.get("input_hash") or (json.loads((lp.parent / "cfd" / "cfd_input.json").read_text()).get("input_hash"))
    run = {"id": "cfd-" + datetime.datetime.now().strftime("%Y%m%dT%H%M%S"), "kind": "cfd-run", "date": now(),
           "input_hash": run_hash, "case_id": rel(case) if str(case).startswith(str(ROOT)) else str(case),
           "solver": par.get("solver"), "solver_version": solver_version, "end_time": end_time,
           "convergence": f"time-averaged from {avg_from:g} s (transient); check the case report" if avg_from else None,
           "mesh": {"cells": cells, "base_cell_m": float(par.get("cellSize", 0) or 0)},
           "state": "complete" if per_rack and not missing else ("partial" if per_rack else "no-results"),
           "missing_racks": missing, "per_rack": per_rack,
           "max_inlet_c": max((v["inlet_c"] for v in per_rack.values()), default=None),
           "max_inlet_peak_c": max((v["inlet_peak_c"] for v in per_rack.values()), default=None),
           "over_limit": sorted(r for r, v in per_rack.items() if v["inlet_peak_c"] > limits[r][0]),
           "report": next((rel(Path(f)) for f in glob.glob(str(case / "report*.html"))), None)}
    p, st = registry(lp)
    st["runs"].append(run)
    p.write_text(json.dumps(st, indent=1) + "\n")
    th = attach_write(lp)
    print(f"[thermal] registered {run['id']} ({run['state']}, {len(per_rack)} racks); status {th['status']}"
          + ("" if run_hash == h_now else " (case was for other inputs: stale)"))
    return run


# ---------------------------------------------------------------------------------------------- status/attach

def attach_write(lp, write=True):
    lp = Path(lp).resolve()
    layout = load(lp)
    p, st = registry(lp)
    case = None
    if st.get("case"):
        case = {"input_hash": st["case"]["input_hash"], "cfd_input": st["case"]["cfd_input"],
                "pods": st["case"]["pods"]}
    th = T.attach(layout, st.get("runs"), cfg_for(layout), case=case)
    if write:
        lp.write_text(json.dumps(layout, indent=1) + "\n")
    return th


# -------------------------------------------------------------------------------------------------- optimise

def optimise(lp, w_air, w_cable, out, verify=True):
    import copy
    lp = Path(lp).resolve()
    base = load(lp)
    lay = copy.deepcopy(base)
    opts = T._merge(cfg_for(base), {"placement": {"w_air": w_air, "w_cable": w_cable}})
    rec = T.place(lay, opts)
    lay.setdefault("request", {}).setdefault("thermal", {})["placement"] = {"w_air": w_air, "w_cable": w_cable}
    out = Path(out).resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(lay, indent=1) + "\n")
    if verify:
        import to_cfd
        to_cfd.main([str(out), "--no-generate"])
    return rec


def _layout_cfd_dir(lp):
    return Path(lp).resolve().parent / "cfd"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    paths.add_args(ap)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("twin")
    p.add_argument("layout")
    p.add_argument("--compare", action="store_true", help="also report zonal model vs twin differences")
    p = sub.add_parser("register-cfd")
    p.add_argument("layout")
    p.add_argument("case")
    p = sub.add_parser("status")
    p.add_argument("layout")
    p.add_argument("--write", action="store_true")
    p = sub.add_parser("optimise")
    p.add_argument("layout")
    p.add_argument("--w-air", type=float, default=1.0)
    p.add_argument("--w-cable", type=float, default=1.0)
    p.add_argument("--out")
    a = paths.apply_args(ap.parse_args(argv))
    if a.cmd == "twin":
        r = twin_run(a.layout, compare=a.compare)
        print(json.dumps({k: v for k, v in r.items() if k not in ("per_rack", "scenarios")}, indent=1))
        for k, s in r["scenarios"].items():
            print(f"  {k:16s} {s['verdict']:8s} max inlet {s['max_inlet_c']:.2f} C, peak {s['max_inlet_peak_c']:.2f} C"
                  + (f", over limit {s['over_limit']}" if s["over_limit"] else ""))
    elif a.cmd == "register-cfd":
        register_cfd(a.layout, a.case)
    elif a.cmd == "status":
        th = attach_write(a.layout, write=a.write)
        print(json.dumps({k: th[k] for k in ("status", "status_label", "input_hash", "latest", "hot_spots", "verdict")},
                         indent=1))
    elif a.cmd == "optimise":
        name = Path(a.layout).resolve().parent.name
        out = a.out or str(paths.out_dir() / "thermal" / f"{name}-wa{a.w_air:g}-wc{a.w_cable:g}" / "layout.json")
        rec = optimise(a.layout, a.w_air, a.w_cable, out)
        print(json.dumps({k: v for k, v in rec.items() if k not in ("moved",)}, indent=1, default=str)[:4000])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
