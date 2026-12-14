#!/usr/bin/env python3
"""Build viewer folders (TOOLKIT.md section 7).

  tools/viewer/build.py out/<example> [out/<example> ...]   index.html + models/ next to layout.json
  tools/viewer/build.py --all                               every out/*/layout.json
  tools/viewer/build.py --builder out/builder               the site: workflow home (index.html), the Pyodide builder
                                                            (builder.html), review page, workflow plan (workflows.html)

A layout folder keeps its layout.json (stream A's output, never rewritten here). index.html is self-contained
(layout inlined); 3D models are copied to models/<equipment-id>/ so the folder works from `share`.
"""
import argparse
import json
import pathlib
import shutil
import sys
import pathlib as _pl  # noqa: E402
import sys as _sys  # noqa: E402
_sys.path.insert(0, str(_pl.Path(__file__).resolve().parent.parent))  # tools/ (the refarch package)
from refarch import paths  # noqa: E402

HERE = pathlib.Path(__file__).resolve().parent
ROOT = paths.CODE_ROOT  # dcforge/
sys.path.insert(0, str(HERE.parent))
import render_html  # noqa: E402


def find_model(eq_id):
    """Return (glb, meta) from the data repo's catalogue/models3d (built GLBs) or the models3d/poc proof of concept."""
    d = paths.cat("models3d") / eq_id
    if not (d / "model.glb").exists():
        idx = paths.cat("models3d") / "index.json"
        try:
            items = json.loads(idx.read_text()).get("items", []) if idx.exists() else []
        except ValueError:  # stream C rewriting it right now
            items = []
        if items:
            for it in items:
                if eq_id in (it.get("aliases") or []) and it.get("glb"):
                    d = paths.cat("models3d") / it.get("path", it["id"])
                    break
    if (d / "model.glb").exists():
        meta = json.loads((d / "model.json").read_text()) if (d / "model.json").exists() else {}
        feats = {}
        for name, n in (meta.get("nodes") or {}).items():
            if not name.startswith("feat:"):
                continue
            fid = name.split(":", 2)[-1]  # node name feat:<face>:<id> is what the GLB carries
            feats[fid] = {"label": n.get("label"), "kind": n.get("kind"), "node": name, "tol_mm": n.get("tol_mm"),
                          "method": n.get("method"), "conf": n.get("conf")}
        return d / "model.glb", {"lod": meta.get("lod"), "tolerance_mm": meta.get("tolerance_mm"), "method": meta.get("method"),
                                 "features": feats, "up": "y"}
    p = paths.out_dir("poc") / eq_id
    if (p / f"{eq_id}.glb").exists():
        feats = {}
        if (p / "nodes.json").exists():
            for n in json.loads((p / "nodes.json").read_text()).get("nodes", []):
                ex, name = n.get("extras") or {}, n.get("name", "")
                if "." in name and not ex.get("zone"):
                    feats[name.split(".", 1)[1]] = {"label": ex.get("label"), "kind": ex.get("kind"), "node": name}
        return p / f"{eq_id}.glb", {"lod": "poc", "tolerance_mm": None, "method": "proof of concept", "features": feats, "up": "z"}
    return None, None


def load_ontology():
    f = paths.cat("ontology", "gpu-cluster.yaml")
    if not f.exists():
        return None, None
    try:
        import yaml
        o = yaml.safe_load(f.read_text())
    except Exception as e:  # PyYAML missing or file mid-edit
        print(f"  ontology not loaded: {e}")
        return None, None
    href = "../../ontology/index.html" if (paths.out_dir("ontology", "index.html")).exists() else None
    return o, href


def build(folder, ontology=None, href=None):
    folder = pathlib.Path(folder)
    lay = json.loads((folder / "layout.json").read_text())
    models = {}
    for eq_id in lay.get("equipment", {}):
        glb, meta = find_model(eq_id)
        if not glb:
            continue
        dst = folder / "models" / eq_id
        dst.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(glb, dst / "model.glb")
        meta["glb"] = f"models/{eq_id}/model.glb"
        models[eq_id] = meta
    racks3d, hall3d = build_3d(folder, lay)
    build_usd(folder)
    overlay = None
    ov = paths.overlay_file(lay.get('architecture', {}).get('id'))
    if ontology and ov.exists():
        import yaml
        overlay = yaml.safe_load(ov.read_text())
    (folder / "index.html").write_text(render_html.render(lay, models=models, ontology=ontology, ontology_href=href, overlay=overlay,
                                                                racks3d=racks3d, hall3d=hall3d))
    print(f"{folder}/index.html  ({len(lay.get('racks', []))} racks, {len(models)} 3D models)")


def build_usd(folder):
    """OpenUSD copies of the layout (tools/export_usd.py) in <folder>/usd/: hall.usdz (binary layer when usd-core is
    installed, instanced), hall.usda (instanced, text) and hall-web.usdz (flat text, for the three.js reader on usd.html)."""
    import importlib.util
    spec = importlib.util.spec_from_file_location("export_usd", HERE.parent / "export_usd.py")
    eu = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(eu)
    out = folder / "usd"
    out.mkdir(exist_ok=True)
    src = str(folder / "layout.json")
    try:
        for name, flat in (("hall.usdz", False), ("hall.usda", False), ("hall-web.usdz", True)):
            eu.main([src, str(out / name)] + (["--flat", "--text"] if flat else []))
    except Exception as e:  # an export failure must not stop the viewer build
        print(f"  usd export skipped: {e}")


def build_3d(folder, lay):
    """Rack-type and hall GLBs via stream C's equipment/models3d/build_rack.py (skipped if absent or failing)."""
    br = paths.CODE_ROOT / "models3d" / "build_rack.py"
    if not br.exists() or not lay.get("rack_types"):
        return {}, None
    import subprocess
    out = folder / "models" / "racks"
    out.mkdir(parents=True, exist_ok=True)
    racks3d, hall3d = {}, None
    for t in lay["rack_types"]:
        dst = out / f"{t['id']}.glb"
        r = subprocess.run([sys.executable, str(br), str(folder / "layout.json"), "--rack", t["members"][0], "--out", str(dst)],
                           capture_output=True, text=True)
        if r.returncode == 0 and dst.exists():
            racks3d[t["id"]] = f"models/racks/{t['id']}.glb"
    dst = folder / "models" / "hall.glb"
    r = subprocess.run([sys.executable, str(br), str(folder / "layout.json"), "--hall", "--out", str(dst)], capture_output=True, text=True)
    if r.returncode == 0 and dst.exists():
        hall3d = "models/hall.glb"
    return racks3d, hall3d


def build_builder(folder):
    folder = pathlib.Path(folder)
    (folder / "py").mkdir(parents=True, exist_ok=True)
    st = HERE / "static"
    for f in ("app.css", "app.js", "views2.js", "views3.js", "views4.js", "views5.js", "views6.js", "views7.js", "builder.js",
              "review.html", "review.js", "configs.js", "home.js"):
        shutil.copyfile(st / f, folder / f)
    # index.html = the workflow home (WORKFLOWS.md); the builder is builder.html next to it
    (folder / "builder.html").write_text((st / "builder.html").read_text().replace("<!--HEAD_LIBS-->", render_html.HEAD_LIBS))
    for src, dst in (("home.html", "index.html"), ("workflows.html", "workflows.html"), ("usd.html", "usd.html")):
        (folder / dst).write_text((st / src).read_text().replace("<!--HEAD_LIBS-->", render_html.HEAD_LIBS))
    wf = ROOT / "docs" / "WORKFLOWS.md"
    if wf.exists():
        shutil.copyfile(wf, folder / "workflows.md")
    # generator sources for Pyodide: stream A's pure core (tools/refarch/ package or tools/refarch_core.py), plus upgrade.py
    files = [HERE / "upgrade.py"]
    pkg = paths.TOOLS / "refarch"
    if pkg.is_dir():
        files += sorted(pkg.rglob("*.py"))
    for alt in ("refarch_core.py", "core.py"):
        if (paths.TOOLS / alt).exists():
            files.append(paths.TOOLS / alt)
    manifest = []
    for f in files:
        rel = f.relative_to(paths.TOOLS) if f.is_relative_to(paths.TOOLS / "refarch") or f.parent == paths.TOOLS else pathlib.Path(f.name)
        if f.name == "upgrade.py":
            rel = pathlib.Path("upgrade.py")
        (folder / "py" / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(f, folder / "py" / rel)
        manifest.append(str(rel))
    cat = paths.db_dir("catalogue.json")
    if cat.exists():
        shutil.copyfile(cat, folder / "catalogue.json")
    (folder / "py" / "manifest.json").write_text(json.dumps(manifest))
    o, _ = load_ontology()
    (folder / "ontology.json").write_text(json.dumps(o, default=str) if o else "null")
    # 3D models for any equipment in the catalogue
    models = {}
    if cat.exists():
        c = json.loads(cat.read_text())
        eqs = c.get("equipment") or {}
        for eq_id in (eqs if isinstance(eqs, dict) else [e.get("id") for e in eqs]):
            glb, meta = find_model(eq_id)
            if glb:
                (folder / "models" / eq_id).mkdir(parents=True, exist_ok=True)
                shutil.copyfile(glb, folder / "models" / eq_id / "model.glb")
                meta["glb"] = f"models/{eq_id}/model.glb"
                models[eq_id] = meta
    (folder / "models.json").write_text(json.dumps(models))
    (folder / "home.json").write_text(json.dumps(home_data(folder, cat), default=str))
    print(f"{folder}/index.html  builder ({len(manifest)} python files, catalogue {'yes' if cat.exists() else 'MISSING'}, {len(models)} models)")


def home_data(folder, cat):
    """home.json for the workflow home: catalogue summary and architectures, example viewers placed under
    <folder>/examples/<name>/ (index.html + layout.json), and the construction options (dcforge-data
    catalogue/construction/shell-options.yaml) for the site master plan mockup."""
    out = {"catalogue": {}, "architectures": [], "examples": [], "construction": None}
    if cat.exists():
        c = json.loads(cat.read_text())
        A, E = c.get("architectures") or {}, c.get("equipment") or {}
        out["catalogue"] = {"built": c.get("built"), "items": len(E), "architectures": len(A)}
        out["architectures"] = sorted(({"id": k, "title": v.get("title") or k, "publisher": v.get("publisher")} for k, v in A.items()),
                                      key=lambda a: a["title"])
    for lay in sorted(pathlib.Path(folder).glob("examples/*/layout.json")):
        try:
            L = json.loads(lay.read_text())
        except ValueError:
            continue
        a, t = L.get("architecture") or {}, L.get("totals") or {}
        deploy = (L.get("mgmt") or {}).get("deploy")
        out["examples"].append({"name": lay.parent.name, "href": f"examples/{lay.parent.name}/",
                                "title": a.get("title") or a.get("id") or lay.parent.name, "publisher": a.get("publisher"),
                                "gpus": t.get("gpus"), "racks": t.get("racks"), "design_kw": t.get("design_kw"),
                                "liquid_kw": t.get("to_liquid_kw"), "deploy": deploy})
    f = paths.cat("construction", "shell-options.yaml")
    if f.exists():
        try:
            import yaml
            out["construction"] = yaml.safe_load(f.read_text())
        except Exception as e:  # PyYAML missing or file mid-edit
            print(f"  construction options not loaded: {e}")
    return out


def generate(folder, request):
    """Run stream A's refarch.core.generate on the YAML catalogue and write layout.json (then build the viewer)."""
    from refarch import catalogue, core
    global _CAT
    if "_CAT" not in globals():
        _CAT = catalogue.load_catalogue()
    lay = core.generate(request, _CAT)
    folder = pathlib.Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "layout.json").write_text(json.dumps(lay, indent=1, default=str))
    return folder


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    paths.add_args(ap)
    ap.add_argument("folders", nargs="*")
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--builder")
    ap.add_argument("--request", help="JSON generator request: run refarch.core.generate into the (single) folder first")
    ap.add_argument("--layout", help="layout JSON file to copy into the (single) folder before building")
    ap.add_argument("--examples", help="JSON file {folder: request}: generate and build each")
    a = paths.apply_args(ap.parse_args())
    o, href = load_ontology()
    folders = list(a.folders)
    if a.all:
        folders += [p.parent for p in sorted((paths.out_dir()).glob("*/layout.json"))]
    if a.layout:  # a layout file elsewhere (e.g. out/cabling/<case>.layout.json) -> its own viewer folder
        dst = pathlib.Path(folders[0]); dst.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(a.layout, dst / "layout.json")
    if a.request:
        generate(folders[0], json.loads(a.request))
    if a.examples:
        for f, req in json.loads(pathlib.Path(a.examples).read_text()).items():
            folders.append(generate(ROOT / f if not pathlib.Path(f).is_absolute() else f, req))
    for f in folders:
        build(f, o, href)
    if a.builder:
        build_builder(a.builder)


if __name__ == "__main__":
    main()
