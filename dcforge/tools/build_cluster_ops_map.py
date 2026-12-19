#!/usr/bin/env python3
"""Render cluster-ops/data/features.yaml + sources.yaml into a self-contained HTML feature map.

Usage: python3 scripts/build_feature_map.py [--data DIR] [--out FILE]
No network access needed to build or to view the result (all CSS/JS inline).
"""
import argparse
import html
import json
from pathlib import Path

import sys

import yaml

HERE = Path(__file__).resolve().parent.parent


def load(data_dir=None):
    """features.yaml and its sources from the data repo (catalogue/cluster-ops, sources/cluster-ops-sources.yaml)."""
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from refarch import paths
    feats = yaml.safe_load(paths.cat("cluster-ops", "features.yaml").read_text())
    srcs = yaml.safe_load(paths.sources("cluster-ops-sources.yaml").read_text())["sources"]
    return feats, srcs


def summarise(feats):
    tools = feats["tools"]
    caps = feats["capabilities"]
    cells = feats["cells"]
    counts = {t["id"]: {"yes": 0, "partial": 0, "no": 0, "unknown": 0} for t in tools}
    for c in caps:
        for t in tools:
            v = cells.get(c["id"], {}).get(t["id"], {}).get("v", "unknown")
            counts[t["id"]][v] += 1
    return counts


def build(feats, srcs, out: Path):
    counts = summarise(feats)
    payload = {"f": feats, "s": srcs, "counts": counts}
    data_json = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    page = TEMPLATE.replace("__DATA__", data_json)
    page = page.replace("__TITLE__", html.escape(feats.get("title", "Cluster tooling feature map")))
    page = page.replace("__DATE__", html.escape(str(feats.get("generated", ""))))
    page = page.replace("__BLUF__", feats.get("bluf_html", ""))
    out.write_text(page)
    return out


TEMPLATE = r"""<!doctype html>
<html lang="en-AU">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Cluster tooling feature map</title>
<meta name="description" content="Which GPU-cluster bring-up and management tools document which capabilities, with a source for every cell.">
<style>
:root {
  --bg:#fbfbfa; --surface:#fff; --sunken:#f3f3f1; --ink:#1d1f23; --ink-2:#4a4f57; --ink-3:#737a84;
  --line:#e3e3df; --accent:#1168bd; --accent-soft:#e8f1fb;
  --ok:#1f7a4d; --ok-soft:#e6f4ec; --warn:#9a6200; --warn-soft:#fdf3e1; --bad:#b42318; --bad-soft:#fdecea;
  --font: ui-sans-serif, system-ui, -apple-system, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif;
  --mono: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; --measure:72ch; --radius:10px; color-scheme: light;
}
@media (prefers-color-scheme: dark) { :root:not([data-theme="light"]) {
  --bg:#121417; --surface:#1a1d21; --sunken:#15181b; --ink:#e8e9eb; --ink-2:#b7bcc4; --ink-3:#8a919b;
  --line:#2c3036; --accent:#6aa9ec; --accent-soft:#16263a; --ok:#57c28b; --ok-soft:#13291f;
  --warn:#e0a64a; --warn-soft:#2d2412; --bad:#f07a70; --bad-soft:#321816; color-scheme: dark; } }
:root[data-theme="dark"] {
  --bg:#121417; --surface:#1a1d21; --sunken:#15181b; --ink:#e8e9eb; --ink-2:#b7bcc4; --ink-3:#8a919b;
  --line:#2c3036; --accent:#6aa9ec; --accent-soft:#16263a; --ok:#57c28b; --ok-soft:#13291f;
  --warn:#e0a64a; --warn-soft:#2d2412; --bad:#f07a70; --bad-soft:#321816; color-scheme: dark; }
* { box-sizing: border-box; }
body { margin:0; background:var(--bg); color:var(--ink); font:15px/1.55 var(--font); }
main { max-width: 1400px; margin: 0 auto; padding: 32px 16px 80px; }
main > p, main > ul, main > ol, main > .bluf, main > h2, main > h3 { max-width: var(--measure); }
h1 { font-size: clamp(1.7rem, 4vw, 2.3rem); margin: 0 0 6px; line-height:1.2; }
h2 { font-size: 1.35rem; margin: 48px 0 10px; padding-top: 12px; border-top: 1px solid var(--line); }
h3 { font-size: 1.08rem; margin: 26px 0 8px; }
a { color: var(--accent); }
code { font-family: var(--mono); font-size: .88em; background: var(--sunken); padding: 1px 5px; border-radius: 5px; }
.eyebrow { font-size:.78rem; font-weight:650; letter-spacing:.08em; text-transform:uppercase; color:var(--accent); margin:0 0 6px; }
.meta { color: var(--ink-3); font-size: .88rem; margin: 0 0 22px; }
.bluf { background:var(--surface); border:1px solid var(--line); border-left:4px solid var(--accent); border-radius:var(--radius); padding:16px 20px; margin:0 0 22px; }
.bluf h2 { margin:0 0 6px; padding:0; border:0; font-size:.82rem; letter-spacing:.08em; text-transform:uppercase; color:var(--accent); }
.bluf ul { margin: 6px 0 0; padding-left: 20px; }
.kpis { display:grid; grid-template-columns: repeat(auto-fit, minmax(160px,1fr)); gap:10px; margin: 0 0 22px; }
.kpi { background:var(--surface); border:1px solid var(--line); border-radius:var(--radius); padding:12px 14px; }
.kpi .v { font-size:1.6rem; font-weight:700; font-variant-numeric: tabular-nums; }
.kpi .l { font-size:.83rem; color:var(--ink-2); }
.controls { position: sticky; top: 0; z-index: 20; background: var(--bg); border-bottom: 1px solid var(--line); padding: 10px 0; margin: 0 0 12px; display:flex; flex-wrap:wrap; gap:8px 14px; align-items:center; font-size:.88rem; }
.controls fieldset { border:1px solid var(--line); border-radius:8px; padding:4px 8px; margin:0; display:flex; flex-wrap:wrap; gap:2px 10px; max-width:100%; }
.controls legend { font-size:.75rem; color:var(--ink-3); padding: 0 4px; }
.controls label { white-space: normal; }
fieldset { min-width: 0; }
.controls input[type=search], .controls select { font: inherit; padding: 4px 8px; border:1px solid var(--line); border-radius:6px; background:var(--surface); color:var(--ink); max-width: 100%; }
.legend { color: var(--ink-2); font-size: .85rem; }
.table-wrap { overflow: auto; max-height: 78vh; border:1px solid var(--line); border-radius: var(--radius); background: var(--surface); margin: 6px 0 8px; }
table.fm { border-collapse: separate; border-spacing: 0; font-size: .84rem; width: max-content; min-width: 100%; }
table.fm th, table.fm td { border-bottom: 1px solid var(--line); border-right: 1px solid var(--line); padding: 4px 6px; vertical-align: top; }
table.fm thead th { position: sticky; top: 0; z-index: 3; background: var(--sunken); font-weight: 650; text-align: center; min-width: 78px; max-width: 110px; font-size:.78rem; line-height:1.25; }
table.fm th.cap, table.fm td.cap { position: sticky; left: 0; z-index: 2; background: var(--surface); text-align: left; min-width: 220px; max-width: 300px; }
table.fm thead th.cap { z-index: 4; background: var(--sunken); }
table.fm tr.grp td { background: var(--accent-soft); font-weight: 650; position: sticky; left: 0; }
td.c { text-align: center; white-space: nowrap; cursor: help; }
td.c .sym { font-weight: 700; font-size: 1rem; }
td.yes { background: var(--ok-soft); } td.yes .sym { color: var(--ok); }
td.partial { background: var(--warn-soft); } td.partial .sym { color: var(--warn); }
td.no { background: var(--bad-soft); } td.no .sym { color: var(--bad); }
td.unknown .sym { color: var(--ink-3); font-weight: 400; }
td.c sup { font-size: .68rem; color: var(--ink-3); margin-left: 2px; }
td.c sup a { color: inherit; text-decoration: none; }
.tip { position: fixed; z-index: 50; max-width: 380px; background: var(--ink); color: var(--bg); padding: 8px 10px; border-radius: 8px; font-size: .8rem; line-height: 1.4; pointer-events: none; display: none; box-shadow: 0 4px 16px rgba(0,0,0,.25); }
.tip b { display:block; margin-bottom: 2px; }
.tip .s { opacity: .8; margin-top: 4px; }
ol.fn { font-size: .82rem; color: var(--ink-2); padding-left: 3.2em; columns: 2 420px; max-width: 100%; }
ol.fn li { break-inside: avoid; margin: 2px 0; overflow-wrap: anywhere; }
ol.fn li:target { background: var(--warn-soft); }
.profiles { display:grid; grid-template-columns: repeat(auto-fit, minmax(min(320px,100%), 1fr)); gap: 12px; }
.profile { background: var(--surface); border: 1px solid var(--line); border-radius: var(--radius); padding: 12px 14px; font-size: .87rem; }
.profile h3 { margin: 0 0 4px; }
.profile dl { margin: 0; display: grid; grid-template-columns: 7.5em 1fr; gap: 3px 8px; }
.profile dt { color: var(--ink-3); } .profile dd { margin: 0; overflow-wrap: anywhere; min-width: 0; }
.profile .cnt { font-size: .8rem; color: var(--ink-3); margin: 0 0 6px; }
.hidden { display: none !important; }
@media (max-width: 600px) { .controls { position: static; } table.fm th.cap, table.fm td.cap { min-width: 150px; max-width: 170px; } }
</style>
</head>
<body>
<main>
<p class="eyebrow">sd-dc cluster-ops · research</p>
<h1>__TITLE__</h1>
<p class="meta">Generated from <code>cluster-ops/data/features.yaml</code> and <code>sources.yaml</code> · research date __DATE__ · every non-? cell cites a numbered source (hover a cell for the note).</p>
<section class="bluf">__BLUF__</section>
<div class="kpis" id="kpis"></div>

<div class="controls" id="controls">
  <fieldset id="f-layer"><legend>Matrices</legend></fieldset>
  <label>Group <select id="f-group"><option value="">all groups</option></select></label>
  <label><input type="search" id="f-q" placeholder="filter capabilities"></label>
  <label><input type="checkbox" id="f-hideunk"> hide rows that are all ?</label>
  <span class="legend"><b style="color:var(--ok)">✓</b> yes · <b style="color:var(--warn)">◐</b> partial · <b style="color:var(--bad)">✗</b> no · ? not found</span>
</div>
<details><summary>Tool columns (click to choose)</summary><fieldset id="f-tool" style="border:0;display:flex;flex-wrap:wrap;gap:4px 14px;padding:6px 0"></fieldset></details>

<div id="matrices"></div>

<h2 id="bringup">Bring-up steps: which tools document each step</h2>
<p>A step counts as covered by a tool when the tool is ✓ or ◐ on any capability mapped to that step (mapping in <code>features.yaml: bringup_steps</code>). This is a coverage map, not a choice.</p>
<div class="table-wrap" style="max-height:none"><table class="fm" id="bringup-t"></table></div>

<h2 id="gaps">Gaps: capabilities no listed tool documents</h2>
<ul id="gaps-l"></ul>

<h2 id="profiles">Tool profiles</h2>
<div class="profiles" id="profiles-d"></div>

<h2 id="sources">Sources</h2>
<ol class="fn" id="fn"></ol>
</main>
<div class="tip" id="tip"></div>
<script id="data" type="application/json">__DATA__</script>
<script>
(function(){
const D = JSON.parse(document.getElementById('data').textContent);
const F = D.f, S = D.s;
const srcIdx = {}; S.forEach((s,i)=>{ srcIdx[s.id] = i+1; });
const toolById = {}; F.tools.forEach(t=>toolById[t.id]=t);
const SYM = {yes:'✓', partial:'◐', no:'✗', unknown:'?'};
const groups = F.groups;
const cell = (c,t) => ((F.cells[c]||{})[t]) || {v:'unknown'};
const esc = s => String(s==null?'':s).replace(/[&<>"]/g, ch=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[ch]));
const state = { matrices: new Set(F.matrices.map(m=>m.id)), tools: new Set(F.tools.map(t=>t.id)), group:'', q:'', hideunk:false };

// KPIs
const nCaps = F.capabilities.length, nTools = F.tools.length;
let nUnk=0, nYes=0, nCells=0; F.capabilities.forEach(c=>F.tools.forEach(t=>{ nCells++; const v=cell(c.id,t.id).v; if(v==='unknown') nUnk++; if(v==='yes'||v==='partial') nYes++; }));
document.getElementById('kpis').innerHTML = [
  [nCaps,'capabilities (rows)'],[nTools,'tools (columns)'],[nCells,'cells'],[nYes,'cells ✓ or ◐'],[nUnk,'cells still ?'],[S.length,'sources']
].map(([v,l])=>`<div class="kpi"><div class="v">${v}</div><div class="l">${l}</div></div>`).join('');

// Controls
const fl = document.getElementById('f-layer');
F.matrices.forEach(m=>{ fl.insertAdjacentHTML('beforeend', `<label><input type="checkbox" data-m="${m.id}" checked> ${esc(m.name)}</label>`); });
const ft = document.getElementById('f-tool');
F.tools.forEach(t=>{ ft.insertAdjacentHTML('beforeend', `<label><input type="checkbox" data-t="${t.id}" checked> ${esc(t.short||t.name)}</label>`); });
const fg = document.getElementById('f-group');
groups.forEach(g=>fg.insertAdjacentHTML('beforeend', `<option value="${g.id}">${esc(g.name)}</option>`));
fl.addEventListener('change', e=>{ const m=e.target.dataset.m; e.target.checked?state.matrices.add(m):state.matrices.delete(m); apply(); });
ft.addEventListener('change', e=>{ const t=e.target.dataset.t; e.target.checked?state.tools.add(t):state.tools.delete(t); apply(); });
fg.addEventListener('change', e=>{ state.group=e.target.value; apply(); });
document.getElementById('f-q').addEventListener('input', e=>{ state.q=e.target.value.toLowerCase(); apply(); });
document.getElementById('f-hideunk').addEventListener('change', e=>{ state.hideunk=e.target.checked; apply(); });

function cellHtml(c,t){
  const x = cell(c,t); const v = x.v||'unknown';
  const sups = (x.src||[]).map(id=>srcIdx[id]?`<a href="#s${srcIdx[id]}">${srcIdx[id]}</a>`:'').filter(Boolean).join(',');
  return `<td class="c ${v}" data-c="${c}" data-t="${t}"><span class="sym">${SYM[v]||'?'}</span>${sups?`<sup>${sups}</sup>`:''}</td>`;
}
function matrixHtml(m){
  let h = `<h2 id="m-${m.id}">${esc(m.name)}</h2>`;
  if (m.note) h += `<p>${esc(m.note)}</p>`;
  h += `<div class="table-wrap"><table class="fm" data-m="${m.id}"><thead><tr><th class="cap">Capability</th>`;
  m.tools.forEach(t=>{ h += `<th data-t="${t}">${esc(toolById[t]?(toolById[t].short||toolById[t].name):t)}</th>`; });
  h += `</tr></thead><tbody>`;
  groups.forEach(g=>{
    const caps = F.capabilities.filter(c=>c.group===g.id && (!m.caps || m.caps.includes(c.id)));
    if (!caps.length) return;
    h += `<tr class="grp" data-g="${g.id}"><td colspan="${m.tools.length+1}">${esc(g.name)}</td></tr>`;
    caps.forEach(c=>{
      h += `<tr data-c="${c.id}" data-g="${g.id}"><td class="cap" title="${esc(c.id)}">${esc(c.name)}</td>`;
      m.tools.forEach(t=>{ h += cellHtml(c.id,t); });
      h += `</tr>`;
    });
  });
  return h + `</tbody></table></div>`;
}
document.getElementById('matrices').innerHTML = F.matrices.map(m=>`<section data-m="${m.id}">${matrixHtml(m)}</section>`).join('');

function apply(){
  document.querySelectorAll('#matrices section').forEach(sec=>{
    sec.classList.toggle('hidden', !state.matrices.has(sec.dataset.m));
    const tbl = sec.querySelector('table'); const m = F.matrices.find(x=>x.id===sec.dataset.m);
    const vis = m.tools.filter(t=>state.tools.has(t));
    tbl.querySelectorAll('[data-t]').forEach(el=>el.classList.toggle('hidden', !state.tools.has(el.dataset.t)));
    const shownGroups = new Set();
    tbl.querySelectorAll('tbody tr[data-c]').forEach(tr=>{
      const c = tr.dataset.c, cap = F.capabilities.find(x=>x.id===c);
      let show = (!state.group || tr.dataset.g===state.group) && (!state.q || cap.name.toLowerCase().includes(state.q) || c.includes(state.q));
      if (show && state.hideunk) show = vis.some(t=>cell(c,t).v!=='unknown');
      tr.classList.toggle('hidden', !show); if (show) shownGroups.add(tr.dataset.g);
    });
    tbl.querySelectorAll('tbody tr.grp').forEach(tr=>{ tr.classList.toggle('hidden', !shownGroups.has(tr.dataset.g)); tr.firstElementChild.colSpan = vis.length+1; });
  });
}
apply();

// Tooltip
const tip = document.getElementById('tip');
document.addEventListener('mouseover', e=>{
  const td = e.target.closest('td.c'); if (!td) { tip.style.display='none'; return; }
  const x = cell(td.dataset.c, td.dataset.t); const cap = F.capabilities.find(c=>c.id===td.dataset.c);
  const srcs = (x.src||[]).map(id=>{ const s=S[srcIdx[id]-1]; return s?`[${srcIdx[id]}] ${esc(s.title)} (${esc(s.version_or_date||'')})`:esc(id); }).join('<br>');
  tip.innerHTML = `<b>${esc(toolById[td.dataset.t].name)} · ${esc(cap.name)}</b>${SYM[x.v]} ${esc(x.v)}${x.note?': '+esc(x.note):''}${srcs?`<div class="s">${srcs}</div>`:''}`;
  tip.style.display='block';
});
document.addEventListener('mousemove', e=>{ if (tip.style.display==='block'){ const w=tip.offsetWidth, h=tip.offsetHeight; let x=e.clientX+14, y=e.clientY+14; if (x+w>innerWidth-8) x=e.clientX-w-14; if (y+h>innerHeight-8) y=e.clientY-h-14; tip.style.left=Math.max(4,x)+'px'; tip.style.top=Math.max(4,y)+'px'; }});

// Bring-up coverage
const bt = document.getElementById('bringup-t');
let bh = `<thead><tr><th class="cap">Step</th><th style="min-width:300px;max-width:none;text-align:left">Tools documenting it (✓ or ◐ on a mapped capability)</th></tr></thead><tbody>`;
F.bringup_steps.forEach(st=>{
  const tl = F.tools.filter(t=>st.capabilities.some(c=>['yes','partial'].includes(cell(c,t.id).v))).map(t=>esc(t.short||t.name));
  const caps = st.capabilities.map(c=>{ const x=F.capabilities.find(y=>y.id===c); return x?esc(x.name):c; }).join('; ');
  bh += `<tr><td class="cap"><b>${esc(st.name)}</b><br><span style="color:var(--ink-3);font-size:.78rem">${caps}</span></td><td>${tl.join(' · ')||'<i>none</i>'}</td></tr>`;
});
bt.innerHTML = bh + '</tbody>';

// Gaps
const gl = document.getElementById('gaps-l');
const gaps = F.capabilities.filter(c=>!F.tools.some(t=>['yes','partial'].includes(cell(c.id,t.id).v)));
gl.innerHTML = gaps.length ? gaps.map(c=>`<li>${esc(c.name)} <code>${c.id}</code></li>`).join('') : '<li>None: every capability is documented by at least one tool.</li>';

// Profiles
const pd = document.getElementById('profiles-d');
const PF = [['what','What'],['scope','Scope'],['licence','Licence'],['cost_model','Cost model'],['versions','Versions'],['hardware_support','Hardware'],['inputs','Inputs'],['apis','APIs']];
F.tools.forEach(t=>{
  const p = t.profile||{}; const k = D.counts[t.id];
  const ps = (t.profile_sources||[]).map(id=>srcIdx[id]?`<a href="#s${srcIdx[id]}">${srcIdx[id]}</a>`:'').filter(Boolean).join(', ');
  pd.insertAdjacentHTML('beforeend', `<div class="profile" id="p-${t.id}"><h3>${esc(t.short||t.name)}</h3><p class="cnt">${esc(t.name)}</p><p class="cnt">${esc(t.layer)} · ✓ ${k.yes} · ◐ ${k.partial} · ✗ ${k.no} · ? ${k.unknown}</p><dl>${PF.map(([f,l])=>p[f]?`<dt>${l}</dt><dd>${esc(p[f])}</dd>`:'').join('')}<dt>Sources</dt><dd>${ps||'-'}</dd></dl></div>`);
});

// Footnotes
document.getElementById('fn').innerHTML = S.map((s,i)=>`<li id="s${i+1}"><code>${esc(s.id)}</code> ${s.url?`<a href="${esc(s.url)}" rel="noopener">${esc(s.title)}</a>`:esc(s.title)}${s.version_or_date?` (${esc(s.version_or_date)})`:''}</li>`).join('');
})();
</script>
</body>
</html>
"""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", help="dcforge-data checkout (else $DCFORGE_DATA)")
    ap.add_argument("--out", help="default: <data>/reports/2026-12-07-cluster-tooling-feature-map.html")
    a = ap.parse_args()
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from refarch import paths
    paths.apply_args(a)
    a.out = a.out or str(paths.data("reports", "2026-12-07-cluster-tooling-feature-map.html"))
    feats, srcs = load()
    print(build(feats, srcs, Path(a.out)))


if __name__ == "__main__":
    main()
