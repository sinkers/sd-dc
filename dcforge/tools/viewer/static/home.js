/* dcforge home (WORKFLOWS.md): three ways in, your saved configs, examples. #preview-hall / #preview-site show
   the mockups for the two approaches not built yet.
   Reads home.json (written by tools/viewer/build.py --builder: catalogue summary, examples, construction options).
   Approaches 2 and 3 and the job queue are MOCKUPS: their forms are disabled and their sketches are fixed
   illustrations, not calculations. */
(function () {
'use strict';
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]));
const $ = s => document.querySelector(s);
const C = window.DCConfigs;
const API = location.protocol.startsWith('http') ? '' : null;
let H = {architectures: [], examples: [], construction: null, catalogue: {}}, ACCT = {state: 'checking', user: null, rows: [], err: null};
const STAT = {available: ['st-av', 'Available'], partial: ['st-pa', 'Partial'], ni: ['st-ni', 'Not implemented'], mock: ['st-ni', 'Not implemented · mockup']};
const chip = k => `<span class="st-chip ${STAT[k][0]}">${STAT[k][1]}</span>`;
const DOC = 'workflows.html';

try { const t = localStorage.getItem('ra-theme'); if (t) document.documentElement.dataset.theme = t; } catch (e) {}
document.addEventListener('click', ev => {
  const t = ev.target.closest('[data-act]'); if (!t) return;
  const a = t.dataset.act;
  if (a === 'theme') {
    const cur = document.documentElement.dataset.theme || (matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light');
    document.documentElement.dataset.theme = cur === 'dark' ? 'light' : 'dark';
    try { localStorage.setItem('ra-theme', document.documentElement.dataset.theme); } catch (e) {}
  }
  if (a === 'rename') { const c = C.get(localStorage, t.dataset.id); const n = c && prompt('Rename config', c.title); if (n) { C.rename(localStorage, c.id, n); drawConfigs(); } }
  if (a === 'delete') { const c = C.get(localStorage, t.dataset.id); if (c && confirm(`Delete "${c.title}" from this browser?`)) { C.remove(localStorage, c.id); drawConfigs(); } }
  if (a === 'show') { const el = document.getElementById(t.dataset.k); if (el) { el.scrollIntoView({behavior: 'smooth', block: 'start'}); } }
});

/* ---------- saved configs ---------- */
async function account() {
  if (API === null) { ACCT.state = 'no-service'; return; }
  try {
    const r = await fetch('/api/whoami', {credentials: 'include'});
    const ct = r.headers.get('content-type') || '';
    if (!r.ok || !ct.includes('json')) { ACCT.state = 'no-service'; return; }
    const j = await r.json();
    if (!j.signed_in) { ACCT.state = 'signed-out'; ACCT.login = j.login_url || '/auth/login'; return; }
    ACCT.user = j.user; ACCT.state = 'signed-in';
    const l = await fetch('/api/layouts', {credentials: 'include'});
    if (!l.ok) throw new Error(`saved layouts: ${l.status}`);
    ACCT.rows = await l.json();
  } catch (e) { ACCT.state = ACCT.state === 'signed-in' ? 'error' : 'no-service'; ACCT.err = e.message; }
}
function acctNote() {
  const here = encodeURIComponent(location.pathname);
  return {checking: 'checking for your account…',
    'no-service': 'Configs are saved in this browser. Saving to an account needs the hosted dcforge service (sign in with Google).',
    'signed-out': `Configs are saved in this browser. <a class="lnk" href="${esc((ACCT.login || '/auth/login') + '?next=' + here)}">Sign in</a> to see and save configs in your account.`,
    'signed-in': `Signed in as ${esc((ACCT.user || {}).email || (ACCT.user || {}).name || '')}: configs from this browser and your account.`,
    error: `Signed in, but your account's configs did not load (${esc(ACCT.err)}).`}[ACCT.state];
}
function when(ms) { if (!ms) return '—'; const d = new Date(C.toMs(ms)); return d.toLocaleDateString('en-AU', {day: 'numeric', month: 'short'}) + ' ' + d.toLocaleTimeString('en-AU', {hour: '2-digit', minute: '2-digit'}); }
function drawConfigs() {
  const el = $('#cfgs'); if (!el) return;
  const list = C.merged(localStorage, ACCT.rows);
  if (!list.length) { el.innerHTML = ''; return; }
  el.innerHTML = `<h2 class="hh">Your configs</h2><div class="card" style="padding:0;overflow:auto"><table class="t cfgs">${list.map(c => `<tr>
    <td><a class="lnk t" href="${esc(C.href(c))}">${esc(c.title)}</a><div class="note">${esc(C.summary(c.request))}</div></td>
    <td class="note mono">${esc(when(c.updated))}${c.store === 'account' ? ' · account' : ''}</td>
    <td style="white-space:nowrap;text-align:right">${c.store === 'browser' ? `<button class="chip click" data-act="rename" data-id="${esc(c.id)}">Rename</button> <button class="chip click" data-act="delete" data-id="${esc(c.id)}">Delete</button>` : ''}</td></tr>`).join('')}</table></div>
    <div class="note" style="margin-top:6px">${acctNote()}</div>`;
}

/* ---------- entry approaches ---------- */
function tiles() {
  const t = (id, title, line, act, soon) => `<a class="tile${soon ? ' soon' : ''}" href="${act}"><div class="tt">${title}${soon ? ' <span class="st-chip st-ni">coming soon</span>' : ''}</div><div class="tl">${line}</div></a>`;
  return `<div class="tiles">
    ${t('cluster', 'Start from a cluster', 'Pick a reference architecture and size. Get racks, cabling, power, cooling and the management stack.', 'builder.html#new')}
    ${t('hall', 'Start from a hall', 'Fit one or more cluster types into a data hall.', '#preview-hall', true)}
    ${t('site', 'Start from a site', 'Master plan a site from a target MW: halls, plant, power and amenities.', '#preview-site', true)}
  </div>`;
}

/* ---------- mockups ---------- */
function mockWhitespace() {
  const archs = H.architectures.slice(0, 8);
  // fixed illustration: a 2-block hall, hot-aisle pairs, CDUs and PDUs on the long walls
  const W = 620, Hh = 300, x0 = 20, y0 = 30, hw = 560, hh = 230;
  let s = `<rect x="${x0}" y="${y0}" width="${hw}" height="${hh}" fill="none" stroke="var(--ink-2)" stroke-width="2"/>`;
  s += `<text class="lbl" x="${x0}" y="${y0 - 10}">Hall A (mockup) · 48 × 20 m</text>`;
  const blocks = [{x: x0 + 20, w: 250, kind: 'liquid · 132 kW racks', col: 'var(--gpu)'}, {x: x0 + 300, w: 240, kind: 'air · 40 kW racks', col: 'var(--eth)'}];
  blocks.forEach((b, bi) => {
    s += `<rect x="${b.x - 6}" y="${y0 + 26}" width="${b.w + 12}" height="${hh - 52}" fill="none" stroke="${b.col}" stroke-dasharray="5 4"/>`;
    s += `<text x="${b.x}" y="${y0 + 20}">block ${bi + 1}: ${b.kind}</text>`;
    for (let r = 0; r < 4; r++) {
      const y = y0 + 40 + r * 42 + (r % 2 ? -8 : 0);
      for (let k = 0; k < Math.floor(b.w / 21); k++) s += `<rect x="${b.x + k * 21}" y="${y}" width="18" height="14" fill="${b.col}" opacity=".55"/>`;
      if (r % 2 === 0) s += `<rect x="${b.x}" y="${y + 16}" width="${Math.floor(b.w / 21) * 21 - 3}" height="10" fill="none" stroke="var(--bad)" stroke-dasharray="2 2"/>`;
    }
  });
  for (let i = 0; i < 6; i++) s += `<rect x="${x0 + 30 + i * 88}" y="${y0 + hh - 18}" width="40" height="12" fill="var(--c2)" opacity=".6"/>`;
  s += `<text x="${x0 + 30}" y="${y0 + hh + 16}">CDUs / PDUs along the wall · dashed red = hot-aisle containment</text>`;
  return `<section class="mock" id="mock-whitespace"><span class="ribbon">START FROM A HALL · COMING SOON · MOCKUP</span>
    <div class="two"><div><fieldset disabled><div class="form">
      <label>Hall length m<input value="48"></label><label>Hall width m<input value="20"></label><label>Clear height m<input value="6"></label>
      <label>IT capacity kW<input value="6000"></label><label>Liquid-cooled share %<input value="70"></label><label>Max rack kW<input value="140"></label>
      <label>Containment<select><option>hot aisle</option></select></label><label>Max row length m<input value="24"></label></div>
      <label style="margin-bottom:6px">Cluster types the hall must accept</label>
      <div class="checks">${archs.map(a => `<label><input type="checkbox" ${/b300/.test(a.id) && !/spectrum|rtx/.test(a.id) ? 'checked' : ''}> ${esc(a.title)}</label>`).join('') || '<span class="note">from the catalogue\'s reference architectures</span>'}</div></fieldset>
      <div class="note" style="margin-top:12px">Will produce: rows and rack positions per block, kW and cooling per row, the cluster types and sizes each block can take, and one cluster config per block. Parts of the hall planning already exist in "Start from a cluster" (row splitting, aisle widths, containment, floor checks) and will be reused.</div></div>
    <div><svg class="sk" viewBox="0 0 ${W} ${Hh}" width="100%">${s}</svg><div class="note">Illustrative sketch, not a calculation.</div></div></div></section>`;
}
function mockSite() {
  const opts = (H.construction && H.construction.options) || [];
  const it = opts.filter(o => (o.uses || []).includes('it-hall'));
  const keys = H.construction ? Object.keys(H.construction.rating_keys || {}) : [];
  const W = 640, Hh = 380;
  let s = `<rect x="10" y="20" width="${W - 20}" height="${Hh - 40}" fill="none" stroke="var(--ink-2)" stroke-width="2"/><rect x="26" y="36" width="${W - 52}" height="${Hh - 72}" fill="none" stroke="var(--ink-3)" stroke-dasharray="6 4"/>`;
  s += `<text class="lbl" x="12" y="14">Site boundary · dashed = setback (mockup)</text>`;
  const box = (x, y, w, h, fill, label, sub) => `<rect x="${x}" y="${y}" width="${w}" height="${h}" fill="${fill}" opacity=".22" stroke="${fill}"/><text class="lbl" x="${x + 6}" y="${y + 15}">${label}</text>${sub ? `<text x="${x + 6}" y="${y + 29}">${sub}</text>` : ''}`;
  s += box(50, 60, 250, 120, 'var(--gpu)', 'Data hall building 1', 'halls A + B · phase 1');
  s += box(50, 196, 250, 120, 'var(--gpu)', 'Data hall building 2', 'halls C + D · phase 2');
  s += box(312, 60, 120, 256, 'var(--c2)', 'Plant yard', 'cooling plant') + `<text x="318" y="103">generators</text>`;
  s += box(446, 60, 150, 96, 'var(--pwr)', 'Substation', 'HV intake');
  s += box(446, 170, 150, 70, 'var(--eth)', 'Offices / NOC', 'amenities');
  s += box(446, 252, 70, 64, 'var(--stor)', 'Store', '');
  s += box(526, 252, 70, 64, 'var(--oob)', 'Dock', 'loading');
  s += `<rect x="26" y="${Hh - 46}" width="60" height="10" fill="var(--ink-3)"/><text x="92" y="${Hh - 37}">entry / gatehouse</text>`;
  const rt = o => keys.map(k => `<td class="mono">${esc((o.ratings || {})[k] ?? '—')}</td>`).join('');
  return `<section class="mock" id="mock-site"><span class="ribbon">START FROM A SITE · COMING SOON · MOCKUP</span>
    <div class="two"><div><fieldset disabled><div class="form">
      <label>Nominal IT MW<input value="40"></label><label>Phases<input value="2"></label><label>Site area ha<input value="6"></label>
      <label>Liquid-cooled AI %<input value="80"></label><label>Air-cooled %<input value="20"></label><label>Halls<input value="4"></label>
      <label>Hall size m²<input value="1800"></label>
      <label>Space strategy<select><option>everything compact: one building</option><option>halls + attached support block</option><option>separate buildings per space type</option><option>campus: repeatable hall buildings</option></select></label>
      <label>Hall shell construction<select>${it.map(o => `<option>${esc(o.name)}</option>`).join('') || '<option>(construction options not loaded)</option>'}</select></label></div>
      <label style="margin-bottom:6px">Amenities and support space</label>
      <div class="checks">${['offices', 'NOC / security', 'loading dock', 'storage / staging', 'workshop', 'amenities (end of trip, kitchen)', 'parking', 'plant yards', 'substation', 'generator yard', 'water storage'].map((a, i) => `<label><input type="checkbox" ${i < 9 ? 'checked' : ''}> ${esc(a)}</label>`).join('')}</div></fieldset>
      <div class="note" style="margin-top:12px">Will produce: a block plan with building and yard areas, a site brief (<span class="mono">sd-dc/brief@1</span>, as in reference-sites/) for the power, cooling and yard-placement tools, hall envelopes for "Start from a hall", and FreeCAD / CFD jobs submitted for approval.</div></div>
    <div><svg class="sk" viewBox="0 0 ${W} ${Hh}" width="100%">${s}</svg><div class="note">Illustrative sketch, not a calculation.</div></div></div>
    ${opts.length ? `<div class="card" style="margin-top:14px;padding:0;overflow:auto"><h3 style="padding:12px 14px 0">Shell construction options (catalogue/construction/shell-options.yaml · relative, shell only · <span title="every rating is conf: estimate">estimate</span>)</h3>
      <table class="t"><tr><th>Option</th><th>Use</th>${keys.map(k => `<th title="${esc(H.construction.rating_keys[k])}">${esc(k.replace(/_/g, ' '))}</th>`).join('')}</tr>
      ${opts.map(o => `<tr><td>${esc(o.name)}</td><td class="note">${esc((o.uses || []).join(', '))}</td>${rt(o)}</tr>`).join('')}</table>
      <div class="note" style="padding:8px 14px">${esc(H.construction.rating_basis || '')}. Cost and lead time: not published (not yet sourced).</div></div>` : ''}</section>`;
}
function jobsPanel() {
  const jobs = [['FreeCAD model: racks, hall and buildings', 'headless freecadcmd', 'config v3', 'approved'], ['Hall CFD (OpenFOAM)', 'paid compute', 'config v3', 'submitted'],
    ['IFC / STEP export', 'from the FreeCAD model', 'config v2', 'done'], ['Site fly-through render', 'Blender', 'config v2', 'draft']];
  return `<section class="mock" id="jobs"><span class="ribbon">JOBS · QUEUED AND APPROVED · COMING SOON · MOCKUP</span>
    <div class="note" style="margin-bottom:8px">Heavy or paid work runs only after approval: draft → submitted → approved → running → done / failed. Results link back to the config version they were made from.</div>
    <table class="t"><tr><th>Job</th><th>Runs on</th><th>From</th><th>State</th></tr>${jobs.map(j => `<tr><td>${esc(j[0])}</td><td class="note">${esc(j[1])}</td><td class="mono">${esc(j[2])}</td><td><span class="chip">${esc(j[3])}</span></td></tr>`).join('')}</table>
    <div class="note" style="margin-top:8px">Sample rows. <a class="lnk" href="${DOC}#jobs">Job pipeline plan</a></div></section>`;
}
const EX_TITLE = {
  'nvidia-dgx-superpod-b300-xdr-72': ['DGX SuperPOD B300', 'XDR InfiniBand'],
  'superpod-b300-xdr-72-virtualised': ['DGX SuperPOD B300', 'XDR InfiniBand, virtualised management'],
  'nvidia-dgx-superpod-b300-spectrum-x-64': ['DGX SuperPOD B300', 'Spectrum-X Ethernet, DC busbar'],
  'nvidia-dgx-superpod-gb300-8': ['DGX SuperPOD GB300 NVL72', 'XDR InfiniBand'],
  'nvidia-enterprise-ra-vera-rubin-nvl72-3': ['Vera Rubin NVL72', 'Enterprise RA, Spectrum-X'],
  'nvidia-enterprise-ra-hgx-b300-32': ['HGX B300 AI Factory', 'Enterprise RA, Supermicro air-cooled'],
  'supermicro-supercluster-b300-72n-lc-72': ['Supermicro SuperCluster B300', 'liquid-cooled'],
  'superpod-b300-xdr-72-hpe-xd685': ['HPE ProLiant XD685 B300', 'SuperPOD XDR layout, liquid-cooled'],
  'nvidia-dgx-basepod-8': ['DGX BasePOD B200', 'NDR InfiniBand'],
};
const EX_ORDER = Object.keys(EX_TITLE);
function mw(kw) { return kw == null ? '—' : kw >= 1000 ? `${(kw / 1000).toFixed(1)} MW` : `${Math.round(kw)} kW`; }
function examples() {
  if (!H.examples.length) return '';
  const ex = [...H.examples].sort((a, b) => (EX_ORDER.indexOf(a.name) + 1 || 99) - (EX_ORDER.indexOf(b.name) + 1 || 99));
  return `<h2 class="hh" id="examples">Examples</h2><div class="exs">${ex.map(e => {
    const [t, sub] = EX_TITLE[e.name] || [e.title, ''];
    const liq = e.liquid_kw && e.design_kw ? `${Math.round(100 * e.liquid_kw / e.design_kw)}% liquid` : 'air-cooled';
    return `<a class="ex" href="${esc(e.href)}"><div class="tt">${esc(t)}</div><div class="tl">${esc(sub)}</div>
      <div class="nums"><span><b>${e.gpus ?? '—'}</b> GPUs</span><span><b>${e.racks ?? '—'}</b> racks</span><span><b>${mw(e.design_kw)}</b></span><span>${liq}</span></div></a>`;
  }).join('')}</div>`;
}

function draw() {
  const h = location.hash;
  const back = `<p><a class="lnk" href="./">← Home</a></p>`;
  if (h === '#preview-hall') { $('#home').innerHTML = back + mockWhitespace(); scrollTo(0, 0); return; }
  if (h === '#preview-site') { $('#home').innerHTML = back + mockSite() + jobsPanel(); scrollTo(0, 0); return; }
  $('#home').innerHTML = `${tiles()}<div id="cfgs"></div>${examples()}
    <p class="note" style="margin-top:28px"><a class="lnk" href="${DOC}">How the three approaches fit together</a> · the plan for automation, MCP and approved FreeCAD jobs.<br><a class="lnk" href="usd.html">OpenUSD export</a> · every example as a .usdz and .usda stage, for Omniverse, usdview, Blender and AR Quick Look.</p>`;
  drawConfigs();
}
addEventListener('hashchange', draw);
async function init() {
  try { const r = await fetch('home.json'); if (r.ok) H = Object.assign(H, await r.json()); } catch (e) {}
  const c = H.catalogue || {};
  $('#cat-meta').textContent = c.built ? `catalogue ${c.built} · ${c.items} items · ${c.architectures} architectures` : '';
  draw();
  await account(); drawConfigs();
}
init();
})();
