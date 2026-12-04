#!/usr/bin/env python3
"""Draw a connection ontology as entity-relationship diagrams, one per view.

Input: an IndustroML ontology document (meta.format "IndustroML-Ontology"; its domains are the views), or a legacy
ontology JSON with
  classes    {name: {"where": "yard" | "hall" | "external", "note": optional}}
  relations  [{"view", "from", "to", "service", "size", "multiplicity": "1:1" | "1:N" | "N:1" | "N:M", "note", "confirm": optional bool}]
Multiplicity reads from -> to: "1:N" is one 'from' to many 'to'. No instance counts are drawn.
Needs Graphviz (dot) on the path.

Usage: python3 ontology_diagram.py ontology.json out_folder [--combined name.png] [--rankdir LR|TB]
"""
import json
import os
import subprocess
import sys

import industroml_ontology

END = {"1": "teetee", "N": "crowtee", "M": "crowtee"}         # crow's foot notation: exactly one | one or many
FILL = {"yard": "#FFFDF9", "hall": "#E6EEEA", "external": "#EFE7DA"}


def dot(onto, view, rankdir="LR"):
    rel = [r for r in onto["relations"] if r["view"] == view]
    used = []
    for r in rel:
        used += [x for x in (r["from"], r["to"]) if x not in used]
    out = ['digraph G {', f' rankdir={rankdir}; bgcolor="#F4F1EB"; nodesep=0.45; ranksep=0.6; fontname="Calibri";',
           ' node [shape=box, style=filled, color="#2A5A3D", fontname="Calibri", fontsize=13, margin="0.14,0.08"];',
           ' edge [fontname="Consolas", fontsize=10.5, color="#1F1C1A", dir=both, arrowsize=1.1];']
    ids = {n: f"n{i}" for i, n in enumerate(used)}
    for where, label in (("external", "Outside the site"), ("yard", "Yard: placeable"), ("hall", "Hall: fixed")):
        names = [n for n in used if onto["classes"].get(n, {}).get("where", "yard") == where]
        if not names:
            continue
        out.append(f' subgraph cluster_{where} {{ label="{label}"; fontname="Georgia"; fontsize=13; color="#8A847A"; style=dashed;')
        for n in names:
            note = onto["classes"].get(n, {}).get("note")
            text = n + ("\\n" + note if note else "")
            out.append(f'  {ids[n]} [label="{text}", fillcolor="{FILL[where]}"];')
        out.append(' }')
    for r in rel:
        a, b = r["multiplicity"].split(":")
        label = r["service"] + ("\\n" + r["size"] if r.get("size") else "") + ("\\n" + r["note"] if r.get("note") else "")
        style = ', style=dashed, color="#8A847A", fontcolor="#8A847A"' if r.get("confirm") else ""
        out.append(f' {ids[r["from"]]} -> {ids[r["to"]]} [label="{label}", arrowtail={END[a]}, arrowhead={END[b]}{style}];')
    out.append(' key [shape=plaintext, style="", fontname="Calibri", fontsize=10, label="Line ends: two bars = exactly one;  crow\'s foot = one or many.  Dashed = not in the source schedule, to confirm."];')
    out.append('}')
    return "\n".join(out)


def main(argv):
    onto, folder = json.load(open(argv[0])), argv[1]
    if industroml_ontology.is_industroml(onto):
        onto = industroml_ontology.to_legacy(onto)
    os.makedirs(folder, exist_ok=True)
    rankdir = argv[argv.index("--rankdir") + 1] if "--rankdir" in argv else "LR"
    views, files = [], []
    for r in onto["relations"]:
        if r["view"] not in views:
            views.append(r["view"])
    for v in views:
        path = os.path.join(folder, f"ontology_{v}.png")
        subprocess.run(["dot", "-Tpng", "-Gdpi=170", "-o", path], input=dot(onto, v, rankdir).encode(), check=True)
        files.append(path)
        print(path)
    if "--combined" in argv:
        from PIL import Image
        ims = [Image.open(f) for f in files]
        w = max(i.size[0] for i in ims)
        sheet = Image.new("RGB", (w, sum(i.size[1] for i in ims)), "#F4F1EB")
        y = 0
        for i in ims:
            sheet.paste(i, (0, y))
            y += i.size[1]
        sheet.save(os.path.join(folder, argv[argv.index("--combined") + 1]))


if __name__ == "__main__":
    main(sys.argv[1:])
