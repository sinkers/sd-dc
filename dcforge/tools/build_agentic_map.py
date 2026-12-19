#!/usr/bin/env python3
"""Render data/agentic-stack.yaml (sd-dc/agentic-stack@0.1) to reports/2026-12-07-agentic-stack-feature-map.html.
Stream D, 7 Dec 2026. Static page, no JS except Mermaid for the two figures. Usage:
  python3 tools/build_agentic_map.py [data/agentic-stack.yaml] [reports/2026-12-07-agentic-stack-feature-map.html]
"""
import html
import sys
from pathlib import Path

import yaml
import pathlib as _pl  # noqa: E402
import sys as _sys  # noqa: E402
_sys.path.insert(0, str(_pl.Path(__file__).resolve().parent))  # tools/ (the refarch package)
from refarch import paths  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
src = Path(sys.argv[1]) if len(sys.argv) > 1 else paths.cat("research", "agentic-stack.yaml")
out = Path(sys.argv[2]) if len(sys.argv) > 2 else paths.data("reports", "2026-12-07-agentic-stack-feature-map.html")
D = yaml.safe_load(open(src))
TEMPLATE = Path.home() / ".claude/skills/html-report/assets/template.html"
tpl = TEMPLATE.read_text()
css = tpl[tpl.index("<style>"): tpl.index("</style>") + len("</style>")]
script = tpl[tpl.index('<script src="https://cdn.jsdelivr.net/npm/mermaid'):tpl.index("</body>")]
e = lambda s: html.escape(str(s if s is not None else ""), quote=True)
SYM = {"y": ("✓", "ok"), "p": ("◐", "warn"), "n": ("✗", "bad"), "u": ("?", "")}
srcmap = {s["id"]: s for s in D["sources"]}
src_index = {s["id"]: i + 1 for i, s in enumerate(D["sources"])}

extra_css = """
<style>
td.c { text-align: center; font-weight: 700; white-space: nowrap; }
td.c.ok { color: var(--ok); } td.c.warn { color: var(--warn); } td.c.bad { color: var(--bad); } td.c.u { color: var(--ink-3); }
td.c a { color: inherit; text-decoration: none; }
td.c sup { font-weight: 400; font-size: .68em; color: var(--ink-3); }
table.fm th.opt { min-width: 92px; text-transform: none; letter-spacing: 0; font-size: .78rem; color: var(--ink-2); }
table.fm td.f { font-size: .88rem; min-width: 190px; }
table.fm td.what { font-size: .8rem; color: var(--ink-2); }
nav.toc { font-size: .9rem; } nav.toc a { margin-right: 14px; white-space: nowrap; }
.notes { font-size: .85rem; color: var(--ink-2); }
.sources li { word-break: break-word; }
</style>"""


def cell(c):
    sym, cls = SYM.get(c.get("v"), ("?", ""))
    refs = c.get("src") or []
    tip = (c.get("note") or "") + ((" | sources: " + ", ".join(refs)) if refs else "")
    sup = "".join(f'<a href="#src-{src_index[r]}">{src_index[r]}</a> ' for r in refs[:2] if r in src_index)
    return f'<td class="c {cls or "u"}" title="{e(tip)}">{sym}<sup>{sup.strip()}</sup></td>'


def layer_table(L):
    opts = L["options"]
    head = "".join(f'<th class="opt">{e(o["name"])}</th>' for o in opts)
    rows = []
    for f in L["features"]:
        rows.append(f'<tr><td class="f">{e(f["label"])}</td>' + "".join(cell(o["cells"][f["id"]]) for o in opts) + "</tr>")
    rows.append('<tr><td class="f"><i>Licence / version</i></td>' + "".join(
        f'<td class="what">{e(o.get("licence") or "")}<br>{e(o.get("version") or "")}</td>' for o in opts) + "</tr>")
    tbl = f'<div class="table-wrap"><table class="fm"><thead><tr><th>Feature</th>{head}</tr></thead><tbody>{"".join(rows)}</tbody></table></div>'
    what = "".join(f'<li><b>{e(o["name"])}</b> ({e(o.get("vendor"))}): {e(o.get("what"))}'
                   + (f' <a href="{e(o["url"])}">link</a>' if o.get("url", "").startswith("http") else "") + "</li>" for o in opts)
    cnt = {k: 0 for k in SYM}
    for o in opts:
        for f in L["features"]:
            cnt[o["cells"][f["id"]]["v"]] += 1
    return (f'<h2 id="{e(L["id"])}">{e(L["title"])}</h2><p>{e(L["what"])}</p>'
            f'<p class="notes">{len(opts)} options × {len(L["features"])} features: {cnt["y"]} ✓, {cnt["p"]} ◐, {cnt["n"]} ✗, {cnt["u"]} ?. '
            f'Hover a cell for the note; the small numbers link to the sources list.</p>{tbl}'
            f'<details><summary>What each option is</summary><ul class="notes">{what}</ul></details>')


fig1 = """flowchart TB
  user["<b>Users and applications</b>"] --> gw["<b>Inference gateway / hub</b><br/>auth, quotas, routing"]
  gw --> agent["<b>Agent runtime</b><br/>NeMo Agent Toolkit / Fabric, LangGraph, ADK, Agents SDKs"]
  agent -- "tool calls, code" --> sb["<b>Tool sandboxes</b><br/>OpenShell, agent-sandbox, gVisor, Kata, Firecracker"]
  agent -- "retrieve" --> rt["<b>Retrieval</b><br/>NeMo Retriever, cuVS, Milvus, OpenSearch"]
  agent -- "LLM calls" --> gr["<b>Guardrails</b><br/>NeMo Guardrails, safety models"]
  gr --> sv["<b>Serving orchestration</b><br/>Dynamo, llm-d, KServe"]
  sv --> eng["<b>Engines</b><br/>TensorRT-LLM, vLLM, SGLang, NIM"]
  eng <-- "KV blocks" --> kv["<b>KV / context tiers</b><br/>HBM G1, DRAM G2, SSD G3, CMX G3.5, storage G4"]
  agent -. traces .-> ob["<b>Observability and evals</b><br/>OTel GenAI, Langfuse, Phoenix, MLflow"]
  eng --> hwg["<b>GPU racks</b><br/>Vera Rubin NVL72 (prefill, decode)<br/>Groq 3 LPX (decode)<br/>RTX PRO servers (small models)"]
  sb --> hwc["<b>CPU racks</b><br/>MGX Vera C2, Vera CPU Rack"]
  kv --> hws["<b>Context storage</b><br/>CMX on BlueField-4 STX"]
  classDef hw fill:#eef3ea,stroke:#4e7a3a
  class hwg,hwc,hws hw"""

fig2 = """flowchart LR
  subgraph SU["1 SU in the NVIDIA Vera Rubin NVL72 RA sample layout: 12 racks"]
    direction TB
    vr["3 x Vera Rubin NVL72<br/>216 GPUs, 108 Vera CPUs<br/>up to 227 kW each, DLC"]
    c2["3 x MGX Vera C2 racks<br/>54 chassis = 108 Vera CPUs<br/>air + 70 kW sidecar each"]
    cmx["1 x CMX rack<br/>G3.5 KV tier, 8x400GbE per chassis"]
    sup["1 x support rack"]
    ew["2 x E-W switch racks<br/>12 SN6600-LD/AC or SN6810-LD"]
    ns["2 x N-S switch racks<br/>11 SN5610"]
  end
  vr -- "432 x 800G E-W" --> ew
  vr -- "108 x 400G" --> ns
  c2 -- "services pod" --> ns
  cmx -- "128 x 400G" --> ns"""

L = D["layers"]
toc = " ".join(f'<a href="#{e(x["id"])}">{e(x["title"].split(" (")[0])}</a>' for x in L)
c = D["counts"]
body = f"""<main>
<p class="eyebrow">sd-dc ref-arch · research feature map</p>
<h1>Agentic AI stack: what NVIDIA ships and what each layer offers</h1>
<p class="subtitle">Layers × options feature map for an agentic AI cluster, from the special-purpose NVIDIA hardware up to agent runtimes, sandboxes, guardrails and observability. Facts only, no recommended stack.</p>
<ul class="meta"><li><b>Date</b> {e(D["date"])}</li><li><b>Data</b> <code>data/agentic-stack.yaml</code></li><li><b>Report</b> <code>reports/2026-12-07-agentic-stack-and-hardware.md</code></li><li><b>Status</b> <span class="badge info">Research</span></li></ul>
<section class="bluf"><h2>Bottom line</h2>
<p>NVIDIA now sells separate hardware for each job in an agentic AI factory: GPU racks for prefill and decode, SRAM LPU racks for low-latency decode, CPU-only racks for agent sandboxes and RL environments, and a flash tier for shared KV cache.</p>
<ul>
<li>The Vera Rubin NVL72 RA is the first NVIDIA RA that sizes agentic extensions: one 2U MGX Vera C2 (2 Vera CPUs) per GPU compute tray, i.e. 3 CPU racks per 3 GPU racks, plus an optional CMX context-memory rack.</li>
<li>The software stack splits into 8 layers above the hardware; {sum(len(x["options"]) for x in L)} options are mapped against {sum(len(x["features"]) for x in L)} features in {len(L)} layers.</li>
<li>Gaps: no published power for Groq 3 LPX, CMX or MGX Vera C2; Rubin CPX is off the 2026 roadmap; NeMo Agent Toolkit is deprecated (end of 2026) in favour of NeMo Relay, Helix and Fabric.</li>
</ul></section>
<div class="kpis">
<div class="kpi"><div class="v">{len(L)}</div><div class="l">Layers</div><div class="d">1 hardware + 8 software</div></div>
<div class="kpi"><div class="v">{sum(len(x["options"]) for x in L)}</div><div class="l">Options mapped</div><div class="d">{len(D["sources"])} sources</div></div>
<div class="kpi ok"><div class="v">{c["y"]}</div><div class="l">✓ documented cells</div><div class="d">of {sum(c.values())}</div></div>
<div class="kpi"><div class="v">{c["u"]}</div><div class="l">? cells</div><div class="d">not determinable from public docs</div></div>
</div>
<nav class="toc"><b>Layers:</b> {toc}</nav>

<h2 id="stack">The agentic stack has a CPU and a context-memory path beside the GPU path</h2>
<p>Agents add three kinds of work that a training cluster does not have: tool and code execution (CPU-bound), shared context reuse across turns (KV-cache tiers), and many short, latency-sensitive model calls (decode-bound).</p>
<figure><p class="lead">Software layers on top, the NVIDIA hardware NVIDIA assigns to each path at the bottom (green).</p>
<div class="diagram"><pre class="mermaid">
{html.escape(fig1, quote=False).replace("&lt;b&gt;", "<b>").replace("&lt;/b&gt;", "</b>").replace("&lt;br/&gt;", "<br/>")}
</pre></div>
<figcaption><b>Figure 1.</b> Agentic stack layers and the hardware paths they land on. Names are the options in the tables below; not a recommended combination.</figcaption></figure>

<h2 id="rackmix">An agentic SU in NVIDIA's RA is half GPU racks, half CPU racks by count</h2>
<p>NVIDIA's Vera Rubin NVL72 RA sample 1-SU layout has 12 racks: 3 GPU, 3 CPU sandbox, 1 CMX, 1 support and 4 network racks. Counts are the RA's; the figure is drawn from its text and tables.</p>
<figure><div class="diagram"><pre class="mermaid">
{html.escape(fig2, quote=False).replace("&lt;br/&gt;", "<br/>")}
</pre></div>
<figcaption><b>Figure 2.</b> Rack mix of one SU (3 VR NVL72 racks) with the optional agentic extensions, per the RA's Data Center Design and Network Logical Architecture pages.<span class="key">Link counts: RA Tables 5, 7 and the services-pod text.</span></figcaption></figure>
"""
body += "".join(layer_table(x) for x in L)
body += '<h2 id="legend">Legend</h2><ul>' + "".join(f"<li><b>{SYM[k][0]}</b> {e(v)}</li>" for k, v in D["legend"].items()) + "</ul>"
body += '<h2 id="sources">Sources</h2><ol class="sources">' + "".join(
    f'<li id="src-{i + 1}"><code>{e(s["id"])}</code> ' + (f'<a href="{e(s["url"])}">{e(s["title"])}</a>' if str(s.get("url", "")).startswith("http") else f'{e(s["title"])} ({e(s.get("url"))})')
    + (f' ({e(s["date"])})' if s.get("date") else "") + "</li>" for i, s in enumerate(D["sources"])) + "</ol></main>"
body += f'<footer>Generated {e(D["date"])} by tools/build_agentic_map.py from data/agentic-stack.yaml. Accessed dates are in the YAML. Diagrams are Mermaid; their source is in this page.</footer>'

page = f"""<!doctype html>
<html lang="en-AU"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Agentic stack feature map</title>
<meta name="description" content="What NVIDIA hardware and which software options exist for each layer of an agentic AI stack, with documented features.">
{css}{extra_css}</head><body>{body}
{script}</body></html>"""
out.write_text(page)
print("wrote", out, len(page) // 1024, "KB")
