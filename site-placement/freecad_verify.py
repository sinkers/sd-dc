"""Independent check of a placement result in FreeCAD.

Builds every item, fixed object, building and the boundary as FreeCAD solids from a result file, then re-measures the
worst pair of every clearance rule with Part distToShape and compares it with the figure the placement engine reported.
The solids are left in a document named after the result so the layout can be inspected to scale.

Run inside FreeCAD (Python console, macro, or an RPC bridge):

    import sys; sys.path.insert(0, "<path to site-placement>")
    import freecad_verify
    print(freecad_verify.verify("<project.json>", "<name>.result.json"))

Returns a dict: checked, worst_difference_mm, mismatches, overlaps. A mismatch is a difference above tol_mm.
"""
import json
import os


def verify(project_json, result_json, tol_mm=1.0, doc_name=None, keep=True):
    import FreeCAD as App
    import Part
    V = App.Vector
    base = os.path.dirname(os.path.abspath(project_json))
    site = json.load(open(os.path.join(base, json.load(open(project_json))["site"])))
    res = json.load(open(result_json))
    name = doc_name or ("SP_" + "".join(c if c.isalnum() else "_" for c in os.path.basename(result_json).split(".")[0]))
    if name in App.listDocuments():
        App.closeDocument(name)
    try:
        doc = App.newDocument(name, hidden=True)   # does not take over the active view
    except TypeError:
        doc = App.newDocument(name)

    def solid(label, r, z0, h, group):
        s = Part.makeBox(max(r[2] - r[0], 1), max(r[3] - r[1], 1), max(h, 1), V(r[0], r[1], z0))
        o = doc.addObject("Part::Feature", "".join(c if c.isalnum() else "_" for c in label))
        o.Label, o.Shape = label, s
        group.addObject(o)
        return s

    def prism(label, pts, h, group):
        f = Part.Face(Part.makePolygon([V(p[0], p[1], 0) for p in pts] + [V(pts[0][0], pts[0][1], 0)]))
        s = f.extrude(V(0, 0, h))
        o = doc.addObject("Part::Feature", "".join(c if c.isalnum() else "_" for c in label))
        o.Label, o.Shape = label, s
        group.addObject(o)
        return s

    g = res["geometry"]
    gi, gp, gf, gs = (doc.addObject("App::DocumentObjectGroup", n) for n in ("Items", "Plinths", "Fixed", "Site"))
    shapes = {}
    for k, v in g["items"].items():
        body = solid(k, v["body"], v["z0"], v["top"] - v["z0"], gi)
        plinth = solid(k + " plinth", v["plinth"], v["z0"], 100, gp)
        shapes[k] = [Part.Face(Part.makePolygon(_ring(v["body"]))), Part.Face(Part.makePolygon(_ring(v["plinth"])))]
    for k, f in g["fixed"].items():
        solid(k, f["rect"], 0, f["height"], gf)
        shapes[k] = [Part.Face(Part.makePolygon(_ring(f["rect"])))]
    for k, r in g["zones"].items():
        solid(k, r, 0, 50, gs)
        shapes[k] = [Part.Face(Part.makePolygon(_ring(r)))]
    for b in site.get("buildings", []):
        prism(b["name"], b["polygon"], 6000, gs)
        shapes[b["name"]] = [Part.Face(Part.makePolygon([V(p[0], p[1], 0) for p in b["polygon"]] + [V(*b["polygon"][0], 0)]))]
    bpts = site["boundary"]
    wire = Part.makePolygon([V(p[0], p[1], 0) for p in bpts] + [V(bpts[0][0], bpts[0][1], 0)])
    o = doc.addObject("Part::Feature", "boundary")
    o.Shape = wire
    gs.addObject(o)
    shapes["boundary"] = [wire]
    for op in site.get("openings", []):
        shapes[op["name"]] = [Part.makeLine(V(op["p1"][0], op["p1"][1], 0), V(op["p2"][0], op["p2"][1], 0))]
    for i, w in enumerate(g["walls"]):
        shapes[f"wall {i + 1}"] = [Part.makeLine(V(w[0], w[1], 0), V(w[2], w[3], 0))]
    doc.recompute()

    checked, mism, worst = 0, [], 0.0
    for r in res["rows"]:
        d = r.get("detail") or {}
        if r["type"] != "clearance" or "pair" not in d or d["pair"][0] not in shapes or d["pair"][1] not in shapes:
            continue
        cands = [a.distToShape(b)[0] for a in shapes[d["pair"][0]] for b in shapes[d["pair"][1]]]
        diff = min(abs(c - d["worst"]) for c in cands)
        checked += 1
        worst = max(worst, diff)
        if diff > tol_mm:
            mism.append(dict(rule=r["id"], pair=d["pair"], engine=d["worst"], freecad=[round(c, 1) for c in cands]))
    ground = [(k, v) for k, v in g["items"].items() if not v["on"]]
    overlaps = []
    for n, (a, va) in enumerate(ground):
        for b, vb in ground[n + 1:]:
            c = shapes[a][1].common(shapes[b][1])
            if c.Area > 1:
                overlaps.append([a, b, round(c.Area)])
    out = dict(document=name, verdict=res["verdict"], solids=len(doc.Objects), checked=checked, worst_difference_mm=round(worst, 3), mismatches=mism, overlaps=overlaps)
    if not keep:
        App.closeDocument(name)
    return out


def _ring(r):
    import FreeCAD as App
    V = App.Vector
    return [V(r[0], r[1], 0), V(r[2], r[1], 0), V(r[2], r[3], 0), V(r[0], r[3], 0), V(r[0], r[1], 0)]
