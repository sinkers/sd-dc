#!/usr/bin/env python3
"""Merge a measured faces fragment (poc/<model>-faces.yaml) into a model file.
    python3 poc/merge_faces.py models/nvidia/dgx-b200.yaml poc/dgx-b200-faces.yaml [--out path]
Replaces faces.front/rear features+zones (keeps existing inventory), interfaces, power_ports, console_ports;
sets physical.body.w_mm if absent."""
import argparse
import yaml

ap = argparse.ArgumentParser()
ap.add_argument("model"); ap.add_argument("frag"); ap.add_argument("--out")
a = ap.parse_args()
m = yaml.safe_load(open(a.model)); f = yaml.safe_load(open(a.frag))
faces = m.setdefault("faces", {})
for name, face in f["faces"].items():
    tgt = faces.setdefault(name, {})
    inv = tgt.get("inventory"); old_fig = tgt.get("figure")
    tgt.update(face)
    if inv:
        tgt["inventory"] = inv
    if old_fig and old_fig != face.get("figure"):
        tgt["figure_inventory"] = old_fig
keys = {x["key"] for x in m.get("sources") or []}
m.setdefault("sources", []).extend(x for x in f.get("sources", []) if x["key"] not in keys)
for k in ("interfaces", "power_ports", "console_ports"):
    cur = {i["name"]: i for i in m.get(k) or []}
    for i in f.get(k) or []:
        if i["name"] in cur:
            cur[i["name"]]["feature"] = i["feature"]
        else:
            m.setdefault(k, []).append(i)
phys = m.setdefault("physical", {})
body = phys.setdefault("body", {})
for k, v in f["physical_body_derived"].items():
    cur = body.get(k)
    cur = cur.get("v") if isinstance(cur, dict) else cur
    if cur is None or abs(float(cur) - v) > 2:   # published "max width" includes ears; body comes from the figure
        body[k] = {"v": v, "conf": "derived", "src": ["nv-dgxb200-ug-intro"], "note": "from figure scale, see poc/dgx_b200_measurements.py"}
if "body" in phys and "d_mm" not in body:
    body["d_mm"] = m.get("depth_mm") or (m.get("envelope_mm") or {}).get("d")
yaml.safe_dump(m, open(a.out or a.model, "w"), sort_keys=False, width=140, allow_unicode=True)
