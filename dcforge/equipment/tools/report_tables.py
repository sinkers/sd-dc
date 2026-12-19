#!/usr/bin/env python3
"""Markdown comparison matrices (one row per attribute, one column per model, grouped by platform) and
coverage statistics, from the same cells as the HTML comparison.

    python3 tools/report_tables.py > /tmp/tables.md
"""
from collections import Counter, defaultdict

from build_comparison import ATTRS, PLATFORM_NAME, PLATFORM_ORDER, build

KEY = ["Cooling variant", "Form", "Status", "Rack units", "Width", "Depth", "Height", "Net weight", "Max system power",
       "Nameplate (summary)", "PSU count", "PSU rating", "PSU redundancy", "PSU inlet", "Busbar", "Airflow",
       "Airflow (max)", "Inlet temperature", "Heat to liquid", "Liquid connectors", "GPU", "GPU count", "CPU",
       "NICs", "DPUs", "BMC", "Default credentials", "CAD (STEP etc.)", "BIM (Revit/IFC)", "Labelled drawings",
       "LOD reached", "Overall confidence"]
MARK = {"published": "", "quoted": " (q)", "distributor": " (dist)", "derived": " (d)", "estimate": " (e)",
        "allowance": " (a)"}


def short(v, n=38):
    v = str(v).replace("|", "/").replace("\n", " ")
    return v if len(v) <= n else v[:n - 1] + "…"


def cell_md(c):
    if c is None or (c["v"] is None and not c["c"]):
        return "–"
    if c["v"] is None:
        return "n/p"
    return short(c["v"]) + MARK.get(c["c"] or "published", "")


def main():
    models, rows, errors = build()
    units = {l: u for _, l, _, u in ATTRS}
    by = defaultdict(list)
    for r in rows:
        if (r["category"] or "").startswith(("it.gpu_server", "it.rack")):
            by[r["platform"]].append(r)
    print("Legend: (d) derived, (e) estimate, (q) vendor quote, (dist) distributor, n/p not published (looked), – not recorded.\n")
    for p in PLATFORM_ORDER:
        rs = by.get(p)
        if not rs:
            continue
        print(f"### {PLATFORM_NAME.get(p, p)} ({len(rs)} models)\n")
        print("| Attribute | " + " | ".join(f"{r['vendor'].split(' (')[0]} {r['cells']['Model']['v']}" for r in rs) + " |")
        print("|---|" + "---|" * len(rs))
        for k in KEY:
            vals = [cell_md(r["cells"].get(k)) for r in rs]
            if all(v == "–" for v in vals):
                continue
            u = f" ({units[k]})" if units.get(k) else ""
            print(f"| {k}{u} | " + " | ".join(vals) + " |")
        print()
    # coverage: share of GPU servers/racks with a value per attribute
    srv = [r for r in rows if (r["category"] or "").startswith(("it.gpu_server", "it.rack"))]
    print("### Coverage across GPU servers and racks\n")
    print(f"| Attribute | recorded (of {len(srv)}) | of which published or unlabelled | not published (looked) |")
    print("|---|---|---|---|")
    for k in KEY + ["Shipping weight", "ASHRAE class", "Acoustics", "Flow", "Supply temperature", "Pressure drop",
                    "Min rack depth", "Rail kit", "List price", "Warranty", "Typical system power", "Per-port interfaces listed"]:
        cs = [r["cells"].get(k) or {} for r in srv]
        rec = sum(1 for c in cs if c.get("v") is not None)
        pub = sum(1 for c in cs if c.get("v") is not None and (c.get("c") in (None, "published")))
        np_ = sum(1 for c in cs if c.get("v") is None and c.get("c") == "not_published")
        print(f"| {k} | {rec} | {pub} | {np_} |")
    print()
    cnt = defaultdict(Counter)
    for r in rows:
        cnt[r["vendor"].split(" (")[0]][r["platform"]] += 1
    plats = [p for p in PLATFORM_ORDER if any(c[p] for c in cnt.values())]
    print("### Model count by vendor and platform\n")
    print("| Vendor | " + " | ".join(PLATFORM_NAME.get(p, p) for p in plats) + " | Total |")
    print("|---|" + "---|" * (len(plats) + 1))
    for v in sorted(cnt):
        print(f"| {v} | " + " | ".join(str(cnt[v][p] or "") for p in plats) + f" | {sum(cnt[v].values())} |")
    print("| **Total** | " + " | ".join(str(sum(cnt[v][p] for v in cnt)) for p in plats) + f" | {len(rows)} |")
    if errors:
        print("\nFiles with validation errors:", errors)


if __name__ == "__main__" and len(__import__("sys").argv) == 1:
    main()


def geometry_by_vendor():
    """Per vendor: models, CAD/BIM/viewer offers by access, labelled drawings, highest LOD."""
    from schema import load, lod_reached
    from build_comparison import ROOT
    agg = defaultdict(lambda: {"n": 0, "cad": Counter(), "bim": Counter(), "viewer": 0, "draw": 0, "lod": Counter()})
    for p in sorted((ROOT / "models").rglob("*.yaml")):
        if p.name.startswith("_"):
            continue
        d = load(p)
        a = agg[d["vendor"].split(" (")[0]]
        a["n"] += 1
        geo = d.get("geometry") or {}
        for k in ("cad", "bim"):
            for i in geo.get(k) or []:
                if i.get("access") not in (None, "none"):
                    a[k][f"{i.get('format') or '?'} ({i['access']})"] += 1
        a["viewer"] += bool(geo.get("viewer"))
        a["draw"] += any(x.get("labelled") for x in geo.get("drawings") or [])
        a["lod"][lod_reached(d)] += 1
    print("| Vendor | Models | CAD offered (access) | BIM offered | 3D viewer | Labelled face drawings | LOD reached (count) |")
    print("|---|---|---|---|---|---|---|")
    for v, a in sorted(agg.items()):
        f = lambda c: "; ".join(f"{k} ×{n}" for k, n in c.items()) or "none found"
        print(f"| {v} | {a['n']} | {f(a['cad'])} | {f(a['bim'])} | {a['viewer'] or '–'} | {a['draw'] or '–'} | "
              + ", ".join(f"{k}: {n}" for k, n in sorted(a["lod"].items())) + " |")


if __name__ == "__main__" and len(__import__("sys").argv) > 1 and __import__("sys").argv[1] == "geo":
    geometry_by_vendor()
