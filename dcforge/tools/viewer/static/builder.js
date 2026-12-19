/* Builder page: pick architecture -> GPU platform -> server -> count + hall options, run stream A's
   refarch core (Python) in Pyodide against catalogue.json, then show the result with RA.mount. */
(function () {
'use strict';
const PYODIDE = 'https://cdn.jsdelivr.net/pyodide/v0.27.7/full/';
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]));
const fmt = (v, d = 1) => v == null ? '—' : (+v).toLocaleString('en-AU', {maximumFractionDigits: d});
const $ = s => document.querySelector(s);
const log = (m, cls) => { const l = $('#log'); l.innerHTML += `<div class="${cls || ''}">${esc(m)}</div>`; l.scrollTop = 1e9; };
let CAT = null, CATTXT = null, MODELS = {}, ONTO = null, py = null;
const R = {mgmt: {deploy: 'bare-metal', hypervisor: 'proxmox-ve', sizing: 'recommended', ha: true}, storage: {system: '', tb_per_gpu: '', read: '', write: '', tier: 'standard'}, power: {trains: 2, topology: '2N', rack_feed: 'dual', train_rating_kw: null}, arch: null, platform: null, node: null, nodes: null, sus: null, override: false, rack_kw: null, pack_basis: 'distribution',
  hall: {containment: 'hac', racks_per_row: null, max_row_length_m: null, cold_aisle_mm: 1200, hot_aisle_mm: 1200}, best_row: false};

try { const t = localStorage.getItem('ra-theme'); if (t) document.documentElement.dataset.theme = t; } catch (e) {}
document.addEventListener('click', ev => {
  const t = ev.target.closest('[data-act=theme]'); if (!t || !$('#builder').contains(t)) return;
  const cur = document.documentElement.dataset.theme || (matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light');
  document.documentElement.dataset.theme = cur === 'dark' ? 'light' : 'dark';
  try { localStorage.setItem('ra-theme', document.documentElement.dataset.theme); } catch (e) {}
});

async function init() {
  try {
    const [c, m, o] = await Promise.all([fetch('catalogue.json'), fetch('models.json').catch(() => null), fetch('ontology.json').catch(() => null)]);
    if (!c.ok) throw new Error('catalogue.json missing (run tools/build_db.py, then tools/viewer/build.py --builder)');
    CATTXT = await c.text(); CAT = JSON.parse(CATTXT);
    if (m && m.ok) MODELS = await m.json();
    if (o && o.ok) ONTO = await o.json();
  } catch (e) {
    $('#steps').innerHTML = `<div class="empty err">${esc(e.message)}<br>Open this page over http (share), not file://.</div>`; return;
  }
  await loadConfigFromHash();
  if (location.hash.startsWith('#req=')) {
    try { const req = JSON.parse(decodeURIComponent(escape(atob(decodeURIComponent(location.hash.slice(5))))));
      log(`request from a viewer: ${req.arch} with ${(req.overrides || []).length} overrides`); setTimeout(() => run(req), 0); } catch (e) { log('could not read the request in the link: ' + e.message, 'err'); }
  }
  $('#cat-meta').textContent = `catalogue ${CAT.built || ''} · ${Object.keys(CAT.equipment).length} items · ${Object.keys(CAT.architectures).length} architectures`;
  draw();
}

const compat = () => (CAT.compatibility || []).filter(r => r.arch === R.arch);
const statusOf = s => s === 'compatible' ? ['ok', '✓ fits'] : s === 'compatible-with-notes' ? ['warn', '! fits, notes'] : s === 'unknown' ? ['unk', '? unknown'] : ['unk', '✕'];

function draw() {
  const A = CAT.architectures, a = R.arch && A[R.arch];
  const archs = Object.values(A).sort((x, y) => (x.title || x.id).localeCompare(y.title || y.id));
  let h = step(1, 'Architecture', a ? a.title : '', `<div class="opts">${archs.map(x => {
    const n = (CAT.compatibility || []).filter(r => r.arch === x.id && r.status !== 'incompatible').length;
    return `<button class="opt ${R.arch === x.id ? 'on' : ''}" data-arch="${esc(x.id)}"><span class="t">${esc(x.title || x.id)}</span><span class="s">${esc(x.publisher || '')} ${esc(x.version || '')}</span><span class="m"><span>SU ${esc(x.su?.nodes ?? '?')} nodes</span><span>${n} servers fit</span>${x.workload ? [].concat(typeof x.workload === 'object' && !Array.isArray(x.workload) ? (x.workload.classes || []) : x.workload).map(w => `<span class="chip">${esc(w)}</span>`).join('') : ''}</span></button>`;
  }).join('')}</div>`);
  if (a) {
    const rows = compat().filter(r => r.status !== 'incompatible');
    const plats = {}; rows.forEach(r => { const k = r.platform || r.gpu; (plats[k] = plats[k] || {gpu: r.gpu, n: 0, ok: 0}).n++; if (r.status === 'compatible') plats[k].ok++; });
    h += step(2, 'GPU platform', R.platform || '', `<div class="opts">${Object.entries(plats).map(([k, v]) => `<button class="opt ${R.platform === k ? 'on' : ''}" data-plat="${esc(k)}"><span class="t">${esc(v.gpu || k)}</span><span class="s mono">${esc(k)}</span><span class="m"><span>${v.n} servers</span><span>${v.ok} fully compatible</span></span></button>`).join('') || '<div class="note">No compatible servers in the catalogue.</div>'}</div>`);
  }
  if (a && R.platform) {
    const rows = compat().filter(r => (r.platform || r.gpu) === R.platform && r.status !== 'incompatible')
      .sort((x, y) => ['compatible', 'compatible-with-notes', 'unknown'].indexOf(x.status) - ['compatible', 'compatible-with-notes', 'unknown'].indexOf(y.status));
    h += step(3, 'Server', R.node ? (CAT.equipment[R.node]?.model || R.node) : '', `<div class="opts">${rows.map(r => {
      const e = CAT.equipment[r.equipment] || {}; const [c, l] = statusOf(r.status);
      return `<button class="opt ${R.node === r.equipment ? 'on' : ''}" data-node="${esc(r.equipment)}" title="${esc((r.reasons || []).join('\n'))}"><span class="stat ${c}">${l}</span><span class="t">${esc(e.vendor || '')} ${esc(e.model || r.equipment)}</span>
        <span class="m"><span>${esc(r.cooling || e.cooling_variant || '')}</span><span>${e.ru ? e.ru + 'U' : esc(r.rack_standard || '')}</span><span>${r.nameplate_kw != null ? fmt(r.nameplate_kw) + ' kW' : 'kW n/p'}</span>${a.node?.default_equipment === r.equipment ? '<span>RA default</span>' : ''}</span>
        <span class="s">${esc((r.reasons || []).filter(x => !/matches|meet/.test(x)).join('; ') || (r.reasons || [])[0] || '')}</span></button>`;
    }).join('')}</div>`);
  }
  if (a && R.node) {
    const su = a.su?.nodes || 1;
    const D = suDef(a), pts = new Set(D.table_points || []);
    if (R.sus == null) R.sus = D.table_points && D.table_points.length ? D.table_points[Math.min(1, D.table_points.length - 1)] : D.min;
    if (!R.override) R.nodes = R.sus * D.su_nodes;
    const counts = []; for (let n = D.min; n <= D.max; n += D.step || 1) counts.push(n);
    const ro = readout(a, D);
    h += step(4, 'Scalable units and hall', `${R.override ? R.nodes + ' nodes' : R.sus + ' SU'}`, `
      <div style="display:flex;gap:16px;flex-wrap:wrap;align-items:flex-end;margin-bottom:14px">
        <div><div class="note" style="margin-bottom:4px">SU = ${D.su_nodes} ${esc(D.unit || 'nodes')} · ${fmt(D.su_gpus, 0)} GPUs · allowed ${D.min}-${D.max}${D.step > 1 ? ' step ' + D.step : ''} · ★ = published scaling-table point</div>
          <div class="sus">${counts.map(n => `<button data-sus="${n}" class="${!R.override && R.sus === n ? 'on' : ''}${pts.has(n) ? ' pt' : ''}">${n}${pts.has(n) ? '★' : ''}</button>`).join('')}</div></div>
        <div class="readout">${[['Nodes', ro.nodes], ['GPUs', ro.gpus], ['Compute racks', ro.racks], ['IT kW (nodes)', ro.kw]].map(([k, v]) => `<div><div class="k">${k}</div><div class="v">${v}</div></div>`).join('')}</div></div>
      ${ro.partial ? `<div class="note" style="color:var(--warn);margin-bottom:8px">${esc(ro.partial)}</div>` : ''}
      <div class="note" style="margin-bottom:12px">${esc(D.max_basis || '')} ${esc(D.partial_rule || '')}</div>
      <div class="form">
      <label>Nodes override<span style="display:flex;gap:6px;align-items:center"><input type="checkbox" data-ovr="1" ${R.override ? 'checked' : ''} style="height:auto"><input type="number" min="1" step="1" data-f="nodes" value="${R.nodes}" ${R.override ? '' : 'disabled'} style="flex:1"></span><span class="hint">for a partial last SU</span></label>
      <label>Compute rack limit kW<input type="number" min="5" step="1" data-f="rack_kw" value="${R.rack_kw ?? ''}" placeholder="architecture default"><span class="hint">sets nodes per rack</span></label>
      <label>Pack against<select data-f="pack_basis">${['distribution', 'design', 'nameplate'].map(x => `<option ${R.pack_basis === x ? 'selected' : ''}>${x}</option>`).join('')}</select></label>
      <label>Containment<span class="seg">${[['hac', 'Hot aisle'], ['cac', 'Cold aisle'], ['open', 'Open']].map(([k, n]) => `<button data-cont="${k}" class="${R.hall.containment === k ? 'on' : ''}">${n}</button>`).join('')}</span></label>
      <label>Racks per row<input type="number" min="2" max="40" data-h="racks_per_row" value="${R.hall.racks_per_row ?? ''}" placeholder="auto (≤16)"></label>
      <label>Max row length (m)<input type="number" min="1" step="0.1" data-h="max_row_length_m" value="${R.hall.max_row_length_m ?? ''}" placeholder="no limit"><span class="hint">racks + in-row CDUs; the stricter of this and racks per row wins</span></label>
      <label>Pick best row length<span style="display:flex;gap:6px;align-items:center;height:34px"><input type="checkbox" data-best="1" ${R.best_row ? 'checked' : ''} style="height:auto"> try 8-16 racks per row</span><span class="hint">runs the generator once per row length (slower); keeps the lowest cable metres within the limit</span></label>
      <label>Cold aisle mm<input type="number" min="900" step="100" data-h="cold_aisle_mm" value="${R.hall.cold_aisle_mm}"></label>
      <label>Hot aisle mm<input type="number" min="900" step="100" data-h="hot_aisle_mm" value="${R.hall.hot_aisle_mm}"></label>
      <label>Power trains<select data-p="trains">${[2, 3, 4, 6].map(n => `<option ${+R.power.trains === n ? 'selected' : ''}>${n}</option>`).join('')}</select><span class="hint">A, B, C… one busway per train per row</span></label>
      <label>Topology<select data-p="topology">${['2N', 'N+1', 'distributed-redundant', 'block-redundant', 'catcher'].map(x => `<option ${R.power.topology === x ? 'selected' : ''}>${x}</option>`).join('')}</select></label>
      <label>Rack feed<select data-p="rack_feed">${[['dual', 'dual (rotating pairs)'], ['from-trains', 'every train']].map(([k, n]) => `<option value="${k}" ${R.power.rack_feed === k ? 'selected' : ''}>${n}</option>`).join('')}</select></label>
      <label>Train rating kW<input type="number" min="0" step="50" data-p="train_rating_kw" value="${R.power.train_rating_kw ?? ''}" placeholder="—"></label>
      </div><h3 class="note" style="margin:16px 0 8px;text-transform:uppercase;letter-spacing:.08em;font-size:11px">Management plane</h3><div class="form">
      <label>Deploy<select data-m="deploy">${[['bare-metal', 'bare metal'], ['virtualised', 'virtualised']].map(([k, n]) => `<option value="${k}" ${R.mgmt.deploy === k ? 'selected' : ''}>${n}</option>`).join('')}</select></label>
      ${R.mgmt.deploy === 'virtualised' ? `<label>Hypervisor<select data-m="hypervisor">${((CAT.software || {}).virtualisation || {}).hypervisors ? CAT.software.virtualisation.hypervisors.map(h => `<option value="${esc(h.id)}" ${R.mgmt.hypervisor === h.id ? 'selected' : ''}>${esc(h.name || h.id)}</option>`).join('') : ''}</select></label>` : ''}
      <label>Sizing level<select data-m="sizing">${['recommended', 'minimum'].map(x => `<option ${R.mgmt.sizing === x ? 'selected' : ''}>${x}</option>`).join('')}</select><span class="hint">recommended falls back to RA spec, formula, minimum (stated)</span></label>
      <label>High availability<span style="display:flex;gap:6px;align-items:center;height:34px"><input type="checkbox" data-m="ha" ${R.mgmt.ha ? 'checked' : ''} style="height:auto"> HA instance counts</span></label>
      </div><h3 class="note" style="margin:16px 0 8px;text-transform:uppercase;letter-spacing:.08em;font-size:11px">Storage</h3><div class="form">
      <label>System<select data-s="system"><option value="">default</option><option value="none" ${R.storage.system === 'none' ? 'selected' : ''}>no storage</option>${Object.keys(((CAT.storage_sizing || {}).systems) || {}).map(k => `<option value="${esc(k)}" ${R.storage.system === k ? 'selected' : ''}>${esc(k)}</option>`).join('')}</select></label>
      <label>Usable TB per GPU<input type="number" min="0" step="0.1" data-s="tb_per_gpu" value="${R.storage.tb_per_gpu}" placeholder="not set"><span class="hint" style="${R.storage.tb_per_gpu ? '' : 'color:var(--warn)'}">${R.storage.tb_per_gpu ? 'capacity sized from this' : 'no public per-GPU capacity: sized on throughput and vendor minimum only'}</span></label>
      <label>Tier<select data-s="tier">${['standard', 'enhanced'].map(x => `<option ${R.storage.tier === x ? 'selected' : ''}>${x}</option>`).join('')}</select><span class="hint">SuperPOD per-GPU throughput tier</span></label>
      <label>Read GB/s per GPU<input type="number" min="0" step="0.01" data-s="read" value="${R.storage.read}" placeholder="tier default"></label>
      <label>Write GB/s per GPU<input type="number" min="0" step="0.01" data-s="write" value="${R.storage.write}" placeholder="tier default"></label>
      </div><h3 class="note" style="margin:16px 0 8px;text-transform:uppercase;letter-spacing:.08em;font-size:11px">Floor</h3><div class="form">
      <label>Floor rating kg/m²<input type="number" min="0" step="50" data-h="floor_kg_m2" value="${R.hall.floor_kg_m2 ?? ''}" placeholder="report only"><span class="hint">checks racks and bays against it (floor: checks)</span></label>
      <label>Floor point load kg<input type="number" min="0" step="50" data-h="floor_point_kg" value="${R.hall.floor_point_kg ?? ''}" placeholder="—"></label>
      <label>Floor kind<select data-h="floor_kind">${['', 'slab', 'raised'].map(x => `<option ${R.hall.floor_kind === x ? 'selected' : ''} value="${x}">${x || '—'}</option>`).join('')}</select></label></div>`);
  }
  $('#steps').innerHTML = h;
  const req = request();
  $('#req').innerHTML = Object.entries({Architecture: a?.title, Platform: R.platform, Server: R.node && (CAT.equipment[R.node]?.model || R.node), SU: R.override ? `${(R.nodes / suDef(a).su_nodes).toFixed(2)} (override)` : R.sus, Nodes: R.nodes, 'Rack limit': R.rack_kw ? R.rack_kw + ' kW' : 'default', Containment: R.hall.containment.toUpperCase(), Power: `${R.power.trains} trains · ${R.power.topology}`, Mgmt: `${R.mgmt.deploy}${R.mgmt.deploy === 'virtualised' ? ' · ' + R.mgmt.hypervisor : ''} · ${R.mgmt.sizing}`, Storage: R.storage.system === 'none' ? 'none' : `${R.storage.system || 'default'} · ${R.storage.tb_per_gpu ? R.storage.tb_per_gpu + ' TB/GPU' : 'capacity not set'}`, Floor: R.hall.floor_kg_m2 ? R.hall.floor_kg_m2 + ' kg/m²' : 'report only', Rows: `${R.hall.racks_per_row ? R.hall.racks_per_row + ' racks' : 'auto'}${R.hall.max_row_length_m ? ' · ≤ ' + R.hall.max_row_length_m + ' m' : ''}${R.best_row ? ' · best of 8-16' : ''}`})
    .map(([k, v]) => `<div>${k}</div><div>${esc(v ?? '—')}</div>`).join('');
  $('#go').disabled = !(R.arch && R.node && R.nodes > 0);
  $('#go').dataset.req = JSON.stringify(req);
  drawCfg();
}

/* ---------- saved configs (configs.js; WORKFLOWS.md section 3) ---------- */
const CFG = {id: null, server_id: null, store: null, title: '', acct: null};
const API = location.protocol.startsWith('http') ? '' : null;
async function whoami() {
  if (CFG.acct !== null || API === null) return CFG.acct;
  try { const r = await fetch('/api/whoami', {credentials: 'include'}); const j = r.ok ? await r.json() : null; CFG.acct = j && j.signed_in ? j.user : false; }
  catch (e) { CFG.acct = false; }
  drawCfg(); return CFG.acct;
}
function drawCfg() {
  const ok = !!(R.arch && R.node), t = $('#cfg-title');
  if (!t) return;
  if (document.activeElement !== t) t.value = CFG.title || '';
  t.placeholder = ok ? DCConfigs.defaultTitle(request()) : 'pick an architecture and server first';
  $('#cfg-save').disabled = !ok; $('#cfg-new').style.display = CFG.id ? '' : 'none';
  $('#cfg-save-acct').style.display = ok && CFG.acct ? '' : 'none';
  $('#cfg-where').innerHTML = CFG.id ? `· ${esc(CFG.store === 'account' ? 'in your account' : 'in this browser')}` : '· not saved';
}
function fromRequest(q) {
  if (!q || !q.arch || !CAT.architectures[q.arch]) throw new Error('the saved request names an architecture this catalogue does not have: ' + (q && q.arch));
  R.arch = q.arch; R.node = q.node || CAT.architectures[q.arch].node?.default_equipment || null;
  const row = compat().find(r => r.equipment === R.node); R.platform = row ? (row.platform || row.gpu) : null;
  if (q.nodes != null) { R.override = true; R.nodes = +q.nodes; R.sus = null; } else { R.override = false; R.sus = q.sus != null ? +q.sus : null; }
  R.pack_basis = q.pack_basis || 'distribution'; R.rack_kw = q.rack_kw ?? null;
  const h = q.hall || {}, f = h.floor || {};
  R.hall = Object.assign({}, R.hall, {containment: h.containment || 'hac', racks_per_row: h.racks_per_row ?? null, cold_aisle_mm: h.cold_aisle_mm ?? 1200,
    hot_aisle_mm: h.hot_aisle_mm ?? 1200, floor_kg_m2: f.rating_kg_m2 ?? null, floor_point_kg: f.point_load_kg ?? null, floor_kind: f.kind || ''});
  const m = q.mgmt || {}; R.mgmt = {deploy: m.deploy || 'bare-metal', hypervisor: m.hypervisor || 'proxmox-ve', sizing: m.sizing || 'recommended', ha: m.ha !== false};
  if (q.storage === false) R.storage = {system: 'none', tb_per_gpu: '', read: '', write: '', tier: 'standard'};
  else { const st = q.storage || {}, pf = st.perf_gbs_per_gpu || {};
    R.storage = {system: st.system || '', tb_per_gpu: st.tb_per_gpu ?? '', read: pf.read ?? '', write: pf.write ?? '', tier: st.tier || 'standard'}; }
  const p = q.power || {}; R.power = {trains: (p.trains || ['A', 'B']).length, topology: p.topology || '2N', rack_feed: p.rack_feed || 'dual', train_rating_kw: p.train_rating_kw ?? null};
}
async function loadConfigFromHash() {
  const h = location.hash;
  try {
    if (h.startsWith('#cfg=')) {
      const c = DCConfigs.get(localStorage, decodeURIComponent(h.slice(5)));
      if (!c) throw new Error('no saved config with that id in this browser');
      fromRequest(c.request); Object.assign(CFG, {id: c.id, store: 'browser', title: c.title}); log(`opened config "${c.title}" (this browser)`);
    } else if (h.startsWith('#layout=')) {
      const id = decodeURIComponent(h.slice(8));
      const r = await fetch(`/api/layouts/${encodeURIComponent(id)}?part=request`, {credentials: 'include'});
      if (!r.ok) throw new Error(`the service answered ${r.status} for saved layout ${id} (signed in?)`);
      const j = await r.json(); fromRequest(j.data);
      Object.assign(CFG, {id: 'srv-' + id, server_id: id, store: 'account', title: j.title}); log(`opened config "${j.title}" (your account)`);
    }
  } catch (e) { log('could not open the config: ' + e.message, 'err'); }
  whoami();
}
function saveLocal(asNew) {
  const title = ($('#cfg-title').value || '').trim() || DCConfigs.defaultTitle(request());
  const c = DCConfigs.upsert(localStorage, {id: asNew || CFG.store !== 'browser' ? null : CFG.id, title, kind: 'cluster', request: request()});
  Object.assign(CFG, {id: c.id, store: 'browser', server_id: null, title: c.title});
  history.replaceState(null, '', '#cfg=' + encodeURIComponent(c.id));
  $('#cfg-msg').innerHTML = `<span class="st ok">✓ saved in this browser</span> · <a class="lnk" href="./">all configs</a>`; drawCfg();
}
async function saveAccount() {
  const title = ($('#cfg-title').value || '').trim() || DCConfigs.defaultTitle(request());
  const msg = $('#cfg-msg'); msg.textContent = 'saving to your account (the service generates the layout)…';
  try {
    const url = CFG.store === 'account' ? `/api/layouts/${encodeURIComponent(CFG.server_id)}` : '/api/layouts';
    const r = await fetch(url, {method: CFG.store === 'account' ? 'PUT' : 'POST', credentials: 'include', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({title, request: request()})});
    if (!r.ok) throw new Error(`${r.status} ${(await r.text()).slice(0, 160)}`);
    const j = await r.json(); Object.assign(CFG, {id: 'srv-' + j.id, server_id: j.id, store: 'account', title: j.title || title});
    history.replaceState(null, '', '#layout=' + encodeURIComponent(j.id));
    msg.innerHTML = `<span class="st ok">✓ saved to your account</span> · <a class="lnk" href="./">all configs</a>`; drawCfg();
  } catch (e) { msg.innerHTML = `<span class="st bad">✕ ${esc(e.message)}</span>`; }
}
document.addEventListener('click', ev => {
  const t = ev.target.closest('#cfg-save,#cfg-new,#cfg-save-acct'); if (!t) return;
  if (t.id === 'cfg-save-acct') saveAccount(); else saveLocal(t.id === 'cfg-new');
});
document.addEventListener('input', ev => { if (ev.target.id === 'cfg-title') CFG.title = ev.target.value; });
function suDef(a) {
  const d = (CAT.su_definitions || {})[a.id];
  if (d) return Object.assign({step: 1, min: 1}, d);
  const su = a.su?.nodes || 1, tbl = Object.values(a.fabrics || {}).map(f => f.sizing || f.table || f.scaling).find(Array.isArray) || [];
  const pts = tbl.map(r => r.su).filter(Boolean);
  return {su_nodes: su, su_gpus: a.su?.gpus || su * 8, unit: 'nodes', min: a.scale?.su_min || 1, max: Math.max(1, ...pts, a.scale?.focus_su || 1), step: 1, table_points: pts, max_basis: 'derived from the architecture scaling table (catalogue su_definitions not present)'};
}
function readout(a, D) {
  const row = (CAT.compatibility || []).find(r => r.arch === a.id && r.equipment === R.node) || {}, e = CAT.equipment[R.node] || {};
  const nodes = R.override ? +R.nodes : R.sus * D.su_nodes;
  const gpn = D.su_gpus && D.su_nodes ? D.su_gpus / D.su_nodes : (e.gpus?.count || 8);
  const kw = row.nameplate_kw ?? e.power?.nameplate_kw;
  const lim = +R.rack_kw || a.facility?.compute_rack_kw, ru = e.ru || 0;
  let npr = a.facility?.nodes_per_rack || null;
  if (lim && kw) npr = Math.max(1, Math.min(npr || 99, Math.floor((lim - .3) / (kw * 1.125)), ru ? Math.floor(42 / ru) : 99));
  if (row.rack_standard === 'rack-scale') npr = 1;
  const partial = nodes % D.su_nodes ? `Last SU is partial: ${nodes % D.su_nodes} of ${D.su_nodes} nodes. ${D.partial_rule || ''}` : '';
  return {nodes: fmt(nodes, 0), gpus: fmt(nodes * gpn, 0), racks: npr ? '≈ ' + Math.ceil(nodes / npr) : '—', kw: kw ? '≈ ' + fmt(nodes * kw, 0) : 'n/p', partial};
}
function step(n, title, pick, body) { return `<section class="step"><header><span class="n">${n}</span><h2>${title}</h2><span class="pick">${esc(pick || '')}</span></header><div class="body">${body}</div></section>`; }
function request() {
  const hall = {containment: R.hall.containment, cold_aisle_mm: +R.hall.cold_aisle_mm, hot_aisle_mm: +R.hall.hot_aisle_mm};
  if (R.hall.racks_per_row) hall.racks_per_row = +R.hall.racks_per_row;
  if (R.hall.max_row_length_m) hall.max_row_length_mm = Math.round(+R.hall.max_row_length_m * 1000);
  if (R.hall.floor_kg_m2 || R.hall.floor_point_kg) hall.floor = Object.assign({point_divisor: 3}, R.hall.floor_kg_m2 ? {rating_kg_m2: +R.hall.floor_kg_m2} : {}, R.hall.floor_point_kg ? {point_load_kg: +R.hall.floor_point_kg} : {}, R.hall.floor_kind ? {kind: R.hall.floor_kind} : {});
  const q = Object.assign({arch: R.arch, node: R.node, pack_basis: R.pack_basis, hall}, R.override ? {nodes: +R.nodes} : {sus: +R.sus});
  q.mgmt = Object.assign({deploy: R.mgmt.deploy, sizing: R.mgmt.sizing, ha: !!R.mgmt.ha}, R.mgmt.deploy === 'virtualised' ? {hypervisor: R.mgmt.hypervisor} : {});
  if (R.storage.system === 'none') q.storage = false;
  else { const st = {tier: R.storage.tier}; if (R.storage.system) st.system = R.storage.system; if (R.storage.tb_per_gpu) st.tb_per_gpu = +R.storage.tb_per_gpu;
    if (R.storage.read || R.storage.write) st.perf_gbs_per_gpu = Object.assign({}, R.storage.read ? {read: +R.storage.read} : {}, R.storage.write ? {write: +R.storage.write} : {});
    q.storage = st; }
  const nT = +R.power.trains || 2;
  if (nT !== 2 || R.power.topology !== '2N' || R.power.rack_feed !== 'dual' || R.power.train_rating_kw)
    q.power = Object.assign({trains: 'ABCDEFGH'.slice(0, nT).split(''), topology: R.power.topology, rack_feed: R.power.rack_feed}, R.power.train_rating_kw ? {train_rating_kw: +R.power.train_rating_kw} : {});
  if (R.rack_kw) q.rack_kw = +R.rack_kw;
  return q;
}

document.addEventListener('click', ev => {
  const t = ev.target.closest('[data-arch],[data-plat],[data-node],[data-cont],[data-sus],[data-ovr],[data-best],#go'); if (!t) return;
  const d = t.dataset;
  if (d.arch) { R.arch = d.arch; R.platform = R.node = null; R.nodes = null; R.sus = null; R.override = false;
    const plats = [...new Set(compat().filter(r => r.status !== 'incompatible').map(r => r.platform || r.gpu))]; if (plats.length === 1) R.platform = plats[0]; }
  if (d.plat) { R.platform = d.plat; R.node = null; const def = CAT.architectures[R.arch]?.node?.default_equipment; if (compat().some(r => r.equipment === def && (r.platform || r.gpu) === d.plat)) R.node = def; }
  if (d.node) R.node = d.node;
  if (d.cont) { ev.preventDefault(); R.hall.containment = d.cont; }
  if (d.sus) { R.sus = +d.sus; R.override = false; }
  if (d.ovr) { R.override = t.checked; }
  if (d.best) { R.best_row = t.checked; }
  if (t.id === 'go') return run(JSON.parse(t.dataset.req), R.best_row);
  draw();
});
document.addEventListener('change', ev => {
  const t = ev.target;
  if (t.dataset.f) R[t.dataset.f] = t.value === '' ? null : t.value;
  if (t.dataset.h) R.hall[t.dataset.h] = t.value === '' ? null : t.value;
  if (t.dataset.p) R.power[t.dataset.p] = t.value === '' ? null : t.value;
  if (t.dataset.m) R.mgmt[t.dataset.m] = t.type === 'checkbox' ? t.checked : t.value;
  if (t.dataset.s) R.storage[t.dataset.s] = t.value;
  if (t.dataset.m || t.dataset.s) { draw(); return; }
  if (t.dataset.p) { draw(); return; }
  if (t.dataset.f || t.dataset.h) draw();
});

async function loadPy() {
  if (py) return py;
  log('loading Pyodide…');
  if (!window.loadPyodide) await new Promise((ok, no) => { const s = document.createElement('script'); s.src = PYODIDE + 'pyodide.js'; s.onload = ok; s.onerror = () => no(new Error('Pyodide did not load')); document.head.appendChild(s); });
  py = await loadPyodide({indexURL: PYODIDE});
  const files = await (await fetch('py/manifest.json')).json();
  py.FS.mkdirTree('/ra/refarch');
  for (const f of files) {
    const txt = await (await fetch('py/' + f)).text();
    const dst = '/ra/' + f; py.FS.mkdirTree(dst.split('/').slice(0, -1).join('/')); py.FS.writeFile(dst, txt);
  }
  py.runPython(`import sys; sys.path.insert(0, '/ra'); sys.path.insert(0, '/ra/refarch')`);
  py.globals.set('CAT_JSON', CATTXT);
  py.runPython(`import json; CAT = json.loads(CAT_JSON); del CAT_JSON`);
  log(`Python ready (${files.length} files)`);
  return py;
}
async function run(req, best) {
  const go = $('#go'); go.disabled = true; go.textContent = 'Generating…';
  try {
    const p = await loadPy();
    const t0 = performance.now();
    p.globals.set('REQ', JSON.stringify(req));
    p.globals.set('BEST', !!best);
    if (best) log('row length search: one layout per row length (8-16 racks per row and auto)…');
    const out = p.runPython(`
import json, importlib
try:
    from refarch import core, cabling
except Exception:
    import core, cabling
import upgrade
if BEST:
    lay, table = cabling.shape_search(json.loads(REQ), CAT)
    lay["shape_search"] = {"table": table, "basis": "cabling.shape_search: one generated and placed layout per racks_per_row candidate; hall.max_row_length_mm applies to each; best = fewest rows over the length, then links over reach, then placement energy"}
else:
    lay = core.generate(json.loads(REQ), CAT)
upgrade.upgrade(lay)
json.dumps(lay, default=str)`);
    const L = JSON.parse(out);
    log(`generated in ${((performance.now() - t0) / 1000).toFixed(1)} s: ${L.racks.length} racks, ${L.devices.length} devices, ${L.cables.length} cables`);
    if (L.shape_search) L.shape_search.table.forEach(r => log(`  ${r.racks_per_row ?? 'auto'} per row -> ${r.racks_per_row_used} used (${r.limited_by}), ${r.rows} rows, longest ${r.longest_row_m} m: ${fmt(r.total_m, 0)} m of cable${r.same_as !== undefined ? ' (same split as ' + r.same_as + ')' : ''}${r.best ? '  ← best' : ''}`));
    show(L);
  } catch (e) {
    log(String(e.message || e).split('\n').slice(-3).join('\n'), 'err');
  } finally { go.disabled = false; go.textContent = 'Generate layout'; }
}
function show(L) {
  $('#builder').style.display = 'none';
  const old = $('#app'), app = document.createElement('div'); app.id = 'app'; old.replaceWith(app);  // fresh root: no stacked listeners
  history.replaceState(null, '', '#floor');
  RA.mount(L, app, {models: MODELS, ontology: ONTO, back: () => { app.style.display = 'none'; app.innerHTML = ''; $('#builder').style.display = ''; history.replaceState(null, '', '#'); window.scrollTo(0, 0); }});
  window.scrollTo(0, 0);
}
init();
})();
