"""Golden-figure regression against private site data.

The public repository holds no project figures. A private sites directory
(``$DTCOOL_SITES_DIR``) holds, per site, ``golden.json`` (figures the site's
issued documents quote) and ``golden_cases.json``, which says how to reproduce
each one:

    {"cases": [{"id": "V4-HT-duty", "golden": "V4_sizing.HT.duty",      # path into golden.json
                "site": "site.json", "op": "size",                       # run | size
                "set": {"HT.units.rated_kw": 1744}, "unset": [],         # --set / --unset
                "metric": "loops.HT.duty",                               # path into the result
                "tol_rel": 0, "indicative": false, "note": "..."}]}

`tol_rel` 0 means exact. An `indicative` case is reported with its gap and never
fails: for figures whose own provenance is weaker than a calculation record.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from . import engine, params


def _get(d, path):
    return engine.get(d, path)


def case_dirs(sites_dir) -> list[Path]:
    root = Path(sites_dir)
    return sorted(p.parent for p in root.glob("*/golden_cases.json"))


def run_cases(site_dir) -> list[dict]:
    site_dir = Path(site_dir)
    golden = json.loads((site_dir / "golden.json").read_text())
    spec = json.loads((site_dir / "golden_cases.json").read_text())
    cache: dict = {}
    rows = []
    for c in spec["cases"]:
        key = (c.get("site", "site.json"), c.get("op", "run"), json.dumps(c.get("set", {}), sort_keys=True),
               tuple(c.get("unset", [])))
        if key not in cache:
            sf = params.load_site(site_dir / key[0], sets=c.get("set", {}), unsets=c.get("unset", []))
            cache[key] = engine.size(sf) if key[1] == "size" else engine.run(sf)
        value = _get(cache[key], c["metric"])
        target = c["target"] if "target" in c else _get(golden, c["golden"])
        gap = (value - target) / target if target else value - target
        tol = c.get("tol_rel", 0.001)
        ok = abs(gap) <= tol + 1e-12
        rows.append({"id": c["id"], "metric": c["metric"], "value": value, "target": target,
                     "gap_pct": 100 * gap, "tol_pct": 100 * tol,
                     "status": ("indicative" if c.get("indicative") else ("pass" if ok else "FAIL")),
                     "within_tol": ok, "note": c.get("note", "")})
    return rows


def report(rows: list[dict]) -> str:
    out = [f"{'case':26s} {'value':>12s} {'target':>12s} {'gap %':>8s} {'tol %':>6s}  status"]
    for r in rows:
        out.append(f"{r['id']:26s} {r['value']:12.4f} {r['target']:12.4f} {r['gap_pct']:8.3f} "
                   f"{r['tol_pct']:6.2f}  {r['status']}{'' if r['within_tol'] or r['status'] == 'FAIL' else ' (outside tol)'}")
    return "\n".join(out)


def sites_dir_from_env() -> Path | None:
    p = os.environ.get("DTCOOL_SITES_DIR")
    return Path(p) if p else None
