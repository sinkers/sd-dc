#!/usr/bin/env python3
"""Render ontology/index.html: the gpu-cluster ontology's classes and relations as diagrams per domain, the
per-architecture overlays, and the check result of every example layout in out/.

    tools/render_ontology.py [--out ontology/index.html]
"""
import argparse
import datetime
import html
import json
import pathlib
import sys

import yaml
import pathlib as _pl  # noqa: E402
import sys as _sys  # noqa: E402
_sys.path.insert(0, str(_pl.Path(__file__).resolve().parent))  # tools/ (the refarch package)
from refarch import paths  # noqa: E402

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from refarch.onto import check  # noqa: E402

ROOT = HERE.parent
TEMPLATE = pathlib.Path.home() / ".claude/skills/html-report/assets/template.html"

GROUPS = [
    ("Data: compute and north-south fabrics", "data",
     ["rail", "rail-tray", "leaf-spine", "ns", "ns-tray", "ns-uplink", "storage", "nvlink"]),
    ("Data: management (out-of-band)", "data", ["bmc", "dpu-oob", "oob-uplink"]),
    ("Electrical: rack power", "electrical", ["psu", "pdu-feed", "shelf-feed", "shelf-busbar", "tray-busbar"]),
    ("Mechanical: liquid cooling", "mechanical", ["dlc", "tcs"]),
]
NOT_WIRED = {"storage", "oob-uplink"}


def esc(s):
    return html.escape(str(s if s is not None else ""))


def mermaid(onto, rel_ids):
    cls = {c["id"]: c for c in onto["classes"]}
    ext = ((onto.get("meta") or {}).get("sddc") or {}).get("relations") or {}
    rels = [r for r in onto["relations"] if r["id"] in rel_ids]
    used = []
    for r in rels:
        for e in (r["from"], r["to"]):
            if e not in used:
                used.append(e)
    lines = ["flowchart LR"]
    for c in used:
        n = cls[c]
        lines.append(f'  {c.replace("-", "_")}["<b>{esc(n.get("name", c))}</b><br/>[{esc(n.get("where", ""))}: {c}]"]:::cls')
    for r in rels:
        same = (ext.get(r["id"]) or {}).get("same")
        lab = f'{r["id"]} {r["multiplicity"]}' + (f" same {same}" if same else "")
        arrow = "-. \"" + esc(lab) + " (not wired yet)\" .->" if r["id"] in NOT_WIRED else "-- \"" + esc(lab) + "\" -->"
        lines.append(f'  {r["from"].replace("-", "_")} {arrow} {r["to"].replace("-", "_")}')
    lines.append("  classDef cls fill:#438dd5,stroke:#2e6295,color:#fff")
    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    paths.add_args(ap)
    ap.add_argument("--out", default=str(paths.out_dir("ontology", "index.html")))
    a = paths.apply_args(ap.parse_args())
    onto = yaml.safe_load((paths.cat("ontology", "gpu-cluster.yaml")).read_text())
    ext = ((onto.get("meta") or {}).get("sddc") or {}).get("relations") or {}
    overlays = {p.stem: yaml.safe_load(p.read_text()) for p in sorted((paths.cat("ontology", "overlays")).glob("*.yaml"))}
    results = []
    for lp in sorted((paths.out_dir()).glob("*/layout.json")):
        layout = json.loads(lp.read_text())
        if not str(layout.get("schema", "")).endswith("@0.2"):
            continue
        rows, unmatched = check(layout, onto, overlays.get(layout["architecture"]["id"]))
        probs = [f"{r['item']}: {p}" for r in rows for p in r["problems"]]
        results.append({"name": lp.parent.name, "arch": layout["architecture"]["id"], "cables": len(layout["cables"]),
                        "problems": len(probs) + len(unmatched), "first": probs[:1] or
                        ([f"{len(unmatched)} cables match no relation"] if unmatched else []),
                        "private": layout.get("private")})
    npass = sum(1 for r in results if not r["problems"])
    examples = [r for r in results if not r["private"]]
    epass = sum(1 for r in examples if not r["problems"])
    page = TEMPLATE.read_text()
    head, rest = page.split("<main>", 1)
    _, tail = rest.split("</main>", 1)
    head = head.replace("<title>Report title in two to five words</title>", "<title>GPU cluster ontology</title>")
    head = head.replace('content="One sentence: what this report answers."',
                        'content="What connects to what in a GPU cluster, and does each generated layout obey it?"')
    today = datetime.date.today().isoformat()
    tail = tail.replace("Generated 2026-12-05 by an agent from the evidence listed above.",
                        f"Generated {today} by tools/render_ontology.py from ontology/gpu-cluster.yaml, "
                        f"ontology/overlays/ and out/*/layout.json.")
    B = []
    B.append(f"""<p class="eyebrow">dcforge · ontology</p>
<h1>Every generated cluster layout obeys one connection ontology</h1>
<p class="subtitle">The classes of equipment in a GPU cluster (HGX B300 nodes and GB300 NVL72 racks), what each connects
to in the data, electrical and mechanical domains, and the check of every example layout against it.</p>
<ul class="meta"><li><b>Date</b> {today}</li><li><b>Format</b> IndustroML-Ontology 0.2</li>
<li><b>Source</b> <code>ontology/gpu-cluster.yaml</code></li><li><b>Status</b> <span class="badge info">Working</span></li></ul>
<section class="bluf"><h2>Bottom line</h2>
<p>{len(onto['classes'])} classes and {len(onto['relations'])} relations describe the cluster; {epass} of {len(examples)}
example layouts pass the check with every cable matched to a relation.</p>
<ul><li>Each architecture has an overlay with its counts: rails per node (node ports x planes), NVLink 9 x 18 per NVL72
rack, one BMC per device, supply and return per liquid-cooled item.</li>
<li>Rules IndustroML 0.2 cannot state yet (same rack / same row, InfiniBand, NVLink and coolant media) are kept under
<code>meta.sddc</code>, so IndustroML's own <code>ontology.py validate</code> accepts the file and
<code>ontology.py check</code> runs on the exported model (<code>tools/to_industroml.py</code>).</li>
<li>Storage-node and OOB-uplink cabling are in the ontology but not generated yet (dashed in the figures).</li></ul></section>
<div class="kpis">
<div class="kpi"><div class="v">{len(onto['classes'])}</div><div class="l">Classes</div><div class="d">selected by label</div></div>
<div class="kpi"><div class="v">{len(onto['relations'])}</div><div class="l">Relations</div><div class="d">data, electrical, mechanical</div></div>
<div class="kpi {'ok' if epass == len(examples) else 'bad'}"><div class="v">{epass}/{len(examples)}</div><div class="l">Examples pass</div><div class="d">out/*/layout.json at 0.2</div></div>
<div class="kpi"><div class="v">{len(overlays)}</div><div class="l">Architecture overlays</div><div class="d">derived from the architecture files</div></div>
</div>""")
    for k, (title, dom, ids) in enumerate(GROUPS, 1):
        B.append(f"""<h2 id="g{k}">{k}. {esc(title)}</h2>
<figure><p class="lead">Each arrow is a relation: its id, multiplicity (from : to, per asset pair) and placement rule.</p>
<div class="diagram"><pre class="mermaid">
{mermaid(onto, ids)}
</pre></div>
<figcaption><b>Figure {k}.</b> {esc(title)}. <span class="key">Key: box = class (where it sits: class id); solid = generated
in every layout; dashed = in the ontology, not generated yet.</span></figcaption></figure>""")
    rows = []
    for r in onto["relations"]:
        x = ext.get(r["id"]) or {}
        rows.append(f"<tr><td><code>{esc(r['id'])}</code></td><td>{esc(r['domain'])}</td><td>{esc(r['from'])} → {esc(r['to'])}</td>"
                    f"<td>{esc(r['multiplicity'])}</td><td>{esc(r.get('type'))}</td><td>{esc(r.get('medium') or '')}"
                    f"{'<br/>' if r.get('medium') and x.get('medium') else ''}{esc(x.get('medium', ''))}</td>"
                    f"<td>{esc(x.get('same', ''))}</td><td>{esc(r.get('service'))}</td></tr>")
    B.append(f"""<h2 id="rel">{len(GROUPS) + 1}. Every relation carries a type, a medium and a placement rule</h2>
<p>IndustroML medium values where the enum has one; the physical medium from <code>meta.sddc</code> otherwise.</p>
<div class="table-wrap"><table><thead><tr><th>Relation</th><th>Domain</th><th>From → to</th><th>Mult.</th><th>Type</th>
<th>Medium</th><th>Same</th><th>Service</th></tr></thead><tbody>{''.join(rows)}</tbody></table></div>""")
    orow = []
    for aid, ov in overlays.items():
        rel = ov.get("relations") or {}
        g = lambda k, f="per_from": (rel.get(k) or {}).get(f, "")
        orow.append(f"<tr><td><code>{esc(aid)}</code></td><td class='num'>{esc(g('rail'))}</td><td class='num'>{esc(g('rail-tray'))}</td>"
                    f"<td class='num'>{esc(g('ns'))}</td><td class='num'>{esc(g('nvlink'))}{' x ' + str(g('nvlink', 'per_to')) if g('nvlink') else ''}</td>"
                    f"<td>{esc(', '.join(ov.get('classes_required') or []))}</td></tr>")
    B.append(f"""<h2 id="ov">{len(GROUPS) + 2}. Overlays fix the counts per architecture</h2>
<p>Generated by <code>tools/build_overlays.py</code> from each architecture file; connections per member of the from class.</p>
<div class="table-wrap"><table><thead><tr><th>Architecture</th><th class="num">Rails / node</th><th class="num">Rails / tray</th>
<th class="num">N-S / node</th><th class="num">NVLink</th><th>Classes required</th></tr></thead><tbody>{''.join(orow)}</tbody></table></div>""")
    rrow = []
    for r in results:
        badge = '<span class="badge ok">Pass</span>' if not r["problems"] else f'<span class="badge bad">{r["problems"]} problems</span>'
        rrow.append(f"<tr><td><code>{esc(r['name'])}</code>{' (private fixture)' if r['private'] else ''}</td>"
                    f"<td>{esc(r['arch'])}</td><td class='num'>{r['cables']:,}</td><td>{badge}</td><td>{esc('; '.join(r['first']))}</td></tr>")
    B.append(f"""<h2 id="res">{len(GROUPS) + 3}. {npass} of {len(results)} generated layouts pass</h2>
<p>Run: <code>tools/check_ontology.py out/&lt;example&gt;/layout.json</code>. A private project fixture drawn from a workbook
can fail where the workbook omits items (for example rack PDUs in non-compute cabinets).</p>
<div class="table-wrap"><table><thead><tr><th>Layout</th><th>Architecture</th><th class="num">Cables</th><th>Result</th>
<th>First problem</th></tr></thead><tbody>{''.join(rrow)}</tbody></table></div>
<h2 id="glossary">Glossary</h2>
<dl class="glossary"><dt>Class</dt><dd>A named set of assets, selected by label (labels come from the layout's roles and properties).</dd>
<dt>Relation</dt><dd>Every member of the from class connects to members of the to class at the multiplicity.</dd>
<dt>Overlay</dt><dd>Per-architecture counts and required classes on top of the generic relations.</dd>
<dt>Rail</dt><dd>The compute-fabric link from GPU k of a node to the rail-k leaf of each plane.</dd>
<dt>TCS</dt><dd>Technology cooling system: the coolant loop between CDU and rack manifolds.</dd></dl>
<h2 id="sources">Evidence and sources</h2>
<ul class="sources"><li><code>ontology/gpu-cluster.yaml</code>, <code>ontology/overlays/*.yaml</code></li>
<li><code>tools/refarch/onto.py</code> (labels and check), <code>tools/check_ontology.py</code>, <code>tools/to_industroml.py</code></li>
<li>IndustroML-Ontology 0.2: IndustroML, branch <code>ontology</code>, <code>ontology.py</code>,
<code>examples/ontologies/gb300_50mw_yard.yaml</code></li></ul>""")
    out = pathlib.Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(head + "<main>\n" + "\n".join(B) + "\n</main>" + tail)
    print(f"{out}: {npass}/{len(results)} layouts pass")


if __name__ == "__main__":
    main()
