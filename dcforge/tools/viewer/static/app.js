/* ref-arch viewer (stream B). Renders an sd-dc/rack-layout@0.2 object: RA.mount(layout, rootEl, {models, ontology}).
   No framework; every drawing is SVG built as strings. Elevations and the floor plan are to scale. */
(function () {
'use strict';
const RA = window.RA = window.RA || {};

/* ---------------- helpers ---------------- */
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const fmt = (v, d = 1) => v == null || v === '' || Number.isNaN(+v) ? '—' : (+v).toLocaleString('en-AU', {maximumFractionDigits: d, minimumFractionDigits: 0});
const fx = (v, d = 1) => v == null ? '—' : (+v).toLocaleString('en-AU', {maximumFractionDigits: d, minimumFractionDigits: d});
const pct = v => v == null ? '—' : (100 * v).toFixed(1).replace(/\.0$/, '') + '%';
const sum = (a, f) => a.reduce((s, x) => s + (+f(x) || 0), 0);
const by = (a, f) => a.reduce((m, x) => ((m[f(x)] = m[f(x)] || []).push(x), m), {});


/* human fabric labels: never print a bare fabric id */
const FABDEF = [
  ['Data', 'Compute E-W', f => /^(ew|ib|compute|east-west)$/.test(f)],
  ['Data', 'Converged N-S', f => /^(conv|ns|north-south|frontend)$/.test(f)],
  ['Data', 'In-band mgmt (N-S)', f => f === 'inband'],
  ['Data', 'Storage', f => /^stor/.test(f)],
  ['Data', 'OOB / BMC', f => /^(oob|bmc)$/.test(f)],
  ['Data', 'NVLink', f => f === 'nvlink'],
  ['Power', 'PSU → PDU cords', f => f === 'power'],
  ['Power', 'PDU → busway tap-off', f => f === 'feed'],
  ['Power', 'Busbar', f => f === 'busbar'],
  ['Liquid', 'Liquid (manifold hoses, CDU loop)', f => f === 'liquid'],
];
function fabInfo(f, c) {
  f = String(f || '');
  if (f === 'liquid' && c) { const cdu = x => /^CDU|cdu/.test(x || ''); return {kind: 'Liquid', label: cdu(c.a) || cdu(c.b) ? 'CDU loop' : 'Manifold hoses'}; }
  const d = FABDEF.find(x => x[2](f));
  return d ? {kind: d[0], label: d[1]} : {kind: 'Other', label: f.replace(/[-_]/g, ' ').replace(/^./, m => m.toUpperCase())};
}
const fabLabel = (f, c) => fabInfo(f, c).label;
const fabKindOrder = ['Data', 'Power', 'Liquid', 'Other'];
const fabSort = (a, b) => { const A = fabInfo(a), B = fabInfo(b); return fabKindOrder.indexOf(A.kind) - fabKindOrder.indexOf(B.kind) || FABDEF.findIndex(x => x[2](a)) - FABDEF.findIndex(x => x[2](b)); };
RA.fabInfo = fabInfo; RA.fabLabel = fabLabel; RA.fabSort = fabSort;

const CATS = [
  ['gpu', 'GPU compute'], ['ib', 'InfiniBand switch'], ['eth', 'Ethernet switch'], ['oob', 'OOB switch'],
  ['stor', 'Storage'], ['srv', 'Server / mgmt'], ['pwr', 'Power'], ['cool', 'Cooling'], ['passive', 'Passive / patch'], ['blank', 'Blanking panel']];
const CATNAME = Object.fromEntries(CATS);
function catKey(c) {
  c = c || '';
  if (c.startsWith('it.gpu')) return 'gpu';
  if (c.includes('infiniband') || c.includes('nvlink')) return 'ib';
  if (c.includes('.oob')) return 'oob';
  if (c.startsWith('it.network')) return 'eth';
  if (c.startsWith('it.storage')) return 'stor';
  if (c.startsWith('it.server')) return 'srv';
  if (c.startsWith('power')) return 'pwr';
  if (c.startsWith('cooling')) return 'cool';
  if (c.includes('blank')) return 'blank';
  return 'passive';
}
const DARKTEXT = new Set(['oob', 'eth', 'stor', 'blank', 'passive']);
const cv = k => `var(--${k})`;
const ink = k => DARKTEXT.has(k) ? '#14171a' : '#ffffff';
const statusCls = s => s === 'OK' ? 'ok' : (s === 'WARN' || s === 'MORE') ? 'warn' : 'bad';
const statusIcon = s => s === 'OK' ? '✓' : (s === 'WARN' || s === 'MORE') ? '!' : '✕';

/* one hidden SVG with shared patterns */
function ensureDefs() {
  if (document.getElementById('ra-defs')) return;
  const d = document.createElement('div');
  d.innerHTML = `<svg id="ra-defs" width="0" height="0" style="position:absolute" aria-hidden="true"><defs>
  <pattern id="perf" width="4" height="4" patternUnits="userSpaceOnUse"><circle cx="2" cy="2" r=".75" fill="rgba(255,255,255,.28)"/></pattern>
  <pattern id="perfd" width="4" height="4" patternUnits="userSpaceOnUse"><circle cx="2" cy="2" r=".75" fill="rgba(0,0,0,.22)"/></pattern>
  <pattern id="hatch" width="160" height="160" patternUnits="userSpaceOnUse" patternTransform="rotate(45)"><line x1="0" y1="0" x2="0" y2="160" stroke="var(--contain)" stroke-width="18" opacity=".22"/></pattern>
  <pattern id="esthatch" width="6" height="6" patternUnits="userSpaceOnUse" patternTransform="rotate(45)"><line x1="0" y1="0" x2="0" y2="6" stroke="#f2a600" stroke-width="2.2"/></pattern>
  <pattern id="tiles" width="600" height="600" patternUnits="userSpaceOnUse"><path d="M600 0H0V600" fill="none" stroke="var(--grid)" stroke-width="8"/></pattern>
  </defs></svg>`;
  document.body.appendChild(d.firstChild);
}

/* ---------------- mount ---------------- */
RA.mount = function (L, root, opts = {}) {
  ensureDefs();
  const E = L.equipment || {};
  const devs = L.devices || [];
  const dev = Object.fromEntries(devs.map(d => [d.id, d]));
  const racks = L.racks || [];
  const rackBy = Object.fromEntries(racks.map(r => [r.id, r]));
  const types = L.rack_types || [];
  const typeBy = Object.fromEntries(types.map(t => [t.id, t]));
  const cablesBy = {};
  (L.cables || []).forEach(c => { (cablesBy[c.a] = cablesBy[c.a] || []).push(c); if (c.b !== c.a) (cablesBy[c.b] = cablesBy[c.b] || []).push(c); });
  const models = opts.models || {};
  const eqOf = id => E[id] || {id, model: id, category: ''};
  // slot -> device id
  const devByRackU = {};
  devs.forEach(d => { if (d.rack) (devByRackU[d.rack] = devByRackU[d.rack] || []).push(d); });
  function slotDevice(rackId, s) {
    if (s.device) return s.device;
    const l = devByRackU[rackId] || [];
    const hit = l.find(d => d.equipment === s.equipment && d.u >= s.u && d.u <= s.u + s.ru - 1);
    return hit ? hit.id : null;
  }
  function typeCat(t) {
    const ru = {};
    (t.slots || []).forEach(s => { const k = catKey(eqOf(s.equipment).category); if (k !== 'blank' && k !== 'passive') ru[k] = (ru[k] || 0) + s.ru * (k === 'gpu' ? 3 : 1); });
    return Object.entries(ru).sort((a, b) => b[1] - a[1])[0]?.[0] || 'passive';
  }
  types.forEach(t => { t._cat = typeCat(t); });
  const rackType = r => typeBy[r.type] || {id: r.template || '?', _cat: typeCat(r), members: [r.id]};

  const S = {tab: 'floor', rack: null, dev: null, eq: null, colour: 'type', ftype: null, cab: {q: '', fabric: '', kind: '', rack: '', medium: '', n: 400, mode: 'tree'}};
  const partial = t => !!(t && (t.max_demand_partial || (t.max_demand_unpublished || []).length));
  const T = L.totals || {}, F = L.facility || null, A = L.architecture || {}, Z = L.sizing || {};
  const bad = (L.checks || []).filter(c => c.status !== 'OK').length;

  /* ---------- shell ---------- */
  const liq = T.to_liquid_kw || 0, air = T.to_air_kw || 0;
  const maxd = T.max_demand_kw;
  const kpis = [
    ['Racks', `${T.racks ?? racks.length}<small>${types.length} types</small>`],
    ['GPU nodes', fmt(T.gpu_nodes, 0)], ['GPUs', fmt(T.gpus, 0)],
    ['IT design', `${fmt(T.design_kw, 0)}<small>kW</small>`],
    ['Nameplate', `${fmt(T.nameplate_kw, 0)}<small>kW</small>`],
    ['Max demand', maxd == null || (!maxd && (partial(T) || racks.some(r => partial(r.totals)))) ? '<span style="opacity:.55">n/p</span>' : `${fmt(maxd, 0)}<small>kW${partial(T) || racks.some(r => partial(r.totals)) ? '*' : ''}</small>`],
    [`Heat to liquid / air · ${liq + air ? Math.round(100 * liq / (liq + air)) : 0}% liquid`, `${fmt(liq, 0)}<small>/</small>${fmt(air, 0)}<small>kW</small>`, true, 'wide'],
    ['Facility', F ? `${fmt(F.facility_kw, 0)}<small>kW</small>` : '—'],
    ['PUE ind.', F ? fx(F.pue_indicative, 2) : '—'],
    ['Weight', `${fmt((T.weight_kg || 0) / 1000, 1)}<small>t</small>`],
    ['Cables', fmt((L.cables || []).length, 0)],
    ['Checks', bad ? `${bad}<small>not OK</small>` : 'all OK', false, bad ? 'bad' : 'ok'],
  ];
  const tabs = [['floor', 'Floor'], ['types', 'Rack types', types.length], ['facility', 'Facility'], ['bom', 'BOM', (L.bom || []).length],
    ['fabrics', 'Fabrics'], ['cables', 'Cables', (L.cables || []).length], ['power', 'Power'], ...(L.trays ? [['trays', 'Trays']] : []), ...(L.storage ? [['storage', 'Storage']] : []), ...(L.thermal ? [['thermal', 'Thermal']] : []), ['checks', 'Checks', bad || null], ['provenance', 'Provenance'], ['overrides', 'Overrides'], ['ontology', 'Ontology']];
  const fixture = L.fixture && (L.fixture.fields || []).length;
  root.innerHTML = `
  <header class="bar">
    <div class="top"><div style="min-width:0">
      <div class="eyebrow"><span>${esc(A.publisher || '')}</span><span>${esc(L.schema || '')}</span>
        ${fixture ? `<span class="tag fx" title="Derived by tools/viewer/upgrade.py: ${esc(L.fixture.fields.join(', '))}">FIXTURE VALUES</span>` : ''}
        ${L.private ? '<span class="tag pv">PRIVATE</span>' : ''}${wl(A.workload)}</div>
      <h1>${esc(A.title || A.id || 'Rack layout')}</h1>
      <div class="sub">${fmt(Z.nodes, 0)} nodes · <b>${Z.sus ?? Z.su ?? '—'} SU</b> × ${Z.su_nodes ?? '—'} ${esc(Z.su_unit || 'nodes')}${Z.partial_su ? ' (last SU partial)' : ''} · node <span class="mono">${esc(Z.node_equipment || '')}</span>${Z.project ? ' · project ' + esc(Z.project) : ''}${L.hall ? ' · ' + esc((L.hall.containment || '').toUpperCase()) + ' containment' : ''}</div>
    </div>
    <div class="tools">${opts.back ? `<button class="ibtn" data-act="back">← Builder</button>` : ''}<button class="ibtn" data-x="est" title="Highlight every figure that is not a published vendor figure: estimates, allowances, figures copied from another reference architecture, partly published and not published"><span class="est-lbl-off">Show estimates</span><span class="est-lbl-on">Hide estimates</span></button><button class="ibtn" data-x="ovpanel" title="Your overrides">✎<span id="ov-n"></span></button><button class="ibtn hide-s" data-act="dl" title="Download layout.json">JSON</button><button class="ibtn" data-act="theme" title="Light / dark">◐</button></div></div>
    <div class="kpis">${kpis.map(([k, v, split, cls]) => `<div class="kpi ${cls || ''}"><div class="v">${v}</div><div class="k">${k}</div>${split && (liq + air) ? `<div class="split"><i style="flex:${liq};background:var(--gpu)"></i><i style="flex:${air};background:var(--eth)"></i></div>` : ''}</div>`).join('')}</div>
  </header>
  <nav class="tabs"></nav>
  <main id="ra-view"></main>
  <div class="scrim" data-act="close"></div>
  <aside class="panel" aria-label="Rack and item detail"><div class="p-head"><div class="crumbs"></div><button class="x" data-act="close" title="Close (Esc)">×</button></div><div class="p-body"><div class="p-elev"></div><div class="p-det"></div></div></aside>
  <div class="tip"></div>`;
  const nav = root.querySelector('nav.tabs');
  // two top-level sections: Infrastructure (racks, fabrics, power ...) and Software (views7.js sub-views)
  function navHTML() {
    const sw = S.tab === 'software';
    const sec = `<div class="secsw" role="tablist" aria-label="Section"><button data-sec="infra" class="${sw ? '' : 'on'}">Infrastructure</button><button data-sec="software" class="${sw ? 'on' : ''}">Software</button></div>`;
    if (sw) return sec + (X.swv ? X.swv.tabs() : '');
    return sec + tabs.map(([id, n, c]) => `<button data-tab="${id}" class="${S.tab === id ? 'on' : ''}">${n}${c ? `<span class="ct">${c}</span>` : ''}</button>`).join('');
  }
  const view = root.querySelector('#ra-view'), panel = root.querySelector('aside.panel'), scrim = root.querySelector('.scrim');
  const tip = root.querySelector('.tip');

  /* ---------- elevation ---------- */
  function elevSVG(rk, o = {}) {
    const px = o.px || 14, U = rk.rack_u || 48;
    const inner = Math.round(482.6 / 44.45 * px), post = Math.max(5, Math.round(px * .55));
    const zu = rk.zero_u || [];
    const zw = zu.length ? Math.max(8, Math.round(px * .7)) : 0;
    const gl = 20, top = 8, H = U * px;
    const W = gl + post * 2 + inner + (zu.length ? 6 + zu.length * (zw + 3) : 0) + 4;
    const x0 = gl + post;
    let s = `<svg class="elev" width="${W}" height="${H + top + 18}" viewBox="0 0 ${W} ${H + top + 18}" data-rack="${esc(rk.id || '')}">`;
    s += `<rect x="${gl}" y="${top - 4}" width="${inner + post * 2}" height="${H + 8}" rx="2" fill="var(--frame)"/>`;
    s += `<rect x="${x0}" y="${top}" width="${inner}" height="${H}" fill="var(--paper)"/>`;
    for (let u = 1; u <= U; u++) {
      const y = top + (U - u) * px;
      if (u % (px < 10 ? 5 : 1) === 0 || u === 1) s += `<text class="u-n" x="${gl - 3}" y="${y + px / 2 + 3}" text-anchor="end">${u}</text>`;
      s += `<circle cx="${gl + post / 2}" cy="${y + px / 2}" r=".9" fill="var(--paper)" opacity=".5"/><circle cx="${x0 + inner + post / 2}" cy="${y + px / 2}" r=".9" fill="var(--paper)" opacity=".5"/>`;
    }
    (rk.slots || []).forEach((sl, i) => {
      const e = eqOf(sl.equipment), k = catKey(e.category), y = top + (U - (sl.u + sl.ru - 1)) * px, h = sl.ru * px;
      const did = rk.id ? slotDevice(rk.id, sl) : null;
      const sel = (did && did === S.dev) || (!did && S.eq && S.eq.rack === rk.id && S.eq.u === sl.u);
      s += `<g class="itm${sel ? ' sel' : ''}" data-i="${i}" ${did ? `data-dev="${esc(did)}"` : ''} data-u="${sl.u}" data-rk="${esc(rk.id || '')}">`;
      s += face(k, e, sl, x0 + .5, y + .5, inner - 1, h - 1, px);
      if (['estimate', 'allowance', 'copied'].includes(e.confidence) && k !== 'blank') s += `<rect class="est-ov" x="${x0 + .5}" y="${y + .5}" width="${inner - 1}" height="${h - 1}" fill="url(#esthatch)" opacity=".55" pointer-events="none"><title>${esc(e.confidence)}: catalogue facts for this item</title></rect>`;
      if (k !== 'blank' && h >= 9) {
        const tc = ink(k), dp = did && dev[did] && dev[did].power, kw = dp ? dp.nameplate_kw : e.power && e.power.nameplate_kw;
        const sw = k === 'ib' || k === 'eth' || k === 'oob';
        const name = shortName(e, sl);
        const fs = Math.min(11, Math.max(7.5, px * .62));
        if (h >= 22 && inner > 120) {
          s += `<text class="lbl" x="${x0 + 6}" y="${y + fs + 3}" fill="${tc}" style="font-size:${fs + .5}px;font-weight:600">${esc(clip(name, inner / (fs * .5)))}</text>`;
          s += `<text class="lbl2" x="${x0 + 6}" y="${y + fs * 2 + 5}" fill="${tc}" opacity=".85" style="font-size:${fs - .5}px">${esc(clip((did || sl.role || ''), inner / (fs * .55)))}</text>`;
          if (kw) s += `<text class="lbl2" x="${x0 + inner - 6}" y="${y + fs + 3}" fill="${tc}" text-anchor="end" style="font-size:${fs - .5}px">${fx(kw, 1)} kW</text>`;
        } else {
          s += `<text class="lbl" x="${x0 + 5}" y="${y + h / 2 + fs * .36}" fill="${tc}" style="font-size:${fs}px">${esc(clip(name, (sw ? inner * .5 : inner - (kw ? 44 : 10)) / (fs * .5)))}</text>`;
          if (kw && inner > 90) s += `<text class="lbl2" x="${x0 + inner - 5}" y="${y + h / 2 + fs * .36}" fill="${tc}" text-anchor="end" style="font-size:${fs - 1}px">${fx(kw, 1)}</text>`;
        }
      }
      s += `</g>`;
    });
    zu.forEach((z, j) => {
      const e = eqOf(z.equipment), k = catKey(e.category), x = x0 + inner + post + 6 + j * (zw + 3);
      const sel = z.device && z.device === S.dev;
      s += `<g class="itm${sel ? ' sel' : ''}" ${z.device ? `data-dev="${esc(z.device)}"` : ''} data-z="${j}" data-rk="${esc(rk.id || '')}"><rect class="face" x="${x}" y="${top + 6}" width="${zw}" height="${H - 12}" rx="2" fill="${cv(k)}"/>`;
      for (let yy = top + 16; yy < top + H - 14; yy += px * 1.5) s += `<rect x="${x + zw / 2 - 1.6}" y="${yy}" width="3.2" height="${px * .55}" rx=".6" fill="rgba(0,0,0,.35)"/>`;
      s += `</g>`;
    });
    if (zu.length) s += `<text class="u-n" x="${x0 + inner + post + 6}" y="${top + H + 14}">0U</text>`;
    s += `<text class="u-n" x="${x0 + inner / 2}" y="${top + H + 14}" text-anchor="middle">FRONT · ${U}U</text></svg>`;
    return s;
  }
  function clip(t, n) { n = Math.max(3, Math.floor(n)); return t.length > n ? t.slice(0, n - 1) + '…' : t; }
  function shortName(e, sl) {
    if (sl.role === 'blank') return 'Blank';
    return (e.model || e.id || sl.equipment).replace(/^NVIDIA\s+/, '');
  }
  function face(k, e, sl, x, y, w, h, px) {
    const r = `x="${x}" y="${y}" width="${w}" height="${h}"`;
    if (k === 'blank') {
      let s = `<rect class="face" ${r} rx="1" fill="var(--blank)" stroke="var(--blank-line)" stroke-width=".8"/>`;
      for (let u = 0; u < sl.ru; u++) s += `<line x1="${x + w * .3}" x2="${x + w * .7}" y1="${y + px * u + px / 2}" y2="${y + px * u + px / 2}" stroke="var(--blank-line)" stroke-width="1"/>`;
      return s;
    }
    let s = `<rect class="face" ${r} rx="1.5" fill="${cv(k)}" stroke="rgba(0,0,0,.25)" stroke-width=".6"/>`;
    const dk = DARKTEXT.has(k) ? 'perfd' : 'perf';
    if (k === 'gpu' && sl.ru >= 2) {
      const bh = Math.min(h * .28, px * 1.4);
      s += `<rect x="${x + 3}" y="${y + h - bh - 3}" width="${w - 6}" height="${bh}" fill="url(#${dk})"/>`;
      const n = Math.max(4, Math.floor((w - 10) / 12));
      for (let i = 0; i < n; i++) s += `<rect x="${x + 5 + i * (w - 10) / n}" y="${y + h - bh - 3 - Math.min(px * .7, 7) - 2}" width="${(w - 10) / n - 2}" height="${Math.min(px * .7, 7)}" rx=".5" fill="rgba(0,0,0,.18)"/>`;
      s += `<rect x="${x}" y="${y}" width="3" height="${h}" fill="rgba(0,0,0,.25)"/><rect x="${x + w - 3}" y="${y}" width="3" height="${h}" fill="rgba(0,0,0,.25)"/>`;
    } else if (k === 'ib' || k === 'eth' || k === 'oob') {
      const n = Math.min(32, Math.floor((w * .5 - 34) / 4.4)), ph = Math.min(px * .32, 4), rows = sl.ru >= 2 ? 2 : 1;
      for (let rr = 0; rr < rows; rr++) for (let i = 0; i < n; i++) s += `<rect x="${x + w * .52 + i * 4.4}" y="${y + (rows === 2 ? h * (.3 + rr * .38) : h * .62) - ph / 2}" width="3.6" height="${ph}" rx=".4" fill="rgba(0,0,0,.28)"/>`;
    } else if (k === 'passive') {
      const n = 4; for (let i = 0; i < n; i++) s += `<rect x="${x + w * .38 + i * w * .15}" y="${y + h * .22}" width="${w * .13}" height="${h * .56}" rx=".8" fill="rgba(0,0,0,.14)" stroke="rgba(0,0,0,.25)" stroke-width=".5"/>`;
    } else if (k === 'srv' || k === 'stor') {
      s += `<rect x="${x + w * .55}" y="${y + 2}" width="${w * .42}" height="${h - 4}" fill="url(#${dk})"/>`;
    }
    return s;
  }

  /* hover lens + tooltip on any elevation */
  function wireElev(host) {
    host.querySelectorAll('svg.elev').forEach(svg => {
      svg.addEventListener('mouseover', ev => {
        const g = ev.target.closest('.itm'); if (!g || g === svg._hover) return;
        clearLens(svg); svg._hover = g;
        const info = itemInfo(g); if (!info) return;
        const bb = g.getBBox();
        if (!g.dataset.z && info.k !== 'blank') {
          const lh = Math.max(bb.height + 6, 46), lw = Math.max(bb.width + 22, 236);
          const ly = Math.max(2, Math.min(svg.viewBox.baseVal.height - lh - 2, bb.y + bb.height / 2 - lh / 2));
          const tc = ink(info.k), lx = bb.x - 11;
          const l = document.createElementNS('http://www.w3.org/2000/svg', 'g');
          l.setAttribute('class', 'lens');
          l.innerHTML = `<rect x="${lx}" y="${ly}" width="${lw}" height="${lh}" rx="3" fill="${cv(info.k)}" stroke="var(--sel)" stroke-width="2"/>
            <text x="${lx + 8}" y="${ly + 15}" fill="${tc}" style="font:600 12px var(--f-ui)">${esc(clip(info.name, lw / 6.2))}</text>
            <text x="${lx + 8}" y="${ly + 28}" fill="${tc}" style="font:500 10px var(--f-num)">${esc(clip(`${info.did || info.role}  U${info.u}${info.ru > 1 ? '-' + (info.u + info.ru - 1) : ''}`, lw / 6))}</text>
            <text x="${lx + 8}" y="${ly + 40}" fill="${tc}" style="font:500 10px var(--f-num)" opacity=".9">${esc(clip(`${fx(info.p.nameplate_kw, 2)} kW np · ${fmt(info.e.weight_kg, 1)} kg · ${info.ru}U`, lw / 6))}</text>`;
          svg.appendChild(l); svg._lens = l;
        }
        showTip(ev, info);
      });
      svg.addEventListener('mousemove', ev => { if (svg._hover) placeTip(ev); });
      svg.addEventListener('mouseleave', () => { clearLens(svg); tip.classList.remove('on'); });
    });
  }
  function clearLens(svg) { if (svg._lens) svg._lens.remove(); svg._lens = null; svg._hover = null; }
  function itemInfo(g) {
    const rk = rackBy[g.dataset.rk] || typeBy[g.dataset.rk] || g.closest('[data-type]') && typeBy[g.closest('[data-type]').dataset.type];
    if (!rk) return null;
    const sl = g.dataset.z != null ? rk.zero_u[+g.dataset.z] : rk.slots[+g.dataset.i];
    if (!sl) return null;
    const e = eqOf(sl.equipment), k = catKey(e.category), did = g.dataset.dev || null;
    const d = did ? dev[did] : null;
    const p = (d && d.power) || itemPower(e, rk);
    return {e, k, sl, did, d, p, name: shortName(e, sl), role: sl.role, u: sl.u ?? 0, ru: sl.ru ?? 0};
  }
  function itemPower(e, rk) {
    const np = (e.power || {}).nameplate_kw || 0, der = rk.totals ? (rk.derating ?? 0) : 0;
    return {nameplate_kw: np, design_kw: np * (1 - der), max_demand_kw: null, derating: der};
  }
  function showTip(ev, i) {
    const p = i.p || {};
    tip.innerHTML = `<h4>${esc(i.e.vendor ? i.e.vendor + ' ' : '')}${esc(i.name)}</h4><div style="color:var(--bar-ink-2);font:500 11px var(--f-num)">${esc(i.did || '')} ${esc(i.role || '')} · ${esc(CATNAME[i.k] || '')}</div>
      ${i.k === 'blank' ? '' : `<div class="tg"><span>Nameplate</span><span>${fx(p.nameplate_kw, 2)} kW</span><span>Max demand</span><span>${p.max_demand_kw == null ? 'not published' : fx(p.max_demand_kw, 2) + ' kW'}</span>
      <span>Derating</span><span>${pct(p.derating)}</span><span>Design</span><span>${fx(p.design_kw, 2)} kW</span>
      ${p.to_liquid_kw ? `<span>To liquid / air</span><span>${fx(p.to_liquid_kw, 1)} / ${fx(p.to_air_kw, 1)} kW</span>` : ''}
      <span>Weight</span><span>${fmt(i.e.weight_kg, 1)} kg</span>
      ${i.d && i.d.connections_summary ? `<span>Links</span><span>${Object.entries(i.d.connections_summary).map(([f, n]) => `${fabLabel(f)} ${n}`).join(' · ') || '—'}</span>` : ''}</div>`}`;
    tip.classList.add('on'); placeTip(ev);
  }
  function placeTip(ev) {
    const w = tip.offsetWidth, h = tip.offsetHeight;
    let x = ev.clientX + 18, y = ev.clientY + 14;
    if (x + w > innerWidth - 8) x = ev.clientX - w - 18;
    if (y + h > innerHeight - 8) y = innerHeight - h - 8;
    tip.style.left = x + 'px'; tip.style.top = y + 'px';
  }

  /* ---------- floor ---------- */
  let vb = null;
  function floorView() {
    const H = L.hall;
    if (!H) return `<div class="empty">This layout has no hall block (layout@0.2 <span class="mono">hall</span>).</div>`;
    const tl = types.map(t => {
      const tt = t.totals || {};
      return `<div class="tcard ${S.ftype === t.id ? 'on' : ''}" data-ftype="${esc(t.id)}"><div class="tid" style="color:${cv(t._cat)}">${esc(t.id)}</div>
      <div class="tt" title="${esc(t.title)}">${esc(t.title)}</div><div class="qty">×${t.members.length}${typeSU(t, true)}</div>
      <div class="mem">${esc(t.member_ranges || t.members.join(', '))}</div><div class="kw">${fmt(tt.design_kw, 1)} kW · ${fmt(tt.weight_kg, 0)} kg</div></div>`;
    }).join('');
    return `<div class="floor-wrap"><div class="plan" id="plan">
      <div class="mode seg">${[['type', 'Type'], ['load', 'Load / limit'], ['liquid', 'Liquid share']].concat(racks.some(r => r.totals && r.totals.floor) ? [['floor', 'Floor load']] : []).concat(racks.some(r => r.su != null) ? [['su', 'SU']] : []).concat(L.thermal && L.thermal.per_rack ? [['margin', 'Inlet margin']] : []).map(([k, n]) => `<button data-colour="${k}" class="${S.colour === k ? 'on' : ''}">${n}</button>`).join('')}</div>
      <div class="ctl">${opts.hall3d ? `<button data-hall3d="1" title="3D hall" style="font-size:11px">${S.hall3d ? '2D' : '3D'}</button>` : ''}<button data-zoom="1.25" title="Zoom in">+</button><button data-zoom="0.8" title="Zoom out">−</button><button data-zoom="fit" title="Fit">⤢</button></div>
      ${S.hall3d ? `<div class="m3d" id="hall" style="height:100%;border:0;border-radius:0"><div class="msg"><div>Loading 3D hall…</div></div></div>` : floorSVG()}
      <div class="scale"><i style="width:60px"></i><span id="scale-l"></span></div><div class="north">N<br>▲</div></div>
      <div><div class="sec-h"><h2>Rack types</h2><span class="note">${racks.length} racks · click to highlight</span></div><div class="typelist">${tl}</div>
      <div class="card" style="margin-top:12px"><h3>Key</h3><div class="legend" id="floor-key"></div></div>${shapeCard()}</div></div>`;
  }
  function shapeCard() {
    const Q = L.shape_search; if (!Q || !(Q.table || []).length) return '';
    const LB = {max_row_length_mm: 'length', racks_per_row: 'count', max_racks_per_row: 'auto'}, orr = Q.table.some(r => r.over_reach);
    return `<div class="card" style="margin-top:12px;padding:0;overflow:auto"><h3 style="padding:12px 14px 0">Row length search</h3><table class="t"><tr><th>Racks / row</th><th class="n">rows</th><th class="n">longest m</th><th class="n">cable m</th>${orr ? '<th class="n">over reach</th>' : ''}</tr>
      ${Q.table.map(r => `<tr style="${r.best ? 'font-weight:700' : r.same_as !== undefined ? 'opacity:.55' : ''}"><td>${esc(r.racks_per_row ?? 'auto')} → ${esc(r.racks_per_row_used ?? '')} <span class="note">${esc((r.limited_by || '').split(',').map(x => LB[x] || x).join(', '))}</span>${r.best ? ' ← best' : ''}${r.same_as !== undefined ? `<div class="note">same split as ${esc(r.same_as)}</div>` : ''}</td><td class="n">${r.rows}</td><td class="n" style="${r.over_length ? 'color:var(--bad)' : ''}">${fx(r.longest_row_m, 2)}</td><td class="n">${fmt(r.total_m, 0)}</td>${orr ? `<td class="n">${fmt(r.over_reach, 0)}</td>` : ''}</tr>`).join('')}</table>
      <div class="note" style="padding:8px 14px 12px">asked → used racks per row; limited by the row length limit, the requested count or the auto count${Q.table[0].max_row_length_m ? ` · limit ${fx(Q.table[0].max_row_length_m, 2)} m` : ''}. ${esc(Q.basis || '')}</div></div>`;
  }
  function floorKey() {
    const k = document.getElementById('floor-key'); if (!k) return;
    let h = '';
    if (S.colour === 'type') {
      const seen = [...new Set(types.map(t => t._cat))];
      h += seen.map(c => `<span><i class="sw" style="background:${cv(c)}"></i>${CATNAME[c]}</span>`).join('');
    } else {
      if (S.colour === 'margin') h += `<span style="display:flex;align-items:center;gap:6px">12 K<i style="display:inline-block;width:120px;height:10px;border-radius:2px;background:linear-gradient(90deg,${seqColor(0)},${seqColor(.5)},${seqColor(1)})"></i>0 K</span><span><i class="sw" style="background:var(--bad)"></i>over the inlet limit</span><span><i class="sw" style="border:2px solid var(--accent)"></i>hot spot</span><span style="flex-basis:100%" class="note">margin = limit − peak inlet (${esc((L.thermal.limit || {}).class || '')} ${esc((L.thermal.limit || {}).basis || '')}), from ${esc(L.thermal.status_label || L.thermal.status)}${L.thermal.status === 'stale' ? '; hatched = values from a run for earlier inputs' : ''}</span>`;
      else if (S.colour === 'su') h += suList().map(k => `<span><i class="sw" style="background:${SUPAL[(k - 1) % SUPAL.length]}"></i>SU ${k}</span>`).join('') + `<span><i class="sw" style="background:var(--sheet-2);border:1px solid var(--rule)"></i>cluster-wide</span><span><i class="sw" style="background:url(#);border:1px dashed var(--ink-3)"></i>spans SUs</span><span style="flex-basis:100%" class="note">${esc((L.sizing || {}).su_rule || '')}</span>`;
      else if (S.colour === 'floor') h += `<span style="display:flex;align-items:center;gap:6px">0<i style="display:inline-block;width:120px;height:10px;border-radius:2px;background:linear-gradient(90deg,${seqColor(0)},${seqColor(.5)},${seqColor(1)})"></i>${fmt(floorMax(), 0)} kg/m²</span><span style="flex-basis:100%">operating weight over the rack footprint${racks.some(r => r.totals.floor && r.totals.floor.kg_m2 == null) ? '; lower bounds where weights are unpublished' : ''}${(L.hall.floor || {}).rating_kg_m2 ? ' · scale = floor rating ' + fmt(L.hall.floor.rating_kg_m2, 0) + ' kg/m²' : ''}</span>`;
      else h += `<span style="display:flex;align-items:center;gap:6px">0%<i style="display:inline-block;width:120px;height:10px;border-radius:2px;background:linear-gradient(90deg,${seqColor(0)},${seqColor(.5)},${seqColor(1)})"></i>100%</span><span style="flex-basis:100%">${S.colour === 'load' ? 'design load / cabinet limit' : 'heat to liquid / design load'}</span>`;
    }
    if (netRacks.length) h += [...new Set(netRacks.map(r => r.network.tier))].map(t => `<span><i class="sw" style="background:${NETCOL[t] || 'var(--ink-3)'}"></i>${esc(NETNAME[t] || t)} network rack (badge: tier · SU)</span>`).join('');
    const rws = (L.hall.rows || []).filter(r => r.length_mm != null);
    if (rws.length) { const lim = L.hall.max_row_length_mm, SPLIT = {max_racks_per_row: 'rack count (auto, ≤ max_racks_per_row)', racks_per_row: 'racks per row', max_row_length_mm: 'row length limit'};
      const cb = [...new Set((L.hall.row_split || []).map(x => SPLIT[x.constrained_by] || x.constrained_by))].join(', ');
      h += `<div style="flex-basis:100%;width:100%" class="note">Row length (racks + in-row CDUs + end clearances): ${rws.map(r => `<span style="display:inline;${lim && r.length_mm > lim + 1e-6 ? 'color:var(--bad);font-weight:700' : ''}">${esc(r.id)} ${fx(r.length_mm / 1000, 2)} m</span>`).join(' · ')}${lim ? ` · limit ${fx(lim / 1000, 2)} m` : ' · no length limit set'}${cb ? ` · split by ${esc(cb)}` : ''}</div>`; }
    h += `<span><i class="sw" style="background:var(--cold);border:1px solid var(--cold-ink)"></i>Cold aisle</span><span><i class="sw" style="background:var(--hot);border:1px solid var(--hot-ink)"></i>Hot aisle</span>
      <span><i class="sw" style="background:url(#);border:2px solid var(--contain)"></i>Containment</span><span><i class="sw" style="background:var(--frame)"></i>Rack front</span>${(L.hall.cdus || []).length ? `<span><i class="sw" style="background:var(--cool)"></i>CDU</span>` : ''}${(L.hall.busways || []).length ? [...new Set(L.hall.busways.map(b => b.side).concat((L.cables || []).filter(c => c.fabric === 'feed').map(c => c.side)).filter(Boolean))].sort().map((t, i) => `<span><i class="sw" style="background:${['var(--gpu)', 'var(--ib)', 'var(--c2)', 'var(--eth)', 'var(--stor)', 'var(--oob)', 'var(--srv)', 'var(--pwr)'][i % 8]}"></i>Busway train ${esc(t)}</span>`).join('') : (L.hall.rows || []).some(r => (r.busways || []).length) ? `<span><i class="sw" style="background:var(--pwr);opacity:.6"></i>Overhead busway</span>` : ''}`;
    k.innerHTML = h;
  }
  const SEQ = ['#cce3fd', '#9dc8f7', '#6aabf1', '#338ced', '#2370cd', '#1757ac', '#0e3d7e'];
  function seqColor(v) { v = Math.max(0, Math.min(1, v || 0)); return SEQ[Math.min(SEQ.length - 1, Math.round(v * (SEQ.length - 1)))]; }
  function floorSVG() {
    const H = L.hall, ext = H.extent_mm, pad = 900;
    const sel = S.rack, links = {};
    if (S.dev && cablesBy[S.dev]) cablesBy[S.dev].forEach(c => { const far = c.a === S.dev ? c.b : c.a; const fr = dev[far]?.rack; if (fr) links[fr] = (links[fr] || 0) + 1; });
    let s = `<svg id="floor" viewBox="${-pad} ${-pad - 500} ${ext.w + pad * 2} ${ext.d + pad * 2 + 500}" preserveAspectRatio="xMidYMid meet">`;
    s += `<rect x="-120" y="-120" width="${ext.w + 240}" height="${ext.d + 240}" fill="var(--frame)" rx="20"/><rect x="0" y="0" width="${ext.w}" height="${ext.d}" fill="var(--sheet)"/><rect x="0" y="0" width="${ext.w}" height="${ext.d}" fill="url(#tiles)"/>`;
    // overall dimension
    s += `<g stroke="var(--ink-3)" stroke-width="14" fill="none"><path d="M0 -380V-240M${ext.w} -380V-240M0 -310H${ext.w}"/></g><text x="${ext.w / 2}" y="-380" text-anchor="middle" style="font:500 190px var(--f-num);fill:var(--ink-3)">${fx(ext.w / 1000, 1)} m</text>`;
    s += `<g stroke="var(--ink-3)" stroke-width="14" fill="none"><path d="M${ext.w + 240} 0H${ext.w + 380}M${ext.w + 240} ${ext.d}H${ext.w + 380}M${ext.w + 310} 0V${ext.d}"/></g><text transform="translate(${ext.w + 560} ${ext.d / 2}) rotate(90)" text-anchor="middle" style="font:500 190px var(--f-num);fill:var(--ink-3)">${fx(ext.d / 1000, 1)} m</text>`;
    (H.aisles || []).forEach(a => {
      const hot = a.kind === 'hot', w = a.x1 - a.x0, h = a.y1 - a.y0;
      s += `<rect x="${a.x0}" y="${a.y0}" width="${w}" height="${h}" fill="var(--${hot ? 'hot' : 'cold'})"/>`;
      const lab = `${hot ? 'HOT' : 'COLD'} AISLE ${a.id}${a.contained ? ' · CONTAINED' : ''}`;
      s += `<text x="${a.x0 + 220}" y="${a.y0 + h / 2 + 60}" style="font:600 170px var(--f-ui);letter-spacing:30px;fill:var(--${hot ? 'hot' : 'cold'}-ink)" opacity=".85">${lab}</text>`;
      // airflow arrows
      if (false) s += hot
        ? `<path d="M${x} ${a.y0 + h / 2 - 160}l0 -0M${x - 120} ${a.y0 + h / 2}h240" stroke="var(--hot-ink)" stroke-width="22" opacity=".35"/><path d="M${x} ${a.y0 + 120}v${h - 240}" stroke="var(--hot-ink)" stroke-width="22" stroke-dasharray="40 40" opacity=".35"/>`
        : '';
      if (a.contained) {
        s += `<rect x="${a.x0}" y="${a.y0}" width="${w}" height="${h}" fill="url(#hatch)"/>`;
        s += `<rect x="${a.x0 - 25}" y="${a.y0 - 25}" width="${w + 50}" height="${h + 50}" fill="none" stroke="var(--contain)" stroke-width="50"/>`;
        // end doors (swing arcs)
        [[a.x0, 1], [a.x1, -1]].forEach(([x, dir]) => {
          const d = h / 2;
          s += `<path d="M${x} ${a.y0}l${-dir * d} 0" stroke="var(--contain)" stroke-width="30"/><path d="M${x - dir * d} ${a.y0}A${d} ${d} 0 0 ${dir > 0 ? 0 : 1} ${x} ${a.y0 + d}" fill="none" stroke="var(--contain)" stroke-width="12" stroke-dasharray="40 30"/>`;
          s += `<path d="M${x} ${a.y1}l${-dir * d} 0" stroke="var(--contain)" stroke-width="30"/><path d="M${x - dir * d} ${a.y1}A${d} ${d} 0 0 ${dir > 0 ? 1 : 0} ${x} ${a.y1 - d}" fill="none" stroke="var(--contain)" stroke-width="12" stroke-dasharray="40 30"/>`;
        });
      }
    });
    (H.rows || []).forEach(rw => {
      const first = rackBy[rw.racks[0]]?.position; if (!first) return;
      s += `<text x="${first.x_mm - 250}" y="${first.y_mm + (first.d_mm || 1200) / 2 + 90}" text-anchor="end" style="font:600 260px var(--f-num);fill:var(--ink-3)">${esc(rw.id)}</text>`;
      if (rw.length_mm != null) { const over = H.max_row_length_mm && rw.length_mm > H.max_row_length_mm + 1e-6, lp = rw.length_parts || {};
        s += `<text x="${first.x_mm - 250}" y="${first.y_mm + (first.d_mm || 1200) / 2 + 300}" text-anchor="end" style="font:600 130px var(--f-num);fill:${over ? 'var(--bad)' : 'var(--ink-3)'}">${fx(rw.length_mm / 1000, 2)} m<title>row ${esc(rw.id)}: ${fx(rw.length_mm / 1000, 2)} m = racks ${fmt((lp.racks_mm || 0) / 1000, 2)} m + CDUs ${fmt((lp.cdus_mm || 0) / 1000, 2)} m + end clearance ${fmt((lp.end_clearance_mm || 0) / 1000, 2)} m${H.max_row_length_mm ? ' · limit ' + fx(H.max_row_length_mm / 1000, 2) + ' m' : ''}</title></text>`; }
    });
    // link lines
    if (S.dev && dev[S.dev]?.rack && rackBy[dev[S.dev].rack]?.position) {
      const c0 = rc(rackBy[dev[S.dev].rack]);
      Object.entries(links).forEach(([rid, n]) => {
        const r = rackBy[rid]; if (!r?.position || rid === dev[S.dev].rack) return;
        const c1 = rc(r), mx = (c0[0] + c1[0]) / 2, my = Math.min(c0[1], c1[1]) - 500 - Math.abs(c0[0] - c1[0]) * .08;
        s += `<path d="M${c0[0]} ${c0[1]}Q${mx} ${my} ${c1[0]} ${c1[1]}" fill="none" stroke="var(--accent)" stroke-width="${Math.min(90, 18 + n * 6)}" opacity=".75" stroke-linecap="round"/>`;
      });
    }
    racks.forEach(r => {
      const p = r.position; if (!p) return;
      const w = p.w_mm || H.rack_w_mm || 600, d = p.d_mm || H.rack_d_mm || 1200, t = rackType(r), tt = r.totals || {};
      let fill, tc;
      if (S.colour === 'type') { fill = cv(t._cat); tc = ink(t._cat); }
      else if (S.colour === 'margin') { const pr = (L.thermal.per_rack || {})[r.id]; const m = pr && pr.margin_c; fill = m == null ? 'var(--sheet-2)' : m < 0 ? 'var(--bad)' : seqColor(1 - Math.min(1, m / 12)); tc = m != null && (m < 0 || m < 6) ? '#fff' : '#14171a'; }
      else if (S.colour === 'su') { const k = suKey(r); fill = k == null ? 'var(--sheet-2)' : Array.isArray(r.su) ? 'url(#hatch)' : SUPAL[(k - 1) % SUPAL.length]; tc = k == null || Array.isArray(r.su) ? 'var(--ink-2)' : '#fff'; }
      else if (S.colour === 'floor') { const v = floorKg(r) / floorMax(); fill = seqColor(v); tc = v > .45 ? '#fff' : '#14171a'; }
      else { const v = S.colour === 'load' ? (tt.design_kw || 0) / (r.power_limit_kw || tt.limit_kw || tt.design_kw || 1) : (tt.design_kw ? (tt.to_liquid_kw || 0) / tt.design_kw : 0); fill = seqColor(v); tc = v > .45 ? '#fff' : '#14171a'; }
      const dim = (S.ftype && r.type !== S.ftype) || (S.dev && dev[S.dev]?.rack !== r.id && !links[r.id]);
      const fy = p.front === 'S' ? p.y_mm + d - 70 : p.y_mm;
      s += `<g class="r-rect${sel === r.id ? ' sel' : ''}${dim ? ' dim' : ''}" data-rack="${esc(r.id)}">
        <rect class="body" x="${p.x_mm + 15}" y="${p.y_mm + 15}" width="${w - 30}" height="${d - 30}" fill="${fill}" stroke="var(--ink)" stroke-width="10" rx="18"/>
        <rect x="${p.x_mm + 15}" y="${fy}" width="${w - 30}" height="70" fill="var(--frame)"/>
        <text x="${p.x_mm + w / 2}" y="${p.y_mm + d / 2 - 40}" text-anchor="middle" fill="${tc}" style="font:600 150px var(--f-num)">${esc(r.id)}</text>
        <text x="${p.x_mm + w / 2}" y="${p.y_mm + d / 2 + 120}" text-anchor="middle" fill="${tc}" style="font:500 105px var(--f-num)" opacity=".92">${fmt(tt.design_kw, 1)}kW</text>
        <text x="${p.x_mm + w / 2}" y="${p.y_mm + d / 2 + 250}" text-anchor="middle" fill="${tc}" style="font:500 90px var(--f-ui)" opacity=".75">${esc(t.id)}${links[r.id] ? ' · ' + links[r.id] + ' links' : ''}</text>
        ${r.network ? (() => { const by_ = p.front === 'S' ? p.y_mm + 100 : p.y_mm + d - 250; return `<rect x="${p.x_mm + 30}" y="${by_}" width="${w - 60}" height="140" rx="16" fill="${NETCOL[r.network.tier] || 'var(--ink-3)'}" stroke="var(--sheet)" stroke-width="8"/><text x="${p.x_mm + w / 2}" y="${by_ + 100}" text-anchor="middle" fill="#fff" style="font:700 ${netBadge(r.network).length > 9 ? 70 : 82}px var(--f-num)">${esc(netBadge(r.network))}</text>`; })() : ''}
        ${S.colour === 'margin' && L.thermal && (L.thermal.per_rack || {})[r.id] && L.thermal.per_rack[r.id].stale ? `<rect x="${p.x_mm + 15}" y="${p.y_mm + 15}" width="${w - 30}" height="${d - 30}" fill="url(#hatch)" opacity=".5" pointer-events="none"/>` : ''}
        ${S.colour === 'margin' && L.thermal && (L.thermal.hot_spots || []).includes(r.id) ? `<rect x="${p.x_mm - 10}" y="${p.y_mm - 10}" width="${w + 20}" height="${d + 20}" fill="none" stroke="var(--accent)" stroke-width="45" rx="24"/>` : ''}
        ${S.colour === 'margin' && L.thermal && (L.thermal.per_rack || {})[r.id] ? `<text x="${p.x_mm + w / 2}" y="${p.y_mm + d - 80}" text-anchor="middle" fill="${tc}" style="font:600 95px var(--f-num)">${fx(L.thermal.per_rack[r.id].margin_c, 1)}K</text>` : ''}
        ${stN(r) ? `<rect x="${p.x_mm + w - 230}" y="${p.y_mm + 40}" width="200" height="120" rx="14" fill="var(--stor)" stroke="var(--ink)" stroke-width="8"/><text x="${p.x_mm + w - 130}" y="${p.y_mm + 130}" text-anchor="middle" style="font:700 80px var(--f-num);fill:#14171a">S${stN(r)}</text>` : ''}
        <title>${esc(r.id)} · type ${esc(t.id)} · ${r.network ? esc(r.title || '') + ' · ' : ''}${esc(suOf(r))} · ${fmt(tt.design_kw, 1)} kW design / ${fmt(r.power_limit_kw, 0)} kW limit · ${fmt(tt.weight_kg, 0)} kg${stN(r) ? ' · ' + stN(r) + ' storage nodes' : ''}</title></g>`;
    });
    if (S.colour === 'su') suList().forEach(k => {
      const rs = racks.filter(r => r.position && [].concat(r.su ?? []).includes(k)); if (!rs.length) return;
      const byRow = by(rs, r => r.position.row);
      Object.values(byRow).forEach(l => { const x0 = Math.min(...l.map(r => r.position.x_mm)) - 40, x1 = Math.max(...l.map(r => r.position.x_mm + (r.position.w_mm || 600))) + 40, y0 = l[0].position.y_mm - 40, y1 = y0 + (l[0].position.d_mm || 1200) + 80;
        s += `<rect x="${x0}" y="${y0}" width="${x1 - x0}" height="${y1 - y0}" rx="30" fill="none" stroke="${SUPAL[(k - 1) % SUPAL.length]}" stroke-width="40" stroke-dasharray="120 60"/><text x="${x0 + 30}" y="${y0 - 40}" style="font:700 150px var(--f-num);fill:${SUPAL[(k - 1) % SUPAL.length]}">SU ${k}</text>`; });
    });
    const TRN = [...new Set((H.busways || []).map(b => b.side).concat((L.cables || []).filter(c => c.fabric === 'feed').map(c => c.side)).filter(Boolean))].sort();
    const TPAL = ['var(--gpu)', 'var(--ib)', 'var(--c2)', 'var(--eth)', 'var(--stor)', 'var(--oob)', 'var(--srv)', 'var(--pwr)'];
    if ((H.busways || []).some(b => b.y_mm != null)) H.busways.forEach(b => {
      const col = TPAL[Math.max(0, TRN.indexOf(b.side)) % TPAL.length];
      s += `<g class="r-rect" data-dev="${esc(b.id)}"><line x1="${b.x0}" x2="${b.x1}" y1="${b.y_mm}" y2="${b.y_mm}" stroke="${col}" stroke-width="22" stroke-dasharray="140 50" opacity=".6"/><text x="${b.x1 + 60}" y="${b.y_mm + 30}" style="font:600 90px var(--f-num);fill:${col}">${esc(b.side || '')}</text><title>${esc(b.id)} · train ${esc(b.side || '?')} · ${esc(b.kind || 'busway')}</title></g>`;
    });
    else (H.rows || []).forEach(rw => {
      const bws = rw.busways || []; if (!bws.length || rw.x0 == null) return;
      bws.forEach((b, i) => { const y = rw.y0 + (rw.y1 - rw.y0) * (bws.length === 1 ? .5 : .1 + .8 * i / (bws.length - 1));
        s += `<g class="r-rect" data-dev="${esc(b)}"><line x1="${rw.x0 - 150}" x2="${rw.x1 + 150}" y1="${y}" y2="${y}" stroke="var(--pwr)" stroke-width="18" stroke-dasharray="120 50" opacity=".8"/><title>${esc(b)} overhead busway</title></g>`; });
    });
    (H.cdus || []).forEach(c => {
      const w = c.w_mm || 600, d = c.d_mm || 1200;
      s += `<g class="r-rect" ${dev[c.id] ? `data-dev="${esc(c.id)}"` : ''}><rect x="${c.x_mm}" y="${c.y_mm}" width="${w}" height="${d}" rx="18" fill="var(--cool)" stroke="var(--ink)" stroke-width="10"/><text x="${c.x_mm + w / 2}" y="${c.y_mm + d / 2 + 40}" text-anchor="middle" fill="#fff" style="font:600 110px var(--f-num)">${esc(c.id)}</text></g>`;
    });
    return s + `</svg>`;
  }
  const rc = r => [r.position.x_mm + (r.position.w_mm || 600) / 2, r.position.y_mm + (r.position.d_mm || 1200) / 2];
  function wireFloor() {
    const svg = document.getElementById('floor'); if (!svg) return;
    const base = svg.getAttribute('viewBox').split(' ').map(Number);
    if (!vb) vb = base.slice();
    const apply = () => {
      svg.setAttribute('viewBox', vb.join(' '));
      const mmpx = vb[2] / svg.clientWidth * Math.max(1, (vb[3] / vb[2]) / (svg.clientHeight / svg.clientWidth));
      const len = [250, 500, 1000, 2000, 5000, 10000, 20000].find(m => m / mmpx >= 50) || 20000;
      const el = document.getElementById('scale-l'), bar = el && el.previousElementSibling;
      if (el) { el.textContent = len >= 1000 ? len / 1000 + ' m' : len + ' mm'; bar.style.width = Math.round(len / mmpx) + 'px'; }
    };
    apply();
    const zoom = (f, cx, cy) => { const nw = vb[2] / f, nh = vb[3] / f; vb = [cx - (cx - vb[0]) / f, cy - (cy - vb[1]) / f, nw, nh]; apply(); };
    const toSvg = (ex, ey) => { const pt = svg.createSVGPoint(); pt.x = ex; pt.y = ey; return pt.matrixTransform(svg.getScreenCTM().inverse()); };
    svg.addEventListener('wheel', ev => { ev.preventDefault(); const p = toSvg(ev.clientX, ev.clientY); zoom(ev.deltaY < 0 ? 1.15 : 1 / 1.15, p.x, p.y); }, {passive: false});
    let drag = null, moved = false;
    svg.addEventListener('pointerdown', ev => { drag = {x: ev.clientX, y: ev.clientY, vb: vb.slice()}; moved = false; });
    svg.addEventListener('pointermove', ev => {
      if (!drag) return;
      const dx = ev.clientX - drag.x, dy = ev.clientY - drag.y;
      if (Math.abs(dx) + Math.abs(dy) > 4) { moved = true; svg.classList.add('drag'); }
      if (!moved) return;
      const k = vb[2] / svg.clientWidth * Math.max(1, (vb[3] / vb[2]) / (svg.clientHeight / svg.clientWidth));
      vb = [drag.vb[0] - dx * k, drag.vb[1] - dy * k, vb[2], vb[3]]; apply();
    });
    const end = () => { drag = null; svg.classList.remove('drag'); };
    svg.addEventListener('pointerup', end); svg.addEventListener('pointerleave', end);
    svg.addEventListener('click', ev => { if (moved) { ev.stopPropagation(); ev.preventDefault(); moved = false; } }, true);
    document.querySelectorAll('[data-zoom]').forEach(b => b.onclick = () => {
      if (b.dataset.zoom === 'fit') { vb = base.slice(); apply(); return; }
      zoom(+b.dataset.zoom, vb[0] + vb[2] / 2, vb[1] + vb[3] / 2);
    });
    floorKey();
  }

  /* ---------- rack types ---------- */
  function powerTable(t, qty) {
    const lim = t.power_limit_kw ?? t.totals?.power_limit_kw ?? t.totals?.limit_kw ?? (rackBy[(t.members || [])[0]] || {}).power_limit_kw;
    const row = (k, v, d = 1, unit = 'kW', cls = '') => `<tr class="${cls}"><td>${k}</td><td class="n">${v == null ? '—' : fx(v, d)}${v == null ? '' : ' ' + unit}</td>${qty ? `<td class="n2">${v == null || unit !== 'kW' ? '' : fmt(v * qty, 0)}</td>` : ''}</tr>`;
    const tt = t.totals || {};
    const u = lim ? (tt.design_kw || 0) / lim : null;
    return `<table class="pw"><tr><th></th><th>per rack</th>${qty ? `<th>× ${qty}</th>` : ''}</tr>
      ${row('Equipment nameplate', tt.nameplate_kw, 2)}
      ${row('Max demand' + (partial(tt) && tt.max_demand_kw != null ? ' (partial)' : ''), tt.max_demand_kw, 2)}
      ${row('Typical' + ((tt.typical_unpublished || []).length ? ' (partial)' : ''), tt.typical_kw, 2, 'kW', 'sub')}
      <tr><td>Derated by</td><td class="n">${pct(tt.derating ?? t.derating)}</td>${qty ? '<td></td>' : ''}</tr>
      ${row('Cabinet design load', tt.design_kw, 2, 'kW', 'em')}
      ${row('Distribution sizing', tt.distribution_kw, 2)}
      ${row('Cabinet power limit', lim, 0)}
      ${row('Heat to liquid', tt.to_liquid_kw, 1)}
      ${row('Heat to air', tt.to_air_kw, 1)}
      <tr><td>DLC capture</td><td class="n">${pct(t.dlc_capture ?? (rackBy[(t.members || [])[0]] || {}).dlc_capture)}</td>${qty ? '<td></td>' : ''}</tr>
    </table>${u != null ? `<div class="meter" title="design ${fx(tt.design_kw, 1)} of ${fmt(lim, 0)} kW"><i style="width:${Math.min(100, u * 100)}%;background:${u > 1 ? 'var(--bad)' : u > .9 ? 'var(--warn)' : 'var(--gpu)'}"></i></div><div class="note" style="margin-top:3px">${pct(u)} of cabinet limit (design)${(tt.distribution_kw || 0) > lim ? ` · <span style="color:var(--warn)">distribution ${fx(tt.distribution_kw, 1)} kW exceeds limit</span>` : ''}</div>` : ''}`;
  }
  function fitTable(t) {
    const tt = t.totals || {};
    const blanks = (t.slots || []).filter(s => s.role === 'blank').reduce((a, s) => a + s.ru, 0);
    return `<table class="pw" style="margin-top:10px"><tr><th>Fit</th><th></th></tr>
      <tr><td>U used (equipment)</td><td class="n">${(t.slots || []).filter(s => s.role !== 'blank').reduce((a, s) => a + s.ru, 0)} / ${t.rack_u}</td></tr>
      <tr><td>U blanked</td><td class="n">${blanks || tt.u_blanked || 0}</td></tr>
      <tr><td>Equipment weight</td><td class="n">${fmt(tt.weight_kg, 1)} kg</td></tr>
      ${tt.weight_kg_incl_0u && tt.weight_kg_incl_0u !== tt.weight_kg ? `<tr><td>incl. 0U items</td><td class="n">${fmt(tt.weight_kg_incl_0u, 1)} kg</td></tr>` : ''}
      ${weightRows(tt)}
      <tr><td>Fit</td><td class="n"><span class="st ${statusCls(tt.fit || 'OK')}">${statusIcon(tt.fit || 'OK')} ${esc(tt.fit || 'OK')}</span></td></tr></table>`;
  }
  const pv = (o, k) => o == null ? null : o[k] != null ? {v: o[k], p: false} : o[k + '_partial'] != null ? {v: o[k + '_partial'], p: true} : null;
  const pfmt = (x, u, d = 0) => x == null ? '—' : `${x.p ? '≥ ' : ''}${fmt(x.v, d)} ${u}`;
  function weightRows(tt) {
    if (tt.weight_rack_kg === undefined && tt.weight_operating_kg === undefined && !tt.floor) return '';
    const f = tt.floor || {}, rr = f.rack_rating_kg, op = pv(tt, 'weight_operating_kg');
    return `${tt.weight_frame_kg != null ? `<tr class="sub"><td>Rack frame</td><td class="n">${fmt(tt.weight_frame_kg, 0)} kg</td></tr>` : ''}
      <tr><td>Rack weight (dry)</td><td class="n">${pfmt(pv(tt, 'weight_rack_kg'), 'kg')}</td></tr>
      <tr class="em"><td>Operating weight</td><td class="n">${pfmt(op, 'kg')}</td></tr>
      ${rr ? `<tr><td>Frame static rating</td><td class="n" style="${op && op.v > rr ? 'color:var(--bad)' : ''}">${fmt(rr, 0)} kg</td></tr>` : ''}
      <tr><td>Floor load, footprint</td><td class="n">${pfmt(pv(f, 'kg_m2'), 'kg/m²')}</td></tr>
      <tr><td>Floor load, bay incl. aisles</td><td class="n">${pfmt(pv(f, 'kg_m2_bay'), 'kg/m²')}</td></tr>
      <tr><td>Point load (÷${fmt(f.point_divisor || 3, 0)})</td><td class="n">${pfmt(pv(f, 'point_load_kg'), 'kg')}</td></tr>
      ${(tt.weight_unpublished || []).length ? `<tr class="sub"><td colspan="2">no published weight: ${esc(tt.weight_unpublished.join(', '))}</td></tr>` : ''}`;
  }
  const SUPAL = ['var(--gpu)', 'var(--c2)', 'var(--eth)', 'var(--stor)', 'var(--srv)', 'var(--ib)', 'var(--pwr)', 'var(--oob)'];
  const suKey = r => r.su == null ? null : Array.isArray(r.su) ? r.su[0] : r.su;
  const suList = () => [...new Set(racks.flatMap(r => r.su == null ? [] : [].concat(r.su)))].sort((a, b) => a - b);
  const suOf = r => r.su == null ? 'cluster-wide' : Array.isArray(r.su) ? 'SU ' + r.su.join('+') : 'SU ' + r.su;
  /* network racks (racks[].network): tier and scope */
  const NETCOL = {leaf: 'var(--accent)', spine: 'var(--frame)', core: 'var(--pwr)', mixed: 'var(--ink-3)'};
  const NETNAME = {leaf: 'Leaf', spine: 'Spine', core: 'Core', mixed: 'Mixed'};
  const suSpan = l => { l = [...(l || [])].sort((a, b) => a - b); if (!l.length) return ''; return l.length > 2 && l[l.length - 1] - l[0] === l.length - 1 ? l[0] + '-' + l[l.length - 1] : l.join(','); };
  const netScope = n => n.scope === 'su' ? 'SU ' + n.su : n.scope === 'pod' ? 'pod · SUs ' + suSpan(n.sus) : n.group === 'all' ? 'cluster · all switches' : 'cluster';
  const netBadge = n => ({leaf: 'LEAF', spine: 'SPINE', core: 'CORE', mixed: 'NET'}[n.tier] || String(n.tier).toUpperCase()) + (n.scope === 'su' ? ' SU' + n.su : n.scope === 'pod' ? ' SU' + suSpan(n.sus) : n.group === 'all' ? ' ALL' : n.tier === 'leaf' ? ' CL' : '');
  const netRacks = racks.filter(r => r.network);
  const stN = r => { const st = X.storage && X.storage.devices; if (!st || !st.size) return 0; return devs.filter(d => d.rack === r.id && st.has(d.id)).length; };
  function typeSU(t, short) {
    const su = [...new Set(t.members.flatMap(m => { const r = rackBy[m]; return !r || r.su == null ? ['—'] : [].concat(r.su); }))];
    if (!racks.some(r => r.su != null)) return '';
    const nums = su.filter(x => x !== '—').sort((a, b) => a - b), cw = su.includes('—');
    const txt = nums.length ? 'SU ' + (nums.length > 2 && nums[nums.length - 1] - nums[0] === nums.length - 1 ? nums[0] + '-' + nums[nums.length - 1] : nums.join(',')) : '';
    const s2 = [txt, cw ? 'cluster-wide' : ''].filter(Boolean).join(' · ');
    return short ? `<div class="mem" style="text-align:right">${esc(s2)}</div>` : `<span style="display:block;margin-top:3px;font:500 10.5px var(--f-num);color:var(--ink-2)">${esc(s2)}</span>`;
  }
  const floorKg = r => { const x = pv((r.totals || {}).floor, 'kg_m2'); return x ? x.v : 0; };
  let _fm = null;
  const floorMax = () => _fm || (_fm = ((L.hall || {}).floor || {}).rating_kg_m2 || Math.max(1, ...racks.map(floorKg)));
  function contents(t) {
    const c = {};
    (t.slots || []).concat(t.zero_u || []).forEach(s => { if (s.role === 'blank') return; const k = s.equipment; c[k] = c[k] || {n: 0, role: s.role}; c[k].n++; });
    return `<div class="legend" style="margin-top:10px;gap:4px 10px">${Object.entries(c).map(([k, v]) => { const e = eqOf(k); return `<span><i class="sw" style="background:${cv(catKey(e.category))}"></i><b class="mono">${v.n}×</b> ${esc(e.model || k)}</span>`; }).join('')}</div>`;
  }
  function typesView() {
    if (!types.length) return `<div class="empty">No rack_types in this layout.</div>`;
    const legend = `<div class="legend" style="margin-bottom:12px">${CATS.filter(([k]) => types.some(t => (t.slots || []).some(s => catKey(eqOf(s.equipment).category) === k))).map(([k, n]) => `<span><i class="sw" style="background:${cv(k)};${k === 'blank' ? 'border:1px solid var(--blank-line)' : ''}"></i>${n}</span>`).join('')}<span class="note">Hover an item to magnify it; click for detail.</span></div>`;
    return `<div class="sec-h"><h2>${types.length} rack types, ${racks.length} racks</h2><span class="note">Elevations drawn to scale, front view. Totals per rack and for all members.</span></div>${legend}
    <div class="types">${types.map(t => `<div class="type" data-type="${esc(t.id)}">
      <div class="th"><div class="id" style="background:${cv(t._cat)};color:${ink(t._cat)}">${esc(t.id)}</div><div class="mid"><div class="t1">${esc(t.title)}</div>
      <div class="t2">${t.members.map(m => `<span class="chip click" data-rack="${esc(m)}">${esc(m)}</span>`).join('')}</div></div>
      <div class="qty"><b>${t.members.length}</b><span>racks</span>${typeSU(t)}</div></div>
      <div class="tb"><div class="ev">${elevSVG(Object.assign({}, t, {id: t.id}), {px: 11})}</div>
      <div class="dat">${powerTable(t, t.members.length)}${fitTable(t)}${contents(t)}</div></div></div>`).join('')}</div>`;
  }

  /* ---------- side panel ---------- */
  function openPanel() { panel.classList.add('on'); scrim.classList.add('on'); }
  function closePanel() { panel.classList.remove('on'); scrim.classList.remove('on'); S.rack = S.dev = S.eq = null; dispose3d(); syncHash(); if (S.tab === 'floor' && !S.hall3d) render(); }
  function renderPanel() {
    if (!S.rack && S.dev && dev[S.dev]) {  // hall-level device (CDU, busway): no elevation
      const d = dev[S.dev];
      panel.querySelector('.crumbs').innerHTML = `<a data-act="close">Floor</a> › <span>${esc(d.location || 'hall')}${d.row ? ' row ' + esc(d.row) : ''}</span> › <b>${esc(d.id)}</b>`;
      panel.querySelector('.p-elev').innerHTML = '';
      panel.querySelector('.p-elev').style.display = 'none';
      dispose3d();
      const det = panel.querySelector('.p-det'); det.innerHTML = deviceDetail(d); det.scrollTop = 0; mount3dFor(d.equipment);
      return;
    }
    panel.querySelector('.p-elev').style.display = '';
    if (!S.rack) return;
    const r = rackBy[S.rack]; if (!r) return;
    const t = rackType(r);
    const d = S.dev ? dev[S.dev] : null;
    panel.querySelector('.crumbs').innerHTML = `<a data-act="close">Floor</a> › <a data-rack="${esc(r.id)}">${esc(r.id)}</a> <span class="chip">${esc(t.id)}</span>${d ? ` › <b>${esc(d.id)}</b>` : S.eq ? ` › <b>U${S.eq.u}</b>` : ''}`;
    const pe = panel.querySelector('.p-elev');
    pe.innerHTML = elevSVG(r, {px: innerWidth < 700 ? 12 : 14});
    wireElev(pe);
    const det = panel.querySelector('.p-det');
    dispose3d();
    det.innerHTML = d ? deviceDetail(d) : S.eq ? slotDetail(r, S.eq) : rackDetail(r);
    if (X.after) X.after(panel);
    det.scrollTop = 0;
    if (d) mount3dFor(d.equipment);
    else if (!S.eq && (opts.racks3d || {})[t.id] && document.getElementById('m3d-rack')) mount3d('m3d-rack', {glb: opts.racks3d[t.id], up: 'y', note: 'rack type ' + t.id, dist: 1.2});  // 3D rack loads with the panel
    const selEl = pe.querySelector('.itm.sel'); if (selEl) { const bb = selEl.getBBox(); pe.scrollTop = Math.max(0, bb.y - pe.clientHeight / 2); }
  }
  function rackDetail(r) {
    const t = rackType(r), tt = r.totals || {}, p = r.position || {};
    const rows = (r.slots || []).filter(s => s.role !== 'blank').map(s => {
      const e = eqOf(s.equipment), k = catKey(e.category), did = slotDevice(r.id, s);
      return `<tr class="clk" ${did ? `data-dev="${esc(did)}"` : `data-slot="${s.u}"`}><td class="mono">U${s.u}${s.ru > 1 ? '-' + (s.u + s.ru - 1) : ''}</td><td><i class="sw" style="background:${cv(k)};display:inline-block;margin-right:6px;vertical-align:-1px"></i>${esc(e.model || s.equipment)}</td><td>${esc(s.role)}</td><td class="n">${fx(e.power?.nameplate_kw, 2)}</td><td class="n">${fmt(e.weight_kg, 1)}</td></tr>`;
    }).join('');
    const z = (r.zero_u || []).map(s => { const e = eqOf(s.equipment); return `<tr ${s.device ? `class="clk" data-dev="${esc(s.device)}"` : ''}><td class="mono">0U</td><td><i class="sw" style="background:${cv(catKey(e.category))};display:inline-block;margin-right:6px"></i>${esc(e.model || s.equipment)}</td><td>${esc(s.role)}</td><td class="n">${fx(e.power?.nameplate_kw, 2)}</td><td class="n">${fmt(e.weight_kg, 1)}</td></tr>`; }).join('');
    return `<div class="d-head"><div class="cat" style="background:${cv(t._cat)}"></div><div><div class="meta"><span>RACK</span><span>type ${esc(t.id)} (×${t.members?.length || 1})</span>${r.network ? `<span style="color:${NETCOL[r.network.tier] || ''}">${esc(NETNAME[r.network.tier] || r.network.tier)} · ${esc(netScope(r.network))} · ${esc((r.network.fabrics || []).map(f => fabLabel(f)).join(', '))}</span>` : ''}${p.row ? `<span>row ${esc(p.row)} · position ${p.index} · front ${esc(p.front)}</span>` : ''}</div><h2>${esc(r.id)} · ${esc(r.title || '')}</h2></div></div>
      <div class="pgrid">${(() => { const P = tt.prov || {}, pb = (f, dflt) => P[f] ? Object.assign({note: (P[f].counts ? Object.entries(P[f].counts).map(([c, n]) => n + ' ' + c).join(', ') : '') + (dflt ? ' · ' + dflt : '')}, P[f]) : dflt;
        return tile('Nameplate', tt.nameplate_kw, 'kW', pb('nameplate_kw')) + tile('Max demand', tt.max_demand_kw, 'kW', pb('max_demand_kw', tt.max_demand_kw == null ? 'not published' : partial(tt) ? 'excludes ' + ((tt.max_demand_unpublished || []).join(', ') || 'unpublished items') : '')) + tile('Derating', tt.derating == null ? null : tt.derating * 100, '%', pb('derating')) + tile('Design load', tt.design_kw, 'kW', pb('design_kw')) + tile('Distribution', tt.distribution_kw, 'kW', '× 1.125 nameplate') + tile('Limit', r.power_limit_kw ?? tt.limit_kw, 'kW', '', `rack|${r.id}|power_limit_kw`) + tile('To liquid', tt.to_liquid_kw, 'kW', pb('to_liquid_kw')) + tile('To air', tt.to_air_kw, 'kW', pb('to_air_kw')) + tile('Weight', tt.weight_kg, 'kg', pb('weight_kg')); })()}</div>
      ${powerTable(Object.assign({}, r, {totals: tt}), 0).replace(/^<table[\s\S]*?<\/table>/, '')}
      ${(opts.racks3d || {})[t.id] ? `<div class="blk"><h3>3D rack</h3><div class="m3d" id="m3d-rack" style="height:360px"><div class="msg"><div>Loading 3D rack ${esc(t.id)}…<div class="note">assembled from the item models; items without a model are grey boxes</div></div></div></div></div>` : ''}
      ${X.power ? X.power.rackBlock(r) : ''}
      <div class="blk"><h3>Contents</h3><table class="t"><tr><th>U</th><th>Item</th><th>Role</th><th class="n">kW np</th><th class="n">kg</th></tr>${rows}${z}</table></div>
      <div class="blk">${fitTable(Object.assign({}, r, {totals: tt}))}</div>`;
  }
  function tile(k, v, u, b = '', ovk = '') {
    const pc = provConf(b);
    return `<div><div class="k">${k}${pc ? ' ' + provMark(pc, b) : ''}</div><div class="v ${v == null ? 'na' : ''} ${pc ? 'pv-v pv-' + pc : ''}" ${ovk ? `data-ovk="${esc(ovk)}" data-orig="${v ?? ''}" data-unit="${esc(u)}"` : ''}>${v == null ? '—' : fmt(v, v >= 100 ? 0 : 1)}${v == null ? '' : `<small>${u}</small>`}</div>${b ? `<div class="b">${esc(typeof b === 'object' ? [b.note, [].concat(b.src || []).join(', ')].filter(Boolean).join(' · ') : String(b).replace(/^[a-z_]+:\s*/, ''))}</div>` : ''}</div>`;
  }
  const PROVS = ['published', 'vendor', 'quoted', 'distributor', 'derived', 'estimate', 'copied', 'allowance', 'not_published', 'unpublished', 'partial', 'user'];
  function provConf(b) { if (!b) return null; if (typeof b === 'object') return b.conf || null; const m = String(b).match(/^([a-z_]+)\s*[:(]/); return m && PROVS.includes(m[1]) ? m[1] : null; }
  const PGLYPH = {derived: 'ƒ', estimate: '~', copied: '⧉', allowance: '≈', not_published: 'n/p', unpublished: 'n/p', partial: '≥', user: '✎'};
  function provMark(c, b) { if (!PGLYPH[c]) return ''; const t = typeof b === 'object' ? [b.conf, b.src, b.note].filter(Boolean).join(' · ') : String(b || c); return `<span class="pv pv-${c}" title="${esc(t)}">${PGLYPH[c]}</span>`; }
  RA.provConf = provConf; RA.provMark = provMark;
  function eqBlocks(e) {
    const ph = e.physical || {}, th = e.thermal || {}, co = e.cooling || {}, cp = e.compute || {};
    const kv = [['Vendor / model', `${e.vendor || ''} ${e.model || ''}`], ['Part numbers', (e.part_numbers || []).join(', ')], ['Category', e.category], ['Form', e.form],
      ['Rack units', e.ru ? e.ru + 'U' : ''], ['Envelope (w×d×h)', e.envelope_mm ? `${e.envelope_mm.w} × ${e.envelope_mm.d} × ${e.envelope_mm.h} mm` : ''], ['Weight', e.weight_kg ? e.weight_kg + ' kg' : ''],
      ['GPUs', e.gpus ? `${e.gpus.count}× ${e.gpus.model || ''}${e.gpus.hbm_gb ? ' · ' + e.gpus.hbm_gb + ' GB' : ''}` : ''], ['CPU', cp.cpu ? (cp.cpu.model || cp.cpu.count && `${cp.cpu.count}× ${cp.cpu.model || ''}` || '') : ''],
      ['Cooling', [co.method || th.cooling_method, co.airflow || th.airflow].filter(Boolean).join(' · ')], ['Liquid fraction', co.liquid_fraction != null ? pct(co.liquid_fraction) : ''],
      ['Inlet', th.inlet_c ? `${th.inlet_c.min ?? ''}–${th.inlet_c.max ?? ''} °C` : ''], ['Status', e.status], ['Confidence', e.confidence]].filter(x => x[1]);
    const ovk = {'Weight': ['weight_kg', e.weight_kg, 'kg'], 'Rack units': ['ru', e.ru, 'U']};
    const ec = ['estimate', 'allowance', 'copied'].includes(e.confidence) ? e.confidence : null;
    return `<div class="kv">${kv.map(([k, v]) => `<div>${esc(k)}${ec && ovk[k] ? ' ' + provMark(ec, ec + ': catalogue item confidence') : ''}</div><div ${ovk[k] ? `data-ovk="equipment|${esc(e.id)}|${ovk[k][0]}" data-orig="${ovk[k][1] ?? ''}" data-unit="${ovk[k][2]}" class="${ec ? 'pv-v pv-' + ec : ''}"` : ''}>${esc(v)}</div>`).join('')}</div>`;
  }
  function powerBlock(p, e, d) {
    const b = Object.assign({}, p.basis || {}, p.prov || {}, (d && d.prov) || {}), k = f => d ? `device|${d.id}|power.${f}` : `equipment|${e.id}|power.${f}`;
    return `<div class="pgrid">${tile('Nameplate', p.nameplate_kw, 'kW', b.nameplate_kw || (e.power || {}).basis || '', `equipment|${e.id}|power.nameplate_kw`)}${tile('Max demand', p.max_demand_kw, 'kW', b.max_demand_kw || '', k('max_demand_kw'))}${tile('Typical', p.typical_kw, 'kW', b.typical_kw || '')}${tile('Derating', p.derating == null ? null : p.derating * 100, '%', b.derating || '', k('derating'))}${tile('Design', p.design_kw, 'kW', b.design_kw || '')}${tile('Distribution', p.distribution_kw, 'kW')}${tile('To liquid', p.to_liquid_kw, 'kW')}${tile('To air', p.to_air_kw, 'kW')}</div>`;
  }
  function deviceDetail(d) {
    const e = eqOf(d.equipment), k = catKey(e.category), cs = cablesBy[d.id] || [];
    const byF = by(cs, c => c.fabric || c.kind);
    const m = models[d.equipment];
    const feats = m ? Object.keys(m.features || {}) : [];
    const fab = Object.entries(byF).sort((x, y) => fabSort(x[0], y[0])).map(([f, l]) => {
      const far = l.map(c => c.a === d.id ? {me: c.a_port, id: c.b, port: c.b_port, c} : {me: c.b_port, id: c.a, port: c.a_port, c});
      const racksN = new Set(far.map(x => dev[x.id]?.rack)).size;
      const spd = [...new Set(l.map(c => c.speed_gbps).filter(Boolean))].map(s => s + 'G').join('/');
      const med = [...new Set(l.map(c => c.medium).filter(Boolean))].join('/');
      const len = sum(l, c => c.length_m);
      return `<details class="fab" ${Object.keys(byF).length <= 4 || f === Object.keys(byF)[0] ? 'open' : ''}><summary><span class="note">${esc(fabInfo(f).kind)}</span><b style="font-family:var(--f-ui)">${esc(fabLabel(f))}</b><span class="chip">${l.length} links</span><span class="note">${spd} ${esc(med)} · ${racksN} rack${racksN > 1 ? 's' : ''}${len ? ' · ' + fmt(len, 0) + ' m' : ''}</span></summary>
        <table class="t"><tr><th>Port</th><th>Far end</th><th>Far port</th><th>Rack</th><th class="n">m</th></tr>${far.slice(0, 300).map(x => {
          const fd = dev[x.id], fe = fd ? eqOf(fd.equipment) : {};
          const hasF = m && m.features && (m.features[x.me] || m.features[String(x.me).split('.')[0]]);
          return `<tr><td class="mono">${hasF ? `<a class="lnk" data-feat="${esc(m.features[x.me] ? x.me : String(x.me).split('.')[0])}">${esc(x.me)}</a>` : esc(x.me)}</td><td><a class="lnk" data-dev="${esc(x.id)}">${esc(x.id)}</a> <span class="note">${esc(fd?.role || '')} · ${esc((fe.model || '').replace(/^NVIDIA /, ''))}</span></td><td class="mono">${esc(x.port)}</td><td><a class="lnk" data-rack="${esc(fd?.rack || '')}">${esc(fd?.rack || '')}</a></td><td class="n">${(x.c.route || []).length ? `<a class="lnk" data-route="${esc(x.c.id)}" title="route on the Trays plan">${fmt(x.c.length_m, 1)}</a>` : fmt(x.c.length_m, 1)}</td></tr>`;
        }).join('')}${far.length > 300 ? `<tr><td colspan="5" class="note">${far.length - 300} more in the Cables tab</td></tr>` : ''}</table></details>`;
    }).join('');
    const p = d.power || itemPower(e, rackBy[d.rack] || {});
    return `<div class="d-head"><div class="cat" style="background:${cv(k)}"></div><div style="min-width:0"><div class="meta"><span>${esc(CATNAME[k] || '').toUpperCase()}</span><span>${esc(d.role)}</span><span>${esc(d.id)}</span><span>${esc(d.rack || '')} ${devLoc(d)}</span></div>
      <h2>${esc(e.vendor || '')} ${esc(e.model || d.equipment)}</h2>${d.parent ? `<div class="note">part of <a class="lnk" data-dev="${esc(d.parent)}">${esc(d.parent)}</a></div>` : ''}${(d.children || []).length ? `<div class="note">system of ${d.children.length} items: ${d.children.slice(0, 40).map(c => `<a class="lnk" data-dev="${esc(c)}">${esc(c)}</a>`).join(' ')}</div>` : ''}${e.description ? `<div class="note" style="max-width:640px">${esc(e.description)}</div>` : ''}</div></div>
      <div class="blk"><h3>3D model</h3><div class="m3d" id="m3d"><div class="msg"><div>${m ? 'Loading model…' : `No 3D model yet for <span class="mono">${esc(d.equipment)}</span>.<br><span class="mono" style="font-size:11px">equipment/models3d/${esc(d.equipment)}/model.glb</span>`}</div></div></div>${feats.length ? `<div class="feats">${feats.slice(0, 120).map(f => `<span class="chip click" data-feat="${esc(f)}" title="${esc(m.features[f].label || '')}">${esc(f)}</span>`).join('')}</div>` : ''}</div>
      ${hostServices(d.id)}
      <div class="blk"><h3>Power</h3>${powerBlock(p, e, d)}</div>
      ${X.power ? X.power.deviceBlock(d) : ''}
      <div class="blk"><h3>Connections · ${cs.length}</h3>${fab || '<div class="note">No cables recorded for this item.</div>'}</div>
      <div class="blk"><h3>Specification</h3>${eqBlocks(e)}</div>
      ${(e.ports || []).length ? `<div class="blk"><h3>Port groups</h3><table class="t"><tr><th>Group</th><th class="n">Count</th><th>Speed</th><th>Connector</th><th>Fabric role</th></tr>${e.ports.map(pt => `<tr><td>${esc(pt.group)}</td><td class="n">${pt.count ?? ''}</td><td class="mono">${pt.speed_gbps ? pt.speed_gbps + 'G' : ''}</td><td>${esc(pt.connector || '')}</td><td>${esc(pt.fabric_role || pt.kind || '')}</td></tr>`).join('')}</table></div>` : ''}
      ${sources(e)}`;
  }
  function devLoc(d) {
    const r = rackBy[d.rack]; if (!r) return '';
    const sl = (r.slots || []).find(x => slotDevice(r.id, x) === d.id);
    if (sl) return `U${sl.u}${sl.ru > 1 ? '–' + (sl.u + sl.ru - 1) : ''}`;
    return (r.zero_u || []).some(z => z.device === d.id) ? '0U' : `U${d.u}`;
  }
  function slotDetail(r, q) {
    const s = (r.slots || []).find(x => x.u === q.u) || {}, e = eqOf(s.equipment);
    return `<div class="d-head"><div class="cat" style="background:${cv(catKey(e.category))}"></div><div><div class="meta"><span>${esc(r.id)} U${s.u}</span><span>${esc(s.role)}</span></div><h2>${esc(e.vendor || '')} ${esc(e.model || s.equipment)}</h2></div></div>
      <div class="blk"><h3>Specification</h3>${eqBlocks(e)}</div>${sources(e)}`;
  }
  function sources(e) {
    return (e.sources || []).length ? `<div class="blk"><h3>Sources</h3>${e.sources.map(s => `<div class="src">${s.url ? `<a href="${esc(s.url)}" target="_blank" rel="noopener">${esc(s.title || s.key)}</a>` : esc(s.title || s.key)} <span class="note">${esc(s.kind || '')} ${esc(s.date || '')}${s.public === false ? ' · private' : ''}</span></div>`).join('')}</div>` : '';
  }

  /* ---------- 3D (three.js, lazy) ---------- */
  let G3 = null, G3s = {};
  function dispose3d(key) {
    if (key) { if (G3s[key]) { G3s[key].stop(); delete G3s[key]; } if (key === 'm3d') G3 = null; return; }
    Object.keys(G3s).forEach(k => { if (k !== 'hall') dispose3d(k); });
  }
  function mount3dFor(eqId) { const m = models[eqId]; if (m) mount3d('m3d', m); }
  async function mount3d(hostId, m) {
    const host = document.getElementById(hostId);
    if (!m || !host) return;
    dispose3d(hostId);
    try {
      const THREE = await import('three');
      const {GLTFLoader} = await import('three/addons/loaders/GLTFLoader.js');
      const {OrbitControls} = await import('three/addons/controls/OrbitControls.js');
      if (!host.isConnected) return;
      const rd = new THREE.WebGLRenderer({antialias: true, alpha: true});
      rd.setPixelRatio(Math.min(2, devicePixelRatio));
      const w = host.clientWidth, h = host.clientHeight; rd.setSize(w, h);
      const scene = new THREE.Scene();
      scene.add(new THREE.HemisphereLight(0xffffff, 0x445566, 2.2));
      const dl = new THREE.DirectionalLight(0xffffff, 2.2); dl.position.set(2, 3, -4); scene.add(dl);
      const dl2 = new THREE.DirectionalLight(0xffffff, .8); dl2.position.set(-3, 1, 4); scene.add(dl2);
      const cam = new THREE.PerspectiveCamera(32, w / h, .001, 1e6);
      const gltf = await new GLTFLoader().loadAsync(m.glb);
      const obj = gltf.scene; scene.add(obj);
      const box = new THREE.Box3().setFromObject(obj), size = box.getSize(new THREE.Vector3()), ctr = box.getCenter(new THREE.Vector3());
      const R = size.length();
      const ctl = new OrbitControls(cam, rd.domElement); ctl.target.copy(ctr); ctl.enableDamping = true;
      // slow turntable so the view reads as 3D; stops for good once the user drags, zooms or picks a view
      ctl.autoRotate = !matchMedia('(prefers-reduced-motion: reduce)').matches; ctl.autoRotateSpeed = 0.8;
      ctl.addEventListener('start', () => { ctl.autoRotate = false; });
      // front face is -Z (contract); for Z-up proof-of-concept exports the thin axis decides
      const zUp = m.up === 'z';
      const view = v => { const dir = {front: [0.55, 0.35, -1], rear: [-0.55, 0.35, 1], iso: [1, .7, -1], top: [0, 3, -.6]}[v]; const d = new THREE.Vector3(...dir).normalize();
        if (zUp) d.set(dir[0], dir[2], dir[1]).normalize();
        cam.position.copy(ctr).addScaledVector(d, R * (m.dist || 1.45)); if (zUp) cam.up.set(0, 0, 1); cam.lookAt(ctr); ctl.update(); };
      view(m.view || 'front');
      host.innerHTML = ''; host.appendChild(rd.domElement);
      const hud = document.createElement('div'); hud.className = 'hud';
      hud.innerHTML = `${esc(m.lod ? 'LOD ' + m.lod : '')} ${m.tolerance_mm ? '±' + m.tolerance_mm + ' mm' : ''} · drag to orbit, wheel to zoom · <a class="lnk" data-view="front">front</a> <a class="lnk" data-view="rear">rear</a> <a class="lnk" data-view="iso">iso</a>${m.hall ? ' <a class="lnk" data-view="top">top</a>' : ''}${m.note ? ' · ' + esc(m.note) : ''}`;
      host.appendChild(hud);
      hud.onclick = ev => { const v = ev.target.dataset.view; if (v) { ctl.autoRotate = false; view(v); } };
      const feats = {};
      obj.traverse(o => { const n = (o.userData && o.userData.name) || o.name || ''; /* GLTFLoader strips ':' from .name */ let mm = n.match(/^feat:([^:]+):(.+)$/) || n.match(/^(front|rear|top|left|right|bottom)\.(.+)$/); if (mm) (feats[mm[2]] = feats[mm[2]] || []).push(o); });
      const FM = m.features || {}, isEst = f => !!f && (f.conf === 'estimate' || f.conf === 'copied' || f.method === 'estimate' || f.method === 'copied');
      let nEst = 0;
      Object.entries(feats).forEach(([fid, objs]) => { if (!isEst(FM[fid])) return; nEst++;
        objs.forEach(o => o.traverse(ms => { if (!ms.isMesh) return; const mt = ms.material.clone(); mt.transparent = true; mt.opacity = .38; mt.depthWrite = false; ms.material = mt;
          const eg = new THREE.LineSegments(new THREE.EdgesGeometry(ms.geometry), new THREE.LineDashedMaterial({color: 0xd28e05, dashSize: R * .004, gapSize: R * .003})); eg.computeLineDistances(); ms.add(eg); })); });
      if (nEst) { const lg = document.createElement('div'); lg.className = 'hud'; lg.style.cssText = 'left:auto;right:8px;top:8px;bottom:auto'; lg.innerHTML = `<span style="color:#d28e05">┅</span> ${nEst} estimated / copied features (translucent, dashed)`; host.appendChild(lg); }
      const tipEl = document.createElement('div'); tipEl.className = 'hud'; tipEl.style.cssText = 'top:8px;bottom:auto;display:none'; host.appendChild(tipEl);
      const rc = new THREE.Raycaster(), mv = new THREE.Vector2(), fOf = new Map();
      Object.entries(feats).forEach(([fid, objs]) => objs.forEach(o => o.traverse(x => fOf.set(x, fid))));
      rd.domElement.addEventListener('pointermove', ev => { const r0 = rd.domElement.getBoundingClientRect(); mv.set((ev.clientX - r0.left) / r0.width * 2 - 1, -(ev.clientY - r0.top) / r0.height * 2 + 1); rc.setFromCamera(mv, cam);
        const hit = rc.intersectObject(obj, true).find(h => fOf.has(h.object)); if (!hit) { tipEl.style.display = 'none'; return; }
        const fid = fOf.get(hit.object), f = FM[fid] || {}; tipEl.style.display = ''; tipEl.innerHTML = `<b>${esc(f.label || fid)}</b> · ${esc(f.kind || '')} · ±${f.tol_mm != null ? f.tol_mm : '?'} mm · ${esc(f.conf || f.method || 'method not stated')}`; });
      let hl = [];
      const helper = new THREE.Group(); scene.add(helper);
      const highlight = id => {
        hl.forEach(([mesh, mat]) => { mesh.material = mat; }); hl = []; helper.clear();
        (feats[id] || []).forEach(o => o.traverse(ms => { if (ms.isMesh) { hl.push([ms, ms.material]); const mt = ms.material.clone(); mt.emissive = new THREE.Color(0xff6a1a); mt.emissiveIntensity = 1.2; ms.material = mt; } }));
        if (feats[id]) { const b = new THREE.Box3(); feats[id].forEach(o => b.expandByObject(o)); helper.add(new THREE.Box3Helper(b.expandByScalar(R * .006), 0xff6a1a)); }
      };
      let run = true;
      const tick = () => { if (!run) return; ctl.update(); rd.render(scene, cam); requestAnimationFrame(tick); };
      tick();
      const ro = new ResizeObserver(() => { const w2 = host.clientWidth, h2 = host.clientHeight; rd.setSize(w2, h2); cam.aspect = w2 / h2; cam.updateProjectionMatrix(); }); ro.observe(host);
      G3s[hostId] = {highlight, stop() { run = false; ro.disconnect(); rd.dispose(); }};
      if (hostId === 'm3d') G3 = G3s[hostId];
    } catch (err) {
      host.innerHTML = `<div class="msg">3D model could not load (${esc(err.message || err)}).<br>${location.protocol === 'file:' ? 'Open the folder over http (share) rather than file://.' : ''}</div>`;
    }
  }

  /* ---------- facility ---------- */
  function facilityView() {
    if (!F) return `<div class="empty">No facility block in this layout.</div>`;
    const tiles = [['Facility power', F.facility_kw, 'kW', 'CDCDP #9'], ['IT design load', F.it_design_kw, 'kW', `nameplate ${fmt(F.it_nameplate_kw, 0)} kW`],
      ['PUE indicative', F.pue_indicative, '', '(IT + cooling) / IT'], ['Electrical service', F.service_kva, 'kVA', `${fmt(F.service_a, 0)} A at ${(F.factors || F.inputs || {}).voltage_v || 400} V`],
      ['Standby generator', F.generator_kw, 'kW', 'CDCDP #15'], ['Heat to liquid', F.heat_to_liquid_kw, 'kW', pct(F.heat_to_liquid_kw / (F.heat_to_liquid_kw + F.heat_to_air_kw || 1))],
      ['Heat to air', F.heat_to_air_kw, 'kW', pct(F.heat_to_air_kw / (F.heat_to_liquid_kw + F.heat_to_air_kw || 1))], ['Cooling plant', (F.cooling_liquid_kw || 0) + (F.cooling_air_kw || 0), 'kW', `liquid ${fmt(F.cooling_liquid_kw, 0)} · air ${fmt(F.cooling_air_kw, 0)}`]];
    const lines = F.lines || [];
    const tot = new Set(['4', '7', '8', '9', '10', '12', '13', '14', '15']);
    const FI = F.factors || F.inputs || {};
    return `<div class="sec-h"><h2>Facility requirement · ${esc(F.method || '')} method</h2><span class="note">Lines follow the CDCDP facility requirements method; inputs are editable in the generator request.</span></div>
      <div class="tiles">${tiles.map(([k, v, u, s]) => `<div><div class="k">${k}</div><div class="v">${u ? fmt(v, 0) : fx(v, 2)}${u ? `<small>${u}</small>` : ''}</div><div class="s">${esc(s)}</div></div>`).join('')}</div>
      <div class="cols"><div class="card"><h3>From IT load to facility power</h3>${waterfall()}</div>
      <div class="card"><h3>Heat rejection</h3>${heatSplit()}<h3 style="margin-top:22px">Rack power by type</h3>${typeBars()}</div></div>
      <div class="card" style="margin-top:16px;padding:0"><table class="t"><tr><th>#</th><th>Item</th><th>Calculation</th><th class="n">Input</th><th class="n">Sub total</th></tr>
      ${lines.map(l => `<tr class="${tot.has(String(l.n).replace(/^#/, '')) ? 'tot' : ''}"><td class="mono">#${esc(String(l.n).replace(/^#/, ''))}</td><td>${esc(l.item)}</td><td class="note">${esc(l.calc)}</td><td class="n">${l.input == null ? '' : fmt(l.input, 4)}</td><td class="n">${l.a != null ? fmt(l.a, 0) + ' A' : l.kw == null ? '' : fmt(l.kw, 1) + ' kW'}</td></tr>`).join('')}</table></div>`;
  }
  function waterfall() {
    const st = [['IT design (#1)', F.it_design_kw], ['Critical other (#2)', F.critical_other_kw], ['Growth (#3)', F.growth_kw],
      ['Peak uplift (#4)', (F.peak_kw || 0) - (F.it_design_kw + F.critical_other_kw + F.growth_kw)], ['UPS losses (#5)', F.ups_losses_kw], ['Lighting (#6)', F.lighting_kw],
      ['Liquid plant (#8a)', F.cooling_liquid_kw], ['Air plant (#8b)', F.cooling_air_kw]];
    const max = F.facility_kw || 1, W = 560, lw = 130, bw = W - lw - 70, rh = 26;
    let acc = 0, s = `<svg class="chart" viewBox="0 0 ${W} ${(st.length + 1) * rh + 26}" width="100%">`;
    for (let g = 0; g <= 4; g++) { const x = lw + bw * g / 4; s += `<line class="grid" x1="${x}" x2="${x}" y1="0" y2="${(st.length + 1) * rh}"/><text x="${x}" y="${(st.length + 1) * rh + 16}" text-anchor="middle">${fmt(max * g / 4, 0)}</text>`; }
    st.forEach(([k, v], i) => {
      const x = lw + acc / max * bw, w = Math.max(1.5, (v || 0) / max * bw), y = i * rh + 4;
      s += `<text class="lab" x="${lw - 8}" y="${y + 13}" text-anchor="end">${k}</text><rect class="bar" x="${x}" y="${y}" width="${w}" height="${rh - 9}" rx="2" fill="${i === 0 ? 'var(--gpu)' : i >= 6 ? 'var(--eth)' : '#84b9f3'}"><title>${k}: ${fmt(v, 1)} kW</title></rect><text x="${x + w + 5}" y="${y + 13}">${fmt(v, 0)}</text>`;
      if (i) s += `<line x1="${x}" x2="${x}" y1="${y - 9}" y2="${y}" stroke="var(--ink-3)" stroke-dasharray="2 2"/>`;
      acc += v || 0;
    });
    const y = st.length * rh + 4;
    s += `<text class="lab" x="${lw - 8}" y="${y + 13}" text-anchor="end" style="font-weight:600;fill:var(--ink)">Facility (#9)</text><rect x="${lw}" y="${y}" width="${bw}" height="${rh - 9}" rx="2" fill="var(--ink)"/><text x="${lw + bw + 5}" y="${y + 13}" style="fill:var(--ink);font-weight:600">${fmt(F.facility_kw, 0)}</text></svg>`;
    return s + `<div class="legend" style="margin-top:6px"><span><i class="sw" style="background:var(--gpu)"></i>IT load</span><span><i class="sw" style="background:#84b9f3"></i>Electrical allowances</span><span><i class="sw" style="background:var(--eth)"></i>Cooling plant</span><span class="note">kW</span></div>`;
  }
  function heatSplit() {
    const a = F.heat_to_liquid_kw || 0, b = F.heat_to_air_kw || 0, t = a + b || 1;
    return `<div style="display:flex;height:28px;gap:2px;border-radius:3px;overflow:hidden"><div style="flex:${a};background:var(--gpu)" title="liquid"></div><div style="flex:${b};background:var(--eth)" title="air"></div></div>
      <div class="legend" style="margin-top:6px;justify-content:space-between"><span><i class="sw" style="background:var(--gpu)"></i>Liquid (TCS) <b class="mono">&nbsp;${fmt(a, 0)} kW · ${pct(a / t)}</b></span><span><i class="sw" style="background:var(--eth)"></i>Air <b class="mono">&nbsp;${fmt(b, 0)} kW · ${pct(b / t)}</b></span></div>`;
  }
  function typeBars() {
    const rows = types.map(t => [t.id, (t.totals?.design_kw || 0) * t.members.length, t._cat]).sort((a, b) => b[1] - a[1]);
    const max = Math.max(...rows.map(r => r[1]), 1), W = 560, lw = 50, bw = W - lw - 80, rh = 22;
    return `<svg class="chart" viewBox="0 0 ${W} ${rows.length * rh + 4}" width="100%">${rows.map(([id, v, c], i) => `<text class="lab" x="${lw - 8}" y="${i * rh + 15}" text-anchor="end" style="font-family:var(--f-num)">${esc(id)}</text><rect class="bar" x="${lw}" y="${i * rh + 4}" width="${Math.max(1.5, v / max * bw)}" height="${rh - 8}" rx="2" fill="${cv(c)}"/><text x="${lw + v / max * bw + 5}" y="${i * rh + 15}">${fmt(v, 0)} kW</text>`).join('')}</svg>`;
  }

  /* ---------- BOM ---------- */
  function bomView() {
    const rows = (L.bom || []).map(b => { const e = eqOf(b.equipment); return Object.assign({}, b, {e, k: catKey(b.category || e.category)}); });
    const g = by(rows, r => r.k);
    const order = CATS.map(c => c[0]).filter(k => g[k]);
    let tq = 0, tk = 0, tw = 0;
    const body = order.map(k => {
      const l = g[k];
      return `<tr class="grp"><td colspan="9"><i class="sw" style="background:${cv(k)};display:inline-block;margin-right:6px;vertical-align:-1px"></i>${CATNAME[k]}</td></tr>` + l.map(r => {
        const np = (L.equipment_power || {})[r.equipment]?.nameplate_kw ?? r.e.power?.nameplate_kw ?? 0, kg = r.e.weight_kg || 0;
        tq += r.qty; tk += np * r.qty; tw += kg * r.qty;
        const src = (r.e.sources || [])[0];
        const ecl = ['estimate', 'allowance', 'copied'].includes(r.e.confidence) ? 'pv-v pv-' + r.e.confidence : '';
        return `<tr><td class="n">${r.qty}</td><td>${esc(r.vendor || r.e.vendor || '')}</td><td>${esc(r.model || r.e.model || '')}<div class="note mono">${esc(r.equipment)}</div></td><td class="n">${r.e.ru ?? ''}</td><td class="n ${ecl}" data-ovk="equipment|${esc(r.equipment)}|power.nameplate_kw" data-orig="${np}" data-unit="kW">${fx(np, 2)}</td><td class="n">${fmt(np * r.qty, 1)}</td><td class="n ${ecl}" data-ovk="equipment|${esc(r.equipment)}|weight_kg" data-orig="${r.e.weight_kg ?? ''}" data-unit="kg">${fmt(kg, 1)}</td><td class="n">${fmt(kg * r.qty, 0)}</td><td><span class="chip">${esc(r.e.confidence || '')}</span> ${src ? (src.url ? `<a class="note" href="${esc(src.url)}" target="_blank" rel="noopener">${esc(src.kind || 'source')}</a>` : `<span class="note">${esc(src.title || '')}</span>`) : ''}</td></tr>`;
      }).join('');
    }).join('');
    return `<div class="sec-h"><h2>Bill of materials</h2><span class="note">Every rack slot and 0U item, blanking panels included. Cables and optics are under Fabrics.</span></div>
      <div class="tscroll"><table class="t"><tr><th class="n">Qty</th><th>Vendor</th><th>Model</th><th class="n">RU</th><th class="n">kW np each</th><th class="n">kW np total</th><th class="n">kg each</th><th class="n">kg total</th><th>Confidence · source</th></tr>${body}
      <tr class="tot"><td class="n">${tq}</td><td colspan="4">Total</td><td class="n">${fmt(tk, 1)}</td><td></td><td class="n">${fmt(tw, 0)}</td><td></td></tr></table></div>`;
  }

  /* ---------- fabrics ---------- */
  function fabricsView() {
    const cs = L.cables || [];
    const g = by(cs, c => c.fabric || c.kind);
    let lastKind = null;
    const cards = Object.entries(g).sort((x, y) => fabSort(x[0], y[0])).map(([f, l]) => {
      const fi = fabInfo(f), head = fi.kind !== lastKind ? `<div style="grid-column:1/-1;font:600 12px var(--f-ui);text-transform:uppercase;letter-spacing:.09em;color:var(--ink-3);margin-top:6px">${esc(fi.kind)}</div>` : ''; lastKind = fi.kind;
      const sp = by(l, c => c.speed_gbps ? c.speed_gbps + 'G' : '—'), md = by(l, c => c.medium || 'unspecified');
      const len = sum(l, c => c.length_m), ends = new Set(l.flatMap(c => [c.a, c.b]));
      return head + `<div class="card"><h3>${esc(fabLabel(f))}</h3><div class="tiles" style="margin-bottom:10px"><div><div class="k">Links</div><div class="v">${fmt(l.length, 0)}</div></div><div><div class="k">Endpoints</div><div class="v">${fmt(ends.size, 0)}</div></div><div><div class="k">Cable length</div><div class="v">${len ? fmt(len / 1000, 1) : '—'}<small>km</small></div></div></div>
        <div class="kv"><div>Speeds</div><div class="mono">${Object.entries(sp).map(([k, v]) => `${k} × ${v.length}`).join(' · ')}</div><div>Media</div><div class="mono">${Object.entries(md).map(([k, v]) => `${k} × ${v.length}`).join(' · ')}</div>
        <div>Mean length</div><div class="mono">${len ? fx(len / l.length, 1) + ' m' : '—'}</div></div><button class="more" data-cabfab="${esc(f)}" style="margin:10px 0 0">Show cables →</button></div>`;
    }).join('');
    const fs = L.fabric_sizing || [];
    const xc = (L.totals || {}).transceivers_est || {};
    return `<div class="sec-h"><h2>Fabrics</h2><span class="note">${fmt(cs.length, 0)} cables across ${Object.keys(g).length} fabrics</span></div>${netRacksCard()}<div class="cols">${cards}</div>
      <div class="cols" style="margin-top:16px"><div class="card"><h3>Fabric sizing (architecture rule)</h3><table class="t"><tr><th>Fabric</th><th>Rule</th>${[...new Set(fs.flatMap(r => Object.keys(r)).filter(k => !['fabric', 'rule'].includes(k)))].map(k => `<th class="n">${esc(k)}</th>`).join('')}</tr>
        ${fs.map(r => `<tr><td>${esc(fabLabel(r.fabric))}</td><td>${esc(r.rule)}</td>${[...new Set(fs.flatMap(r => Object.keys(r)).filter(k => !['fabric', 'rule'].includes(k)))].map(k => `<td class="n">${esc(r[k] ?? '')}</td>`).join('')}</tr>`).join('')}</table></div>
      <div class="card"><h3>Transceivers (estimate)</h3><table class="t">${Object.entries(xc).map(([k, v]) => `<tr><td>${esc(k.replace(/^([^:]+):/, (m, f) => fabLabel(f) + ':'))}</td><td class="n">${fmt(v, 0)}</td></tr>`).join('')}</table></div></div>
      <div class="card" style="margin-top:16px"><h3>Rack-to-rack links</h3>${matrix()}</div>`;
  }
  function netRacksCard() {
    if (!netRacks.length) return '';
    const sw = r => { const c = {}; (r.slots || []).forEach(s => { if (s.role_index == null && !(r.network.roles || {})[s.role]) return; const m = eqOf(s.equipment).model || s.equipment; c[m] = (c[m] || 0) + 1; }); return Object.entries(c).map(([m, n]) => `${n} × ${esc(m)}`).join('<br>'); };
    const uUsed = r => sum((r.slots || []).filter(s => s.role !== 'blank'), s => s.ru);
    const rows = netRacks.map(r => { const n = r.network, tt = r.totals || {}, p = r.position || {};
      return `<tr><td><a class="lnk" data-rack="${esc(r.id)}">${esc(r.id)}</a>${p.row ? `<div class="note">row ${esc(p.row)}-${p.index}</div>` : ''}</td><td><i class="sw" style="background:${NETCOL[n.tier] || 'var(--ink-3)'};display:inline-block;margin-right:6px;vertical-align:-1px"></i>${esc(NETNAME[n.tier] || n.tier)}</td>
        <td>${esc(netScope(n))}${n.scope !== 'cluster' && (n.sus || []).length > 1 && n.scope === 'su' ? `<div class="note">also serves SU ${esc(suSpan(n.sus.filter(x => x !== n.su)))}</div>` : ''}</td><td>${(n.fabrics || []).map(f => `<span class="chip">${esc(fabLabel(f))}</span>`).join(' ')}</td>
        <td class="mono" style="font-size:11.5px">${sw(r)}</td><td class="n">${fmt(uUsed(r), 0)} / ${fmt(r.rack_u, 0)}</td><td class="n">${fmt(tt.design_kw, 1)}<span class="note"> / ${fmt(r.power_limit_kw, 0)}</span></td><td class="note">${esc(r.title || '')}</td></tr>`; }).join('');
    const tiers = by(netRacks, r => r.network.tier);
    return `<div class="card" style="margin-bottom:16px;padding:0;overflow:auto"><h3 style="padding:12px 14px 0">Network racks <span class="note" style="text-transform:none;letter-spacing:0">${Object.entries(tiers).map(([t, l]) => `${l.length} ${esc((NETNAME[t] || t).toLowerCase())}`).join(' · ')} · switches racked by tier and scope; click a rack for its elevation</span></h3>
      <table class="t"><tr><th>Rack</th><th>Tier</th><th>Scope</th><th>Fabrics</th><th>Switches</th><th class="n">U used</th><th class="n">kW design / limit</th><th>Title</th></tr>${rows}</table>
      <div class="note" style="padding:8px 14px 12px">${esc((netRacks[0].network || {}).basis || '')}. A leaf pair that straddles an SU boundary sits with the SU holding most of its node links.</div></div>`;
  }
  function matrix() {
    if (racks.length > 70) return `<div class="note">${racks.length} racks: too many for a readable matrix.</div>`;
    const ix = Object.fromEntries(racks.map((r, i) => [r.id, i])), n = racks.length, M = Array.from({length: n}, () => new Array(n).fill(0));
    (L.cables || []).forEach(c => { const a = ix[dev[c.a]?.rack], b = ix[dev[c.b]?.rack]; if (a == null || b == null) return; M[a][b]++; if (a !== b) M[b][a]++; });
    const mx = Math.max(1, ...M.flat()), cs = Math.max(10, Math.min(26, 640 / n)), off = 44;
    let s = `<svg class="chart" viewBox="0 0 ${off + n * cs + 4} ${off + n * cs + 4}" style="max-width:${off + n * cs + 4}px;width:100%">`;
    racks.forEach((r, i) => { s += `<text x="${off - 4}" y="${off + i * cs + cs / 2 + 3}" text-anchor="end" style="font-size:${Math.min(10, cs * .6)}px">${esc(r.id)}</text><text transform="translate(${off + i * cs + cs / 2 + 3} ${off - 4}) rotate(-90)" style="font-size:${Math.min(10, cs * .6)}px">${esc(r.id)}</text>`; });
    M.forEach((row, i) => row.forEach((v, j) => { if (v) s += `<rect x="${off + j * cs + .5}" y="${off + i * cs + .5}" width="${cs - 1}" height="${cs - 1}" rx="1" fill="${seqColor(Math.sqrt(v / mx))}"><title>${racks[i].id} ↔ ${racks[j].id}: ${v} links</title></rect>`; }));
    return s + `</svg><div class="note">Cell = cables between two racks (all fabrics), darker = more. Hover for counts.</div>`;
  }

  /* ---------- cables ---------- */
  function cablesView() {
    const cs = L.cables || [], q = S.cab;
    const sw = `<div class="seg" style="display:inline-flex;border:1px solid var(--rule);border-radius:3px;overflow:hidden;margin-left:auto">${[['tree', 'Cable tree'], ['table', 'Table']].map(([k, n]) => `<button data-cabmode="${k}" class="${q.mode === k ? 'on' : ''}">${n}</button>`).join('')}</div>`;
    if (q.mode === 'tree' && X.tree) return `<div class="sec-h"><h2>Cables</h2><span class="note">${fmt(cs.length, 0)} cables</span>${sw}</div>` + X.tree.view();
    const opt = (k, vals) => k === 'fabric' ? `<select data-cf="fabric"><option value="">All fabrics</option>${fabKindOrder.map(kd => { const vs = vals.filter(v => fabInfo(v).kind === kd).sort(fabSort); return vs.length ? `<optgroup label="${kd}">${vs.map(v => `<option value="${esc(v)}" ${q.fabric === v ? 'selected' : ''}>${esc(fabLabel(v))}</option>`).join('')}</optgroup>` : ''; }).join('')}</select>`
      : `<select data-cf="${k}"><option value="">${k}: all</option>${vals.map(v => `<option value="${esc(v)}" ${q[k] === v ? 'selected' : ''}>${esc(v)}</option>`).join('')}</select>`;
    const uniq = f => [...new Set(cs.map(f).filter(Boolean))].sort();
    return `<div class="sec-h"><h2>Cables</h2><span class="note" id="cab-n"></span>${sw}</div>
      <div class="filters"><input type="search" data-cf="q" placeholder="Search device, port, cable id…" value="${esc(q.q)}">${opt('fabric', uniq(c => c.fabric))}${opt('kind', uniq(c => c.kind))}${opt('medium', uniq(c => c.medium))}${opt('rack', racks.map(r => r.id))}</div>
      <div class="tscroll" id="cab-t"></div>`;
  }
  function cablesRows() {
    const q = S.cab, t = q.q.toLowerCase();
    const l = (L.cables || []).filter(c => (!q.fabric || c.fabric === q.fabric) && (!q.kind || c.kind === q.kind) && (!q.medium || c.medium === q.medium) &&
      (!q.rack || dev[c.a]?.rack === q.rack || dev[c.b]?.rack === q.rack) && (!t || `${c.id} ${c.a} ${c.a_port} ${c.b} ${c.b_port}`.toLowerCase().includes(t)));
    document.getElementById('cab-n').textContent = `${fmt(l.length, 0)} of ${fmt((L.cables || []).length, 0)} · ${fmt(sum(l, c => c.length_m), 0)} m`;
    document.getElementById('cab-t').innerHTML = `<table class="t"><tr><th>Cable</th><th>Fabric</th><th>A end</th><th>A port</th><th>B end</th><th>B port</th><th class="n">Speed</th><th>Medium</th><th class="n">Length m</th></tr>${l.slice(0, q.n).map(c => `<tr><td class="mono">${(c.route || []).length ? `<a class="lnk" data-route="${esc(c.id)}" title="show route on the Trays plan">${esc(c.id)}</a>` : esc(c.id)}</td><td>${esc(fabLabel(c.fabric || c.kind, c))}</td><td><a class="lnk" data-dev="${esc(c.a)}">${esc(c.a)}</a></td><td class="mono">${esc(c.a_port)}</td><td><a class="lnk" data-dev="${esc(c.b)}">${esc(c.b)}</a></td><td class="mono">${esc(c.b_port)}</td><td class="n">${c.speed_gbps ? c.speed_gbps + 'G' : ''}</td><td>${esc(c.medium || '')}</td><td class="n">${fmt(c.length_m, 1)}</td></tr>`).join('')}</table>${l.length > q.n ? `<button class="more" data-more="1">Show ${Math.min(2000, l.length - q.n)} more</button>` : ''}`;
  }

  /* ---------- checks ---------- */
  function checksView() {
    const l = (L.checks || []).slice().sort((a, b) => (a.status === 'OK') - (b.status === 'OK'));
    const n = by(l, c => statusCls(c.status));
    return `<div class="sec-h"><h2>Checks</h2><span class="note">${(n.ok || []).length} OK · ${(n.warn || []).length} warnings · ${(n.bad || []).length} failures</span></div>
      <div class="tscroll"><table class="t"><tr><th>Status</th><th>Check</th><th class="n">Architecture</th><th class="n">Layout</th><th>Detail</th></tr>${l.map(c => `<tr><td><span class="st ${statusCls(c.status)}">${statusIcon(c.status)} ${esc(c.status)}</span></td><td>${esc(c.check)}</td><td class="n">${esc(c.architecture ?? '')}</td><td class="n">${esc(c.layout ?? '')}</td><td class="note">${esc(c.detail || '')}</td></tr>`).join('')}</table></div>`;
  }

  /* ---------- ontology ---------- */
  function ontologyView() {
    const O = opts.ontology || L.ontology, OV = opts.overlay || null;
    if (!O) return `<div class="empty">No ontology loaded. Stream A writes <span class="mono">ontology/gpu-cluster.yaml</span>; tools/viewer/build.py embeds it.</div>`;
    const cls = Array.isArray(O.classes) ? O.classes : Object.entries(O.classes || {}).map(([id, v]) => Object.assign({id}, v));
    const rel = Array.isArray(O.relations) ? O.relations : Object.entries(O.relations || {}).map(([id, v]) => Object.assign({id}, v));
    const ext = (O.meta && O.meta.sddc && O.meta.sddc.relations) || {};
    const req = new Set((OV && OV.classes_required) || []), orel = (OV && OV.relations) || {};
    const roleN = {}; devs.forEach(d => { roleN[d.role] = (roleN[d.role] || 0) + 1; });
    const inst = c => (c.labels || [c.id]).reduce((a, l) => a + (roleN[l] || 0), 0);
    const DC = {data: 'var(--gpu)', electrical: 'var(--pwr)', mechanical: 'var(--cool)'};
    // circular graph
    const W = 760, R = 270, cx = W / 2, cy = 330, pos = {};
    cls.forEach((c, i) => { const a = -Math.PI / 2 + 2 * Math.PI * (i + .5) / cls.length; pos[c.id] = [cx + R * Math.cos(a), cy + R * Math.sin(a), a]; });
    let g = `<svg class="chart" viewBox="0 0 ${W} 660" width="100%" style="max-width:820px;display:block;margin:auto">`;
    rel.forEach(r => { const A = pos[r.from], B = pos[r.to]; if (!A || !B) return;
      const on = !OV || orel[r.id];
      g += `<path d="M${A[0]} ${A[1]}Q${cx} ${cy} ${B[0]} ${B[1]}" fill="none" stroke="${DC[r.domain] || 'var(--ink-3)'}" stroke-width="${on ? 2 : 1}" opacity="${on ? .8 : .2}"><title>${esc(r.id)}: ${esc(r.from)} → ${esc(r.to)} (${esc(r.domain)}, ${esc(r.multiplicity || '')})</title></path>`; });
    cls.forEach(c => { const [x, y, a] = pos[c.id], n = inst(c), right = Math.cos(a) >= -0.01;
      g += `<g><circle cx="${x}" cy="${y}" r="${n ? 7 : 5}" fill="${n ? 'var(--ink)' : 'var(--sheet)'}" stroke="var(--ink)" stroke-width="${req.has(c.id) ? 2.5 : 1}"/><text class="lab" x="${x + (right ? 12 : -12)}" y="${y + 4}" text-anchor="${right ? 'start' : 'end'}" style="font-weight:${req.has(c.id) ? 600 : 400}">${esc(c.id)}${n ? ` · ${n}` : ''}</text><title>${esc(c.name || c.id)}${c.note ? ' — ' + esc(c.note) : ''}</title></g>`; });
    g += `</svg><div class="legend" style="justify-content:center">${Object.entries(DC).map(([k, v]) => `<span><i class="sw" style="background:${v}"></i>${k}</span>`).join('')}<span><i class="sw" style="background:var(--ink)"></i>class present in this layout (· count)</span>${OV ? '<span>bold = required by this architecture; faded edges are not used by it</span>' : ''}</div>`;
    const rrows = rel.map(r => { const o = orel[r.id], x = ext[r.id] || {};
      return `<tr style="${OV && !o ? 'opacity:.45' : ''}"><td class="mono">${esc(r.id)}</td><td><i class="sw" style="background:${DC[r.domain]};display:inline-block;margin-right:5px"></i>${esc(r.domain)}</td><td class="mono">${esc(r.from)} → ${esc(r.to)}</td><td class="mono">${esc(r.multiplicity || '')}</td><td>${esc(x.medium || r.connector || '')}${x.port ? ` · ${esc(x.port)}` : ''}</td><td>${esc(x.same || '')}</td><td>${o ? `${o.required ? '<b>required</b> ' : ''}${o.per_from != null ? `${o.per_from} per ${esc(r.from)}` : ''}<div class="note">${esc(o.basis || o.note || '')}</div>` : ''}</td></tr>`; }).join('');
    const crows = cls.map(c => `<tr><td class="mono">${esc(c.id)}</td><td>${esc(c.name || '')}<div class="note">${esc(c.note || '')}</div></td><td>${esc(c.where || '')}</td><td class="n">${inst(c) || ''}</td><td>${req.has(c.id) ? '<b>required</b>' : ''}</td></tr>`).join('');
    const M = O.meta || {};
    return `<div class="sec-h"><h2>${esc(M.name || 'Ontology')}</h2><span class="note">${esc(M.format || '')} ${esc(M.version || '')} · ${cls.length} classes · ${rel.length} relations${OV ? ` · overlay ${esc(OV.arch)}` : ''}</span></div>
      <div class="card">${g}</div>
      <div class="card" style="margin-top:16px;padding:0;overflow:auto"><h3 style="padding:12px 14px 0">Relations${OV ? ' with this architecture’s multiplicities' : ''}</h3><table class="t"><tr><th>Relation</th><th>Domain</th><th>From → to</th><th>Mult.</th><th>Medium · port</th><th>Same</th><th>This architecture</th></tr>${rrows}</table></div>
      <div class="card" style="margin-top:16px;padding:0;overflow:auto"><h3 style="padding:12px 14px 0">Classes</h3><table class="t"><tr><th>Class</th><th>Name</th><th>Where</th><th class="n">In layout</th><th></th></tr>${crows}</table></div>`;
  }

  /* ---------- extensions (views2.js): cable tree, power cabling ---------- */
  const X = {};
  if (RA.ext) RA.ext.forEach(f => f(X, {L, S, E, dev, devs, racks, rackBy, cablesBy, eqOf, catKey, cv, ink, esc, fmt, fx, pct, sum, by,
    slotDevice, rerender: () => render(), select: (r, d) => select(r, d), root, statusCls, statusIcon, seqColor,
    models, opts, rerenderPanel: () => { if (S.rack || S.dev) renderPanel(); }, closePanel: () => { panel.classList.remove('on'); scrim.classList.remove('on'); S.rack = S.dev = S.eq = null; dispose3d(); }, setTab: t => { S.tab = t; syncHash(); render(); window.scrollTo(0, 0); }}));

  /* ---------- software (layout.software, TOOLKIT section 9) ---------- */
  function wl(w) {
    if (!w) return '';
    const k = typeof w === 'string' ? w : Array.isArray(w) ? w.join(' / ') : ((w.classes || []).join(' / ') || w.kind || w.type || '');
    const src = typeof w === 'object' ? (w.source || w.basis || '') : '';
    return k ? `<span class="tag" title="${esc(src)}">${esc(String(k).toUpperCase())}</span>` : '';
  }
  const SW = L.software || null;
  const asList = x => Array.isArray(x) ? x : Object.entries(x || {}).map(([id, v]) => Object.assign({id}, typeof v === 'object' ? v : {value: v}));
  const hostsOf = sv => [].concat(sv.hosts || sv.host || sv.devices || sv.device || sv.placed_on || []).map(h => typeof h === 'object' ? (h.device || h.id) : h);
  function hostServices(id) {
    const d = dev[id], h = SW && (SW.hosts || []).find(x => x.device === id);
    const l = (h && h.services) || (d && d.services) || [];
    if (!l.length && !h) return '';
    const nd = h && h.needs || {};
    return `<div class="blk"><h3>Software on this host · ${l.length} services${h && h.host_role ? ' · ' + esc(h.host_role) : ''}</h3>
      ${h ? `<div class="kv" style="margin-bottom:8px">${h.spec ? `<div>Spec</div><div>${esc(h.spec)}</div>` : ''}<div>Needs</div><div class="mono">${nd.cpu != null ? nd.cpu + ' cores · ' : ''}${nd.ram_gb != null ? nd.ram_gb + ' GB RAM · ' : ''}${nd.disk_gb != null ? nd.disk_gb + ' GB disk' : ''}${(nd.unpublished || []).length ? ' <span class="note">(unpublished: ' + esc(nd.unpublished.join(', ')) + ')</span>' : ''}</div>${h.fit ? `<div>Fit</div><div>${fitChip(h.fit)}</div>` : ''}</div>` : ''}
      <table class="t"><tr><th>Tool</th><th>Layer</th><th>Networks</th><th>Ports</th></tr>${l.map(sv => `<tr><td>${esc(toolName(sv.tool || sv.name || sv.id))}</td><td>${esc([].concat(sv.layer || sv.layers || []).join(', '))}</td><td class="mono">${esc([].concat(sv.networks || sv.network || []).join(', '))}</td><td class="mono">${esc([].concat(sv.ports || []).join(', '))}</td></tr>`).join('')}</table></div>`;
  }
  const toolName = t => (SW && SW.tools && SW.tools[t] && SW.tools[t].name) || t;
  const fitChip = f => { const s = String(f || ''); const c = /^OK/.test(s) ? 'ok' : /UNDER/.test(s) ? 'bad' : 'warn'; return `<span class="st ${c}">${c === 'ok' ? '✓' : c === 'bad' ? '✕' : '?'} ${esc(s.split(':')[0])}</span> <span class="note">${esc(s.split(':').slice(1).join(':'))}</span>`; };
  function records(l) {
    l = asList(l); if (!l.length) return '<div class="note">none</div>';
    const keys = [...new Set(l.flatMap(x => Object.keys(x)))].filter(k => l.some(x => x[k] != null && typeof x[k] !== 'object')).slice(0, 10);
    return `<table class="t"><tr>${keys.map(k => `<th>${esc(k.replace(/_/g, ' '))}</th>`).join('')}</tr>${l.map(x => `<tr>${keys.map(k => `<td class="${typeof x[k] === 'number' ? 'n' : ''}">${dev[x[k]] ? `<a class="lnk" data-dev="${esc(x[k])}">${esc(x[k])}</a>` : esc(typeof x[k] === 'number' ? fmt(x[k], 1) : x[k] ?? '')}</td>`).join('')}</tr>`).join('')}</table>`;
  }
  function softwareView() {
    if (!SW) return `<div class="empty">No software block in this layout (TOOLKIT.md section 9).</div>`;
    // sub-views (views7.js, TOOLKIT section 11.1): overview | physical servers | hypervisor cluster | management services | stack
    if (X.swv && S.swv && S.swv !== 'stack') return X.swv.view(S.swv);
    const swNav = X.swv ? X.swv.stackNote() : '';
    const layers = asList(SW.stack || SW.layers || {});
    const hosts = SW.hosts || [];
    const srcCol = {ra: 'var(--gpu)', request: 'var(--accent)', unspecified: 'var(--warn)', 'not-applicable': 'var(--ink-3)'};
    const W = A.workload;
    const wlTxt = W ? [].concat(W.classes || W.kind || W).join(', ') : '';
    // layers x hosts matrix
    const cell = (h, layer, tool) => (h.services || []).some(sv => sv.tool === tool || [].concat(sv.layer || []).includes(layer));
    const sizing = SW.sizing || SW.management || L.management_sizing || L.management;
    // the cluster stack (scheduler, ai-platform layers) is not defined yet: not listed as unplaced work
    const unpl = asList(SW.unplaced).filter(x => !['scheduler', 'ai-platform'].includes(x.layer));
    return `${swNav}<div class="sec-h"><h2>Software stack</h2><span class="note">${layers.length} layers · ${hosts.length} management hosts${wlTxt ? ' · workload ' + esc(wlTxt) : ''}</span></div>
      ${W && W.quotes ? `<div class="card" style="margin-bottom:16px"><h3>Workload</h3><div>${[].concat(W.classes || []).map(c => `<span class="chip">${esc(c)}</span>`).join(' ')} <span class="note">${esc(W.basis || '')}</span></div>${[].concat(W.quotes || []).slice(0, 3).map(q => `<div class="note" style="margin-top:4px">“${esc(typeof q === 'object' ? q.text || q.quote : q)}”</div>`).join('')}</div>` : ''}
      <div class="card" style="padding:0;overflow:auto"><h3 style="padding:12px 14px 0">Layers × hosts</h3><table class="t"><tr><th>Layer</th><th>Tool</th><th>Source</th>${hosts.map(h => `<th class="n" title="${esc(h.host_role || '')}"><a class="lnk" data-dev="${esc(h.device)}">${esc(h.device)}</a><div class="note" style="text-transform:none;letter-spacing:0">${esc(h.host_role || '')}</div></th>`).join('')}</tr>
      ${layers.map(l => { const t = l.tool || ''; const csl = ['scheduler', 'ai-platform'].includes(l.id); if (csl) return `<tr style="opacity:.6"><td><b>${esc(l.id)}</b></td><td colspan="${2 + hosts.length}"><span class="chip">cluster stack · not defined yet</span> <span class="note">RA candidate: ${esc(toolName(t) || 'none')}${(l.also || []).length ? ', ' + esc(l.also.map(toolName).join(', ')) : ''}</span></td></tr>`; return `<tr style="${l.source === 'not-applicable' ? 'opacity:.45' : ''}"><td><b>${esc(l.id)}</b></td><td>${esc(toolName(t))}${(l.also || []).length ? `<div class="note">also ${esc(l.also.map(toolName).join(', '))}</div>` : ''}${l.fills === 'partial' ? ' <span class="chip">partial</span>' : ''}</td><td><span class="chip" style="color:${srcCol[l.source] || ''}" title="${esc(l.quote || l.basis || '')}">${esc(l.source || '')}</span></td>${hosts.map(h => `<td class="n">${cell(h, l.id, t) ? '<b style="color:var(--gpu)">●</b>' : ''}</td>`).join('')}</tr>`; }).join('')}</table></div>
      <div class="card" style="margin-top:16px;padding:0;overflow:auto"><h3 style="padding:12px 14px 0">Which host runs what</h3><table class="t"><tr><th>Host</th><th>Role</th><th>Rack</th><th>Spec</th><th>Services</th><th>Networks</th><th>Fit</th></tr>${hosts.map(h => `<tr><td><a class="lnk" data-dev="${esc(h.device)}">${esc(h.device)}</a></td><td>${esc(h.host_role || '')}</td><td>${esc(h.rack || dev[h.device]?.rack || '')}</td><td class="note">${esc(h.spec || '')}</td><td>${Object.entries(by(h.services || [], x => x.tool)).map(([tl, l]) => `<span class="chip" title="${esc(l.flatMap(x => [].concat(x.layer || [])).join(', '))}">${esc(toolName(tl))}${l.length > 1 ? ' ×' + l.length + ' layers' : ''}</span>`).join(' ')}</td><td class="mono">${esc([...new Set([].concat(h.networks || []).concat((h.services || []).flatMap(x => x.networks || [])))].join(', '))}</td><td>${h.fit ? fitChip(h.fit) : ''}</td></tr>`).join('')}</table></div>
      ${unpl.length ? `<div class="card" style="margin-top:16px;padding:0"><h3 style="padding:12px 14px 0">Not placed</h3>${records(unpl)}</div>` : ''}
      ${X.mgmt ? X.mgmt.view() : ''}
      ${(SW.checks || []).length ? `<div class="card" style="margin-top:16px;padding:0"><h3 style="padding:12px 14px 0">Software checks</h3><table class="t">${SW.checks.map(c => `<tr><td><span class="st ${statusCls(c.status)}">${statusIcon(c.status)} ${esc(c.status)}</span></td><td>${esc(c.check)}</td><td class="note">${esc(c.detail || '')}</td></tr>`).join('')}</table></div>` : ''}`;
  }

  /* ---------- render / events ---------- */
  function render() {
    nav.innerHTML = navHTML();
    tip.classList.remove('on');
    dispose3d('hall');
    const f = {thermal: () => X.thermal ? X.thermal.view() : '', provenance: () => X.prov ? X.prov.view() : '', overrides: () => X.ovr ? X.ovr.view() : '', storage: () => X.storage ? X.storage.view() : '', trays: () => X.trays ? X.trays.view() : '', power: () => X.power ? X.power.tabView() : '', software: softwareView, floor: floorView, types: typesView, facility: facilityView, bom: bomView, fabrics: fabricsView, cables: cablesView, checks: checksView, ontology: ontologyView}[S.tab] || floorView;
    view.innerHTML = f();
    if (X.after) setTimeout(() => X.after(view), 0);
    if (false) {} if (S.tab === 'floor') { if (S.hall3d) { mount3d('hall', {glb: opts.hall3d, up: 'y', hall: true, view: 'iso', dist: 1.25, note: 'whole hall, racks at layout positions'}); floorKey(); } else wireFloor(); }
    if (S.tab === 'types') wireElev(view);
    if (S.tab === 'trays' && X.trays) X.trays.wire();
    if (S.tab === 'cables') { if (S.cab.mode === 'tree' && X.tree) X.tree.wire(); else cablesRows(); }
  }
  function select(rack, devId, eq) {
    S.rack = rack; S.dev = devId || null; S.eq = eq || null;
    syncHash(); openPanel(); renderPanel();
    if (S.tab === 'floor' && !S.hall3d) { const keep = vb; render(); vb = keep; }
  }
  function syncHash() {
    if (S.tab === 'software') { const h = `#software/${S.swv || 'overview'}`; if (location.hash !== h) history.replaceState(null, '', h); return; }
    const h = `#${S.tab}${S.rack ? '/' + S.rack : ''}${S.dev ? '/' + S.dev : ''}`;
    if (location.hash !== h) history.replaceState(null, '', h);
  }
  root.addEventListener('click', ev => {
    const t = ev.target.closest('[data-sec],[data-cabmode],[data-x],[data-tx],[data-route],[data-tab],[data-dev],[data-rack],[data-act],[data-colour],[data-ftype],[data-slot],[data-feat],[data-more],[data-cabfab],[data-r3d],[data-hall3d],.itm');
    if (!t || !root.contains(t)) return;
    const ds = t.dataset;
    if (ds.act === 'close') return closePanel();
    if (ds.act === 'theme') { const cur = document.documentElement.dataset.theme || (matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light'); document.documentElement.dataset.theme = cur === 'dark' ? 'light' : 'dark'; try { localStorage.setItem('ra-theme', document.documentElement.dataset.theme); } catch (e) {} return; }
    if (ds.act === 'dl') { const a = document.createElement('a'); a.href = URL.createObjectURL(new Blob([JSON.stringify(L, null, 1)], {type: 'application/json'})); a.download = 'layout.json'; a.click(); return; }
    if (ds.act === 'back' && opts.back) return opts.back();
    if (ds.tab) { S.tab = ds.tab; vb = null; syncHash(); render(); return; }
    if (ds.sec) { if (ds.sec === 'software') { if (S.tab !== 'software') S.lastInfra = S.tab; S.tab = 'software'; } else S.tab = S.lastInfra || 'floor'; vb = null; syncHash(); render(); window.scrollTo(0, 0); return; }
    if (ds.colour) { S.colour = ds.colour; const keep = vb; render(); vb = keep; wireFloor(); return; }
    if (ds.ftype) { S.ftype = S.ftype === ds.ftype ? null : ds.ftype; const keep = vb; render(); vb = keep; wireFloor(); return; }
    if (ds.cabmode) { S.cab.mode = ds.cabmode; render(); return; }
    if (X.click && X.click(t, ds)) return;
    if (ds.r3d) { mount3d('m3d-rack', {glb: opts.racks3d[ds.r3d], up: 'y', note: 'rack type ' + ds.r3d, dist: 1.2}); return; }
    if (ds.hall3d) { S.hall3d = !S.hall3d; dispose3d('hall'); render(); return; }
    if (ds.feat) { if (G3) G3.highlight(ds.feat); panel.querySelectorAll('.feats .chip').forEach(c => c.classList.toggle('on', c.dataset.feat === ds.feat)); document.getElementById('m3d')?.scrollIntoView({block: 'nearest', behavior: 'smooth'}); return; }
    if (ds.more) { S.cab.n += 2000; cablesRows(); return; }
    if (ds.cabfab) { S.tab = 'cables'; S.cab.fabric = ds.cabfab; render(); syncHash(); return; }
    if (t.classList.contains('itm')) {
      const rk = ds.rk;
      if (rackBy[rk]) { if (ds.dev) return select(rk, ds.dev); return select(rk, null, {rack: rk, u: +ds.u}); }
      // type elevation: open the first member rack at the same slot
      const ty = typeBy[rk]; if (!ty) return;
      const r0 = rackBy[ty.members[0]]; const sl = ds.z != null ? null : ty.slots[+ds.i];
      if (ds.z != null) { const z = (r0.zero_u || [])[+ds.z]; return select(r0.id, z?.device || null); }
      const did = sl ? slotDevice(r0.id, sl) : null;
      return select(r0.id, did, did ? null : {rack: r0.id, u: sl?.u});
    }
    if (ds.slot) return select(S.rack, null, {rack: S.rack, u: +ds.slot});
    if (ds.dev) { const d = dev[ds.dev]; if (d) select(rackBy[d.rack] ? d.rack : null, d.id); return; }
    if (ds.rack) { if (rackBy[ds.rack]) select(ds.rack, null); }
  });
  root.addEventListener('input', ev => {
    const k = ev.target.dataset.cf; if (!k) return;
    S.cab[k] = ev.target.value; S.cab.n = 400; cablesRows();
  });
  document.addEventListener('keydown', ev => { if (ev.key === 'Escape' && panel.classList.contains('on')) closePanel(); });

  // initial state from hash
  const hp = (location.hash || '').slice(1).split('/').filter(Boolean);
  if (hp[0] && tabs.some(t => t[0] === hp[0])) S.tab = hp[0];
  // #software/<view>; ?sw=<view> is the older deep link and still works
  let qsw = null; try { qsw = new URLSearchParams(location.search).get('sw'); } catch (e) {}
  if (hp[0] === 'software' || qsw) { S.tab = 'software'; if (X.swv) S.swv = X.swv.norm(hp[0] === 'software' && hp[1] ? hp[1] : qsw); syncHash(); }
  render();
  if (S.tab !== 'software' && hp[1] && rackBy[hp[1]]) select(hp[1], hp[2] && dev[hp[2]] ? hp[2] : null);
  // a link that changes only the hash (#software/<view>, #<tab>) re-renders without a reload
  window.addEventListener('hashchange', () => {
    const p = (location.hash || '').slice(1).split('/').filter(Boolean);
    if (p[0] === 'software') { S.tab = 'software'; if (X.swv) S.swv = X.swv.norm(p[1]); }
    else if (p[0] && tabs.some(t => t[0] === p[0])) S.tab = p[0];
    else return;
    render();
  });
  return {select, state: S};
};

// remembered theme
try { const t = localStorage.getItem('ra-theme'); if (t) document.documentElement.dataset.theme = t; } catch (e) {}
})();
