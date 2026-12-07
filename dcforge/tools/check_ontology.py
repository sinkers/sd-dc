#!/usr/bin/env python3
"""Validate a generated layout against the gpu-cluster ontology and its architecture overlay.

    tools/check_ontology.py out/<example>/layout.json [--ontology ontology/gpu-cluster.yaml]
                            [--overlay ontology/overlays/<arch>.yaml | --no-overlay] [--json] [-v]

Checks, per relation: every cable of the relation's type between members of its two classes is counted; `same: rack|row`
(meta.sddc) holds; a '1' end has one partner; required relations leave no member of the from class unconnected; the
overlay's per-member connection counts hold. Every cable must match at least one relation. Exit 0 when all hold.
"""
import argparse
import json
import pathlib
import sys

import yaml
import pathlib as _pl  # noqa: E402
import sys as _sys  # noqa: E402
_sys.path.insert(0, str(_pl.Path(__file__).resolve().parent))  # tools/ (the refarch package)
from refarch import paths  # noqa: E402

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from refarch.onto import check  # noqa: E402

ROOT = HERE.parent


def run(layout_path, onto_path=None, overlay_path=None, no_overlay=False):
    layout = json.loads(pathlib.Path(layout_path).read_text())
    onto = yaml.safe_load(pathlib.Path(onto_path or paths.cat("ontology", "gpu-cluster.yaml")).read_text())
    ov = None
    if not no_overlay:
        p = pathlib.Path(overlay_path) if overlay_path else paths.cat("ontology", "overlays") / f"{layout['architecture']['id']}.yaml"
        ov = yaml.safe_load(p.read_text()) if p.exists() else None
    rows, unmatched = check(layout, onto, ov)
    return layout, rows, unmatched, ov


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    paths.add_args(ap)
    ap.add_argument("layout")
    ap.add_argument("--ontology")
    ap.add_argument("--overlay")
    ap.add_argument("--no-overlay", action="store_true")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("-v", action="store_true", help="list every problem (default: first 3 per relation)")
    a = paths.apply_args(ap.parse_args())
    layout, rows, unmatched, ov = run(a.layout, a.ontology, a.overlay, a.no_overlay)
    bad = sum(len(r["problems"]) for r in rows) + len(unmatched)
    if a.json:
        print(json.dumps({"layout": a.layout, "overlay": (ov or {}).get("arch"), "rows": rows,
                          "unmatched_cables": [c["id"] for c in unmatched], "problems": bad}, indent=1))
        sys.exit(1 if bad else 0)
    print(f"{a.layout}: {layout['architecture']['id']}, overlay {(ov or {}).get('arch') or 'none'}")
    for r in rows:
        if r["kind"] == "class":
            print(f"  {'FAIL' if r['problems'] else 'ok  '} {r['item']:28} {r['members']} members")
            continue
        if not r["connections"] and not r["problems"] and not a.v:
            continue
        st = "FAIL" if r["problems"] else "ok  "
        print(f"  {st} {r['item']:14} {r['domain']:10} {r['from']}({r['from_members']}) -> {r['to']}({r['to_members']}) "
              f"{r['multiplicity']:4} {r['connections']} connections")
        for p in (r["problems"] if a.v else r["problems"][:3]):
            print(f"         {p}")
        if not a.v and len(r["problems"]) > 3:
            print(f"         ... {len(r['problems']) - 3} more")
    if unmatched:
        from collections import Counter
        print(f"  FAIL {len(unmatched)} cables match no relation: "
              f"{dict(Counter((c['kind'], c['fabric']) for c in unmatched))}, e.g. {unmatched[0]['id']} "
              f"{unmatched[0]['a']} -> {unmatched[0]['b']}")
    print(f"{'PASS' if not bad else 'FAIL'}: {sum(r['connections'] for r in rows if r['kind'] == 'relation')} "
          f"relation matches over {len(layout['cables'])} cables, {bad} problems")
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
