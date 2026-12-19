#!/usr/bin/env python3
"""Reference-architecture rack layout generator: CLI around refarch.core.generate (layout sd-dc/rack-layout@0.2).

    refarch.py list
    refarch.py generate --arch <arch-id> (--sus S | --nodes N) [--variant V] [--node <equipment-id>] [--project <private overlay dir>]
                        [--pack-basis design|nameplate|distribution] [--containment hac|cac|open] [--request req.json]
                        --out out/<name>
    refarch.py build --arch <arch-id> --gpu B300 --server <equipment-id> (--sus S | --count N) --out out/<name>
                        (checks the pair against the compatibility table of the built catalogue, then generates)
    refarch.py check-templates --project <private overlay dir> --layout out/<name>/layout.json

Every command takes --data <dcforge-data checkout> (else $DCFORGE_DATA or .data/dcforge-data; DEPLOY-CONTRACT.md).
The core (tools/refarch/core.py) takes a request dict and a catalogue dict and touches no files; this wrapper builds
the catalogue from the YAML in the data repo (or reads a built catalogue.json, path or https URL, with --catalogue),
merges a private project overlay given with --project, and writes layout.json and index.html.
Needs Python 3.9+ and PyYAML (only for the YAML catalogue).
"""
import argparse
import json
import pathlib
import sys

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from refarch import core, paths  # noqa: E402  (tools/refarch/ package)
from refarch.remote import default_catalogue, load_catalogue_json  # noqa: E402

ROOT = paths.CODE_ROOT


def get_catalogue(path=None, project=None):
    """Built catalogue.json (path or https URL) when given, else built from the data repo YAML; plus the overlay."""
    if path:
        cat, _ = load_catalogue_json(path)
        if project:
            from refarch.catalogue import apply_project
            apply_project(cat, project)
        return cat
    from refarch.catalogue import load_catalogue
    return load_catalogue(with_compat=False, project=project or None)


def request_from_args(a):
    req = json.loads(pathlib.Path(a.request).read_text()) if getattr(a, "request", None) else {}
    req.setdefault("arch", a.arch)
    for k in ("nodes", "sus", "variant", "node", "rack_kw", "nodes_per_rack", "bf3_mode", "pack_basis", "library"):
        v = getattr(a, k, None)
        if v is not None:
            req[k] = v
    if getattr(a, "project", None):
        from refarch.catalogue import load_project
        proj = load_project(a.project)
        req["project"] = proj
        req.setdefault("library", proj.get("library", "seed"))
        req.setdefault("nameplate_rule", "catalogue")
        dp = pathlib.Path(a.project) / "defaults.yaml"
        if dp.exists():  # private project request defaults (e.g. storage TB per GPU)
            import yaml
            for k, v in (yaml.safe_load(dp.read_text()) or {}).items():
                req[k] = {**v, **req.get(k, {})} if isinstance(v, dict) else req.get(k, v)
        if proj.get("facility_inputs"):
            req["facility"] = {**proj["facility_inputs"], **req.get("facility", {})}
    hall = req.setdefault("hall", {})
    if getattr(a, "containment", None):
        hall["containment"] = a.containment
    if getattr(a, "racks_per_row", None):
        hall["racks_per_row"] = a.racks_per_row
    if getattr(a, "max_row_length_m", None):
        hall["max_row_length_mm"] = round(a.max_row_length_m * 1000, 1)
    if getattr(a, "row_end_clearance_mm", None) is not None:
        hall["row_end_clearance_mm"] = a.row_end_clearance_mm
    return req


def write(layout, out):
    out = pathlib.Path(out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "layout.json").write_text(json.dumps(layout, indent=1, default=str))
    try:
        from render_html import render
        (out / "index.html").write_text(render(layout))
    except Exception as ex:  # the old single-page viewer; the new one is tools/viewer (stream B)
        print(f"  render_html failed: {ex!r}", file=sys.stderr)


def report(layout, out):
    t = layout["totals"]
    print(f"{t['racks']} racks ({len(layout['rack_types'])} types), {t['gpu_nodes']} nodes, {t['gpus']} GPUs, "
          f"{t['nameplate_kw']} kW nameplate, {t['design_kw']} kW design, {len(layout['cables'])} cables, "
          f"pack basis {layout['sizing']['pack_basis']} -> {out}")
    bad = [c for c in layout["checks"] if c["status"] != "OK"]
    from collections import Counter
    for st, n in Counter(c["status"] for c in bad).items():
        print(f"  {n} checks {st}: e.g. {next(c for c in bad if c['status'] == st)}")


def cmd_generate(a):
    cat = get_catalogue(a.catalogue, a.project)
    req = request_from_args(a)
    try:
        layout = core.generate(req, cat)
    except core.RefArchError as ex:
        sys.exit(str(ex))
    write(layout, a.out)
    report(layout, a.out)
    return layout


def cmd_build(a):
    """Builder path: architecture, GPU, server, count -> layout, refusing pairs the compatibility table rules out."""
    src = a.catalogue or default_catalogue() or paths.db_dir("catalogue.json")
    if not str(src).startswith("https://") and not pathlib.Path(src).exists():
        sys.exit(f"{src} missing: run tools/build_db.py first, or pass --catalogue <path|https url>")
    cat = get_catalogue(str(src), a.project)
    rows = [r for r in cat.get("compatibility", []) if r["arch"] == a.arch and r["equipment"] == a.server]
    if not rows:
        ok = sorted(r["equipment"] for r in cat.get("compatibility", []) if r["arch"] == a.arch
                    and r["status"] != "incompatible" and (not a.gpu or r["gpu"] == a.gpu))
        sys.exit(f"{a.server} is not a GPU node option for {a.arch}. Options{' for ' + a.gpu if a.gpu else ''}: {', '.join(ok)}")
    row = rows[0]
    if a.gpu and row["gpu"] != a.gpu:
        sys.exit(f"{a.server} is a {row['gpu']} system, not {a.gpu}")
    print(f"compatibility {a.arch} x {a.server}: {row['status']} ({'; '.join(row['reasons'])})")
    if row["status"] == "incompatible" and not a.force:
        sys.exit("incompatible (use --force to generate anyway)")
    a.nodes, a.node = a.count, a.server
    req = request_from_args(a)
    layout = core.generate(req, cat)
    layout["sizing"]["compatibility"] = row
    write(layout, a.out)
    report(layout, a.out)


def check_templates(a):
    """Compare each generated rack's totals with the workbook's own figures (`expected`), and the facility block with
    the workbook's facility figures when the project carries them (`facility_expected`)."""
    from refarch.catalogue import load_project
    project = load_project(a.project)
    layout = json.loads(pathlib.Path(a.layout).read_text())
    first = {}
    for r in layout["racks"]:
        first.setdefault(r["template"], r)
    fails = n = 0
    print(f"{'tmpl':5} {'field':14} {'sheet':>10} {'tool':>10}")
    for t in project["templates"]:
        r = first[t["id"]]["totals"]
        for f, want in t["expected"].items():
            have = r["u_blanked"] if f == "blanked_u" else r[f]
            ok = abs(have - want) < 1e-3
            fails += not ok
            n += 1
            print(f"{t['id']:5} {f:14} {want:10.3f} {have:10.3f} {'' if ok else '  <-- MISMATCH'}")
    tot = layout["totals"]
    print(f"\ncluster nameplate {tot['nameplate_kw']} kW, design {tot['design_kw']} kW, liquid {tot['to_liquid_kw']}, "
          f"air {tot['to_air_kw']}")
    print(f"{'PASS' if not fails else 'FAIL'} templates: {n - fails}/{n}")
    fe = project.get("facility_expected")
    if fe:
        fac = layout["facility"]
        ffails = 0
        print(f"\n{'facility field':22} {'sheet':>12} {'tool':>12}")
        for k, want in fe.items():
            have = fac.get(k)
            ok = have is not None and abs(have - want) < 1e-2
            ffails += not ok
            print(f"{k:22} {want:12.3f} {have if have is not None else float('nan'):12.3f} {'' if ok else '  <-- MISMATCH'}")
        print(f"{'PASS' if not ffails else 'FAIL'} facility: {len(fe) - ffails}/{len(fe)}")
        fails += ffails
    return fails


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    paths.add_args(ap, project=False)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list")

    def common(g):
        g.add_argument("--arch", required=True)
        g.add_argument("--variant")
        g.add_argument("--rack-kw", type=float, help="compute rack power limit; sets nodes per rack from the pack basis")
        g.add_argument("--nodes-per-rack", type=int, help="override nodes per compute rack")
        g.add_argument("--bf3-mode", choices=["nic", "dpu"])
        g.add_argument("--pack-basis", choices=["design", "nameplate", "distribution"],
                       help="figure packed against the rack limit (default distribution)")
        g.add_argument("--library", choices=["models", "seed"])
        g.add_argument("--containment", choices=["hac", "cac", "open"])
        g.add_argument("--racks-per-row", type=int)
        g.add_argument("--max-row-length-m", type=float,
                       help="physical row limit in metres: racks + in-row CDUs + end clearances (the stricter of this "
                            "and --racks-per-row wins)")
        g.add_argument("--row-end-clearance-mm", type=float, help="clearance at each row end, inside the row length (default 0)")
        g.add_argument("--project")
        g.add_argument("--request", help="JSON request file; flags override it")
        g.add_argument("--catalogue", help="built catalogue.json (path or https URL); default: build from the data repo")
        g.add_argument("--out", required=True)

    g = sub.add_parser("generate")
    common(g)
    g.add_argument("--nodes", type=int, help="GPU nodes (NVL72: racks); or give --sus")
    g.add_argument("--sus", type=int, help="scalable units; nodes = sus x the architecture's SU size")
    g.add_argument("--node")
    b = sub.add_parser("build")
    common(b)
    b.add_argument("--gpu", help="GPU platform: B300, GB300, B200, ...")
    b.add_argument("--server", required=True)
    b.add_argument("--count", type=int, help="GPU nodes (NVL72: racks); or give --sus")
    b.add_argument("--sus", type=int, help="scalable units")
    b.add_argument("--force", action="store_true")
    c = sub.add_parser("check-templates")
    c.add_argument("--project", required=True)
    c.add_argument("--layout", required=True)
    a = ap.parse_args(argv)
    paths.apply_args(a)
    if a.cmd == "list":
        from refarch.catalogue import load_architectures
        for aid, d in load_architectures().items():
            print(f"{aid:40} {str(d.get('version') or ''):12} {d['title']}")
    elif a.cmd == "generate":
        cmd_generate(a)
    elif a.cmd == "build":
        cmd_build(a)
    else:
        sys.exit(1 if check_templates(a) else 0)


if __name__ == "__main__":
    main()
