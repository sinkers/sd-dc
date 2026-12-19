"""Annotated elevation PNGs (numbered callouts + legend) and three.js 3D renders of a GLB."""
from __future__ import annotations

import base64
from pathlib import Path

COLOURS = {"port": "#16161a", "power_inlet": "#000", "psu": "#55585e", "fan": "#2e3033", "drive_bay": "#777a80",
           "button": "#f2f2f2", "led": "#22c35e", "label": "#fffbe6", "liquid_connector": "#2a5bd7", "usb": "#2a46a0",
           "video": "#2a46a0", "serial": "#2a46a0", "handle": "#333", "ear": "#b9ad8c", "module_bay": "#8a8d93",
           "latch": "#e07b10", "vent": "#44464a", "display": "#24414f", "other": "#9a9a9a", "pcie_slot": "#6d7078",
           "ocp_slot": "#6d7078", "cable_exit": "#555"}
ZC = {"fan_zone": "#3a3c40", "psu_zone": "#7d8087", "io_zone": "#dfe1e4", "drive_zone": "#34363a", "zone": "#a9acb2"}
NAMED = {"amber": "#f29a0c", "blue": "#2766f2", "white": "#fafafa", "red": "#e01b1b", "green": "#22c35e",
         "orange": "#f07a0c", "yellow": "#f2d40c", "black": "#111", "grey": "#888"}


def _fc(ft):
    c = COLOURS.get(ft.get("kind"), "#a33")
    if ft.get("kind") == "liquid_connector":
        lab = (ft.get("label") or "").lower() + ft["id"]
        c = "#d22" if any(t in lab for t in ("return", "outlet", "-out", "hot")) else "#2a5bd7"
    if ft.get("colour") and isinstance(ft["colour"], str):
        c = NAMED.get(ft["colour"].split("/")[0].strip().lower(), c)
    return c


def draw_face(ax, feats, zones, dx=0.0, dy=0.0, numbers=True, start=1, fs=6.5):
    from matplotlib.patches import Rectangle, Circle
    for z in zones or []:
        ax.add_patch(Rectangle((dx + z["x_mm"] - z["w_mm"] / 2, dy + z["y_mm"] - z["h_mm"] / 2), z["w_mm"], z["h_mm"],
                               fc=ZC.get(z.get("kind"), "#aaa"), ec="#555", lw=0.6, alpha=0.55, zorder=1))
    order = sorted(feats, key=lambda f: -(f["w_mm"] * f["h_mm"]))
    for ft in order:
        x, y, w, h = dx + ft["x_mm"], dy + ft["y_mm"], ft["w_mm"], ft["h_mm"]
        c = _fc(ft)
        if ft.get("shape") == "round" or (ft.get("kind") in ("led", "liquid_connector") and ft.get("shape") != "rect"):
            ax.add_patch(Circle((x, y), max(w, 2) / 2, fc=c, ec="#111", lw=0.5, zorder=3))
        else:
            ax.add_patch(Rectangle((x - w / 2, y - h / 2), w, h, fc=c, ec="#111", lw=0.5, zorder=2,
                                   alpha=0.9 if ft.get("kind") in ("psu", "module_bay", "drive_bay", "fan", "ear") else 1))
    if not numbers:
        return []
    called = [f for f in feats if f.get("kind") not in ("ear",)]
    called.sort(key=lambda f: (-round(f["y_mm"] / 12), f["x_mm"]))
    legend = []
    for i, ft in enumerate(called, start):
        x, y = dx + ft["x_mm"], dy + ft["y_mm"]
        big = ft.get("kind") in ("psu", "fan", "drive_bay", "module_bay", "display", "pcie_slot", "ocp_slot") and ft["h_mm"] > 9
        ax.text(x, y + (0 if big else ft["h_mm"] / 2 + 2), str(i), ha="center", va="center" if big else "bottom",
                fontsize=fs, zorder=6, color="white" if big else "#b00020", fontweight="bold")
        t = f"{i:>3} {ft.get('label') or ft['id']}"
        if ft.get("port"):
            t += f" [{ft['port']}]"
        t += f" ({ft['x_mm']:.0f},{ft['y_mm']:.0f})"
        if ft.get("tol_mm") is not None:
            t += f" ±{ft['tol_mm']:g}"
        legend.append(t)
    return legend


def _tr(tols):
    a, b = min(tols, default=0), max(tols, default=0)
    return f"{a:g}" if a == b else f"{a:g}-{b:g}"


def elevation_png(R, face_name, path):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.patches import Rectangle
    W = R["W"]
    H = R["H"] if face_name in ("front", "rear") else R["D"]
    face = R["faces"][face_name]
    feats = face.get("features") or []
    aspect = (H + 30) / (W + 60)
    n = len([f for f in feats if f.get("kind") != "ear"])
    ncol = 3 if W > 300 else 2
    legend_h = max(2.0, (-(-n // ncol)) * 0.105 + 0.6)
    figw = 16 if W > 300 else 9
    plot_h = max(min(figw * aspect, 14), 2.2)
    fig = plt.figure(figsize=(figw, plot_h + legend_h + 0.8))
    tot = plot_h + legend_h + 0.8
    ax = fig.add_axes([0.04, (legend_h + 0.3) / tot, 0.92, plot_h / tot])
    ax.add_patch(Rectangle((0, 0), W, H, fc="#c9cbd0", ec="#333", lw=1.2))
    legend = draw_face(ax, feats, face.get("zones"))
    tols = [f["tol_mm"] for f in feats if f.get("tol_mm") is not None]
    ax.set_title(f"{R.get('vendor') or ''} {R['model']}: {face_name} face, as seen facing it. Datum: bottom-left of the body, mm. "
                 f"Method {face.get('method')}; tolerance ±{_tr(tols)} mm. "
                 f"LOD {R['lod']}.", fontsize=9)
    ax.set_xlim(-25, W + 25)
    ax.set_ylim(-8, H + 10)
    ax.set_aspect("equal")
    step = 50 if W > 200 else 20
    ax.set_xticks(range(0, int(W) + 1, step))
    ax.set_yticks(range(0, int(H) + 1, step if H > 60 else 10))
    ax.tick_params(labelsize=7)
    ax.grid(True, lw=0.25, color="#999", alpha=0.5)
    lx = fig.add_axes([0.02, 0.01, 0.96, legend_h / tot])
    lx.axis("off")
    per = -(-len(legend) // ncol) or 1
    for c in range(ncol):
        lx.text(c / ncol, 1.0, "\n".join(legend[c * per:(c + 1) * per]), va="top", ha="left", fontsize=6.0,
                family="monospace", transform=lx.transAxes)
    fig.savefig(path, dpi=150, bbox_inches="tight", pad_inches=0.15)
    plt.close(fig)


VIEWER = """<!doctype html><html><head><meta charset=utf-8><style>html,body{margin:0;background:#f4f5f7}</style>
<script type="importmap">{"imports":{"three":"https://cdn.jsdelivr.net/npm/three@0.160.0/build/three.module.js",
"three/addons/":"https://cdn.jsdelivr.net/npm/three@0.160.0/examples/jsm/"}}</script></head><body>
<script type="module">
import * as THREE from 'three'; import {GLTFLoader} from 'three/addons/loaders/GLTFLoader.js';
const r=new THREE.WebGLRenderer({antialias:true,preserveDrawingBuffer:true}); r.setSize(1600,900); r.setClearColor(0xf4f5f7);
document.body.appendChild(r.domElement); const s=new THREE.Scene();
s.add(new THREE.HemisphereLight(0xffffff,0x555555,1.6)); const d=new THREE.DirectionalLight(0xffffff,1.4); d.position.set(-1,2,-1.5); s.add(d);
const d2=new THREE.DirectionalLight(0xffffff,0.8); d2.position.set(1,1,1.5); s.add(d2);
window.go=(B64,VIEW,TGT,DIST)=>{const glb=Uint8Array.from(atob(B64),c=>c.charCodeAt(0)).buffer;
new GLTFLoader().parse(glb,'',g=>{s.add(g.scene); const b=new THREE.Box3().setFromObject(g.scene); const c=b.getCenter(new THREE.Vector3());
 const sz=b.getSize(new THREE.Vector3()); const cam=new THREE.PerspectiveCamera(30,16/9,0.01,500);
 const side=VIEW==='rear'?1:-1;
 let tgt=c, dist=sz.length()/2/Math.sin(THREE.MathUtils.degToRad(15))*1.0;
 if(TGT){tgt=new THREE.Vector3(TGT[0],TGT[1],TGT[2]); dist=DIST;}
 let dir=new THREE.Vector3(-0.42*side,0.30,1.0*side);
 if(VIEW==='top') dir=new THREE.Vector3(-0.35,1.0,-0.55);
 if(VIEW==='front-straight') dir=new THREE.Vector3(0,0.05,-1);
 if(VIEW==='side') dir=new THREE.Vector3(-1,0.05,0);
 dir.normalize(); cam.position.copy(tgt).addScaledVector(dir,dist); cam.lookAt(tgt); r.render(s,cam); window.DONE=true;});};
</script></body></html>"""


def render_3d(glb_path, shots, tries=3):
    """Retry on timeouts (the three.js CDN load or a busy machine); raise after `tries` attempts."""
    import time
    for k in range(tries):
        try:
            return _render_3d(glb_path, shots)
        except Exception as e:  # playwright TimeoutError and friends
            if k == tries - 1:
                raise
            print(f"  render retry {k + 1} after: {str(e).splitlines()[0][:120]}")
            time.sleep(5)


def _render_3d(glb_path, shots):
    """shots: list of (out_png, view 'front'|'rear'|'top', target_xyz_m_gltf or None, dist_m or None)."""
    from playwright.sync_api import sync_playwright
    b64 = base64.b64encode(Path(glb_path).read_bytes()).decode()
    with sync_playwright() as p:
        br = p.chromium.launch(args=["--use-gl=angle", "--use-angle=swiftshader", "--enable-unsafe-swiftshader"])
        for out, view, tgt, dist in shots:
            pg = br.new_page(viewport={"width": 1600, "height": 900})
            pg.set_content(VIEWER)
            pg.wait_for_function("typeof window.go==='function'", timeout=90000)
            pg.evaluate("([b, v, t, d]) => window.go(b, v, t, d)", [b64, view, tgt, dist])
            pg.wait_for_function("window.DONE===true", timeout=180000)
            pg.screenshot(path=str(out))
            pg.close()
        br.close()


def device_to_gltf(x, y, z):
    return [-x / 1000.0, z / 1000.0, y / 1000.0]
