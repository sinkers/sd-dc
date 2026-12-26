// One component's electrical model, live (GET /api/live/component/<id>): what it is, the
// equations the 50 ms step uses with this component's own coefficients, its parameters,
// its state now, its characteristic curve with the operating point on it, and a trace of
// its last two minutes. Shared by the live page (Model tab) and the 3D view's panel.
//
//   const cp = componentPanel(host, { api: 'api/live', onLink: (id) => ..., onRack: (rid) => ... });
//   cp.open('TX-HV-A');            // or '<rack id>/shelves'
//   cp.close();

import { fix, el, niceStep, plot, mmss } from './plot.js';

const CSS = `
.cmp { font-size: 13px; }
.cmp h2 { font-size: 16px; margin: 0 0 2px; }
.cmp h3 { font: 600 12px/1.2 var(--font-label, sans-serif); text-transform: uppercase; letter-spacing: .06em; color: var(--muted); margin: 14px 0 6px; }
.cmp .k { color: var(--muted); font-size: 12.5px; margin: 0 0 6px; }
.cmp table { border-collapse: collapse; width: 100%; font-size: 12.5px; }
.cmp table td, .cmp table th { padding: 3px 6px; border-bottom: 1px solid var(--line); text-align: left; vertical-align: top; white-space: normal; font-family: var(--font-ui, sans-serif); }
.cmp table td.v { text-align: right; font-family: var(--font-num, monospace); white-space: nowrap; }
.cmp table td.u { color: var(--muted); white-space: nowrap; }
.cmp .help { color: var(--muted); font-size: 11.5px; }
.cmp .eq { margin: 4px 0 8px; }
.cmp .eq b { display: block; font-weight: 600; font-size: 12px; }
.cmp .eq code { display: block; font: 12px/1.45 var(--font-num, monospace); background: var(--panel-2, #eaedee); padding: 4px 6px; border-radius: 4px; white-space: pre-wrap; }
.cmp .doc p { margin: 0 0 6px; font-size: 12.5px; line-height: 1.45; }
.cmp .links a, .cmp a.lnk { color: var(--accent); cursor: pointer; text-decoration: none; margin-right: 8px; display: inline-block; }
.cmp .links a:hover, .cmp a.lnk:hover { text-decoration: underline; }
.cmp .grid2 { display: grid; grid-template-columns: repeat(auto-fit, minmax(300px, 1fr)); gap: 4px 18px; }
.cmp svg { width: 100%; display: block; }
.cmp svg text { font: 11px var(--font-num, monospace); fill: var(--muted); }
.cmp svg .gridl { stroke: var(--line); stroke-width: 1; }
.cmp .cmp-legend { display: flex; flex-wrap: wrap; gap: 4px 14px; font-size: 12px; margin: 2px 0 4px; color: var(--muted); }
.cmp .cmp-legend i { display: inline-block; width: 14px; height: 3px; margin-right: 5px; vertical-align: middle; }
.cmp .est { color: var(--muted); font-size: 11.5px; font-style: italic; }
.cmp details summary { cursor: pointer; color: var(--muted); font-size: 12.5px; }
`;

function injectCss() {
  if (document.getElementById('cmp-css')) return;
  const s = document.createElement('style');
  s.id = 'cmp-css';
  s.textContent = CSS;
  document.head.append(s);
}

const esc = (s) => String(s ?? '').replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
const val = (v) => (typeof v === 'number' && Number.isInteger(v) ? fix(v, 0) : typeof v === 'number' ? fix(v, Math.abs(v) >= 1000 ? 0 : Math.abs(v) >= 100 ? 1 : Math.abs(v) >= 1 ? 2 : 4)
  : typeof v === 'boolean' ? (v ? 'on' : 'off') : esc(v ?? '–'));

// characteristic curve: y (left axis) and y2 (right axis) against x, with the operating point
function curveSvg(host, c) {
  host.replaceChildren();
  const legend = document.createElement('div');
  legend.className = "cmp-legend";
  legend.innerHTML = `<span><i style="background:var(--accent)"></i>${esc(c.y)}</span>`
    + `<span><i style="background:var(--discharge)"></i>${esc(c.y2)} (right)</span>`
    + `<span><i style="background:var(--alarm);height:8px;width:8px;border-radius:50%"></i>now</span>`;
  host.append(legend);
  const w = Math.max(320, host.clientWidth || 600), h = 200, P = { l: 52, r: 52, t: 8, b: 30 };
  const svg = el('svg', { viewBox: `0 0 ${w} ${h}`, height: h });
  host.append(svg);
  const pts = c.points.filter((p) => Number.isFinite(p[1]));
  if (!pts.length) return;
  const xs = pts.map((p) => p[0]);
  const x0 = Math.min(...xs), x1 = Math.max(...xs, c.op?.[0] ?? 0);
  const range = (vals) => { let lo = Math.min(...vals), hi = Math.max(...vals); const pad = (hi - lo) * 0.06 || 1; return [lo - pad, hi + pad]; };
  // efficiency curves: start the axis where the curve is, not at the light-load knee
  const ys = pts.map((p) => p[1]);
  const [lo, hi] = range([...ys.filter((v, i) => pts[i][0] >= 8), c.op?.[1]].filter(Number.isFinite));
  const [lo2, hi2] = range(pts.map((p) => p[2]));
  const X = (v) => P.l + (v - x0) / (x1 - x0 || 1) * (w - P.l - P.r);
  const Y = (v) => P.t + (1 - (Math.max(lo, Math.min(hi, v)) - lo) / (hi - lo)) * (h - P.t - P.b);
  const Y2 = (v) => P.t + (1 - (v - lo2) / (hi2 - lo2)) * (h - P.t - P.b);
  const st = niceStep(hi - lo, 4);
  for (let v = Math.ceil(lo / st) * st; v <= hi; v += st) {
    el('line', { x1: P.l, x2: w - P.r, y1: Y(v), y2: Y(v), class: 'gridl' }, svg);
    el('text', { x: P.l - 6, y: Y(v) + 4, 'text-anchor': 'end' }, svg).textContent = fix(v, st < 1 ? Math.min(3, Math.ceil(-Math.log10(st))) : 0);
  }
  const st2 = niceStep(hi2 - lo2, 4);
  for (let v = Math.ceil(lo2 / st2) * st2; v <= hi2; v += st2) {
    el('text', { x: w - P.r + 6, y: Y2(v) + 4 }, svg).textContent = fix(v, st2 < 1 ? Math.min(3, Math.ceil(-Math.log10(st2))) : 0);
  }
  const sx = niceStep(x1 - x0, 6);
  for (let v = Math.ceil(x0 / sx) * sx; v <= x1 + 1e-9; v += sx) {
    el('line', { x1: X(v), x2: X(v), y1: P.t, y2: h - P.b, class: 'gridl' }, svg);
    el('text', { x: X(v), y: h - P.b + 14, 'text-anchor': 'middle' }, svg).textContent = fix(v, 0);
  }
  el('text', { x: (P.l + w - P.r) / 2, y: h - 3, 'text-anchor': 'middle' }, svg).textContent = c.x;
  const path = (f, k) => pts.map((p, i) => `${i ? 'L' : 'M'}${X(p[0])},${f(p[k])}`).join('');
  el('path', { d: path(Y2, 2), fill: 'none', stroke: 'var(--discharge)', 'stroke-width': 1.5, 'stroke-dasharray': '5 3' }, svg);
  el('path', { d: path(Y, 1), fill: 'none', stroke: 'var(--accent)', 'stroke-width': 2 }, svg);
  if (c.op && Number.isFinite(c.op[0]) && Number.isFinite(c.op[1])) {
    const ox = X(Math.min(x1, c.op[0])), oy = Y(c.op[1]);
    el('line', { x1: ox, x2: ox, y1: P.t, y2: h - P.b, stroke: 'var(--alarm)', 'stroke-dasharray': '2 3' }, svg);
    el('circle', { cx: ox, cy: oy, r: 5, fill: 'var(--alarm)', stroke: '#fff', 'stroke-width': 1.5 }, svg);
    const t = el('text', { x: ox + (ox > w * 0.7 ? -8 : 8), y: Math.max(P.t + 12, oy - 8), 'text-anchor': ox > w * 0.7 ? 'end' : 'start' }, svg);
    t.textContent = `now: ${fix(c.op[0], 1)}, ${fix(c.op[1], 2)}`;
    t.style.fill = 'var(--alarm)';
  }
}

export function componentPanel(host, { api = 'api/live', onLink = () => {}, onRack = null, every = 1000 } = {}) {
  injectCss();
  let id = null, timer = null, built = null, busy = false;

  function build(d) {
    built = d.id;
    host.innerHTML = `<div class="cmp">
      <h2>${esc(d.name)}</h2>
      <p class="k">${esc(d.kind_label)} · <code>${esc(d.id)}</code> · model: ${esc(d.model)}</p>
      <p class="k">${esc(d.summary || '')}</p>
      <div class="grid2">
        <div><h3>State now</h3><table data-k="state"></table></div>
        <div><h3>${esc(d.curve?.title || 'Characteristic')}</h3><div data-k="curve"></div></div>
      </div>
      <h3>Last two minutes</h3><div data-k="trace"></div>
      <h3>Equations this step uses</h3><div data-k="eq"></div>
      <h3>Parameters</h3><table data-k="params"></table>
      <div data-k="links"></div>
      <details><summary>How the model works</summary><div class="doc" data-k="doc"></div></details>
      <p class="est" data-k="basis"></p>
    </div>`;
    const q = (k) => host.querySelector(`[data-k="${k}"]`);
    q('eq').innerHTML = d.equations.map((e) => `<div class="eq"><b>${esc(e.label)}</b><code>${esc(e.text)}</code></div>`).join('');
    q('params').innerHTML = d.params.map((p) => `<tr><td>${esc(p.label)}${p.help ? `<div class="help">${esc(p.help)}</div>` : ''}</td>`
      + `<td class="v">${val(p.value)}</td><td class="u">${esc(p.unit)}</td></tr>`).join('');
    q('doc').innerHTML = d.doc.map((p) => `<p>${esc(p)}</p>`).join('');
    q('basis').textContent = d.basis || '';
    const L = [];
    if (d.rack && onRack) L.push(`<a data-rack="${esc(d.rack)}">Rack ${esc(d.rack)}: trays and GPUs</a>`);
    for (const l of d.links || []) L.push(`<a data-id="${esc(l.id)}">${esc(l.label)}</a>`);
    if (d.upstream?.length) L.push(`<span class="k">Fed from:</span> ${d.upstream.map((u) => `<a data-id="${esc(u)}">${esc(u)}</a>`).join('')}`);
    if (d.downstream?.length) L.push(`<br><span class="k">Feeds:</span> ${d.downstream.map((u) => `<a data-id="${esc(u)}">${esc(u)}</a>`).join('')}`);
    if (d.racks?.length && onRack) L.push(`<br><span class="k">Racks below (${fix(d.racks_total)}):</span> ${d.racks.map((r) => `<a data-shelf="${esc(r)}">${esc(r)}</a>`).join('')}${d.racks_total > d.racks.length ? '…' : ''}`);
    q('links').innerHTML = L.length ? `<h3>Connected</h3><div class="links">${L.join(' ')}</div>` : '';
    for (const a of host.querySelectorAll('[data-id]')) a.onclick = () => onLink(a.dataset.id);
    for (const a of host.querySelectorAll('[data-rack]')) a.onclick = () => onRack(a.dataset.rack);
    for (const a of host.querySelectorAll('[data-shelf]')) a.onclick = () => onLink(`${a.dataset.shelf}/shelves`);
  }

  function update(d) {
    if (built !== d.id) build(d);
    const q = (k) => host.querySelector(`[data-k="${k}"]`);
    q('state').innerHTML = d.state.map((p) => `<tr><td>${esc(p.label)}</td><td class="v">${val(p.value)}</td><td class="u">${esc(p.unit)}</td></tr>`).join('');
    if (d.curve) curveSvg(q('curve'), d.curve); else q('curve').innerHTML = '<p class="k">No load-dependent characteristic: this asset carries what is below it.</p>';
    const T = d.trace, rows = T.rows;
    if (rows.length > 1) {
      const x = rows.map((r) => r[0]);
      const col = (i) => rows.map((r) => r[i]);
      const series = [
        { label: T.columns[1], color: 'var(--ink)', x, y: col(1) },
        { label: T.columns[2], color: 'var(--accent)', x, y: col(2) },
      ];
      plot(q('trace'), { unit: 'kW', height: 150, xFmt: mmss, series });
      const sub = document.createElement('div');
      q('trace').append(sub);
      const s2 = [{ label: T.columns[3], color: 'var(--discharge)', x, y: col(3) }];
      if (rows.some((r) => r[6] != null) && T.columns[6]) s2.push({ label: T.columns[6], color: 'var(--price)', x, y: col(6) });
      plot(sub, { unit: '', height: 110, xFmt: mmss, series: s2 });
      // plot() names its legend 'legend'; pages such as 3d.html use that class for something else
      for (const lg of q('trace').querySelectorAll('.legend')) lg.className = 'cmp-legend';
    } else q('trace').innerHTML = '<p class="k">Recording: the trace starts when the component is opened.</p>';
  }

  async function poll() {
    if (!id || busy) return;
    busy = true;
    try {
      const r = await fetch(`${api}/component/${encodeURIComponent(id)}`, { cache: 'no-store' });
      const d = await r.json();
      if (!r.ok) throw new Error(d.error || r.statusText);
      if (d.id === id) update(d);
    } catch (e) {
      host.innerHTML = `<div class="cmp"><p class="k">Could not load ${esc(id)}: ${esc(e.message)}</p></div>`;
      built = null;
    }
    busy = false;
  }

  return {
    open(cid) { if (cid === id) return; id = cid; built = null; host.innerHTML = '<div class="cmp"><p class="k">Loading…</p></div>'; clearInterval(timer); poll(); timer = setInterval(poll, every); },
    close() { id = null; clearInterval(timer); timer = null; },
    get id() { return id; },
  };
}
