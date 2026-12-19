#!/usr/bin/env python3
"""Build the reference-architecture comparison page (and its Markdown matrix) from data/*.yaml.

    python3 tools/build_comparison.py            # writes reports/2026-12-07-reference-architecture-comparison.html
                                                 # and reports/2026-12-07-comparison-matrix.md

Self-contained HTML (no external scripts): filter by architecture group, individual architecture, attribute group
and free text; hide unpublished cells; every value carries numbered source footnotes; one neutral profile per
architecture. Styling follows the html-report template tokens.
"""
import html
import json
import pathlib

import yaml
import pathlib as _pl  # noqa: E402
import sys as _sys  # noqa: E402
_sys.path.insert(0, str(_pl.Path(__file__).resolve().parent))  # tools/ (the refarch package)
from refarch import paths  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parent.parent
DATE = "2026-12-07"
OUT_HTML = paths.data("reports") / f"{DATE}-reference-architecture-comparison.html"
OUT_MD = paths.data("reports") / f"{DATE}-comparison-matrix.md"


def status(v):
    t = v.lower()
    if t.startswith("not published") or t.startswith("not public") or t.startswith("not stated in ra") or ("gated" in t and len(t) < 40):
        return "np"
    if t.startswith("not stated"):
        return "ns"
    return "pub"


CSS = """
:root{--bg:#fbfbfa;--surface:#fff;--sunken:#f3f3f1;--ink:#1d1f23;--ink-2:#4a4f57;--ink-3:#737a84;--line:#e3e3df;--accent:#1168bd;--accent-soft:#e8f1fb;
--pub:#1f7a4d;--pub-soft:#e6f4ec;--np:#9a6200;--np-soft:#fdf3e1;--ns:#9aa0a8;--ns-soft:#f0f0ee;
--font:ui-sans-serif,system-ui,-apple-system,"Segoe UI",Roboto,Arial,sans-serif;--mono:ui-monospace,Menlo,Consolas,monospace;--radius:10px;color-scheme:light}
@media (prefers-color-scheme:dark){:root:not([data-theme="light"]){--bg:#121417;--surface:#1a1d21;--sunken:#15181b;--ink:#e8e9eb;--ink-2:#b7bcc4;--ink-3:#8a919b;--line:#2c3036;
--accent:#6aa9ec;--accent-soft:#16263a;--pub:#57c28b;--pub-soft:#13291f;--np:#e0a64a;--np-soft:#2d2412;--ns:#6c727b;--ns-soft:#1f2226;color-scheme:dark}}
:root[data-theme="dark"]{--bg:#121417;--surface:#1a1d21;--sunken:#15181b;--ink:#e8e9eb;--ink-2:#b7bcc4;--ink-3:#8a919b;--line:#2c3036;
--accent:#6aa9ec;--accent-soft:#16263a;--pub:#57c28b;--pub-soft:#13291f;--np:#e0a64a;--np-soft:#2d2412;--ns:#6c727b;--ns-soft:#1f2226;color-scheme:dark}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.55 var(--font)}
main{max-width:1240px;margin:0 auto;padding:32px 16px 64px}.measure{max-width:75ch}
h1{font-size:clamp(1.6rem,4vw,2.2rem);margin:0 0 6px;line-height:1.2}h2{font-size:1.35rem;margin:44px 0 10px;padding-top:10px;border-top:1px solid var(--line)}
h3{font-size:1.05rem;margin:22px 0 6px}a{color:var(--accent)}code{font-family:var(--mono);font-size:.88em;background:var(--sunken);padding:1px 5px;border-radius:5px}
.eyebrow{font-size:.8rem;font-weight:650;letter-spacing:.08em;text-transform:uppercase;color:var(--accent);margin:0 0 8px}
.meta{display:flex;flex-wrap:wrap;gap:6px 18px;font-size:.86rem;color:var(--ink-3);margin:0 0 22px;padding:0;list-style:none}
.bluf{background:var(--surface);border:1px solid var(--line);border-left:4px solid var(--accent);border-radius:var(--radius);padding:16px 20px;margin:0 0 22px}
.bluf h2{margin:0 0 8px;padding:0;border:0;font-size:.82rem;letter-spacing:.08em;text-transform:uppercase;color:var(--accent)}
.bluf p:first-of-type{font-size:1.05rem;font-weight:550}.bluf ul{margin:0}
.kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(160px,1fr));gap:12px;margin:0 0 24px}
.kpi{background:var(--surface);border:1px solid var(--line);border-radius:var(--radius);padding:12px 14px}.kpi .v{font-size:1.6rem;font-weight:700}.kpi .l{font-size:.84rem;color:var(--ink-2)}
.filters{position:sticky;top:0;z-index:5;background:var(--bg);padding:10px 0;border-bottom:1px solid var(--line);display:flex;flex-wrap:wrap;gap:8px 14px;align-items:center}
.filters input[type=search]{padding:6px 10px;border:1px solid var(--line);border-radius:8px;background:var(--surface);color:var(--ink);width:240px;max-width:100%}
.filters label{font-size:.86rem;color:var(--ink-2);white-space:nowrap}.chip{border:1px solid var(--line);background:var(--surface);color:var(--ink);border-radius:999px;padding:3px 10px;font-size:.82rem;cursor:pointer}
.chip.off{opacity:.45;text-decoration:line-through}
.table-wrap{overflow:auto;max-height:80vh;border:1px solid var(--line);border-radius:var(--radius);margin:10px 0 24px}
table{border-collapse:separate;border-spacing:0;font-size:.82rem;background:var(--surface)}
th,td{border-bottom:1px solid var(--line);border-right:1px solid var(--line);padding:6px 8px;vertical-align:top;text-align:left}
thead th{position:sticky;top:0;background:var(--sunken);z-index:3;font-size:.76rem;min-width:170px;max-width:220px}
tbody th{position:sticky;left:0;background:var(--sunken);z-index:2;min-width:170px;max-width:190px;font-weight:600}
thead th:first-child{left:0;z-index:4}
td{min-width:170px;max-width:240px}td.np{background:var(--np-soft);color:var(--np)}td.ns{color:var(--ns)}
tr.grp th{background:var(--accent-soft);color:var(--accent);font-size:.75rem;letter-spacing:.06em;text-transform:uppercase}
sup a{text-decoration:none;font-size:.85em}.gh{display:block;font-weight:400;color:var(--ink-3);text-transform:none;letter-spacing:0}
.cov{display:grid;gap:2px;overflow-x:auto;padding:12px;background:var(--surface);border:1px solid var(--line);border-radius:var(--radius)}
.cov div{width:14px;height:14px;border-radius:2px}.cov .pub{background:var(--pub)}.cov .np{background:var(--np)}.cov .ns{background:var(--ns-soft);border:1px solid var(--line)}
.cov .rl{width:auto;height:auto;font-size:.7rem;color:var(--ink-3);white-space:nowrap;padding-right:6px}
figure{margin:8px 0 28px}figcaption{font-size:.86rem;color:var(--ink-2);margin-top:8px;max-width:80ch}
.key i{display:inline-block;width:11px;height:11px;border-radius:2px;margin:0 4px 0 10px;vertical-align:-1px}
.profiles{display:grid;grid-template-columns:repeat(auto-fit,minmax(300px,1fr));gap:12px}
details{border:1px solid var(--line);border-radius:var(--radius);padding:10px 14px;background:var(--surface)}details summary{cursor:pointer;font-weight:600}
details dl{display:grid;grid-template-columns:130px 1fr;gap:4px 10px;font-size:.84rem;margin:10px 0 0}details dt{color:var(--ink-3)}details dd{margin:0;overflow-wrap:anywhere}
ol.sources{overflow-wrap:anywhere;font-size:.85rem;color:var(--ink-2);padding-left:28px}ol.sources li{margin:3px 0}
footer{max-width:1240px;margin:0 auto;padding:20px 16px 40px;font-size:.8rem;color:var(--ink-3);border-top:1px solid var(--line)}
@media (max-width:640px){.filters{position:static}}
"""

JS = r"""
const D = JSON.parse(document.getElementById('data').textContent);
const offGroups = new Set(), offArchs = new Set(), offAttrGroups = new Set();
let q = '', hideNp = false;
function cellHtml(c){ const s=c.s.map(n=>`<a href="#src-${n}">${n}</a>`).join(','); return esc(c.v)+(s?`<sup>${s}</sup>`:''); }
function esc(s){return String(s).replace(/[&<>]/g,x=>({'&':'&amp;','<':'&lt;','>':'&gt;'}[x]));}
function st(v){v=v.toLowerCase(); if(v.startsWith('not published')||v.startsWith('not public')||v.startsWith('not stated in ra')) return 'np'; if(v.startsWith('not stated')) return 'ns'; return 'pub';}
function draw(){
  const archs = D.architectures.filter(a=>!offGroups.has(a.group)&&!offArchs.has(a.id));
  let h = '<table><thead><tr><th>Attribute</th>'+archs.map(a=>`<th>${esc(a.label)}<span class=gh>${esc(a.group)}</span></th>`).join('')+'</tr></thead><tbody>';
  let g = null, rows = 0;
  for (const at of D.attributes){
    if (offAttrGroups.has(at.group)) continue;
    const cells = archs.map(a=>at.cells[a.id]);
    if (q && !(at.label.toLowerCase().includes(q) || cells.some(c=>c.v.toLowerCase().includes(q)))) continue;
    if (at.group!==g){ g=at.group; h+=`<tr class=grp><th colspan=${archs.length+1}>${esc(g)}</th></tr>`; }
    h += `<tr><th>${esc(at.label)}</th>`+cells.map(c=>{const s=st(c.v); return (hideNp&&s!=='pub')?'<td></td>':`<td class=${s}>${cellHtml(c)}</td>`}).join('')+'</tr>';
    rows++;
  }
  h += '</tbody></table>';
  document.getElementById('matrix').innerHTML = h;
  document.getElementById('count').textContent = `${rows} attributes × ${archs.length} architectures`;
}
function chips(el, items, set){
  el.innerHTML = items.map(x=>`<button class=chip data-k="${esc(x[0])}">${esc(x[1])}</button>`).join(' ');
  el.onclick = e=>{const b=e.target.closest('.chip'); if(!b) return; const k=b.dataset.k; set.has(k)?set.delete(k):set.add(k); b.classList.toggle('off'); draw();};
}
const groups=[...new Set(D.architectures.map(a=>a.group))], agroups=[...new Set(D.attributes.map(a=>a.group))];
chips(document.getElementById('fg'), groups.map(g=>[g,g]), offGroups);
chips(document.getElementById('fa'), D.architectures.map(a=>[a.id,a.label]), offArchs);
chips(document.getElementById('ft'), agroups.map(g=>[g,g]), offAttrGroups);
document.getElementById('q').oninput=e=>{q=e.target.value.toLowerCase(); draw();};
document.getElementById('np').onchange=e=>{hideNp=e.target.checked; draw();};
draw();
"""


def main():
    comp = yaml.safe_load(paths.cat("research", "comparison.yaml").read_text())
    srcs = yaml.safe_load(paths.sources("sources.yaml").read_text())["sources"]
    archs, attrs = comp["architectures"], comp["attributes"]
    n_cells = len(archs) * len(attrs)
    cnt = {"pub": 0, "np": 0, "ns": 0}
    for at in attrs:
        for a in archs:
            cnt[status(at["cells"][a["id"]]["v"])] += 1

    # coverage figure: one row per attribute, one square per architecture
    cov = [f'<div class=rl></div>' + "".join(f'<div class=rl title="{html.escape(a["label"])}" style="writing-mode:vertical-rl;transform:rotate(180deg);height:150px;width:14px;font-size:.62rem">{html.escape(a["label"])}</div>' for a in archs)]
    for at in attrs:
        cov.append(f'<div class=rl>{html.escape(at["label"])}</div>' + "".join(
            f'<div class={status(at["cells"][a["id"]]["v"])} title="{html.escape(a["label"])}: {html.escape(at["cells"][a["id"]]["v"])}"></div>' for a in archs))
    cov_html = f'<div class=cov style="grid-template-columns:max-content repeat({len(archs)},14px)">{"".join(cov)}</div>'

    def prof(a):
        rows = "".join(f'<dt>{html.escape(at["label"])}</dt><dd>{html.escape(at["cells"][a["id"]]["v"])}'
                       + (f'<sup>{",".join(f"<a href=#src-{n}>{n}</a>" for n in at["cells"][a["id"]]["s"])}</sup>' if at["cells"][a["id"]]["s"] else "")
                       + "</dd>" for at in attrs if status(at["cells"][a["id"]]["v"]) == "pub")
        cat = f' · catalogue <code>{a["catalogue"]}</code>' if a.get("catalogue") else ""
        return f'<details><summary>{html.escape(a["label"])} <span style="color:var(--ink-3);font-weight:400">({html.escape(a["publisher"])}{cat})</span></summary><dl>{rows}</dl></details>'

    bluf = """
<section class=bluf><h2>What the comparison shows</h2>
<p>All the architectures share one east-west design: rail-optimised, non-blocking, with one leaf port per GPU per plane. They differ in the unit they scale by, the fabric technology, the number of planes, how north-south traffic is split, and how much of the physical design they publish.</p>
<ul>
<li><b>Agree:</b> rail-optimised leaf/spine sized by switch radix. Every leaf/spine table read follows that arithmetic, OEM copies included. SN2201 for OOB, except in Cisco and Supermicro designs. BlueField-3 or BlueField-4 north-south. A control plane of 4-12 nodes built from BCM or Mission Control, Kubernetes and Slurm.</li>
<li><b>Differ:</b>
  <ul>
  <li><b>SU:</b> 4 nodes (Enterprise RA), 32, 64 or 72 nodes (SuperPOD), 1 or 8 NVL72 racks.</li>
  <li><b>Fabric:</b> InfiniBand XDR/NDR or Spectrum-X, one plane or two. At 800 Gb/s per GPU, the switch count per node is 0.17 for XDR and 0.375 for dual-plane Ethernet [INF].</li>
  <li><b>Networks:</b> storage and in-band converged (Enterprise RA, NCP) or separate (SuperPOD).</li>
  <li><b>Storage sizing:</b> GB/s per SU (SuperPOD) or Gb/s per GPU (Enterprise RA).</li>
  <li><b>Rack power:</b> 28.6 kW (2 DGX B200) to 227 kW (VR NVL72).</li>
  </ul></li>
<li><b>Left unspecified:</b> the Enterprise RAs publish no rack elevation, node kW or rack kW, except for Vera Rubin. NVIDIA publishes no NVL72 rack dimensions, weight or liquid split; those are in a gated guide. The NCP hardware design is not public. Nearly every architecture leaves storage product and capacity, cable lengths and media, and facility water to the integrator.</li>
</ul></section>"""

    page = f"""<!doctype html><html lang=en-AU><head><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1">
<title>Reference Architecture Comparison</title>
<meta name=description content="What each published GPU-cluster reference architecture (NVIDIA SuperPOD, BasePOD, Enterprise RA, OEM and power/cooling designs) specifies, attribute by attribute, with sources.">
<style>{CSS}</style></head><body><main>
<p class=eyebrow>sd-dc ref-arch · private</p>
<h1>GPU cluster reference architectures, attribute by attribute</h1>
<ul class=meta><li><b>Date</b> {DATE}</li><li><b>Sources read</b> 2026-12-06</li><li><b>Data</b> <code>data/comparison.yaml</code>, <code>data/sources.yaml</code></li><li><b>Report</b> <code>reports/{DATE}-reference-architectures.md</code></li></ul>
{bluf}
<div class=kpis>
<div class=kpi><div class=v>{len(archs)}</div><div class=l>architectures, one column each</div></div>
<div class=kpi><div class=v>{len(attrs)}</div><div class=l>attributes, one row each</div></div>
<div class=kpi><div class=v>{cnt['pub']}</div><div class=l>of {n_cells} cells have a published value</div></div>
<div class=kpi><div class=v>{len(srcs)}</div><div class=l>numbered sources</div></div></div>

<h2>The SuperPOD columns are the most complete; Enterprise RA and OEM columns are thin on racks and power</h2>
<figure><p class=measure>Each square is one cell of the matrix. Look along a column to see how much one architecture specifies, and along a row to see which architectures publish that attribute.</p>
{cov_html}
<figcaption><b>Figure 1.</b> Coverage of the matrix. Green: a value is published. Amber: looked for and not published. Grey: not stated in the sources read.
The SuperPOD columns are densest; among OEMs, Lenovo LP2286 and Cisco publish the most fabric and cabling detail. The Enterprise RA columns are thin on racks and power, and the power/cooling designs cover only racks and facility.
<span class=key><i style="background:var(--pub)"></i>published<i style="background:var(--np)"></i>not published<i style="background:var(--ns-soft);border:1px solid var(--line)"></i>not stated</span></figcaption></figure>

<h2>The matrix: one row per attribute, one column per architecture</h2>
<p class=measure>Filter by architecture group, single architecture, attribute group or text. Superscripts are source numbers (bottom of the page). <b>[INF]</b> means arithmetic on published figures; <b>DERIVED</b> means a judgement where the source is not public (the NCP column).</p>
<div class=filters><input type=search id=q placeholder="Filter rows by text"> <label><input type=checkbox id=np> hide unpublished cells</label> <span id=count style="color:var(--ink-3);font-size:.84rem"></span></div>
<p style="margin:8px 0 2px;font-size:.84rem;color:var(--ink-3)">Architecture groups</p><div id=fg></div>
<p style="margin:8px 0 2px;font-size:.84rem;color:var(--ink-3)">Architectures</p><div id=fa></div>
<p style="margin:8px 0 2px;font-size:.84rem;color:var(--ink-3)">Attribute groups</p><div id=ft></div>
<div class=table-wrap id=matrix></div>

<h2>Profiles: what each architecture specifies</h2>
<p class=measure>The published cells of each column, in one place. The list is neutral: no ranking, no recommendation.</p>
<div class=profiles>{''.join(prof(a) for a in archs)}</div>

<h2>Sources</h2>
<ol class=sources>{''.join(f'<li id=src-{s["n"]}>{html.escape(s["publisher"])}, {html.escape(s["title"])}. {html.escape(str(s["version"]))}. ' + (f'<a href="{html.escape(s["url"])}">{html.escape(s["url"])}</a>' if s.get("url") else "no public URL") + f' ({html.escape(s["access"])})</li>' for s in srcs)}</ol>
</main>
<footer>Generated by <code>tools/build_comparison.py</code> from <code>data/comparison.yaml</code>. Private: the NCP column holds derived judgements.</footer>
<script id=data type="application/json">{json.dumps({"architectures": archs, "attributes": attrs}).replace("</", "<\\/")}</script>
<script>{JS}</script></body></html>"""
    OUT_HTML.write_text(page)

    # Markdown: the same matrix, split into column groups so each table stays readable
    md = [f"# Reference-architecture comparison matrix ({DATE})", "",
          "Generated from `data/comparison.yaml` by `tools/build_comparison.py`; do not edit by hand. "
          "Superscript-style `[n]` = source number in `data/sources.yaml` (listed at the end). "
          "*not published* = looked for and absent; *not stated* = not found in the sources read. PRIVATE (NCP column is derived).", ""]
    for g in dict.fromkeys(a["group"] for a in archs):
        cols = [a for a in archs if a["group"] == g]
        md += [f"## {g}", "", "| Attribute | " + " | ".join(a["label"] for a in cols) + " |", "|---|" + "---|" * len(cols)]
        for at in attrs:
            cells = []
            for a in cols:
                c = at["cells"][a["id"]]
                v = c["v"].replace("|", "/")
                if status(v) == "ns":
                    v = "*not stated*"
                elif status(v) == "np":
                    v = f"*{v}*"
                cells.append(v + (" [" + ",".join(map(str, c["s"])) + "]" if c["s"] else ""))
            md.append(f"| {at['label']} | " + " | ".join(cells) + " |")
        md.append("")
    md += ["## Sources", ""] + [f"{s['n']}. {s['publisher']}, {s['title']}. {s['version']}. {s.get('url') or 'no public URL'} ({s['access']})" for s in srcs]
    OUT_MD.write_text("\n".join(md) + "\n")
    print(f"{OUT_HTML.name}: {len(archs)} x {len(attrs)}, published {cnt}; {OUT_MD.name}")


if __name__ == "__main__":
    main()
