"""Calibrate the ROM to the 28-rack Pod 1 CFD (DAME-AU01-MEC-C02 Rev C).

    dthall calibrate-28r [--out rom/dthall/params_au01_28r.json]

Reference: `au01_28r_reference.json`, exported by
`planning/cfd-au01-28rack/analysis/export_twin_reference.py` from the steady
cases, time-averaged over t = 18-30 s:

    case-revc-28r      full load, 4 modules at 13.33 kg/s       -> FIT
    case-revc-28r-n1   W1 off, W2/E1/E2 ramped to 17.78 kg/s    -> FIT (stage 2)

Stage 1 starts from the committed 24-rack calibration and fits the same six
coefficients as calibrate.py to full load. Full load is symmetric, so stage 2
fits supply_reach and zone_coupling to N-1 — the asymmetric run calibrate.py
names as the missing reference. Both points are used, so there is no steady
hold-out; the loss-of-cooling transient is the independent check.

The CFD holds supply air at 28 C with no coil limit, so coil capacity is lifted
for the comparison only. In operation the twin keeps the module rating
(237.5 kW), so N-1 with three modules saturates the coils at 771 kW of IT. That
is a real limit the CFD does not test (MEC-C02 Rev C, open item O-3), not a
calibration error.
"""

from __future__ import annotations

import json
import math
from dataclasses import replace
from pathlib import Path

import numpy as np

from .calibrate import BOUNDS, FREE_PARAMETERS, from_vector, to_vector
from .cfddata import CfdReference
from .constants import to_celsius
from .model import HallModel, Inputs
from .params import RomParams
from .topology import HallSpec, from_cfd_export_revc_28r

REFERENCE = Path(__file__).with_name("au01_28r_reference.json")
PARAMS_28R = Path(__file__).with_name("params_au01_28r.json")

GATE = {"mean_abs_max_k": 1.0, "peak_abs_max_k": 2.5, "mean_within_0p5k_frac": 0.9,
        "rack_flow_rel": 0.03, "return_temp_k": 1.0}


def load_points(path: Path = REFERENCE) -> list[dict]:
    return json.loads(Path(path).read_text())["points"]


def reference(point: dict, spec: HallSpec) -> CfdReference:
    names = spec.rack_names
    r = point["racks"]
    return CfdReference(
        name=point["name"],
        case=Path(point["case"]),
        rack_names=list(names),
        inlet_mean_c=np.array([r[n]["inlet_mean_c"] for n in names]),
        inlet_peak_c=np.array([r[n]["inlet_peak_c"] for n in names]),
        rack_flow_kgs=np.array([r[n]["flow_kgs"] for n in names]),
        supply_flow_kgs=point["supply_flow_kgs"],
        return_flow_kgs=point["supply_flow_kgs"],
        return_temp_area_c=point["return_temp_mass_c"],
        supply_temp_c=point["supply_temp_c"],
        it_load_kw=point["it_load_kw"],
    )


def inputs_for(point: dict, spec: HallSpec) -> Inputs:
    """The CFD's boundary conditions: units off, survivors at the CFD's flow."""
    inp = Inputs.design(spec)
    on = np.array([point["modules"][m]["mdot_kgs"] > 0.1 for m in spec.module_names])
    duty = spec.modules[0].airflow_m3h
    from .constants import density, to_kelvin
    frac = np.array([
        point["modules"][m]["mdot_kgs"] / (duty / 3600.0 * density(to_kelvin(point["supply_temp_c"])))
        if on[i] else 0.0 for i, m in enumerate(spec.module_names)])
    return replace(inp, unit_on=on, airflow_fraction=np.where(on, frac, 1.0))


def unlimited_coils(spec: HallSpec) -> HallSpec:
    return replace(spec, modules=tuple(replace(m, capacity_kw=1e5) for m in spec.modules))


def solve(spec: HallSpec, params: RomParams, inp: Inputs, warm: dict | None = None):
    model = HallModel(spec, params)
    state, obs = model.steady_state(inp, dt=1.0, tol=1e-5, max_time=4000.0,
                                    state=(warm or {}).get("state"))
    if warm is not None:
        warm["state"] = state
    return state, obs


def score(spec: HallSpec, params: RomParams, point: dict) -> dict:
    ref = reference(point, spec)
    state, obs = solve(spec, params, inputs_for(point, spec))
    mean = to_celsius(obs.rack_inlet_k)
    peak = to_celsius(obs.rack_inlet_peak_k)
    me, pe = mean - ref.inlet_mean_c, peak - ref.inlet_peak_c
    rack_rel = float(obs.rack_flow.sum()) / ref.total_rack_flow_kgs - 1
    ret = to_celsius(state.T_ret)
    checks = {
        "rack mean intake worst error": (abs(me).max() <= GATE["mean_abs_max_k"], f"{abs(me).max():.2f} K"),
        "rack means within 0.5 K": (np.mean(abs(me) <= 0.5) >= GATE["mean_within_0p5k_frac"],
                                    f"{int((abs(me) <= 0.5).sum())}/{len(me)}"),
        "rack peak intake worst error": (abs(pe).max() <= GATE["peak_abs_max_k"], f"{abs(pe).max():.2f} K"),
        "total flow through racks": (abs(rack_rel) <= GATE["rack_flow_rel"],
                                     f"{obs.rack_flow.sum():.2f} vs {ref.total_rack_flow_kgs:.2f} kg/s"),
        "return air (mass-weighted)": (abs(ret - ref.return_temp_area_c) <= GATE["return_temp_k"],
                                       f"{ret:.2f} vs {ref.return_temp_area_c:.2f} C"),
        "worst rack mean": (True, f"ROM {mean.max():.2f} C ({ref.rack_names[int(mean.argmax())]}) vs "
                                  f"CFD {ref.inlet_mean_c.max():.2f} C ({ref.rack_names[int(ref.inlet_mean_c.argmax())]})"),
        "worst face peak": (True, f"ROM {peak.max():.2f} C ({ref.rack_names[int(peak.argmax())]}) vs "
                                  f"CFD {ref.inlet_peak_c.max():.2f} C ({ref.rack_names[int(ref.inlet_peak_c.argmax())]})"),
    }
    return dict(name=ref.name, names=ref.rack_names, mean=mean, peak=peak, ref=ref, checks=checks,
                passed=all(ok for ok, _ in checks.values()))


def report(card: dict, role: str) -> str:
    ref = card["ref"]
    lines = ["=" * 72, f"  {card['name']}  ({role})", "=" * 72,
             f"  {'rack':>5} {'CFD mean':>9} {'ROM mean':>9} {'err':>6}   {'CFD peak':>9} {'ROM peak':>9} {'err':>6}"]
    for i, n in enumerate(card["names"]):
        lines.append(f"  {n:>5} {ref.inlet_mean_c[i]:9.2f} {card['mean'][i]:9.2f} {card['mean'][i] - ref.inlet_mean_c[i]:+6.2f}"
                     f"   {ref.inlet_peak_c[i]:9.2f} {card['peak'][i]:9.2f} {card['peak'][i] - ref.inlet_peak_c[i]:+6.2f}")
    lines.append("-" * 72)
    for k, (ok, d) in card["checks"].items():
        lines.append(f"  [{'PASS' if ok else 'FAIL'}] {k:<30} {d}")
    lines.append(f"  OVERALL: {'PASS' if card['passed'] else 'FAIL'}")
    return "\n".join(lines)


def fit(base: RomParams | None = None, verbose: bool = False) -> tuple[RomParams, list[dict]]:
    from scipy.optimize import least_squares

    pts = load_points()
    spec = unlimited_coils(from_cfd_export_revc_28r())
    base = base or RomParams.load()
    ref = reference(pts[0], spec)
    inp = inputs_for(pts[0], spec)
    warm: dict = {}

    def resid(x):
        state, obs = solve(spec, from_vector(base, x), inp, warm)
        return np.concatenate([
            (to_celsius(obs.rack_inlet_k) - ref.inlet_mean_c) / 0.3,
            (to_celsius(obs.rack_inlet_peak_k) - ref.inlet_peak_c) / 1.5,
            [(float(obs.rack_flow.sum()) - ref.total_rack_flow_kgs) / 0.5],
            [(to_celsius(state.T_ret) - ref.return_temp_area_c) / 0.5],
        ])

    lo = np.array([BOUNDS[k][0] for k in FREE_PARAMETERS])
    hi = np.array([BOUNDS[k][1] for k in FREE_PARAMETERS])
    x0 = np.clip(to_vector(base), lo, hi)
    res = least_squares(resid, x0, bounds=(lo, hi), diff_step=1e-3, xtol=1e-8, ftol=1e-8,
                        verbose=2 if verbose else 0)
    fitted = from_vector(base, res.x)

    # Stage 2: the N-1 case identifies how a module's air spreads along the pod
    # (supply_reach) and how freely a surplus zone feeds a starved one
    # (zone_coupling). Full load is symmetric and says nothing about either.
    ref1, inp1 = reference(pts[1], spec), inputs_for(pts[1], spec)
    warm1: dict = {}

    def resid1(y):
        prm = replace(fitted, supply_reach=float(y[0]), zone_coupling=float(y[1]))
        _, obs = solve(spec, prm, inp1, warm1)
        return np.concatenate([
            (to_celsius(obs.rack_inlet_k) - ref1.inlet_mean_c) / 0.3,
            (to_celsius(obs.rack_inlet_peak_k) - ref1.inlet_peak_c) / 1.5,
        ])

    y0 = [min(max(fitted.supply_reach, 0.5), 0.95), min(max(fitted.zone_coupling, 0.0), 1.0)]
    r1 = least_squares(resid1, y0, bounds=([0.5, 0.0], [0.95, 1.0]), diff_step=1e-3,
                       verbose=2 if verbose else 0)
    fitted = replace(fitted, supply_reach=float(r1.x[0]), zone_coupling=float(r1.x[1]))
    cards = [score(spec, fitted, p) for p in pts]
    return fitted, cards


def main(argv=None) -> int:
    import argparse

    ap = argparse.ArgumentParser(description="Calibrate the twin to the 28-rack Rev C CFD")
    ap.add_argument("--out", type=Path, default=PARAMS_28R)
    ap.add_argument("--validate-only", action="store_true")
    a = ap.parse_args(argv)
    spec = unlimited_coils(from_cfd_export_revc_28r())
    if a.validate_only:
        params = RomParams.load(a.out if a.out.exists() else None)
        cards = [score(spec, params, p) for p in load_points()]
    else:
        before = [score(spec, RomParams.load(), p) for p in load_points()]
        print("before (24-rack calibration):", "; ".join(
            f"{c['name']} {'PASS' if c['passed'] else 'FAIL'}" for c in before))
        params, cards = fit()
        params.to_json(a.out)
        print(f"wrote {a.out}")
        print("fitted:", {k: round(float(v), 4) for k, v in zip(FREE_PARAMETERS, to_vector(params))},
              "supply_reach", round(params.supply_reach, 4), "zone_coupling", round(params.zone_coupling, 4))
    for c, role in zip(cards, ("fit: flows, recirculation, peaks", "fit: supply reach, zone coupling")):
        print(report(c, role))
    return 0 if all(c["passed"] for c in cards) else 1


if __name__ == "__main__":
    raise SystemExit(main())
