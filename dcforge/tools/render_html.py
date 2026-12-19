"""Render a rack-layout JSON as one self-contained viewer page (thin wrapper over tools/viewer/).

render(layout) -> HTML string, kept for refarch.py's `--out` step. The page inlines the viewer CSS/JS and the
layout (upgraded to the layout@0.2 fields by tools/viewer/upgrade.py when the generator has not written them),
so it opens offline apart from the CDN fonts and three.js. tools/viewer/build.py adds 3D models and the ontology.
"""
import copy
import html
import json
import pathlib
import sys
import os  # noqa: E402
import pathlib as _pl  # noqa: E402
import sys as _sys  # noqa: E402
_sys.path.insert(0, str(_pl.Path(__file__).resolve().parent))  # tools/ (the refarch package)
from refarch import paths  # noqa: E402

VIEWER = pathlib.Path(__file__).resolve().parent / "viewer"
sys.path.insert(0, str(VIEWER))
import upgrade as _upgrade  # noqa: E402

THREE = "0.170.0"
HEAD_LIBS = f"""<link rel="stylesheet" href="https://cdn.jsdelivr.net/npm/@fontsource/ibm-plex-sans-condensed@5.1.0/400.css">
<link rel="stylesheet" href="https://cdn.jsdelivr.net/npm/@fontsource/ibm-plex-sans-condensed@5.1.0/500.css">
<link rel="stylesheet" href="https://cdn.jsdelivr.net/npm/@fontsource/ibm-plex-sans-condensed@5.1.0/600.css">
<link rel="stylesheet" href="https://cdn.jsdelivr.net/npm/@fontsource/ibm-plex-mono@5.1.0/400.css">
<link rel="stylesheet" href="https://cdn.jsdelivr.net/npm/@fontsource/ibm-plex-mono@5.1.0/500.css">
<link rel="stylesheet" href="https://cdn.jsdelivr.net/npm/@fontsource/ibm-plex-mono@5.1.0/600.css">
<script type="importmap">{{"imports":{{"three":"https://cdn.jsdelivr.net/npm/three@{THREE}/build/three.module.js",
"three/addons/":"https://cdn.jsdelivr.net/npm/three@{THREE}/examples/jsm/"}}}}</script>"""


def _js(obj):
    return json.dumps(obj, separators=(",", ":"), default=str).replace("</", "<\\/")


def render(layout, models=None, ontology=None, ontology_href=None, upgrade=True, overlay=None, racks3d=None, hall3d=None):
    L = _upgrade.upgrade(copy.deepcopy(layout)) if upgrade else layout
    if models is None:  # called from refarch.py / make_examples.py: point at the repo's models (page in out/<name>/)
        models = {}
        try:
            import build as _build
            for eq_id in L.get("equipment", {}):
                glb, meta = _build.find_model(eq_id)
                if glb:
                    meta["glb"] = os.path.relpath(glb, paths.out_dir("_page"))  # page in out/<name>/
                    models[eq_id] = meta
        except Exception:
            models = {}
    if ontology is None:
        try:
            import build as _build
            ontology, ontology_href = _build.load_ontology()
            ov = paths.overlay_file(L.get('architecture', {}).get('id'))
            if ontology and overlay is None and ov.exists():
                import yaml
                overlay = yaml.safe_load(ov.read_text())
        except Exception:
            pass
    a = L.get("architecture", {})
    title = f"{a.get('id', 'layout')} · {L.get('sizing', {}).get('nodes', '')} nodes"
    css = (VIEWER / "static" / "app.css").read_text()
    js = (VIEWER / "static" / "app.js").read_text() + "\n" + (VIEWER / "static" / "views2.js").read_text() + "\n" + (VIEWER / "static" / "views3.js").read_text() + "\n" + (VIEWER / "static" / "views4.js").read_text() + "\n" + (VIEWER / "static" / "views5.js").read_text() + "\n" + (VIEWER / "static" / "views6.js").read_text() + "\n" + (VIEWER / "static" / "views7.js").read_text()
    opts = {"models": models or {}, "ontology": ontology, "ontologyHref": ontology_href, "overlay": overlay, "racks3d": racks3d or {}, "hall3d": hall3d}
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Rack Layout Viewer</title><meta name="description" content="{html.escape(title)}">
{HEAD_LIBS}
<style>{css}</style></head><body><div id="app"></div>
<script id="ra-data" type="application/json">{_js(L)}</script>
<script id="ra-opts" type="application/json">{_js(opts)}</script>
<script>{js}</script>
<script>RA.mount(JSON.parse(document.getElementById('ra-data').textContent), document.getElementById('app'),
 JSON.parse(document.getElementById('ra-opts').textContent));</script></body></html>"""


if __name__ == "__main__":
    src = pathlib.Path(sys.argv[1])
    lay = json.loads((src / "layout.json" if src.is_dir() else src).read_text())
    out = pathlib.Path(sys.argv[2]) if len(sys.argv) > 2 else (src if src.is_dir() else src.parent) / "index.html"
    out.write_text(render(lay))
    print(out)
