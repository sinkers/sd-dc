"""Synthetic climate years (model `synthetic-v1`) for the reference sites.

Deterministic: the same block gives the same 8,760 hours on every machine.
Standard library only, so reference-sites and other tools can call it:

    from dtcool.synthclimate import generate
    clim = generate(brief["climate"])          # -> climate.Climate
    python3 -m dtcool.synthclimate rs-50.brief.json -o climate.csv

Construction, for a block with annual_mean_db_c (m), annual_amplitude_k (A),
diurnal_amplitude_k (D), design_db_c, design_wb_c, mean_wb_depression_k, seed:

1. base(d, h) = m + A cos(2 pi (d - 20) / 365) + D cos(2 pi (h - 15) / 24) + a(d)
   where a(d) is a day-to-day weather anomaly, AR(1): a(d) = 0.7 a(d-1) + N(0, 0.15 A),
   drawn from random.Random(seed). Warmest day 20 (southern-hemisphere summer),
   warmest hour 15:00.
2. The warm half (base above m) is stretched piecewise-linearly, then the whole
   year is shifted to keep the annual mean at m, so that the 0.4 % hour
   (exceeded by 35 h) is design_db_c and, when extreme_db_c is given, the hottest
   hour is extreme_db_c. Hours below the mean keep their shape (they move only
   by the re-centring shift), so the cold side is not distorted.
3. Wet-bulb depression linear in dry bulb: mean_wb_depression_k at the mean,
   (design_db_c - design_wb_c) at the design dry bulb, never below 0.2 K.
   So the design hour's wet bulb is the design wet bulb.

Values are rounded to 0.01 C.
"""

from __future__ import annotations

import argparse
import json
import math
import random
import sys

from .climate import HOURS, Climate, ClimateMeta, percentile_hour, write

MODEL = "synthetic-v1"
REQUIRED = ("annual_mean_db_c", "annual_amplitude_k", "diurnal_amplitude_k", "design_db_c",
            "design_wb_c", "mean_wb_depression_k", "seed")


def _stretch(base: list[float], m: float, t_des: float, t_ext: float | None) -> list[float]:
    """Stretch the warm half (base > m) piecewise-linearly so that, after
    re-centring on the annual mean m, the 0.4 % hour is t_des and the hottest
    hour t_ext (when given). Hours at or below m only move by the re-centring."""
    p = percentile_hour(base, 0.004)
    top = max(base)
    if p <= m:
        raise ValueError("synthetic climate has no spread to scale")
    if t_ext is not None and t_ext < t_des:
        raise ValueError("extreme_db_c is below design_db_c")
    shift = 0.0
    for _ in range(60):
        k1 = (t_des + shift - m) / (p - m)
        k2 = k1 if t_ext is None or top <= p else (t_ext - t_des) / (top - p)
        out = []
        for b in base:
            if b <= m:
                out.append(b)
            elif b <= p:
                out.append(m + k1 * (b - m))
            else:
                out.append(t_des + shift + k2 * (b - p))
        new = sum(out) / len(out) - m
        if abs(new - shift) < 1e-9:
            break
        shift = new
    return [t - shift for t in out]


def generate(block: dict) -> Climate:
    if block.get("model", MODEL) != MODEL:
        raise ValueError(f"climate model {block.get('model')!r} is not {MODEL}")
    missing = [k for k in REQUIRED if block.get(k) is None]
    if missing:
        raise ValueError(f"synthetic climate block is missing {', '.join(missing)}")
    m = float(block["annual_mean_db_c"])
    A = float(block["annual_amplitude_k"])
    D = float(block["diurnal_amplitude_k"])
    t_des = float(block["design_db_c"])
    wb_des = float(block["design_wb_c"])
    dep_mean = float(block["mean_wb_depression_k"])
    rng = random.Random(int(block["seed"]))

    base, a = [], 0.0
    for d in range(HOURS // 24):
        a = 0.7 * a + rng.gauss(0.0, 0.15 * A)
        for h in range(24):
            base.append(m + A * math.cos(2 * math.pi * (d - 20) / 365)
                        + D * math.cos(2 * math.pi * (h - 15) / 24) + a)
    t_ext = float(block["extreme_db_c"]) if block.get("extreme_db_c") is not None else None
    t_db_raw = _stretch(base, m, t_des, t_ext)
    dep_des = t_des - wb_des
    t_db, t_wb = [], []
    for t in t_db_raw:
        dep = max(0.2, dep_mean + (dep_des - dep_mean) * (t - m) / (t_des - m))
        t_db.append(round(t, 2))
        t_wb.append(round(t - dep, 2))
    src = f"{MODEL}, seed {block['seed']}"
    if block.get("zone"):
        src += f", {block['zone']}"
    meta = ClimateMeta(source=src, licence="synthetic (no data licence)", station="synthetic",
                       years_covered="1 synthetic year",
                       notes=[f"{MODEL}: deterministic, generated from the brief's climate block"])
    return Climate(t_db, t_wb, source=src, year_labels=["synthetic"], meta=meta)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="dtcool.synthclimate", description=__doc__.split("\n")[0])
    ap.add_argument("brief", help="a brief JSON (its 'climate' block is used) or a bare climate block")
    ap.add_argument("-o", "--out", required=True, help="CSV to write")
    a = ap.parse_args(argv)
    with open(a.brief) as fh:
        d = json.load(fh)
    write(generate(d.get("climate", d)), a.out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
