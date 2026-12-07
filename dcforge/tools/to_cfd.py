#!/usr/bin/env python3
"""Layout -> CFD case input + digital-twin hall preset (stream H, TOOLKIT.md section 12).

    python3 tools/to_cfd.py out/<x>/layout.json [--out out/<x>/cfd] [--config <thermal.yaml>] [--data DIR] [--project DIR] [--no-generate]

Writes, per pod (two rows facing one hot aisle), under out/<x>/cfd/:

  cfd_input.json                 sd-dc/cfd-hall-input@0.1: every air input (rack footprints and positions, heat to
                                 air, airflow m3/s and CFM with basis, containment, fan walls with capacities and
                                 duty, supply temperature, limits) and the input hash runs are matched against
  <pod>/case/                    STL-driven OpenFOAM case in the FreeCAD export contract an STL case generator reads
                                 (system/cfd_export_params.json + constant/triSurface/*.stl + the solver parameter
                                 file, make_dicts hook -> $DCFORGE_CFD_GENERATOR; case template files from
                                 $DCFORGE_CFD_CASE_TEMPLATE; neither ships with dcforge). Runs with the
                                 public sd-dc cfd-cabinet-cooling run.sh / remote/ec2-run.sh unchanged.
  <pod>/case-hall/               the same pod as parameters for the public parametric case-hall
                                 (system/hallParameters + rack_loads.csv; see the proposal: make_hall_dicts.py reads
                                 one uniform rackLoad_kW today)
  twin/<hall>/                   digital-twin hall directory (hall.json + export_params.json [+ params]) so
                                 `dthall run --hall <hall>` runs the layout locally
  status.json                    the run registry (runs[] kept; case record refreshed)

Nothing here launches cloud compute. The EC2 command and the cost/time estimate are written to status.json.
"""

import argparse
import datetime
import json
import math
import os
import shutil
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

# STL case generator and its template (not part of dcforge; e.g. a project's own generator). Unset = the STL case is
# written without the solver dictionaries and --no-generate is implied.
_GEN = os.environ.get("DCFORGE_CFD_GENERATOR")
CFD_GEN = Path(_GEN).expanduser() if _GEN else None
_TPL = os.environ.get("DCFORGE_CFD_CASE_TEMPLATE")
CFD_CASE = Path(_TPL).expanduser() if _TPL else None
CFD_PARAMS_FILE = os.environ.get("DCFORGE_CFD_PARAMS_FILE", "caseParameters")   # file name the generator reads
# Twin ROM parameter files per calibration name, from the project overlay: <project>/twin/params_<calibration>.json
SDDC = Path(os.environ.get("SDDC") or paths.CODE_ROOT.parent)   # the sd-dc checkout (digital-twin, cfd-cabinet-cooling)

# Reference hall run for the estimate: 4.10 M cells, 30 s transient buoyantPimpleFoam, 406 min on c8g.48xlarge
# on-demand at $9.96/h.
REF = {"cells": 4.10e6, "minutes": 406.0, "usd_per_h": 9.96, "instance": "c8g.48xlarge",
       "basis": "scaled by cell count from a reference open-top hall run (4.10 M cells, 30 s buoyantPimpleFoam, "
                "406 min on c8g.48xlarge on-demand at $9.96/h)"}
REF_BASE_CELLS = 1.067e6  # that run's background cells at 0.10 m (27.1 x 8.2 x 4.8 m domain); refined / base = 3.84


def load_config(path):
    over = {}
    if path and Path(path).exists():
        try:
            import yaml
            over = yaml.safe_load(Path(path).read_text()) or {}
        except ImportError:
            print(f"[to_cfd] PyYAML missing; {path} ignored, defaults used", file=sys.stderr)
    return over


def config_for(layout, path):
    """Public thermal config (or --config), then the project overlay's thermal.yaml, then request.thermal."""
    base = load_config(path or paths.cat("rules", "thermal.yaml"))
    proj = paths.project_root()
    if proj:
        base = T._merge(base, load_config(proj / "thermal.yaml"))
    over = T._merge(base, (layout.get("request") or {}).get("thermal") or {})
    return T.config_from(over)


# ------------------------------------------------------------------------------------------------------ STL

def box(name, lo, hi):
    x0, y0, z0 = lo
    x1, y1, z1 = hi
    v = [(x0, y0, z0), (x1, y0, z0), (x1, y1, z0), (x0, y1, z0), (x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1)]
    return poly(name, v, [(0, 3, 2, 1), (4, 5, 6, 7), (0, 1, 5, 4), (2, 3, 7, 6), (1, 2, 6, 5), (3, 0, 4, 7)])


def poly(name, v, quads):
    out = [f"solid {name}"]
    for q in quads:
        for tri in ((q[0], q[1], q[2]), (q[0], q[2], q[3])):
            out.append("  facet normal 0 0 0\n    outer loop")
            out += ["      vertex %.6f %.6f %.6f" % v[i] for i in tri]
            out.append("    endloop\n  endfacet")
    out.append(f"endsolid {name}")
    return "\n".join(out) + "\n"


def face(name, lo, hi):
    flat = [i for i in range(3) if abs(hi[i] - lo[i]) < 1e-12][0]
    u, w = [i for i in range(3) if i != flat]

    def p(a, b):
        q = list(lo)
        q[u], q[w] = a, b
        return tuple(q)
    v = [p(lo[u], lo[w]), p(hi[u], lo[w]), p(hi[u], hi[w]), p(lo[u], hi[w])]
    out = [f"solid {name}"]
    for tri in ((0, 1, 2), (0, 2, 3)):
        out.append("  facet normal 0 0 0\n    outer loop")
        out += ["      vertex %.6f %.6f %.6f" % v[i] for i in tri]
        out.append("    endloop\n  endfacet")
    out.append(f"endsolid {name}")
    return "\n".join(out) + "\n"


def m(*xyz):
    return tuple(round(c * 0.001, 6) for c in xyz)


# -------------------------------------------------------------------------------------------------- geometry

def pod_geometry(layout, pod, inputs, cfg):
    """Export-contract geometry for one pod (mm, room origin at its south-west corner)."""
    h = layout["hall"]
    rows = {r["id"]: r for r in h["rows"]}
    racks = {r["id"]: r for r in layout["racks"]}
    rk = {r["id"]: r for r in inputs["racks"]}
    cooler = next(c for c in inputs["coolers"] if c["pod"] == pod["id"])
    c = cfg["cooling"]
    mod = cooler["module"]
    ra, rb = rows[pod["rows"]["A"]], rows[pod["rows"]["B"]]
    # cold aisles on the outer faces of the pod (fallback: the hall perimeter)
    cold = {a["id"]: a for a in h.get("aisles") or [] if a.get("kind") == "cold"}
    ya0 = min([a["y0"] for a in cold.values() if ra["id"] in (a.get("rows") or [])] or [ra["y0"] - 1200])
    yb1 = max([a["y1"] for a in cold.values() if rb["id"] in (a.get("rows") or [])] or [rb["y1"] + 1200])
    if len(T.pods(layout)[0]) == 1:  # one pod: the whole hall (perimeter included) is the room
        ya0, yb1 = 0.0, float(h["extent_mm"]["d"])
    dy = -ya0
    x_lo = min(ra["x0"], rb["x0"])
    x_hi = max(ra["x1"], rb["x1"])
    w = racks[next(iter(pod["slots"].values()))]["position"]["w_mm"]
    pod_len = len(pod["columns"]) * w
    x_hi = max(x_hi, x_lo + pod_len)
    end = c["rear_gap_mm"] + mod["d_mm"] + c["clearance_mm"]
    dx = end - x_lo
    room_x = [0.0, round(x_hi + dx + end, 1)]
    room_y = [0.0, round(yb1 + dy, 1)]
    room = cfg["room"]
    rack_u = max(r.get("rack_u") or 42 for r in layout["racks"])
    rack_h = room.get("rack_h_mm") or math.ceil(rack_u * 44.45 / 100.0) * 100.0

    def face_y(row):
        return (row["y0"], row["y1"]) if row["front"] == "N" else (row["y1"], row["y0"])
    ai, ae = face_y(ra)
    bi, be = face_y(rb)
    fw_w = cooler["units_per_end"] * mod["w_mm"]
    yc = (room_y[1]) / 2.0
    fw_y = [max(0.0, yc - fw_w / 2.0), min(room_y[1], yc + fw_w / 2.0)]
    top = cooler["modules_stacked"] * mod["h_mm"]
    plenum = room["plenum_floor_mm"]
    hac_x = [x_lo + dx, x_lo + dx + pod_len]
    sched, tags, slot_tag = {}, {}, {}
    for tag in ("A", "B"):
        for pos in range(len(pod["columns"])):
            rid = pod["slots"].get((tag, pos))
            num = f"{tag}{pos + 1:02d}"
            key = f"{num}-{rid}" if rid else f"{num}-SPARE"
            sched[key] = round(rk[rid]["air_kw"], 3) if rid else 0.0
            tags[key] = rid
            slot_tag[num] = rid
    geo = {
        "units_model": "mm", "units_stl": "m", "scale": 0.001,
        "source": f"ref-arch tools/to_cfd.py from {layout.get('architecture', {}).get('id') or ''} layout, {pod['id']}",
        "variant": f"{pod['id']}: rows {pod['rows']['A']} (A) and {pod['rows']['B']} (B) around {pod['aisle']}",
        "x_shift_mm": dx, "y_shift_mm": dy,
        "room": {"x": room_x, "y": room_y, "eave": room["eave_mm"], "apex": room["apex_mm"], "shell_t": 100.0},
        "fanwall": {"w_x": [c["rear_gap_mm"], c["rear_gap_mm"] + mod["d_mm"]],
                    "e_x": [room_x[1] - c["rear_gap_mm"] - mod["d_mm"], room_x[1] - c["rear_gap_mm"]],
                    "y": fw_y, "top": top, "module_split": mod["h_mm"],
                    "unit": f"{cooler['units_per_end']} x {cooler['modules_stacked']}-high {mod['name']} per end, "
                            f"{cooler['modules_per_end'] * mod['capacity_kw']:g} kW and "
                            f"{cooler['modules_per_end'] * mod['airflow_m3h']:g} m3/h per end, rear return / front discharge"},
        "bulkhead": {"t": 80.0, "tops": [plenum], "note": "full height to the plenum deck at the fan wall faces"},
        "pod_origin": [hac_x[0], ai + dy, 0.0],
        "racks": {"rows": {"A": {"intake_y": ai + dy, "exhaust_y": ae + dy},
                           "B": {"intake_y": bi + dy, "exhaust_y": be + dy}},
                  "h": rack_h, "w": w, "d": abs(ae - ai), "pitch": w, "per_row": len(pod["columns"]),
                  "u": f"{rack_u}U", "template": {k: (v or "spare (empty slot, 0 kW)") for k, v in tags.items()}},
        "hac": {"x": hac_x, "y": sorted([ae + dy, be + dy]), "door_h": rack_h, "door_t": 60.0,
                "baffle_z": [rack_h, plenum - 40.0], "baffle_t": 70.0,
                "scheme": "open-top hot aisle sealed to a return plenum deck (plenum-deck arrangement): end doors full "
                          "rack height, aisle-side baffles from rack top to the deck",
                "layout_containment": h.get("containment")},
        "mesh_hint": {"base_cell_mm": 100, "domain": [room_x, room_y, [0, room["apex_mm"]]]},
        "rack_schedule_kw": sched,
    }
    return geo, tags, slot_tag, cooler


def write_stls(tri, geo):
    tri.mkdir(parents=True, exist_ok=True)
    (x0, x1), (y0, y1) = geo["room"]["x"], geo["room"]["y"]
    eave, apex, t = geo["room"]["eave"], geo["room"]["apex"], geo["room"]["shell_t"]
    ym = (y0 + y1) / 2

    def wedge(name, ya, yb, za, zb):
        # closed solid between the roof slope (za at ya -> zb at yb) and z = apex + t
        zt = apex + t
        v = [m(x0 - t, ya, za), m(x1 + t, ya, za), m(x1 + t, yb, zb), m(x0 - t, yb, zb),
             m(x0 - t, ya, zt), m(x1 + t, ya, zt), m(x1 + t, yb, zt), m(x0 - t, yb, zt)]
        return poly(name, v, [(0, 3, 2, 1), (4, 5, 6, 7), (0, 1, 5, 4), (2, 3, 7, 6), (1, 2, 6, 5), (3, 0, 4, 7)])
    (tri / "room_shell.stl").write_text(
        box("room_floor", m(x0 - t, y0 - t, -t), m(x1 + t, y1 + t, 0))
        + box("room_wall_s", m(x0 - t, y0 - t, 0), m(x1 + t, y0, eave))
        + box("room_wall_n", m(x0 - t, y1, 0), m(x1 + t, y1 + t, eave))
        + box("room_wall_w", m(x0 - t, y0, 0), m(x0, y1, apex))
        + box("room_wall_e", m(x1, y0, 0), m(x1 + t, y1, apex))
        + wedge("room_roof_s", y0 - t, ym, eave, apex)
        + wedge("room_roof_n", ym, y1 + t, apex, eave))
    rows = geo["racks"]["rows"]
    w, H = geo["racks"]["w"], geo["racks"]["h"]
    hx0 = geo["hac"]["x"][0]
    bodies, intakes, exhausts = [], [], []
    for tag in geo["rack_schedule_kw"]:
        num = tag.split("-")[0]
        row, i = num[0], int(num[1:3]) - 1
        rx0, rx1 = hx0 + i * w, hx0 + (i + 1) * w
        r = rows[row]
        ylo, yhi = sorted((r["intake_y"], r["exhaust_y"]))
        bodies.append(box(f"rack_{tag}", m(rx0, ylo, 0), m(rx1, yhi, H)))
        intakes.append(face(f"rack_{tag}_intake", m(rx0, r["intake_y"], 0), m(rx1, r["intake_y"], H)))
        exhausts.append(face(f"rack_{tag}_exhaust", m(rx0, r["exhaust_y"], 0), m(rx1, r["exhaust_y"], H)))
    (tri / "racks_body.stl").write_text("".join(bodies))
    (tri / "racks_intake.stl").write_text("".join(intakes))
    (tri / "racks_exhaust.stl").write_text("".join(exhausts))
    fw = geo["fanwall"]
    split, top = fw["module_split"], fw["top"]
    nmod = int(round(top / split))
    for end, (fx0, fx1) in (("w", fw["w_x"]), ("e", fw["e_x"])):
        (tri / f"fanwall_{end}_body.stl").write_text(box(f"fanwall_{end}", m(fx0, fw["y"][0], 0), m(fx1, fw["y"][1], top)))
        sx, ix = (fx1, fx0) if end == "w" else (fx0, fx1)
        for k in range(nmod):
            z0, z1 = k * split, (k + 1) * split
            (tri / f"fw_{end}_supply_m{k + 1}.stl").write_text(
                face(f"fw_{end}_supply_m{k + 1}", m(sx, fw["y"][0], z0), m(sx, fw["y"][1], z1)))
            (tri / f"fw_{end}_intake_m{k + 1}.stl").write_text(
                face(f"fw_{end}_intake_m{k + 1}", m(ix, fw["y"][0], z0), m(ix, fw["y"][1], z1)))
    hac = geo["hac"]
    d, bt = hac["door_t"], hac["baffle_t"]
    (hx0_, hx1), (hy0, hy1) = hac["x"], hac["y"]
    bz0, bz1 = hac["baffle_z"]
    (tri / "hac.stl").write_text(
        box("hac_door_w", m(hx0_ - d, hy0, 0), m(hx0_, hy1, H))
        + box("hac_door_e", m(hx1, hy0, 0), m(hx1 + d, hy1, H))
        + box("hac_baffle_a", m(hx0_, hy0, bz0), m(hx1, hy0 + bt, bz1))
        + box("hac_baffle_b", m(hx0_, hy1 - bt, bz0), m(hx1, hy1, bz1)))
    bt = geo["bulkhead"]["t"]
    btop = geo["bulkhead"]["tops"][0]
    wx, ex = fw["w_x"][1], fw["e_x"][0]
    solids = []
    if fw["y"][0] > y0:
        solids += [box("bh_w_s", m(wx, y0, 0), m(wx + bt, fw["y"][0], btop)),
                   box("bh_e_s", m(ex - bt, y0, 0), m(ex, fw["y"][0], btop))]
    if fw["y"][1] < y1:
        solids += [box("bh_w_n", m(wx, fw["y"][1], 0), m(wx + bt, y1, btop)),
                   box("bh_e_n", m(ex - bt, fw["y"][1], 0), m(ex, y1, btop))]
    (tri / f"bulkheads_h{int(btop)}.stl").write_text("".join(solids) or box("bh_none", m(x0, y0, -2 * t), m(x0 + 1, y0 + 1, -t)))


def stl_case_parameters(geo, cooler, cfg, throttle, limits_c):
    mod = cooler["module"]
    st = cooler["modules_stacked"]
    lines = [
        "# GENERATED by dcforge tools/to_cfd.py - edit catalogue/rules/thermal.yaml or the layout and re-run instead.",
        "# Solver-side parameters for the STL case generator ($DCFORGE_CFD_GENERATOR); geometry is in",
        "# system/cfd_export_params.json and constant/triSurface/*.stl.",
        "cellSize            0.10",
        "thinPlateLevel      2",
        f"modulesPerEnd       {st}         # stacked tiers per end; each tier spans all {cooler['units_per_end']} unit(s) of the bank",
        f"unitAirflow_m3h     {cooler['modules_per_end'] * mod['airflow_m3h']:g}    # PER END",
        f"unitCapacity_kW     {cooler['modules_per_end'] * mod['capacity_kw']:g}    # PER END",
        f"supplyTemp_C        {cfg['supply_temp_c']:g}",
        f"serverDeltaT_K      {cfg['design_delta_t_k']:g}",
        f"bulkhead            h{int(geo['bulkhead']['tops'][0])}",
        "gantry              0         # no overhead structure in a generated layout",
        "intakeBands         4",
        "crossHeadClearance  0",
        f"plenumFloorZ        {cfg['room']['plenum_floor_mm'] / 1000.0:g}",
        "plenumDeckThickness 0.05",
        "sealPodEnds         1",
        f"supplyThrottle      {throttle:.3f}     # rack draw at dT x (1 + duty_margin) / nameplate",
        "unitsOff            none      # N-1: W1 (lower tier, west) etc.",
        f"allowableMax_C      {limits_c[0]:g}    # user-configured class {cfg['inlet_class']} numbers (thermal config)",
        f"recommendedMax_C    {limits_c[1]:g}",
        "solver              buoyantPimpleFoam",
        "endTime             30.0",
        "averageFrom         18.0",
        "maxCo               3.0",
        "maxDeltaT           0.05",
        "writeEvery          15.0",
        "iterations          4000",
        "writeInterval       500",
        "functionInterval    10",
        "numberOfSubdomains  8         # ec2-run.sh rewrites decomposeParDict for the instance",
        "fanStiffness        200",
        "reconstruct         1",
    ]
    return "\n".join(lines) + "\n"


def hall_parameters(pod_geo, cooler, cfg, mean_kw, n, limits_c):
    """case-hall (public, parametric) view of the same pod."""
    mod = cooler["module"]
    g = pod_geo
    side = g["racks"]["rows"]["A"]["intake_y"] - g["room"]["y"][0]
    hot = abs(g["hac"]["y"][1] - g["hac"]["y"][0])
    return "\n".join([
        "# GENERATED by ref-arch tools/to_cfd.py for the public cfd-cabinet-cooling case-hall (make_hall_dicts.py).",
        "# make_hall_dicts.py applies ONE rackLoad_kW to every rack: rackLoad_kW below is the pod mean. The per-rack",
        "# loads are in rack_loads.csv beside this case, for when the generator reads them (see the H proposal).",
        "cellSize            0.05", f"hallWidth           {g['room']['y'][1] / 1000.0:g}",
        f"sideAisle           {side / 1000.0:g}", f"plenumFloorZ        {cfg['room']['plenum_floor_mm'] / 1000.0:g}",
        "plenumHeight        1.0",
        f"unitWidth           {cooler['units_per_end'] * mod['w_mm'] / 1000.0:g}", f"unitDepth           {mod['d_mm'] / 1000.0:g}",
        f"unitHeight          {cooler['modules_stacked'] * mod['h_mm'] / 1000.0:g}",
        f"modulesPerUnit      {cooler['modules_stacked']}", "supplyZ0            0.2", "supplyZ1            1.9",
        f"unitAirflow_m3h     {mod['airflow_m3h'] * cooler['units_per_end']:g}   # per module tier",
        f"unitCapacity_kW     {mod['capacity_kw'] * cooler['units_per_end']:g}", f"supplyTemp_C        {cfg['supply_temp_c']:g}",
        "intakeSide          rear", f"rearGap             {cfg['cooling']['rear_gap_mm'] / 1000.0:g}",
        "nUnitsPerEnd        1", "unitGap             0", "unitsOff",
        f"allowableMax_C      {limits_c[0]:g}", f"recommendedMax_C    {limits_c[1]:g}",
        f"clearance           {cfg['cooling']['clearance_mm'] / 1000.0:g}",
        f"nRacksPerRow        {n}", f"rackPitch           {g['racks']['w'] / 1000.0:g}",
        f"rackDepth           {g['racks']['d'] / 1000.0:g}", f"rackHeight          {min(g['racks']['h'], 2000) / 1000.0:g}",
        f"hotAisleWidth       {hot / 1000.0:g}", f"rackLoad_kW         {mean_kw:.2f}",
        f"serverDeltaT_K      {cfg['design_delta_t_k']:g}", "containmentGap      0.1",
        "endBulkhead         1", "sealEndDoors        1", "reconstruct         0", "fanStiffness        50", ""])


def estimate(geo, cell_m=0.10):
    (x0, x1), (y0, y1) = geo["room"]["x"], geo["room"]["y"]
    vol = (x1 - x0) * (y1 - y0) * geo["room"]["apex"] / 1e9
    base = vol / cell_m ** 3
    cells = base * (REF["cells"] / REF_BASE_CELLS)
    mins = REF["minutes"] * cells / REF["cells"]
    usd = mins / 60.0 * REF["usd_per_h"]
    return {"cells_est": round(cells, -4), "instance": REF["instance"], "minutes_est": round(mins),
            "usd_on_demand_est": round(usd), "usd_spot_note": "spot is cheaper but reclaims cost "
            "restarts; price not checked today", "basis": REF["basis"]}


# ------------------------------------------------------------------------------------------------------ main

def rack_class(rid, kw):
    if rid is None:
        return "spare"
    if rid.startswith("C"):
        return "b300" if kw >= 25 else "hd"
    return "net"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    paths.add_args(ap)
    ap.add_argument("layout")
    ap.add_argument("--out", help="default: <layout dir>/cfd")
    ap.add_argument("--config", default=None, help="thermal config (default: the data repo catalogue/rules/thermal.yaml)")
    ap.add_argument("--no-generate", action="store_true", help="do not run the case's make_dicts to check it")
    a = paths.apply_args(ap.parse_args(argv))
    lp = Path(a.layout).resolve()
    layout = json.loads(lp.read_text())
    cfg = config_for(layout, a.config)
    out = Path(a.out).resolve() if a.out else lp.parent / "cfd"
    out.mkdir(parents=True, exist_ok=True)
    inputs = T.air_inputs(layout, cfg)
    h = T.input_hash(inputs)
    limits = T.rack_limits(layout, cfg)
    cls = cfg["classes"][cfg["inlet_class"]]
    pl, unpaired = T.pods(layout)
    name = lp.parent.name
    rel = lambda p: os.path.relpath(p, ROOT)  # noqa: E731
    pods_out = []
    for pod in pl:
        geo, tags, slot_tag, cooler = pod_geometry(layout, pod, inputs, cfg)
        pm = T.pod_model(layout, pod, inputs, cfg)
        frac_twin, demand_twin, name_twin = T.duty_fraction(pm, cfg, cfg["supply_temp_c"], cfg["design_delta_t_k"])
        # CFD rack fans hold kW / (cp dT) (fan stiffness 200), so its throttle uses the plain design draw
        rho = T.density(cfg["supply_temp_c"] + T.KELVIN)
        demand_cfd = sum(kw * 1000.0 / (T.CP * cfg["design_delta_t_k"]) for _, _, _, kw in pm["racks"])
        name_cfd = cooler["modules_total"] * cooler["module"]["airflow_m3h"] / 3600.0 * rho
        throttle = min(1.0, demand_cfd * (1 + cfg["cooling"]["duty_margin"]) / name_cfd)
        pdir = out / pod["id"]
        # -- STL-driven case
        case = pdir / "case"
        if case.exists():
            shutil.rmtree(case)
        (case / "system").mkdir(parents=True)
        (case / "system" / "cfd_export_params.json").write_text(json.dumps(geo, indent=1) + "\n")
        (case / "system" / CFD_PARAMS_FILE).write_text(
            stl_case_parameters(geo, cooler, cfg, throttle, (cls["allowable_max_c"], cls["recommended_max_c"])))
        write_stls(case / "constant" / "triSurface", geo)
        if CFD_CASE and CFD_CASE.is_dir():
            for f in ("g", "thermophysicalProperties", "turbulenceProperties"):
                if (CFD_CASE / "constant" / f).exists():
                    shutil.copy(CFD_CASE / "constant" / f, case / "constant" / f)
            for f in ("Allrun", "Allclean"):
                if (CFD_CASE / f).exists():
                    shutil.copy(CFD_CASE / f, case / f)
        (case / "mesh_only.sh").write_text(
            "#!/bin/sh\n# Mesh only (no solve): the local smoke test. Runs inside opencfd/openfoam-default:2406.\n"
            "cd \"${0%/*}\" || exit 1\n. \"${WM_PROJECT_DIR:?}/bin/tools/RunFunctions\"\nset -e\n"
            "runApplication blockMesh\nrunApplication decomposePar\nrunParallel snappyHexMesh -overwrite\n"
            "runParallel -s patches topoSet -dict system/topoSetDict.patches\nrunParallel createPatch -overwrite\n"
            "runParallel -s baffles topoSet -dict system/topoSetDict.baffles\nrunParallel createBaffles -overwrite\n"
            "runParallel -s racks topoSet -dict system/topoSetDict.racks\nrunParallel checkMesh -constant\n")
        os.chmod(case / "mesh_only.sh", 0o755)
        gen_report = None
        if CFD_GEN:
            gen_rel = os.path.relpath(CFD_GEN, case)
            (case / "make_dicts").write_text(
                "#!/bin/sh\n# Case-local generator hook (dcforge tools/to_cfd.py). The public sd-dc cfd-cabinet-cooling run.sh\n"
                "# and remote/ec2-run.sh run this instead of their built-in generators.\n"
                f"here=\"$(cd \"$(dirname \"$0\")\" && pwd)\"\nexec python3 \"$here/{gen_rel}\" \"${{1:-$here}}\"\n")
            os.chmod(case / "make_dicts", 0o755)
        if CFD_GEN and not a.no_generate:
            r = subprocess.run([str(case / "make_dicts"), str(case)], capture_output=True, text=True)
            gen_report = {"ok": r.returncode == 0, "output": (r.stdout + r.stderr).strip().splitlines()[-40:]}
        # -- parametric case-hall view
        ch = pdir / "case-hall" / "system"
        ch.mkdir(parents=True, exist_ok=True)
        live = [kw for kw in geo["rack_schedule_kw"].values()]
        (ch / "hallParameters").write_text(hall_parameters(geo, cooler, cfg, sum(live) / len(live),
                                                           len(pod["columns"]), (cls["allowable_max_c"], cls["recommended_max_c"])))
        (pdir / "case-hall" / "rack_loads.csv").write_text(
            "name,rack,kW\n" + "".join(f"r{k[0]}{int(k[1:3]) - 1:02d},{tags[k] or 'SPARE'},{v}\n"
                                       for k, v in geo["rack_schedule_kw"].items()))
        # -- twin hall directory
        hall = f"{name}-{pod['id']}"
        tw = out / "twin" / hall
        tw.mkdir(parents=True, exist_ok=True)
        (tw / "export_params.json").write_text(json.dumps(geo, indent=1) + "\n")
        mod_kgs = cooler["module"]["airflow_m3h"] / 3600.0 * rho
        hj = {
            "_comment": f"GENERATED by dcforge tools/to_cfd.py from {rel(lp)} ({pod['id']}), input hash {h}. "
                        f"Fan walls run at duty ({frac_twin:.3f} of nameplate: modelled rack draw x "
                        f"{1 + cfg['cooling']['duty_margin']:g}); the twin takes duty as 100 % fan speed. ROM "
                        f"coefficients: {cfg['calibration']} calibration, NOT fitted to this hall.",
            "name": hall.upper(), "export": "export_params.json",
            "schedule": {num: [round(geo["rack_schedule_kw"][f"{num}-{rid or 'SPARE'}"], 3),
                               rack_class(rid, geo["rack_schedule_kw"][f"{num}-{rid or 'SPARE'}"])]
                         for num, rid in slot_tag.items()},
            "rack_map": {num: rid for num, rid in slot_tag.items()},
            "fanwall": {"per_end_m3h": cooler["modules_per_end"] * cooler["module"]["airflow_m3h"],
                        "per_end_kw": cooler["modules_per_end"] * cooler["module"]["capacity_kw"],
                        "modules_per_end": cooler["modules_per_end"], "duty_kgs": round(frac_twin * mod_kgs, 4),
                        "nameplate_kgs": round(mod_kgs, 4)},
            "supply_temp_c": cfg["supply_temp_c"], "design_delta_t_k": cfg["design_delta_t_k"],
            "recommended_max_c": cls["recommended_max_c"], "allowable_max_c": cls["allowable_max_c"],
            "geometry": "geometry", "input_hash": h,
        }
        proj = paths.project_root()
        tp = proj / "twin" / f"params_{cfg['calibration']}.json" if proj else None
        if tp and tp.exists():   # a project calibration's own twin ROM parameters
            shutil.copy(tp, tw / "params.json")
            hj["params"] = "params.json"
        (tw / "hall.json").write_text(json.dumps(hj, indent=1) + "\n")
        est = estimate(geo)
        cmd_case = str(case)
        pods_out.append({
            "pod": pod["id"], "rows": pod["rows"], "aisle": pod["aisle"], "case_dir": rel(case),
            "case_hall_dir": rel(pdir / "case-hall"), "twin_hall": hall, "twin_dir": rel(tw),
            "room_mm": {"x": geo["room"]["x"], "y": geo["room"]["y"], "eave": geo["room"]["eave"],
                        "apex": geo["room"]["apex"]},
            "fanwall": {k: cooler[k] for k in ("modules_per_end", "units_per_end", "modules_stacked", "modules_total",
                                                "capacity_kw_total", "capacity_kw_n_minus_1", "airflow_m3h_total",
                                                "redundancy", "fits_hall_depth", "bank_width_mm", "basis")},
            "air_kw": round(sum(geo["rack_schedule_kw"].values()), 2),
            "duty": {"twin_fraction": round(frac_twin, 4), "twin_rack_draw_kgs": round(demand_twin, 2),
                     "cfd_throttle": round(throttle, 4), "cfd_rack_draw_kgs": round(demand_cfd, 2),
                     "nameplate_kgs": round(name_cfd, 2)},
            "generator": gen_report,
            "estimate": est,
            "commands": {
                "twin_headless": f"python3 tools/thermal.py twin {rel(lp)}",
                "twin_interactive": (f"DTHALL_HALLS_DIR={out / 'twin'} PYTHONPATH={SDDC}/digital-twin/rom uv run --no-project "
                                     f"--with numpy --with websockets python3 -m dthall.cli run --hall {hall}"),
                "cfd_mesh_smoke_local": (f"docker run --rm -u $(id -u):$(id -g) -v {cmd_case}:/case "
                                         "opencfd/openfoam-default:2406 bash -lc 'cd /case && ./mesh_only.sh'   "
                                         "# on a copy with cellSize 0.20 + thinPlateLevel 1 for a minutes-long check"),
                "cfd_ec2": (f"cd {SDDC}/cfd-cabinet-cooling && AWS_PROFILE=<your profile> REGION=<your region> "
                            f"TYPE={est['instance']} ./remote/ec2-run.sh {cmd_case}   # "
                            "Spot by default; NOT run by this tool"),
                "register_after": f"python3 tools/thermal.py register-cfd {rel(lp)} {rel(case)}",
            },
        })
        print(f"[to_cfd] {pod['id']}: {len(geo['rack_schedule_kw'])} rack positions, {pods_out[-1]['air_kw']} kW to air, "
              f"{cooler['modules_total']} fan wall modules ({cooler['redundancy']}), case {rel(case)}, twin {hall}"
              + ("" if not gen_report else f", generator {'OK' if gen_report['ok'] else 'FAILED'}"))
        if gen_report and not gen_report["ok"]:
            print("\n".join(gen_report["output"]), file=sys.stderr)
    doc = {"schema": "sd-dc/cfd-hall-input@0.1", "layout": rel(lp), "input_hash": h,
           "written": datetime.datetime.now().isoformat(timespec="seconds"),
           "limits": {"class": cfg["inlet_class"], "basis": cfg["limit_basis"], "classes_note": cfg["classes"]["_note"],
                      "per_rack": {k: {"limit_c": v[0], "basis": v[1]} for k, v in limits.items()}},
           "inputs": inputs, "pods": pods_out, "unpaired_rows": unpaired,
           "notes": ["Rows not paired by a hot aisle are not modelled (neither tool has a single-row pod).",
                     "The CFD case uses the plenum-deck arrangement (open-top hot aisle sealed to a plenum deck); the "
                     "layout's containment kind is recorded but both tools model a hot aisle between two rows.",
                     "Rack airflow in both tools is heat / (cp x design dT); the device-based airflow here is for "
                     "comparison until the per-rack airflow proposal lands."]}
    (out / "cfd_input.json").write_text(json.dumps(doc, indent=1) + "\n")
    st_path = out / "status.json"
    st = json.loads(st_path.read_text()) if st_path.exists() else {"schema": "sd-dc/thermal-runs@0.1", "runs": []}
    st["layout"] = rel(lp)
    st["case"] = {"input_hash": h, "written": doc["written"], "cfd_input": rel(out / "cfd_input.json"),
                  "pods": [{k: p[k] for k in ("pod", "case_dir", "twin_hall", "twin_dir", "estimate", "commands")}
                           for p in pods_out]}
    st_path.write_text(json.dumps(st, indent=1) + "\n")
    print(f"[to_cfd] {rel(out / 'cfd_input.json')} input hash {h}; registry {rel(st_path)} ({len(st['runs'])} runs)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
