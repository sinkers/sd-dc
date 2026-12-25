// The 40 MW site, live: one shared simulation streamed from /api/live/stream.
// Zoom from the site to a block, a hall, a rack and one GPU; every asset's volts and amps;
// the SLD sheets with live values on them (once the drawings are built, see drawings/README).

import { siteOverview } from '../ui/overview.js';
import { fix, plot, mmss } from '../ui/plot.js';
import { sitePlan } from '../ui/siteplan.js';
import { componentPanel } from '../ui/component.js';

const $ = (s, r = document) => r.querySelector(s);
const API = '/api/live';
const S = { topo: null, frame: null, tab: 'site', sel: { block: null, hall: null, rack: null, gpu: null, asset: null, at: null }, sp: null, cp: null,
  hist: [], es: null, esUrl: '', sheet: null, svgIndex: null, sheetsFor: {} };

const heat = (p) => {
  if (p == null) return '#c8ced6';
  const stops = [[0, [200, 214, 229]], [40, [107, 174, 214]], [70, [33, 113, 181]], [85, [253, 141, 60]], [100, [214, 39, 40]]];
  const x = Math.max(0, Math.min(110, p));
  let i = stops.findIndex(([v]) => v >= x);
  if (i <= 0) i = i === 0 ? 1 : stops.length - 1;
  const [a, ca] = stops[i - 1], [b, cb] = stops[i];
  const w = Math.min(1, (x - a) / (b - a || 1));
  return `rgb(${ca.map((c, k) => Math.round(c + w * (cb[k] - c))).join(',')})`;
};
const kv = (v) => (Math.abs(v) >= 1000 ? `${fix(v / 1000, 2)} kV` : `${fix(v, 1)} V`);
const kwf = (v) => (Math.abs(v) >= 1000 ? `${fix(v / 1000, 2)} MW` : `${fix(v, Math.abs(v) >= 100 ? 0 : 1)} kW`);
const amps = (a) => (a >= 1000 ? `${fix(a / 1000, 2)} kA` : `${fix(a, a >= 100 ? 0 : 1)} A`);

async function get(path) { const r = await fetch(API + path); if (!r.ok) throw new Error(await r.text()); return r.json(); }
async function post(path, body) {
  const r = await fetch(API + path, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
  return r.json();
}

// ── stream ───────────────────────────────────────────────────────────────────

function streamUrl() {
  const q = new URLSearchParams({ hz: S.tab === 'layout' ? '2' : '4', racks: '1' });
  if (S.tab === 'layout' && S.sp) { q.set('assets', '1'); q.set('ids', S.sp.ids().join(',')); }
  if (S.sel.rack) q.set('rack', S.sel.rack);
  if (S.tab === 'sld' && S.sheet) { q.set('assets', '1'); q.set('sheet', sheetOf(S.sheet)?.sheet || ''); }
  if (S.tab === 'assets') q.set('assets', '1');
  if ((S.tab || 'site') === 'site' && S.ov?.ids.length) { q.set('assets', '1'); q.set('ids', S.ov.ids.join(',')); }
  if (S.tab === 'floor') q.set('rollup', rollupLevel());
  return `${API}/stream?${q}`;
}

function connect() {
  const url = streamUrl();
  if (S.es && S.esUrl === url) return;
  if (S.es) S.es.close();
  S.esUrl = url;
  S.es = new EventSource(url);
  S.es.onmessage = (e) => { S.frame = JSON.parse(e.data); onFrame(); };
  S.es.onerror = () => { $('#clock').textContent = 'reconnecting…'; };
}

function onFrame() {
  const f = S.frame, m = f.summary;
  S.hist.push([m.t, m.grid.kw, m.it.gpu_dc_kw, m.it.rack_ac_kw, m.mech_kw, m.grid.freq_hz, m.ups_battery_kw.frequency_response]);
  const cut = m.t - 300;
  while (S.hist.length && S.hist[0][0] < cut) S.hist.shift();
  if (S.hist.length > 1 && S.hist[S.hist.length - 2][0] > m.t) S.hist = [S.hist.at(-1)];   // site was reset
  $('#clock').textContent = `t = ${mmss(m.t)} · ${m.speed}× · step ${fix(f.step_ms, 1)} ms`;
  renderKpis(m);
  renderWorkloads(m.workloads || []);
  renderScenarios(m);
  renderEvents(m.events);
  syncControls(m);
  renderCrumbs();
  if (S.tab === 'site') renderSite(m);
  if (S.tab === 'floor') renderFloor(f);
  if (S.tab === 'rack') renderRack(f.rack);
  if (S.tab === 'sld') paintSld(f.assets || {});
  if (S.tab === 'assets') renderAssets(f.assets || {});
  if (S.tab === 'layout' && S.sp) S.sp.update({ assets: f.assets || {}, racks: f.racks || [] });
}

// ── block layout ─────────────────────────────────────────────────────────────

function ensurePlan() {
  if (S.sp || !S.topo.plan) {
    if (!S.topo.plan) $('#plan').innerHTML = '<p class="note">No layout plan: run power-sim/tools/build_site_plan.py.</p>';
    return;
  }
  S.sp = sitePlan($('#plan'), S.topo.plan, {
    actions: [
      { label: 'Open rack', when: (n) => n.rack, run: (n) => go({ tab: 'rack', rack: n.rack, gpu: null }) },
      { label: 'Power shelf model', when: (n) => n.rack, run: (n) => openModel(`${n.rack}/shelves`) },
      { label: 'Electrical model', when: (n) => n.asset && S.topo.nodes.some((x) => x.id === n.asset), run: (n) => openModel(n.asset) },
      { label: 'Show on SLD', when: (n) => n.asset && S.sheetsFor[n.asset]?.length, run: (n) => showOnSld(n.asset) },
      { label: 'Racks it feeds', when: (n) => n.asset && S.topo.racks.some((r) => r.feeds.some((f) => f.node === n.asset)),
        run: (n) => { const r = S.topo.racks.find((x) => x.feeds.some((f) => f.node === n.asset)); go({ tab: 'floor', hall: r.hall, block: r.block, rack: null }); } },
    ],
    onPath: (path, sel) => {
      S.sel.at = sel || path.at(-1);
      writeHash();
      connect();
    },
  });
}

// ── header figures and controls ──────────────────────────────────────────────

// a site's own wording and nominal values (the graph's profile.view); RD110 when it has none
function mvNom() { return S.topo?.view?.mv_v || 11000; }

function applyView(v) {
  if (v.title) { $('#site-title').textContent = v.title; document.title = `Power Sim: ${v.title}`; }
  if (v.subtitle) $('#site-sub').textContent = v.subtitle;
  if (v.floor_note) $('#floor-note').textContent = v.floor_note;
  if (v.trip_tx) {
    const b = $('#trip-btn');
    b.dataset.args = JSON.stringify({ tx: v.trip_tx });
    b.textContent = `Trip ${v.trip_tx}`;
  }
}

function renderKpis(m) {
  const g = m.grid;
  const items = [
    [kwf(g.kw), 'Grid import'], [`${fix(g.kva / 1000, 2)} MVA`, `pf ${fix(g.pf, 3)}`],
    [`${fix(g.freq_hz, 3)} Hz`, g.freq_event ? `replaying ${g.freq_event.split('_')[2] || ''}` : 'Grid frequency', g.freq_hz < 49.85],
    [kv(g.v_11kv_a), `${fix(mvNom() / 1000, 0)} kV bus A`, Math.abs(g.v_11kv_a - mvNom()) > 0.05 * mvNom()],
    [kwf(m.it.gpu_dc_kw), 'GPU racks, DC'], [kwf(m.mech_kw), 'Cooling plant'],
    [fix(m.pue, 3), 'PUE, now'],
    [`${m.job.state}${m.job.state === 'train' ? ` · ${m.job.phase}` : ''}`, `iteration ${m.job.iteration} · ${fix(m.job.gpus, 0)} GPUs`, m.job.state === 'failed'],
    [kwf(m.ups_battery_kw.frequency_response), 'UPS frequency response', m.ups_battery_kw.frequency_response > 1],
  ];
  if (g.tripped.length) items.push([g.tripped.join(', '), 'out of service', true]);
  $('#kpis').innerHTML = items.map(([v, l, a]) => `<div class="k${a ? ' alarm' : ''}"><div class="v">${v}</div><div class="l">${l}</div></div>`).join('');
}

// ── pods and workloads ───────────────────────────────────────────────────────
const NEW_WL = { '+vllm': ['inference', 'vLLM serving'], '+train': ['training', 'Training job'] };
let podSig = '';

function nextId(kind, ws) {
  const pre = kind === 'inference' ? 'vllm' : 'train';
  let n = 1;
  while (ws.some((w) => w.id === `${pre}-${n}`)) n += 1;
  return `${pre}-${n}`;
}

function renderWorkloads(ws) {
  const mw = (kw) => `${fix(kw / 1000, 1)} MW`;
  const act = document.activeElement;
  if (!($('#workloads').contains(act) && act.type === 'range')) $('#workloads').innerHTML = ws.map((w) => {
    const pods = w.pods.length > 6 ? `${w.pods.length} pods` : `pod${w.pods.length === 1 ? '' : 's'} ${w.pods.join(', ') || 'none'}`;
    let body = '', btns = '';
    if (w.type === 'inference') {
      body = `<dl><dt>Requests</dt><dd>${fix(w.rps, 0)} /s of ${fix(w.capacity_rps, 0)}</dd>
        <dt>Output</dt><dd>${fix(w.tok_out_s / 1e6, 2)} M tok/s</dd>
        <dt>TTFT</dt><dd>${fix(w.ttft_ms, 0)} ms</dd><dt>ITL</dt><dd>${fix(w.itl_ms, 1)} ms</dd>
        <dt>Prefill / decode</dt><dd>${fix(100 * w.prefill_util, 0)} % / ${fix(100 * w.decode_util, 0)} %</dd>
        <dt>Queued</dt><dd>${fix(w.queue_tok / 1e3, 0)} k tokens</dd>
        ${w.traffic ? `<dt>Traffic now</dt><dd>${fix(w.traffic_pct, 0)} % of peak hour</dd>
        <dt>Curve</dt><dd>${w.traffic.label}${w.traffic.regions ? ` · ${typeof w.traffic.regions === 'string' ? w.traffic.regions.toUpperCase() : Object.entries(w.traffic.regions).map(([k, v]) => `${k.toUpperCase()} ${fix(100 * v, 0)} %`).join(', ')}` : ''}</dd>` : ''}</dl>
        <label class="field"><span>${w.traffic ? 'Peak-hour load' : 'Offered load'} ${fix(w.load_pct, 0)} % of capacity</span>
          <input type="range" min="0" max="150" step="5" value="${w.load_pct}" data-wl="${w.id}" data-load></label>`;
      btns = `<button data-wcmd="serve" data-wl="${w.id}">Serve</button><button data-wcmd="drain" data-wl="${w.id}">Drain</button>
        <button data-wcmd="surge" data-wl="${w.id}" class="warn">Surge +50 %, 60 s</button>`;
    } else if (w.type === 'training') {
      body = `<dl><dt>Phase</dt><dd>${w.state === 'train' ? w.phase : w.state}</dd><dt>Iteration</dt><dd>${w.iteration}</dd></dl>`;
      btns = ['start', 'checkpoint', 'fail', 'stop'].map((c) => `<button data-wcmd="${c}" data-wl="${w.id}"${c === 'fail' ? ' class="warn"' : ''}>${c[0].toUpperCase() + c.slice(1)}</button>`).join('');
    }
    return `<div class="w"><header><span>${w.label}</span><span class="pill ${w.state === 'failed' ? 'alarm' : 'ok'}">${w.state}</span></header>
      <div class="meta">${w.type} · ${pods} · ${fix(w.racks, 0)} racks · ${mw(w.dc_kw)}${w.model ? `<br>${w.model}` : ''}</div>${body}
      ${btns ? `<div class="btns">${btns}</div>` : ''}</div>`;
  }).join('');
  const sig = JSON.stringify(ws.map((w) => [w.id, w.pods]));
  if (sig !== podSig) {
    podSig = sig;
    renderSizes(ws);
    const pods = ws.flatMap((w) => w.pods.map((p) => [p, w.id])).sort((a, b) => a[0] - b[0]);
    const opts = (cur) => ws.map((w) => `<option value="${w.id}"${w.id === cur ? ' selected' : ''}>${w.id}</option>`).join('')
      + '<option value="+vllm">new vLLM pool</option><option value="+train">new training job</option><option value="+idle">idle</option>';
    $('#pod-assign').innerHTML = pods.map(([p, cur]) => `<label>Pod ${p}<select data-pod="${p}">${opts(cur)}</select></label>`).join('');
    for (const sel of document.querySelectorAll('#pod-assign select')) {
      sel.onchange = async () => {
        let workload = sel.value, type, label;
        if (workload === '+idle') { workload = 'idle'; type = 'idle'; label = 'Idle'; }
        else if (NEW_WL[workload]) { [type, label] = NEW_WL[workload]; workload = nextId(type, ws); }
        await post('/command', { cmd: 'assign', pod: +sel.dataset.pod, workload, type, label });
      };
    }
  }
}

// ── block and cluster sizes, from the site file ─────────────────────────────
function renderSizes(ws) {
  const gpr = S.topo.rack_inside?.gpus || 72;
  const blk = new Map();
  for (const r of S.topo.racks) {
    const b = blk.get(r.block) || { racks: 0, kw: 0, su: new Map() };
    const n = r.count ?? 1;
    b.racks += n; b.kw += n * r.max_kw;
    b.su.set(r.su ?? 1, (b.su.get(r.su ?? 1) || 0) + n);
    blk.set(r.block, b);
  }
  const wOf = new Map(ws.flatMap((w) => w.pods.map((p) => [p, w.id])));
  const types = new Map();
  for (const [id, b] of blk) {
    const sus = [...b.su.values()];
    const key = `${b.racks}|${sus.length}|${sus.join(',')}`;
    const t = types.get(key) || { racks: b.racks, kw: b.kw, sus, blocks: [], wl: new Set() };
    t.blocks.push(id);
    if (wOf.has(id)) t.wl.add(wOf.get(id));
    types.set(key, t);
  }
  const rows = [...types.values()].sort((a, b) => b.racks - a.racks);
  const span = (ids) => ids.length > 4 ? `${ids.length} blocks` : ids.map((i) => `B${i}`).join(', ');
  const cl = (t) => {
    const u = [...new Set(t.sus)];
    return t.sus.length === 1 ? '1 (whole block)'
      : `${t.sus.length} × ${u.length === 1 ? u[0] : u.join('/')} racks`;
  };
  const tot = rows.reduce((a, t) => ({ n: a.n + t.blocks.length, r: a.r + t.racks * t.blocks.length, kw: a.kw + t.kw * t.blocks.length }), { n: 0, r: 0, kw: 0 });
  $('#sizes').innerHTML = `<table><tr><th>Block size</th><th>Blocks</th><th>Racks per block</th><th>Clusters per block</th>
    <th>GPUs per cluster</th><th>GPUs per block</th><th>Max IT per block</th><th>Running</th></tr>` +
    rows.map((t) => `<tr><td>${t.racks} racks <span class="muted">${span(t.blocks)}</span></td><td>${t.blocks.length}</td><td>${t.racks}</td>
      <td>${cl(t)}</td><td>${[...new Set(t.sus)].map((n) => fix(n * gpr, 0)).join(' / ')}</td><td>${fix(t.racks * gpr, 0)}</td>
      <td>${fix(t.kw / 1000, 2)} MW</td><td>${[...t.wl].join(', ') || '–'}</td></tr>`).join('') +
    `<tr><td><b>Site</b></td><td><b>${tot.n}</b></td><td><b>${fix(tot.r, 0)} racks</b></td><td></td><td></td>
      <td><b>${fix(tot.r * gpr, 0)}</b></td><td><b>${fix(tot.kw / 1000, 1)} MW</b></td><td></td></tr></table>
    <p class="note">${S.topo.racks[0]?.max_kw ?? ''} kW max per rack, ${gpr} GPUs per rack. A cluster is a scalable unit (SU) as the site file groups racks; each rack is its own ${gpr}-GPU NVLink domain. Where the file has no SUs, the whole block is one cluster.</p>`;
}

let scenSig = '';
function renderScenarios(m) {
  if (m.clock) $('#site-clock').textContent = `Site clock: ${m.clock.local}`;
  const sel = $('#scenario'), list = m.scenarios || [];
  const sig = JSON.stringify([list.map((x) => x.id), m.scenario]);
  if (sig !== scenSig && document.activeElement !== sel) {
    scenSig = sig;
    sel.innerHTML = (m.scenario ? '' : '<option value="">(custom)</option>')
      + list.map((x) => `<option value="${x.id}"${x.id === m.scenario ? ' selected' : ''}>${x.label}</option>`).join('');
  }
  $('#scenario-note').textContent = list.find((x) => x.id === sel.value)?.note || '';
}

function wireWorkloads() {
  $('#scenario').onchange = () => renderScenarios(S.frame.summary);
  $('#clock-hour').innerHTML = Array.from({ length: 24 }, (_, h) => `<option value="${h}"${h === 14 ? ' selected' : ''}>${String(h).padStart(2, '0')}:00</option>`).join('');
  $('#clock-go').onclick = () => post('/command', { cmd: 'clock', local_hour: +$('#clock-hour').value });
  $('#scenario-go').onclick = () => { if ($('#scenario').value) post('/command', { cmd: 'scenario', name: $('#scenario').value }); };
  const box = $('#workloads');
  box.onclick = (e) => {
    const b = e.target.closest('[data-wcmd]');
    if (!b) return;
    const workload = b.dataset.wl, c = b.dataset.wcmd;
    const body = c === 'serve' ? { cmd: 'serve', workload, on: true }
      : c === 'drain' ? { cmd: 'serve', workload, on: false }
      : c === 'surge' ? { cmd: 'surge', workload, pct: 50, duration_s: 60 }
      : { cmd: c, workload };
    post('/command', body);
  };
  box.onchange = (e) => {
    const r = e.target.closest('[data-load]');
    if (r) post('/command', { cmd: 'load', workload: r.dataset.wl, load_pct: +r.value });
  };
}

function renderEvents(evs) {
  $('#events').innerHTML = evs.slice().reverse().map((e) => `<li><b>${mmss(e.t)}</b>${e.text}</li>`).join('');
}

function syncControls(m) {
  for (const cb of document.querySelectorAll('[data-set]')) {
    const k = cb.dataset.set;
    const v = k in m.smoothing ? m.smoothing[k] : S.topo.settings[k];
    if (document.activeElement !== cb && v != null && k in m.smoothing) cb.checked = v;
  }
  for (const b of document.querySelectorAll('#speed button')) b.classList.toggle('on', +b.dataset.speed === m.speed);
}

function wireControls() {
  for (const b of document.querySelectorAll('[data-cmd]')) {
    b.onclick = async () => {
      const args = b.dataset.args ? JSON.parse(b.dataset.args) : {};
      if (b.dataset.cmd === 'fail' && S.sel.rack) Object.assign(args, { rack: S.sel.rack, gpu: S.sel.gpu ?? undefined });
      await post('/command', { cmd: b.dataset.cmd, ...args });
    };
  }
  for (const cb of document.querySelectorAll('[data-set]')) {
    cb.checked = !!S.topo.settings[cb.dataset.set];
    cb.onchange = () => post('/configure', { [cb.dataset.set]: cb.checked });
  }
  for (const b of document.querySelectorAll('#speed button')) b.onclick = () => post('/configure', { speed: +b.dataset.speed });
  $('#freq-event').innerHTML = S.topo.freq_events.map((e) => `<option value="${e.name}">${e.start.slice(0, 16)} · ${fix(e.min_hz, 3)} Hz</option>`).join('');
  $('#freq-go').onclick = () => post('/command', { cmd: 'freq_event', name: $('#freq-event').value });
  $('#reset').onclick = async () => { S.hist = []; await post('/reset', {}); };
  for (const b of document.querySelectorAll('#tabs button')) b.onclick = () => {
    go({ tab: b.dataset.tab });
    if (matchMedia('(max-width: 900px)').matches) $('#tabs').scrollIntoView({ block: 'start', behavior: 'smooth' });
  };
  $('#filter').oninput = () => renderAssets(S.frame?.assets || {});
  wireWorkloads();
}

// ── navigation ───────────────────────────────────────────────────────────────

function go({ tab, ...sel }) {
  Object.assign(S.sel, sel);
  if (tab) S.tab = tab;
  for (const b of document.querySelectorAll('#tabs button')) b.classList.toggle('on', b.dataset.tab === S.tab);
  for (const s of document.querySelectorAll('section.tab')) s.hidden = s.id !== `tab-${S.tab}`;
  if (S.tab === 'sld') openSheet(S.sheet);
  if (S.tab === 'model' && S.sel.asset) {
    S.cp ||= componentPanel($('#model'), { api: API, onLink: openModel, onRack: (rid) => go({ tab: 'rack', rack: rid, gpu: null }) });
    S.cp.open(S.sel.asset);
  } else if (S.tab === 'model') $('#model').innerHTML = '<p class="note">Choose a component: a box on the site overview, a power shelf or feed on a rack, a row in All assets, or equipment on the layout.</p>';
  if (S.tab !== 'model') S.cp?.close();
  if (S.tab === 'layout') {
    const want = S.sel.at;   // building the plan reports the root; keep where the link pointed
    ensurePlan();
    if (S.sp && want && want !== (S.sp.selected || S.sp.path.at(-1))) S.sp.show([want]);
  }
  writeHash();
  connect();
  if (S.frame) onFrame();
}

function openModel(id) { go({ tab: 'model', asset: id }); }

// halls as the site file names them (H1..H4 on RD110, buildings on larger sites)
function halls() { return [...new Set(S.topo.racks.map((r) => r.hall))]; }
function hallName(h) {
  const bs = [...new Set(S.topo.racks.filter((r) => r.hall === h).map((r) => r.block))];
  return bs.length === 1 ? `Hall ${h} · block ${bs[0]}` : `Hall ${h} · blocks ${bs[0]}–${bs.at(-1)}`;
}
function hallOfBlock(b) { return S.topo.racks.find((r) => r.block === b)?.hall; }

function writeHash() {
  const h = new URLSearchParams({ tab: S.tab, ...Object.fromEntries(Object.entries(S.sel).filter(([, v]) => v != null)) });
  history.replaceState(null, '', `#${h}`);
}

function renderCrumbs() {
  const s = S.sel, parts = [['Site', { tab: 'site', block: null, hall: null, rack: null, gpu: null }]];
  const rk = s.rack && S.topo.racks.find((r) => r.id === s.rack);
  const hall = s.hall || rk?.hall;
  const block = rk ? rk.block : s.block;
  if (hall) parts.push([hallName(hall), { tab: 'floor', hall, block: null, rack: null, gpu: null }]);
  if (block != null && (s.block != null || rk)) parts.push([`Block ${block}`, { tab: 'floor', hall, block, rack: null, gpu: null }]);
  if (rk) parts.push([`Rack ${rk.id}`, { tab: 'rack', rack: rk.id, gpu: null }]);
  if (rk && s.gpu != null && S.tab === 'rack') parts.push([`tray ${Math.floor(s.gpu / 4) + 1} · GPU ${s.gpu % 4}`, { tab: 'rack' }]);
  if (S.tab === 'model' && s.asset) parts.push([`Model: ${s.asset}`, { tab: 'model' }]);
  $('#crumbs').replaceChildren(...parts.flatMap(([t, to], i) => {
    const a = document.createElement('a');
    a.textContent = t;
    a.onclick = () => go(to);
    return i ? [document.createTextNode(' › '), a] : [a];
  }));
}

// ── site ─────────────────────────────────────────────────────────────────────

function renderSite(m) {
  S.ov?.update(S.frame?.assets || {}, m);
  const x = S.hist.map((r) => r[0]);
  const col = (i, k = 1e-3) => S.hist.map((r) => r[i] * k);
  plot($('#p-grid'), { unit: 'MW', height: 200, xFmt: mmss, series: [
    { label: 'Grid import', color: 'var(--ink)', x, y: col(1) },
    { label: 'GPU racks (DC)', color: 'var(--accent)', x, y: col(2) },
    { label: 'Cooling plant', color: 'var(--plant)', x, y: col(4) },
    { label: 'UPS frequency response', color: 'var(--alarm)', x, y: col(6) }] });
  plot($('#p-freq'), { unit: 'Hz', height: 130, xFmt: mmss, yMin: Math.min(49.4, ...col(5, 1)), yMax: 50.2, series: [
    { label: 'Grid frequency', color: 'var(--price)', x, y: col(5, 1) },
    { label: '49.85 Hz trigger', color: 'var(--muted)', x, y: x.map(() => S.topo.settings.ffr_trigger_hz), dash: '4 3' }] });
  const rows = Object.entries(m.blocks);
  $('#blocks').innerHTML = `<tr><th>Block</th><th>GPU racks DC</th><th>Racks AC in</th><th>Network/storage</th><th>Cooling</th><th>UPS charge</th><th>UPS state</th></tr>` +
    rows.map(([b, o]) => `<tr class="click" data-block="${b.slice(1)}"><td>${b} · hall ${hallOfBlock(+b.slice(1)) ?? '–'}</td><td>${kwf(o.rack_dc_kw)}</td><td>${kwf(o.rack_ac_kw)}</td><td>${kwf(o.support_kw)}</td><td>${kwf(o.mech_kw)}</td><td>${fix(o.ups_soc_pct, 1)} %</td><td>${o.ups_status.join(', ')}</td></tr>`).join('');
  for (const tr of document.querySelectorAll('#blocks tr.click')) tr.onclick = () => openBlock(+tr.dataset.block);
  const L = m.losses_kw, it = m.it;
  const flow = [
    ['GPUs, CPUs, switches (rack DC)', it.gpu_dc_kw], ['Power shelves (AC to 50 V DC)', L.shelves],
    ...(Math.abs(it.shelf_store_kw) > 1 ? [[`Shelf energy stores (${it.shelf_store_kw > 0 ? 'giving' : 'taking'})`, -it.shelf_store_kw]] : []),
    ['Network and storage racks', it.support_kw], ['Busways and cables', L.busways_cables],
    ['UPS (double conversion)', L.ups], ['Transformers', L.transformers], ['Cooling plant', m.mech_kw]];
  const tot = m.grid.kw + m.ups_battery_kw.frequency_response;
  $('#losses').innerHTML = `<tr><th>Where</th><th>kW</th><th>% of the site's draw</th></tr>` +
    flow.map(([k, v]) => `<tr><td>${k}</td><td>${kwf(v)}</td><td>${fix(100 * v / tot, 1)}</td></tr>`).join('') +
    `<tr><td><b>Total (grid import${m.ups_battery_kw.frequency_response > 1 ? ' + UPS battery' : ''})</b></td><td>${kwf(tot)}</td><td>100</td></tr>`;
}

// ── racks on the floor ───────────────────────────────────────────────────────

// what the table under the floor sums by: halls, then a hall's blocks (or rows), then a block's groups
function rollupLevel() {
  if (S.sel.block != null) return 'group';
  if (!S.sel.hall) return 'hall';
  return new Set(S.topo.racks.filter((r) => r.hall === S.sel.hall).map((r) => r.block)).size > 1 ? 'block' : 'row';
}
function rollupKeys() {
  const rs = S.topo.racks.filter((r) => (!S.sel.hall || r.hall === S.sel.hall) && (S.sel.block == null || r.block === S.sel.block));
  const lvl = rollupLevel();
  return new Set(rs.map((r) => ({ hall: r.hall, block: `B${r.block}`, row: `${r.hall}-${r.row}`, group: r.group })[lvl]));
}

function openBlock(b) { go({ tab: 'floor', hall: hallOfBlock(b), block: b, rack: null, gpu: null }); }

// Rack positions from the site file; where the file lumps racks (every entry at one point, or
// entries on top of each other) lay the entries out on a grid instead: a column per block.
function rackXY(rs) {
  const key = (r) => `${r.x_mm},${r.y_mm}`;
  if (new Set(rs.map(key)).size === rs.length) return { pos: new Map(rs.map((r) => [r.id, [r.x_mm, r.y_mm]])), w: 600, h: 1200, grid: false };
  const blocks = [...new Set(rs.map((r) => r.block))];
  const pos = new Map();
  for (const r of rs) {
    const col = blocks.indexOf(r.block), inBlock = rs.filter((x) => x.block === r.block);
    // one block: its entries side by side; several: a column per block
    pos.set(r.id, blocks.length === 1 ? [inBlock.indexOf(r) * 2400 + 1200, 1800] : [col * 2400 + 1200, inBlock.indexOf(r) * 2000 + 1800]);
  }
  return { pos, w: 1800, h: 1500, grid: true, blocks, one: blocks.length === 1 };
}

function L0(hs) {
  const n = S.topo.racks.filter((r) => hs.includes(r.hall) && (S.sel.block == null || r.block === S.sel.block)).length;
  return n ? '' : '<p class="note">No racks in this selection.</p>';
}

function renderFloor(f) {
  const hs = S.sel.hall ? [S.sel.hall] : halls();
  const inView = (r) => S.sel.block == null || r.block === S.sel.block;
  const live = Object.fromEntries((f.racks || []).map((r) => [r[0], r]));
  const host = $('#floor');
  const sig = `${hs.join()}|${S.sel.block}`;
  if (host.dataset.halls !== sig) {
    host.dataset.halls = sig;
    host.innerHTML = `<div class="halls${hs.length === 1 ? ' one' : ''}">${hs.map((h) => {
      const rs = S.topo.racks.filter((r) => r.hall === h && inView(r));
      if (!rs.length) return '';
      const L = rackXY(rs);
      const xs = rs.map((r) => L.pos.get(r.id)[0]), ys = rs.map((r) => L.pos.get(r.id)[1]);
      const x0 = Math.min(...xs) - 1200, y0 = Math.min(...ys) - 1600, w = Math.max(...xs) - x0 + 1200, hh = Math.max(...ys) - y0 + 1600;
      const fs = L.one ? 300 : Math.max(260, Math.min(700, w / 40));
      const labels = L.grid && !L.one ? L.blocks.map((b, i) => `<text class="blk" data-block="${b}" x="${i * 2400 + 1200}" y="${y0 + fs * 1.4}" text-anchor="middle" font-size="${fs}">B${b}</text>`).join('') : '';
      const big = L.grid || rs.length <= 60;
      return `<div class="hall"><h4><a class="lnk" data-hall="${h}">${hallName(h)}</a> <span class="note" data-sum="${h}"></span></h4>
        <svg viewBox="${x0} ${y0} ${w} ${hh}">${labels}${rs.map((r) => { const [x, y] = L.pos.get(r.id); return `<g class="rkg"><rect class="rk" data-rack="${r.id}" x="${x - L.w / 2}" y="${y - L.h / 2}" width="${L.w}" height="${L.h}"><title>${r.id}</title></rect>${big && (r.count || 1) > 1 ? `<text x="${x}" y="${y + fs * 0.35}" text-anchor="middle" font-size="${fs * 0.8}">×${r.count}</text>` : ''}</g>`; }).join('')}</svg></div>`;
    }).join('')}</div>${L0(hs)}`;
    for (const r of host.querySelectorAll('rect.rk')) r.onclick = () => go({ tab: 'rack', rack: r.dataset.rack, gpu: null });
    for (const a of host.querySelectorAll('a[data-hall]')) a.onclick = () => go({ hall: a.dataset.hall === S.sel.hall && S.sel.block == null ? null : a.dataset.hall, block: null });
    for (const t of host.querySelectorAll('text.blk')) t.onclick = () => openBlock(+t.dataset.block);
  }
  for (const r of host.querySelectorAll('rect.rk')) {
    const v = live[r.dataset.rack];
    if (!v) continue;
    r.style.fill = heat(v[3]);
    r.classList.toggle('failed', v[5] === 'failed');
    r.classList.toggle('sel', r.dataset.rack === S.sel.rack);
    r.firstChild.textContent = `${v[0]}: ${fix(v[1], 1)} kW DC, ${fix(v[3], 0)} % · lowest feed ${fix(v[4], 1)} V · ${v[5]}`;
  }
  const ru = f.rollup || {};
  for (const s of host.querySelectorAll('[data-sum]')) {
    const o = ru[s.dataset.sum];
    if (o) s.textContent = `${kwf(o.dc_kw)} · ${fix(o.load_pct, 0)} % · ${fix(o.gpus, 0)} GPUs`;
  }
  const keys = rollupKeys();
  $('#rollup').innerHTML = `<tr><th>${({ hall: 'Hall', block: 'Block', row: 'Row', group: 'Rack group' })[rollupLevel()]}</th><th>Racks</th><th>GPUs</th><th>DC kW</th><th>AC kW</th><th>% of max</th><th>Lowest feed V</th><th>Amps at ${fix(Object.values(ru)[0]?.lv_v ?? 400, 0)} V</th></tr>` +
    Object.entries(ru).filter(([k]) => keys.has(k)).map(([k, o]) =>
      `<tr><td>${k}</td><td>${o.racks}</td><td>${fix(o.gpus, 0)}</td><td>${fix(o.dc_kw, 0)}</td><td>${fix(o.ac_kw, 0)}</td><td>${fix(o.load_pct, 1)}</td><td>${fix(o.min_feed_v, 1)}</td><td>${fix(o.amps, 0)}</td></tr>`).join('');
}

// ── one rack ─────────────────────────────────────────────────────────────────

function renderRack(d) {
  const host = $('#rack');
  if (!d) { host.innerHTML = '<p class="note">Choose a rack on the Racks tab.</p>'; return; }
  const g = S.sel.gpu != null ? d.gpus[S.sel.gpu] : null;
  const failed = d.gpus.find((x) => x.state === 'failed');
  host.innerHTML = `
    <h2>Rack ${d.id} <a class="lnk" data-model="${d.id}/shelves">power shelf model ›</a> <span class="pill ${failed ? 'alarm' : 'ok'}">${failed ? 'job halted: a GPU here failed' : d.phase}</span></h2>
    <p class="note">${kwf(d.dc_kw)} on the 50 V busbar (${fix(d.busbar_a, 0)} A) from ${kwf(d.ac_kw)} AC; the shelves lose ${kwf(d.loss_kw)}${Math.abs(d.store_kw || 0) > 0.05 ? `, and their capacitor stores are ${d.store_kw > 0 ? 'giving' : 'taking'} ${kwf(Math.abs(d.store_kw))}` : ''}.</p>
    <h2>72 GPUs, live</h2>
    <p class="note">18 compute trays (columns) of 4 GPUs. Each tile is one GPU's board power in kW; colour is % of 1.4 kW. Click a GPU.</p>
    <div class="gpus">${Array.from({ length: 4 }, (_, row) => Array.from({ length: 18 }, (_, t) => {
      const x = d.gpus[t * 4 + row];
      return `<div class="gpu${x.state === 'failed' ? ' failed' : ''}${S.sel.gpu === x.index ? ' sel' : ''}" data-gpu="${x.index}" style="background:${heat(x.load_pct)}" title="${x.id}: ${fix(x.kw * 1000, 0)} W, ${fix(x.v, 2)} V, ${fix(x.a, 1)} A">${fix(x.kw, 2)}</div>`;
    }).join('')).join('')}</div>
    ${g ? `<div class="tbl"><table><tr><th>GPU ${g.id}</th><th>Board power</th><th>Input voltage</th><th>Current</th><th>% of 1.4 kW</th><th>State</th></tr>
      <tr><td>tray ${g.tray}, position ${g.index % 4}</td><td>${fix(g.kw * 1000, 0)} W</td><td>${fix(g.v, 3)} V DC</td><td>${fix(g.a, 1)} A</td><td>${fix(g.load_pct, 0)}</td><td>${g.state}</td></tr></table></div>` : ''}
    <div class="cols">
      <div><h2>AC feeds (8 × 63 A, two from each busway)</h2><div class="tbl"><table>
        <tr><th>Feed</th><th>Busway</th><th>V</th><th>A</th><th>kW</th><th>% of 63 A</th></tr>
        ${d.feeds.map((f) => `<tr class="click" data-model="${f.busway_node}"><td>${f.id.split('-').pop()}</td><td>${f.busway} · <a class="lnk">${f.busway_node}</a></td><td>${fix(f.v, 1)}</td><td>${fix(f.a, 1)}</td><td>${fix(f.kw, 1)}</td><td>${fix(f.load_pct, 0)}</td></tr>`).join('')}
      </table></div></div>
      <div><h2>Power shelves (6 × 5.5 kW PSUs each) · click for the model</h2><div class="tbl"><table>
        <tr><th>Shelf</th><th>AC in kW</th><th>DC out kW</th><th>Efficiency</th><th>% of 33 kW</th><th>Out A at 50 V</th><th>Store</th></tr>
        ${d.shelves.map((s) => `<tr class="click" data-model="${d.id}/shelves"><td><a class="lnk">${s.id.split('-').pop()}</a></td><td>${fix(s.in_kw, 2)}</td><td>${fix(s.out_kw, 2)}</td><td>${fix(s.eff_pct, 2)} %</td><td>${fix(s.load_pct, 0)}</td><td>${fix(s.out_a, 0)}</td><td>${s.store_pct == null ? '–' : fix(s.store_pct, 0) + ' %'}</td></tr>`).join('')}
      </table></div></div>
    </div>
    <h2>Trays</h2><div class="tbl"><table><tr><th>Tray</th><th>Kind</th><th>kW</th><th>V</th><th>A</th><th>GPUs kW</th><th>CPUs kW</th></tr>
      ${d.trays.map((t) => `<tr><td>${t.id.split('-').pop()}</td><td>${t.kind}</td><td>${fix(t.kw, 2)}</td><td>${fix(t.v, 3)}</td><td>${fix(t.a, 0)}</td><td>${t.gpu_kw == null ? '' : fix(t.gpu_kw, 2)}</td><td>${t.cpu_kw == null ? '' : fix(t.cpu_kw, 2)}</td></tr>`).join('')}
    </table></div>
    <h2>Fed from</h2>
    <p class="note">Every asset upstream of this rack, through all its lineups. Click one for its electrical model.</p>
    <p>${d.upstream.map((u) => `<a class="lnk" data-model="${u}">${u}</a>`).join(' · ')}</p>
    <p class="note">${d.basis}</p>`;
  for (const x of host.querySelectorAll('.gpu')) x.onclick = () => go({ gpu: +x.dataset.gpu });
  for (const a of host.querySelectorAll('[data-model]')) a.onclick = () => openModel(a.dataset.model);
}

// ── SLD with live values ─────────────────────────────────────────────────────
// SVG sheets come from IndustroML's drawing generator (--svg), copied into viewer/drawings/.

const SLD_DIR = 'drawings/rd110_40mw';

async function loadSldIndex() {
  const dir = S.topo?.view && 'sld_dir' in S.topo.view ? S.topo.view.sld_dir : SLD_DIR;
  S.sldDir = dir;
  try {
    if (!dir) throw new Error();
    const r = await fetch(`${dir}/index.json`);
    if (!r.ok) throw new Error();
    S.svgIndex = await r.json();
  } catch {
    S.svgIndex = null;
  }
  const sel = $('#sheet');
  if (!S.svgIndex) {
    const tb = document.querySelector('#tabs button[data-tab=sld]');
    if (tb && !dir) tb.hidden = true;
    sel.closest('label').hidden = true;
    $('#sld-note').textContent = dir ? 'Drawings not built: run power-sim/tools/build_live_drawings.sh'
      : 'No single-line drawings for this site: use the layout, or All assets, for live values.';
    return;
  }
  sel.innerHTML = S.svgIndex.sheets.map((s) => `<option value="${s.file}">${s.number}. ${s.title}</option>`).join('');
  sel.onchange = () => { openSheet(sel.value); connect(); };
  S.sheetsFor = S.svgIndex.asset_sheets || {};
  S.sheet = S.sheet || S.svgIndex.sheets[0].file;
}

function sheetOf(file) { return S.svgIndex?.sheets.find((s) => s.file === file); }
function sheetTitle(file) { return sheetOf(file)?.title; }

// A two-line label in the 8 x 3.6 mm box the drawing generator kept clear, on the side it chose.
const LW = 8, LH = 3.6;
function labelBox(x, y, side) {
  if (side === 'left') return [x - LW, y - LH / 2];
  if (side === 'below') return [x - LW / 2, y];
  if (side === 'above') return [x, y - LH];
  if (side === 'mid') return [x - LW / 2, y - LH / 2];
  return [x, y - LH / 2];
}

async function openSheet(file) {
  if (!S.svgIndex || !file) return;
  const host = $('#sld');
  if (host.dataset.file === file) return highlight();
  S.sheet = file;
  $('#sheet').value = file;
  host.dataset.file = file;
  host.innerHTML = await (await fetch(`${S.sldDir}/${file}`)).text();
  const svg = host.querySelector('svg');
  svg.removeAttribute('width'); svg.removeAttribute('height');
  S.labels = {};
  const layer = document.createElementNS('http://www.w3.org/2000/svg', 'g');
  layer.setAttribute('class', 'live-layer');
  svg.append(layer);
  for (const g of svg.querySelectorAll('g.asset[data-anchor]')) {
    const [ax, ay] = g.dataset.anchor.split(',').map(Number);
    const [x, y] = labelBox(ax, ay, g.dataset.label);
    const t = document.createElementNS('http://www.w3.org/2000/svg', 'g');
    t.setAttribute('class', 'live-label');
    t.innerHTML = `<rect x="${x}" y="${y}" width="${LW}" height="${LH}" rx=".4"/><text x="${x + 0.3}" y="${y + 1.5}" font-size="1.12"></text><text x="${x + 0.3}" y="${y + 3.15}" font-size="1.12"></text>`;
    layer.append(t);
    S.labels[g.dataset.asset] = { g, t };
    g.onclick = (e) => { e.stopPropagation(); selectAsset(g.dataset.asset); };
  }
  fitDrawing(svg);
  panzoom(svg);
  svg.addEventListener('click', (e) => { if (!e.target.closest('g.asset')) { S.sel.asset = null; highlight(); } });
  for (const g of svg.querySelectorAll('g.asset:not([data-anchor])')) g.onclick = (e) => { e.stopPropagation(); selectAsset(g.dataset.asset); };
  $('#sld-note').textContent = `${sheetTitle(file)}: live values from the running site. Colour is loading against the asset's rating.`;
  highlight();
}

function paintSld(assets) {
  for (const [id, { g, t }] of Object.entries(S.labels || {})) {
    const v = assets[id];
    if (!v) continue;
    const [p, , vv, a, pct, , st, soc] = v;
    const [l1, l2] = t.querySelectorAll('text');
    l1.textContent = `${kwf(p)} ${amps(a)}`;
    l2.textContent = st && st !== 'online' ? st.toUpperCase()
      : `${kv(vv)}${soc != null ? ` ${fix(soc, 0)}%SoC` : pct != null ? ` ${fix(pct, 0)}%` : ''}`;
    t.querySelector('rect').style.fill = st === 'out of service' || st === 'standby' ? 'rgba(225,225,225,.92)' : '';
    t.querySelector('rect').style.stroke = heat(pct);
    t.querySelector('rect').style.strokeWidth = pct != null && pct > 80 ? '.5' : '.2';
  }
}

function selectAsset(id) {
  S.sel.asset = id;
  highlight();
  const n = S.topo.nodes.find((x) => x.id === id);
  const racks = S.topo.racks.filter((r) => r.feeds.some((f) => f.node === id));
  const v = S.frame?.assets?.[id];
  const others = (S.sheetsFor[id] || []).filter((f) => f !== S.sheet);
  $('#sld-note').innerHTML = `<b>${id}</b> ${n?.name || ''}${v ? ` · ${kwf(v[0])}, ${amps(v[3])}, ${kv(v[2])}` : ''}` +
    (others.length ? ` · also on ${others.map((f) => `<a class="lnk" data-sheet="${f}">sheet ${sheetOf(f).number}</a>`).join(', ')}` : '') +
    ` · <a class="lnk" data-model="${id}">electrical model</a>` +
    (racks.length ? ` · feeds ${racks.length} racks: ${racks.slice(0, 6).map((r) => `<a class="lnk" data-rack="${r.id}">${r.id}</a>`).join(' ')}${racks.length > 6 ? ' …' : ''}` : '');
  for (const a of document.querySelectorAll('#sld-note [data-model]')) a.onclick = () => openModel(a.dataset.model);
  for (const a of document.querySelectorAll('#sld-note [data-rack]')) a.onclick = () => go({ tab: 'rack', rack: a.dataset.rack, gpu: null });
  for (const a of document.querySelectorAll('#sld-note [data-sheet]')) a.onclick = () => { openSheet(a.dataset.sheet); connect(); setTimeout(() => selectAsset(id), 300); };
}

// The selected asset, everything that feeds it and everything it feeds, with the cables between them.
function trace(id) {
  if (!S.up) {
    S.up = {}; S.down = {};
    for (const n of S.topo.nodes) for (const src of n.sources) {
      (S.up[n.id] ||= []).push(src.id);
      (S.down[src.id] ||= []).push(n.id);
    }
  }
  const seen = new Set([id]);
  for (const [map] of [[S.up], [S.down]]) {
    const stack = [id];
    while (stack.length) for (const k of map[stack.pop()] || []) if (!seen.has(k)) { seen.add(k); stack.push(k); }
  }
  return seen;
}

function highlight() {
  const svg = $('#sld svg');
  if (!svg) return;
  for (const g of svg.querySelectorAll('g.hl')) g.classList.remove('hl');
  const id = S.sel.asset;
  if (!id) return;
  const set = trace(id);
  for (const g of svg.querySelectorAll('g.asset')) if (set.has(g.dataset.asset)) g.classList.add('hl');
  for (const g of svg.querySelectorAll('g.conn')) if (set.has(g.dataset.from) && set.has(g.dataset.to)) g.classList.add('hl');
  S.labels?.[id]?.g.classList.add('hl', 'sel');
}

function showOnSld(id) {
  const sheets = S.sheetsFor[id];
  S.sel.asset = id;
  if (sheets?.length) S.sheet = sheets[0];
  go({ tab: 'sld' });
  setTimeout(() => selectAsset(id), 300);
}

// Open on the drawn equipment rather than the whole sheet; double-click shows the sheet.
function fitDrawing(svg) {
  let x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity;
  for (const g of svg.querySelectorAll('g.asset, g.conn, g.live-label')) {
    const b = g.getBBox();
    if (!b.width && !b.height) continue;
    x0 = Math.min(x0, b.x); y0 = Math.min(y0, b.y); x1 = Math.max(x1, b.x + b.width); y1 = Math.max(y1, b.y + b.height);
  }
  if (!Number.isFinite(x0)) return;
  const vb = svg.viewBox.baseVal, pad = 6;
  svg.dataset.sheet = [vb.x, vb.y, vb.width, vb.height].join(' ');
  svg.setAttribute('viewBox', `${x0 - pad} ${y0 - pad} ${x1 - x0 + 2 * pad} ${y1 - y0 + 2 * pad}`);
  const host = svg.parentElement, aspect = (y1 - y0 + 2 * pad) / (x1 - x0 + 2 * pad);
  host.style.height = `${Math.max(320, Math.min(innerHeight * 0.75, host.clientWidth * aspect))}px`;
}

function panzoom(svg) {
  const vb = svg.viewBox.baseVal;
  const home = (svg.dataset.sheet || '').split(' ').map(Number);
  let drag = null;
  svg.addEventListener('wheel', (e) => {
    e.preventDefault();
    const k = e.deltaY > 0 ? 1.15 : 1 / 1.15;
    const r = svg.getBoundingClientRect();
    const mx = vb.x + (e.clientX - r.left) / r.width * vb.width, my = vb.y + (e.clientY - r.top) / r.height * vb.height;
    vb.x = mx - (mx - vb.x) * k; vb.y = my - (my - vb.y) * k; vb.width *= k; vb.height *= k;
  }, { passive: false });
  svg.addEventListener('pointerdown', (e) => { drag = [e.clientX, e.clientY, vb.x, vb.y]; svg.setPointerCapture(e.pointerId); });
  svg.addEventListener('pointermove', (e) => {
    if (!drag) return;
    const r = svg.getBoundingClientRect();
    vb.x = drag[2] - (e.clientX - drag[0]) / r.width * vb.width;
    vb.y = drag[3] - (e.clientY - drag[1]) / r.height * vb.height;
  });
  svg.addEventListener('pointerup', () => { drag = null; });
  svg.addEventListener('dblclick', () => { if (home.length === 4) [vb.x, vb.y, vb.width, vb.height] = home; });
}

// ── every asset ──────────────────────────────────────────────────────────────

function renderAssets(assets) {
  const q = $('#filter').value.toLowerCase();
  const rows = S.topo.nodes.filter((n) => !q || n.id.toLowerCase().includes(q) || n.kind.includes(q) || (n.name || '').toLowerCase().includes(q)).slice(0, 400);
  $('#assets').innerHTML = `<tr><th>Asset</th><th>Kind</th><th>kW</th><th>kvar</th><th>V</th><th>A</th><th>% rating</th><th>Loss kW</th><th>State</th></tr>` +
    rows.map((n) => { const v = assets[n.id] || []; return `<tr class="click" data-asset="${n.id}"><td>${n.id}</td><td>${n.kind}</td><td>${fix(v[0], 1)}</td><td>${fix(v[1], 1)}</td><td>${fix(v[2], 1)}</td><td>${fix(v[3], 1)}</td><td style="color:${heat(v[4])}">${fix(v[4], 0)}</td><td>${fix(v[5], 2)}</td><td>${v[6] || ''}</td></tr>`; }).join('');
  for (const tr of document.querySelectorAll('#assets tr.click')) tr.onclick = () => openModel(tr.dataset.asset);
}

// ── start ────────────────────────────────────────────────────────────────────

function fromHash() {
  const h = new URLSearchParams(location.hash.slice(1));
  const sel = {};
  for (const k of ['hall', 'rack', 'asset', 'at']) sel[k] = h.get(k) || null;
  sel.block = h.get('block') ? +h.get('block') : null;
  sel.gpu = h.get('gpu') ? +h.get('gpu') : null;
  return { tab: h.get('tab') || 'site', ...sel };
}

window.addEventListener('hashchange', () => {
  const want = fromHash();
  if (['tab', 'rack', 'gpu', 'hall', 'at', 'asset', 'block'].some((k) => (k === 'tab' ? S.tab : S.sel[k]) !== want[k])) go(want);
});

(async function init() {
  S.topo = await get('/topology');
  applyView(S.topo.view || {});
  S.ov = siteOverview($('#overview'), S.topo, { onAsset: openModel, onBlock: openBlock });
  renderSizes([]);
  wireControls();
  await loadSldIndex();
  const hist = await get('/history');
  S.hist = hist.rows.map((r) => [r[0], r[1], r[2], r[3], r[4], r[5], r[6]]);
  go(fromHash());
})();
