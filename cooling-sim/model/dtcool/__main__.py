"""dtcool command line.

    python3 -m dtcool run     <site> [--set PATH=VALUE ...] [--unset PATH ...] [-o out/] [--hourly]
    python3 -m dtcool size    <site> [--set ...]
    python3 -m dtcool check   <site>            # validate; list nulls and grade-L values
    python3 -m dtcool climate <site>            # climate QA, repeats, design points from the data
    python3 -m dtcool brief   <x.brief.json> -o <dir>   # write site.json from a brief
    python3 -m dtcool compare <site> [--options ..] [--climates ..]   # technologies x climates
    python3 -m dtcool golden  [<sites dir>]     # golden cases in a private sites dir ($DTCOOL_SITES_DIR)

<site> is a directory holding site.json, a site JSON file, a brief, or a name
under $DTCOOL_SITES_DIR. --set addresses loops by id: HT.units.rated_kw=1700;
overridden values are graded L and marked.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import brief, climate, engine, golden, params


def _sets(items: list[str], ap) -> dict:
    out = {}
    for item in items:
        k, eq, v = item.partition("=")
        if not eq:
            ap.error(f"--set wants PATH=VALUE, got {item!r}")
        out[k] = v
    return out


def _round(x, nd=4):
    if isinstance(x, float):
        return round(x, nd)
    if isinstance(x, dict):
        return {k: _round(v, nd) for k, v in x.items()}
    if isinstance(x, list):
        return [_round(v, nd) for v in x]
    return x


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="dtcool", description="Hourly heat rejection, PUE, water and peak demand")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("run", "size", "check", "climate"):
        p = sub.add_parser(name)
        p.add_argument("site")
        p.add_argument("--set", action="append", default=[], metavar="PATH=VALUE")
        p.add_argument("--unset", action="append", default=[], metavar="PATH")
        if name == "run":
            p.add_argument("-o", "--out", default="out", help="directory for result.json (default out/)")
            p.add_argument("--hourly", action="store_true", help="include 8,760 hourly rows in result.json")
    b = sub.add_parser("brief")
    b.add_argument("brief")
    b.add_argument("-o", "--out", required=True)
    cp = sub.add_parser("compare", help="every technology option in every climate")
    cp.add_argument("site")
    cp.add_argument("--options", help="comma-separated option ids (default all)")
    cp.add_argument("--climates", help="comma-separated climate ids (default all)")
    cp.add_argument("--set", action="append", default=[], metavar="PATH=VALUE")
    cp.add_argument("-o", "--out", default="out/compare")
    g = sub.add_parser("golden")
    g.add_argument("sites_dir", nargs="?")
    a = ap.parse_args(argv)

    if a.cmd == "brief":
        print(brief.write_site(a.brief, a.out))
        return 0
    if a.cmd == "golden":
        d = a.sites_dir or golden.sites_dir_from_env()
        if not d:
            ap.error("give a sites directory or set DTCOOL_SITES_DIR")
        fail = 0
        for sd in golden.case_dirs(d):
            rows = golden.run_cases(sd)
            print(f"== {sd.name}")
            print(golden.report(rows))
            fail |= any(r["status"] == "FAIL" for r in rows)
        return 1 if fail else 0

    if a.cmd == "compare":
        from . import compare
        sf = params.load_site(a.site, sets=_sets(a.set, ap))
        split = lambda x: [v.strip() for v in x.split(",")] if x else None  # noqa: E731
        res = compare.compare(sf.data, sf.dir, split(a.options), split(a.climates),
                              progress=lambda r: print(f"{r['climate']:10s} {r['option']:8s} PUE {r['pue']:.3f}  "
                                                       f"WUE {r['wue_l_per_kwh']:.2f} L/kWh", file=sys.stderr))
        out = Path(a.out)
        out.mkdir(parents=True, exist_ok=True)
        (out / "compare.json").write_text(json.dumps(_round(res), indent=1))
        print(out / "compare.json")
        return 0

    sf = params.load_site(a.site, sets=_sets(a.set, ap), unsets=a.unset)
    if a.cmd == "check":
        print(f"{sf.id}: valid. Grades: {sf.grade_counts()}")
        for p, note in sf.pending():
            print(f"  null  {p}  (pending {note})")
        for p, v in sf.by_grade("L"):
            print(f"  L     {p} = {v}")
        return 0
    if a.cmd == "climate":
        s = sf.root().sub("climate")
        rep = climate.check(engine.load_climate(sf), s.num("design_db_c"), s.num("design_wb_c"),
                            s.param("design_db_c").source)
        print(json.dumps(_round(rep), indent=1))
        return 0
    if a.cmd == "size":
        print(json.dumps(_round(engine.size(sf)), indent=1))
        return 0
    r = engine.run(sf, hourly=a.hourly)
    out = Path(a.out) / sf.id
    out.mkdir(parents=True, exist_ok=True)
    (out / "result.json").write_text(json.dumps(r, indent=1))
    print(json.dumps(_round({"summary": r["summary"], "warnings": r["checks"]["warnings"],
                             "energy_balance": r["checks"]["energy_balance"]}), indent=1))
    print(f"result: {out / 'result.json'}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
