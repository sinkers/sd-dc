#!/usr/bin/env python3
"""Build the LOD 300 proof-of-concept 3D model of one equipment model file.

    python3 poc/build_model.py models/<vendor>/<model>.yaml poc/out/<model>

Steps: YAML -> JSON; headless FreeCAD (`freecadcmd poc/fc_build.py`) builds the parametric solid (chassis with
port pockets, PSU/fan/drive modules, buttons, LEDs, labels, liquid connectors) and exports STEP and GLB (one
glTF node per feature, label/port/tolerance in node extras); then two PNG sets are drawn:
  <id>-front.png / <id>-rear.png       labelled orthographic elevations drawn from the same feature table
  <id>-3d-front.png / <id>-3d-rear.png perspective renders of the exported GLB (three.js in headless Chromium)
"""
import json
import os
import subprocess
import sys
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "tools"))
from schema import val, validate, lod_reached  # noqa: E402


def elevation_png(doc, face_name, path):
    """Orthographic face elevation drawn from the feature table, with numbered callouts and a legend."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.patches import Rectangle, Circle

    body = doc["physical"]["body"]
    W, H = float(val(body["w_mm"])), float(val(body["h_mm"]))
    face = doc["faces"][face_name]
    feats = face.get("features") or []
    colours = {"port": "#16161a", "power_inlet": "#000", "psu": "#55585e", "fan": "#2e3033", "drive_bay": "#777a80",
               "button": "#f2f2f2", "led": "#22c35e", "label": "#fffbe6", "liquid_connector": "#2a5bd7", "usb": "#2a46a0",
               "video": "#2a46a0", "serial": "#2a46a0", "handle": "#333", "ear": "#b9ad8c", "module_bay": "#8a8d93",
               "latch": "#e07b10", "vent": "#44464a", "display": "#24414f", "other": "#9a9a9a"}
    zc = {"fan_zone": "#3a3c40", "psu_zone": "#7d8087", "io_zone": "#dfe1e4", "drive_zone": "#34363a", "zone": "#a9acb2"}
    fig = plt.figure(figsize=(16, 16 * (H + 40) / (W + 60) * 0.62 + 7))
    ax = fig.add_axes([0.04, 0.42, 0.92, 0.54])
    ax.add_patch(Rectangle((0, 0), W, H, fc="#c9cbd0", ec="#333", lw=1.2))
    for z in face.get("zones") or []:
        ax.add_patch(Rectangle((z["x_mm"] - z["w_mm"] / 2, z["y_mm"] - z["h_mm"] / 2), z["w_mm"], z["h_mm"],
                               fc=zc.get(z.get("kind"), "#aaa"), ec="#555", lw=0.6, alpha=0.55))
    order = sorted(feats, key=lambda f: -(float(val(f.get("w_mm") or 6)) * float(val(f.get("h_mm") or 6))))
    for ft in order:
        x, y = float(val(ft["x_mm"])), float(val(ft["y_mm"]))
        w, h = float(val(ft.get("w_mm") or 6)), float(val(ft.get("h_mm") or 6))
        c = colours.get(ft.get("kind"), "#a33")
        if ft.get("colour") and ft.get("kind") in ("led", "button"):
            c = {"amber": "#f29a0c", "blue": "#2766f2", "white": "#fafafa", "red": "#e01b1b", "green": "#22c35e"}.get(
                ft["colour"].split("/")[0].strip().lower(), c)
        if ft.get("shape") == "round" or ft.get("kind") == "led":
            ax.add_patch(Circle((x, y), max(w, 2) / 2, fc=c, ec="#111", lw=0.5, zorder=3))
        else:
            ax.add_patch(Rectangle((x - w / 2, y - h / 2), w, h, fc=c, ec="#111", lw=0.5, zorder=2,
                                   alpha=0.9 if ft.get("kind") in ("psu", "module_bay", "drive_bay", "fan", "ear") else 1))
    # numbered callouts (manual style): number at the feature, legend below
    called = [f for f in feats if f.get("kind") not in ("ear",)]
    called.sort(key=lambda f: (-round(float(val(f["y_mm"])) / 12), float(val(f["x_mm"]))))
    legend = []
    for i, ft in enumerate(called, 1):
        x, y = float(val(ft["x_mm"])), float(val(ft["y_mm"]))
        big = ft.get("kind") in ("psu", "fan", "drive_bay", "module_bay", "display")
        ax.text(x, y + (0 if big else float(val(ft.get("h_mm") or 6)) / 2 + 3), str(i), ha="center",
                va="center" if big else "bottom", fontsize=6.5, zorder=6, color="white" if big else "#b00020",
                fontweight="bold")
        t = f"{i}  {ft.get('label') or ft['id']}"
        if ft.get("port"):
            t += f"  [{ft['port']}]"
        t += f"  ({x:.0f}, {y:.0f})"
        legend.append(t)
    tol = face.get("tol_mm")
    ax.set_title(f"{doc['vendor']} {doc['model']}: {face_name} face, as seen facing it. Datum: bottom-left corner of the "
                 f"chassis body; mm. Method {face.get('method')}, tolerance ±{tol} mm (per-feature values in the model file)",
                 fontsize=9)
    ax.set_xlim(-25, W + 25)
    ax.set_ylim(-10, H + 12)
    ax.set_aspect("equal")
    ax.set_xticks(range(0, int(W) + 1, 50))
    ax.set_yticks(range(0, int(H) + 1, 50))
    ax.tick_params(labelsize=7)
    ax.grid(True, lw=0.25, color="#999", alpha=0.5)
    lx = fig.add_axes([0.04, 0.01, 0.92, 0.38])
    lx.axis("off")
    ncol = 3
    per = -(-len(legend) // ncol)
    for c in range(ncol):
        lx.text(c / ncol, 1.0, "\n".join(legend[c * per:(c + 1) * per]), va="top", ha="left", fontsize=6.3,
                family="monospace", transform=lx.transAxes)
    fig.savefig(path, dpi=160, bbox_inches="tight", pad_inches=0.2)
    plt.close(fig)


VIEWER = """<!doctype html><html><head><meta charset=utf-8><style>html,body{margin:0;background:#f4f5f7}</style>
<script type="importmap">{"imports":{"three":"https://cdn.jsdelivr.net/npm/three@0.160.0/build/three.module.js",
"three/addons/":"https://cdn.jsdelivr.net/npm/three@0.160.0/examples/jsm/"}}</script></head><body>
<script type="module">
import * as THREE from 'three'; import {GLTFLoader} from 'three/addons/loaders/GLTFLoader.js';
const r=new THREE.WebGLRenderer({antialias:true,preserveDrawingBuffer:true}); r.setSize(1600,900); r.setClearColor(0xf4f5f7);
document.body.appendChild(r.domElement); const s=new THREE.Scene();
s.add(new THREE.HemisphereLight(0xffffff,0x555555,1.6)); const d=new THREE.DirectionalLight(0xffffff,1.4); d.position.set(1,2,1.5); s.add(d);
const d2=new THREE.DirectionalLight(0xffffff,0.8); d2.position.set(-1,1,-1.5); s.add(d2);
window.go=(B64,VIEW,TGT,DIST)=>{const glb=Uint8Array.from(atob(B64),c=>c.charCodeAt(0)).buffer;
new GLTFLoader().parse(glb,'',g=>{s.add(g.scene); const b=new THREE.Box3().setFromObject(g.scene); const c=b.getCenter(new THREE.Vector3());
 const sz=b.getSize(new THREE.Vector3()); const cam=new THREE.PerspectiveCamera(30,16/9,0.01,100);
 const side=VIEW==='rear'?-1:1; const L=Math.max(sz.x,sz.y,sz.z);
 let tgt=c, dist=sz.length()/2/Math.sin(THREE.MathUtils.degToRad(15))*1.02;
 if(TGT){tgt=new THREE.Vector3(TGT[0]/1000,TGT[2]/1000,-TGT[1]/1000); dist=DIST;}
 const dir=new THREE.Vector3(0.42*side,0.30,1.0*side).normalize(); cam.position.copy(tgt).addScaledVector(dir,dist); cam.lookAt(tgt); r.render(s,cam); window.DONE=true;});};
</script></body></html>"""


def render_3d(glb_path, out_png, view, target=None, dist=None):
    import base64
    from playwright.sync_api import sync_playwright
    html = VIEWER
    b64 = base64.b64encode(Path(glb_path).read_bytes()).decode()
    with sync_playwright() as p:
        br = p.chromium.launch(args=["--use-gl=angle", "--use-angle=swiftshader", "--enable-unsafe-swiftshader"])
        pg = br.new_page(viewport={"width": 1600, "height": 900})
        pg.set_content(html)
        pg.wait_for_function("typeof window.go==='function'", timeout=60000)
        pg.evaluate("([b, v, t, d]) => window.go(b, v, t, d)", [b64, view, target, dist])
        pg.wait_for_function("window.DONE===true", timeout=60000)
        pg.screenshot(path=out_png)
        br.close()


def main():
    src, out = Path(sys.argv[1]), Path(sys.argv[2])
    out.mkdir(parents=True, exist_ok=True)
    doc = yaml.safe_load(src.read_text())
    errs, warns = validate(doc)
    if errs:
        sys.exit(f"model file invalid: {errs}")
    j = out / (doc["id"] + ".json")
    j.write_text(json.dumps(doc, default=str))
    env = dict(os.environ, EQ_JSON=str(j), EQ_OUT=str(out))
    r = subprocess.run(["freecadcmd", str(HERE / "fc_build.py")], env=env, capture_output=True, text=True)
    print(r.stdout[-2000:], r.stderr[-2000:])
    if r.returncode:
        sys.exit("freecadcmd failed")
    j.unlink()
    for face in ("front", "rear"):
        if (doc.get("faces") or {}).get(face, {}).get("features"):
            elevation_png(doc, face, out / f"{doc['id']}-{face}.png")
            render_3d(out / f"{doc['id']}.glb", str(out / f"{doc['id']}-3d-{face}.png"), face)
            # close-up of the densest I/O zone on the face (io_zone, else drive_zone)
            zs = [z for z in doc["faces"][face].get("zones") or [] if z.get("kind") in ("io_zone", "drive_zone")]
            if zs:
                z = zs[0]
                W = float(val(doc["physical"]["body"]["w_mm"])); Dd = float(val(doc["physical"]["body"]["d_mm"]))
                x = z["x_mm"] if face == "front" else W - z["x_mm"]
                render_3d(out / f"{doc['id']}.glb", str(out / f"{doc['id']}-3d-{face}-io.png"), face,
                          [x, 0 if face == "front" else Dd, z["y_mm"]], 0.62)
    print("LOD reached:", lod_reached(doc))


if __name__ == "__main__":
    main()
