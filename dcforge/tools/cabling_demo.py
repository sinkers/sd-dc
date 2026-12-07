#!/usr/bin/env python3
"""Before/after cabling comparison for the TOOLKIT.md section 10 examples (stream E).

    python3 tools/cabling_demo.py                 all cases -> out/cabling/<case>.layout.json + out/cabling/summary.json
    python3 tools/cabling_demo.py --check-rules   compare data/cabling.yaml with cabling.DEFAULT_RULES
    python3 tools/cabling_demo.py --shapes        also search row lengths (hall.racks_per_row) for each case

Each case is generated with core.generate (catalogue from the YAML sources), then:
  direct      the lengths core wrote (manhattan between rack centres over one tray, hall.cable_rule)
  routed      cabling.optimise with placement off: same rack order, cables routed over the tray tiers
  optimised   cabling.optimise with placement on (anneal, seed 1)
"""
import argparse
import copy
import json
import pathlib
import sys
import time
import pathlib as _pl  # noqa: E402
import sys as _sys  # noqa: E402
_sys.path.insert(0, str(_pl.Path(__file__).resolve().parent))  # tools/ (the refarch package)
from refarch import paths  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(paths.TOOLS))

from refarch import cabling, core  # noqa: E402

CASES = [
    ("era-hgx-b300-32", "nvidia-enterprise-ra-hgx-b300", 32),
    ("superpod-b300-xdr-72", "nvidia-dgx-superpod-b300-xdr", 72),
    ("superpod-b300-xdr-288", "nvidia-dgx-superpod-b300-xdr", 288),
    ("superpod-gb300-8", "nvidia-dgx-superpod-gb300", 8),
    ("superpod-gb300-16", "nvidia-dgx-superpod-gb300", 16),
]


def load_rules():
    import yaml
    return cabling.rules_section(yaml.safe_load(open(paths.cat("rules", "cabling.yaml"))))


def summary(lay, label):
    devs = {d["id"]: d for d in lay["devices"]}
    data = [c for c in lay["cables"] if c.get("kind") == "data" and devs.get(c["a"], {}).get("rack")
            and devs.get(c["b"], {}).get("rack")]
    c = lay.get("cabling") or {}
    st = lay.get("structured") or {}
    out = {"label": label, "links": len(data)}
    if label == "direct":
        ls = [x.get("length_m_direct", x.get("length_m")) or 0 for x in data]
        out.update(total_m=round(sum(ls), 1), max_m=round(max(ls), 1))
        return out
    out.update(total_m=c.get("total_m"), max_m=c.get("max_m"), over_reach=c.get("over_reach"),
               media_mix=c.get("media_mix"), trays=c.get("trays"), structured=st.get("mode"),
               structured_reason=st.get("reason"),
               trunks=len(st.get("trunks") or []), trunk_m=round(sum(t["length_m"] for t in st.get("trunks") or []), 1),
               panels_ru=sum(p["ru_needed"] for p in st.get("panels") or []),
               panels_short=sum(1 for p in st.get("panels") or [] if not p["ok"]),
               loss_worst_db=(st.get("loss") or {}).get("worst_db"),
               checks={k["check"]: k["status"] for k in c.get("checks") or []})
    if lay.get("placement"):
        out["placement"] = {k: lay["placement"][k] for k in ("method", "start", "iters", "accepted")}
        out["placement"]["moved"] = len(lay["placement"]["moved"])
        out["placement"]["objective_before"] = {k: v for k, v in lay["placement"]["before"].items() if k != "order"}
        out["placement"]["objective_after"] = {k: v for k, v in lay["placement"]["after"].items() if k != "order"}
    return out


def main():
    ap = argparse.ArgumentParser()
    paths.add_args(ap)
    ap.add_argument("--check-rules", action="store_true")
    ap.add_argument("--write-defaults", action="store_true", help="regenerate cabling.DEFAULT_RULES from data/cabling.yaml")
    ap.add_argument("--shapes", action="store_true")
    ap.add_argument("--structured", default=None, choices=["auto", "on", "off"])
    ap.add_argument("cases", nargs="*")
    a = paths.apply_args(ap.parse_args())
    rules = load_rules()
    if a.write_defaults:
        import pprint
        path = paths.TOOLS / "refarch" / "cabling.py"
        src = path.read_text()
        i = src.index("DEFAULT_RULES = ", src.index("# BEGIN DEFAULT_RULES"))
        j = src.index("# END DEFAULT_RULES")
        body = "DEFAULT_RULES = " + pprint.pformat(rules, width=118, sort_dicts=False) + "\n"
        path.write_text(src[:i] + body + src[j:])
        print(f"wrote DEFAULT_RULES ({len(body)} chars)")
        return
    if a.check_rules:
        diff = []

        def walk(d, y, p=""):
            for k, v in d.items():
                if isinstance(v, dict) and isinstance(y.get(k), dict):
                    walk(v, y[k], p + k + ".")
                elif y.get(k, "<missing>") != v:
                    diff.append(f"{p}{k}: code {v!r} yaml {y.get(k, '<missing>')!r}")
        walk(cabling.DEFAULT_RULES, rules)
        print("\n".join(diff) or "DEFAULT_RULES matches data/cabling.yaml (engine block)")
        return
    from refarch.catalogue import load_catalogue
    cat = load_catalogue(with_compat=False)
    outdir = paths.out_dir() / "cabling"
    outdir.mkdir(parents=True, exist_ok=True)
    allres = {}
    for name, arch, n in CASES:
        if a.cases and name not in a.cases:
            continue
        t = time.time()
        base = core.generate({"arch": arch, "nodes": n}, cat)
        opts = {"rules": rules}
        if a.structured:
            opts["structured"] = a.structured
        res = {"arch": arch, "nodes": n, "racks": len(base["racks"]), "rows": len(base["hall"]["rows"])}
        res["direct"] = summary(base, "direct")
        routed = cabling.optimise(copy.deepcopy(base), dict(opts, placement={"enabled": False}))
        res["routed"] = summary(routed, "routed")
        best = cabling.optimise(copy.deepcopy(base), dict(opts, placement={"enabled": True, "seed": 1}))
        res["optimised"] = summary(best, "optimised")
        if a.shapes:
            lay, table = cabling.shape_search({"arch": arch, "nodes": n}, cat, opts)
            res["shapes"] = table
        res["seconds"] = round(time.time() - t, 1)
        allres[name] = res
        json.dump(best, open(outdir / f"{name}.layout.json", "w"), indent=1)
        r0, r1 = res["routed"], res["optimised"]
        print(f"{name}: racks {res['racks']} direct {res['direct']['total_m']} / {res['direct']['max_m']} m; routed "
              f"{r0['total_m']} / {r0['max_m']} m {r0['media_mix']}; optimised {r1['total_m']} / {r1['max_m']} m "
              f"{r1['media_mix']} structured={r1['structured']} ({res['seconds']} s)", flush=True)
    json.dump(allres, open(outdir / "summary.json", "w"), indent=1)


if __name__ == "__main__":
    main()
