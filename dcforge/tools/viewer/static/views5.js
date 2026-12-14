/* ref-arch viewer extension: provenance (estimates shown), user overrides (browser storage, export/import,
   re-generate in the builder), and the correction/sign-in hooks that call the live service when it exists. */
(function () {
'use strict';
const RA = window.RA = window.RA || {};
(RA.ext = RA.ext || []).push(function (X, C) {
  const {L, S, dev, devs, racks, esc, fmt, by} = C;
  const root = C.root;
  const LKEY = 'ra-ov:' + ((L.architecture || {}).id || 'layout') + ':' + ((L.sizing || {}).nodes || '') + ':' + ((L.sizing || {}).node_equipment || '');
  const load = () => { try { return JSON.parse(localStorage.getItem(LKEY) || '[]'); } catch (e) { return []; } };
  const save = l => { try { localStorage.setItem(LKEY, JSON.stringify(l)); } catch (e) {} };
  let OV = load();
  const keyOf = o => `${o.target}|${o.id}|${o.path}`;
  const aTarget = o => ({target: o.target === 'rule' ? `rule:${o.path}` : `${o.target}:${o.id}.${o.path}`, value: o.value, note: o.note});
  const find = k => OV.find(o => keyOf(o) === k);
  const setN = () => { const n = document.getElementById('ov-n'); if (n) n.textContent = OV.length ? ' ' + OV.length : ''; };

  /* ---------- live service (TOOLKIT section 13, stream I): feature-detected ---------- */
  const meta = document.querySelector('meta[name="ra-service"]');
  const SVC = {base: (C.opts && C.opts.service) || window.RA_SERVICE || (meta && meta.content) || (location.protocol.startsWith('http') ? location.origin + '/api' : null), ok: false, user: null, checked: false};
  async function detect() {
    if (SVC.checked || !SVC.base) return SVC.ok; SVC.checked = true;
    try {
      const ctl = new AbortController(); setTimeout(() => ctl.abort(), 1500);
      const r = await fetch(SVC.base + '/health', {signal: ctl.signal, credentials: 'include'});
      const j = r.ok ? await r.json() : null; SVC.ok = !!(j && ((j.service === 'dcforge' || j.service === 'ref-arch') || j.ok));
      if (SVC.ok) { const me = await fetch(SVC.base + '/me', {credentials: 'include'}).catch(() => null); SVC.user = me && me.ok ? await me.json() : null; }
    } catch (e) { SVC.ok = false; }
    return SVC.ok;
  }
  const noSvc = what => `<div class="card" style="border-color:var(--warn)"><b>${esc(what)} needs the live service.</b> <span class="note">This page is a static copy (shared folder), so your overrides stay in this browser only. On the ref-arch service you sign in with Google, save overrides to your account and submit corrections for review. Export the overrides JSON below to keep or send them.</span></div>`;

  /* ---------- inline override (pencil) ---------- */
  X.after = function (el) {
    setN();
    el.querySelectorAll('[data-ovk]').forEach(node => {
      if (node.dataset.ovDone) return; node.dataset.ovDone = 1;
      const o = find(node.dataset.ovk);
      if (o) node.innerHTML = `<span class="pv-user" title="your override: ${esc(o.note || '')}">✎ ${esc(fmt(o.value, 3))}${node.dataset.unit ? ' <small>' + esc(node.dataset.unit) + '</small>' : ''}</span> <s class="note" title="original value">${esc(node.dataset.orig === '' ? '—' : fmt(+node.dataset.orig, 3))}</s>`;
      const b = document.createElement('button'); b.className = 'ov-pen'; b.textContent = '✎'; b.title = 'Override this value'; b.dataset.x = 'ovedit'; b.dataset.k = node.dataset.ovk;
      node.style.position = 'relative'; node.appendChild(b);
    });
    if (document.body.classList.contains('show-est')) markEstimates(el);
  };
  function popover(anchor, k, orig, unit) {
    document.querySelectorAll('.ov-pop').forEach(p => p.remove());
    const o = find(k) || {}, [target, id, path] = k.split('|');
    const p = document.createElement('div'); p.className = 'ov-pop';
    p.innerHTML = `<div class="note mono">${esc(target)} · ${esc(id)} · ${esc(path)}</div>
      <label>New value${unit ? ' (' + esc(unit) + ')' : ''}<input type="number" step="any" value="${o.value ?? orig}" data-ovf="v"></label>
      <label>Note / evidence<input type="text" value="${esc(o.note || '')}" placeholder="e.g. vendor datasheet rev 3, p.4" data-ovf="n"></label>
      <div class="note">original: ${esc(orig === '' ? 'none' : orig)} ${unit || ''}</div>
      <div style="display:flex;gap:6px;margin-top:8px"><button class="more" data-x="ovsave" data-k="${esc(k)}" style="margin:0">Save override</button>${o.value != null ? `<button class="more" data-x="ovdel" data-k="${esc(k)}" style="margin:0">Revert</button>` : ''}<button class="more" data-x="ovclose" style="margin:0">Cancel</button></div>`;
    document.body.appendChild(p);
    const r = anchor.getBoundingClientRect(); p.style.left = Math.min(innerWidth - 300, r.left) + 'px'; p.style.top = Math.min(innerHeight - 220, r.bottom + 6) + 'px';
    p.dataset.orig = orig; p.querySelector('input').focus();
  }
  function refresh() { setN(); C.rerender(); C.rerenderPanel(); }

  /* ---------- provenance list ---------- */
  const WEAK = ['estimate', 'copied', 'allowance', 'unpublished', 'not_published', 'partial'];
  const REPLACE = {estimate: 'a published or measured figure', copied: 'the item\'s own published figure', allowance: 'a chosen product\'s published figure', not_published: 'a vendor-published figure (none found yet)', unpublished: 'a vendor-published figure (none found yet)', partial: 'figures for the items that lack them'};
  function collect() {
    const PS = L.provenance_summary;
    if (PS && Array.isArray(PS.flagged)) return PS.flagged.map(f => { const m = String(f.example || '').match(/^(\w+):([^.]+)\.(.+)$/) || [];
      const d = m[1] === 'device' ? dev[m[2]] : null;
      return {kind: f.kind, id: d ? d.equipment : (m[2] || ''), example: m[2], field: f.field, conf: f.conf, note: f.note || '', n: f.n, value: d ? ((d.power || {})[f.field] ?? d[f.field]) : null,
        target: d && (f.field in (d.power || {})) ? `equipment|${d.equipment}|power.${f.field}` : d && ['weight_kg', 'ru'].includes(f.field) ? `equipment|${d.equipment}|${f.field}` : m[1] ? `${m[1]}|${m[2]}|${f.field}` : ''}; });
    const rows = [];
    devs.forEach(d => Object.entries((d.power || {}).basis || {}).forEach(([f, b]) => { const c = RA.provConf(b); if (WEAK.includes(c)) rows.push({kind: 'device', id: d.id, equipment: d.equipment, field: 'power.' + f, conf: c, note: String(b).replace(/^[a-z_]+:\s*/, ''), value: (d.power || {})[f]}); }));
    // collapse per equipment (same text on every device of a model)
    const byK = by(rows, r => r.equipment + '|' + r.field + '|' + r.conf);
    const out = Object.values(byK).map(l => Object.assign({}, l[0], {kind: 'equipment', id: l[0].equipment, n: l.length}));
    Object.values(L.equipment || {}).forEach(e => { if (['estimate', 'allowance', 'copied'].includes(e.confidence)) out.push({kind: 'equipment', id: e.id, field: 'item (all facts)', conf: e.confidence, note: (e.power || {}).basis || e.note || e.description || '', n: devs.filter(d => d.equipment === e.id).length}); });
    racks.forEach(r => Object.entries((r.totals || {}).basis || {}).forEach(([f, b]) => { const c = RA.provConf(b); if (WEAK.includes(c)) out.push({kind: 'rack', id: r.id, field: 'totals.' + f, conf: c, note: String(b).replace(/^[a-z_]+:\s*/, '')}); }));
    return out;
  }
  function provView() {
    const rows = collect(), cnt = by(rows, r => r.conf);
    const ps = L.provenance_summary, PS = ps;
    return `<div class="sec-h"><h2>Provenance</h2><span class="note">${ps ? 'from layout.provenance_summary' : 'derived from the basis notes on every figure (A\'s uniform tags replace this when they land)'} · <a class="lnk" data-x="est">${document.body.classList.contains('show-est') ? 'hide' : 'show'} estimates across views</a></span></div>
      <div class="tiles">${WEAK.filter(c => (cnt[c] || []).length || ['estimate', 'copied', 'allowance', 'unpublished'].includes(c)).map(c => `<div><div class="k">${RA.provMark(c, c) || ''} ${c.replace('_', ' ')}</div><div class="v">${fmt((cnt[c] || []).reduce((a, r) => a + (r.n || 1), 0), 0)}</div><div class="s">${esc(REPLACE[c])}</div></div>`).join('')}</div>
      <div class="legend" style="margin-bottom:10px"><span>Markers:</span>${['derived', 'estimate', 'copied', 'allowance', 'not_published', 'partial', 'user'].map(c => `<span>${RA.provMark(c, c)} ${c.replace('_', ' ')}</span>`).join('')}<span class="note">published and vendor figures carry no marker</span></div>
      ${PS && PS.counts ? `<div class="legend" style="margin-bottom:10px"><span class="note">All figures in this layout:</span>${Object.entries(PS.counts).map(([c, n]) => `<span>${RA.provMark(c, c) || ''} ${esc(c)} <b class="mono">&nbsp;${fmt(n, 0)}</b></span>`).join('')}</div>` : ''}
      ${L.request_provenance ? `<div class="note" style="margin-bottom:10px">Request keys you set: ${Object.entries(L.request_provenance).filter(([k, v]) => v === 'user').map(([k]) => `<span class="chip">${esc(k)}</span>`).join(' ')} · all others are defaults</div>` : ''}
      <div class="tscroll"><table class="t"><tr><th>Conf</th><th>Item</th><th>Field</th><th class="n">Used by</th><th>Basis today</th><th>Would be replaced by</th><th></th></tr>${rows.sort((a, b) => WEAK.indexOf(a.conf) - WEAK.indexOf(b.conf)).map(r => {
        const e = (L.equipment || {})[r.id];
        return `<tr><td>${RA.provMark(r.conf, r.conf + ': ' + (r.note || ''))} ${esc(r.conf.replace('_', ' '))}</td><td>${e ? esc((e.vendor || '') + ' ' + (e.model || r.id)) + `<div class="note mono">${esc(r.id)}</div>` : dev[r.id] ? `<a class="lnk" data-dev="${esc(r.id)}">${esc(r.id)}</a>` : esc(r.id)}</td><td class="mono">${esc(r.field)}</td><td class="n">${r.n ?? ''}${r.example ? `<div class="note mono">e.g. ${dev[r.example] ? `<a class="lnk" data-dev="${esc(r.example)}">${esc(r.example)}</a>` : esc(r.example)}</div>` : ''}</td><td class="note">${esc(r.note || '')}</td><td class="note">${esc(r.replace_with || REPLACE[r.conf] || '')}</td><td>${(() => { const k = r.target || (r.field.startsWith('power.') || r.field === 'item (all facts)' ? `${r.kind === 'equipment' ? 'equipment' : r.kind}|${r.id}|${r.field === 'item (all facts)' ? 'power.nameplate_kw' : r.field}` : ''); return k ? `<button class="chip click" data-x="ovedit" data-k="${esc(k)}" data-orig="${r.value ?? ''}">✎ override</button>` : ''; })()}</td></tr>`;
      }).join('')}</table></div>`;
  }
  X.prov = {view: provView};
  function markEstimates(el) {
    el.querySelectorAll('.pv-v').forEach(n => n.classList.add('pv-hl'));
  }

  /* ---------- overrides panel ---------- */
  function regenLink() {
    const req = Object.assign({}, L.request || {}, {overrides: OV.map(aTarget)});
    return '../builder/builder.html#req=' + encodeURIComponent(btoa(unescape(encodeURIComponent(JSON.stringify(req)))));
  }
  function ovView() {
    return `<div class="sec-h"><h2>Your overrides</h2><span class="note">${OV.length} value${OV.length === 1 ? '' : 's'} · stored in this browser (${esc(LKEY)})</span></div>
      <div class="filters"><a class="more" style="margin:0;text-decoration:none" href="${esc(regenLink())}" target="_blank" rel="noopener" title="Opens the builder with this layout's request plus your overrides and runs the generator (Pyodide)">Re-generate with overrides ↗</a>
        <button class="more" data-x="ovexport" style="margin:0">Export JSON</button><label class="more" style="margin:0;cursor:pointer">Import JSON<input type="file" accept="application/json" data-x="ovimport" style="display:none"></label>
        <span style="flex:1"></span><button class="more" data-x="signin" style="margin:0">${SVC.user ? 'Signed in as ' + esc(SVC.user.email || SVC.user.name || '') : 'Sign in to save'}</button><button class="more" data-x="correct" style="margin:0;border-color:var(--accent);color:var(--accent)">Submit correction…</button></div>
      <div id="svc-msg"></div>
      ${OV.length ? `<div class="tscroll"><table class="t"><tr><th>Target</th><th>Item</th><th>Field</th><th class="n">Original</th><th class="n">Override</th><th>Note</th><th>When</th><th></th></tr>${OV.map(o => `<tr><td>${esc(o.target)}</td><td class="mono">${dev[o.id] ? `<a class="lnk" data-dev="${esc(o.id)}">${esc(o.id)}</a>` : esc(o.id)}</td><td class="mono">${esc(o.path)}</td><td class="n">${esc(o.original ?? '—')}</td><td class="n"><span class="pv-user">✎ ${esc(o.value)}</span></td><td class="note">${esc(o.note || '')}</td><td class="note">${esc((o.ts || '').slice(0, 16).replace('T', ' '))}</td><td><button class="chip click" data-x="ovdel" data-k="${esc(keyOf(o))}">revert</button></td></tr>`).join('')}</table></div>`
        : '<div class="empty">No overrides yet. Hover any figure with a ✎ (power tiles, item specification, BOM unit kW and kg, Provenance tab) to change it.</div>'}
      ${(L.overrides || []).length ? `<div class="card" style="margin-top:14px;padding:0"><h3 style="padding:12px 14px 0">Applied in this layout (layout.overrides)</h3><table class="t"><tr><th>Target</th><th class="n">Value</th><th>Note</th><th>Applied</th></tr>${L.overrides.map(o => `<tr><td class="mono">${esc(o.target)}</td><td class="n"><span class="pv-user">✎ ${esc(o.value)}</span></td><td class="note">${esc(o.note || '')} ${esc(o.by || '')}</td><td>${o.applied === false ? '<span class="st bad">✕ not applied</span>' : '<span class="st ok">✓</span>'}</td></tr>`).join('')}</table></div>` : ''}
      <div class="note" style="margin-top:10px">Overridden values show here and on the page as ✎ value with the original struck through. A full recalculation (rack totals, facility, checks) runs in the builder: <b>Re-generate with overrides</b> sends <span class="mono">request.overrides[]</span> to the generator.</div>`;
  }
  X.ovr = {view: ovView};

  /* ---------- correction dialog ---------- */
  function correctionDialog() {
    document.querySelectorAll('.ov-modal').forEach(m => m.remove());
    const m = document.createElement('div'); m.className = 'ov-modal';
    m.innerHTML = `<div class="ov-box"><h2 style="margin:0 0 6px;font:600 18px var(--f-ui)">Submit a correction</h2><div class="note">Reviewers check the evidence before the database changes. Nothing is changed until a reviewer accepts it.</div>
      <h3 class="note" style="margin:14px 0 6px;text-transform:uppercase;letter-spacing:.08em;font-size:11px">What will change</h3>
      ${OV.length ? `<table class="t"><tr><th>Item</th><th>Field</th><th class="n">From</th><th class="n">To</th></tr>${OV.map(o => `<tr><td class="mono">${esc(o.id)}</td><td class="mono">${esc(o.path)}</td><td class="n">${esc(o.original ?? '—')}</td><td class="n"><b>${esc(o.value)}</b></td></tr>`).join('')}</table>` : '<div class="note">No overrides to submit. Make an override first (✎ on any figure).</div>'}
      <h3 class="note" style="margin:14px 0 6px;text-transform:uppercase;letter-spacing:.08em;font-size:11px">Evidence</h3>
      <div class="form" style="display:grid;grid-template-columns:1fr 1fr;gap:10px">
        <label>Source URL<input type="url" data-ev="url" placeholder="https://…"></label><label>Document title<input type="text" data-ev="doc" placeholder="Datasheet, user guide…"></label>
        <label>Page / section<input type="text" data-ev="page" placeholder="p. 12, Table 3"></label><label>Document date<input type="date" data-ev="date"></label>
        <label style="grid-column:1/-1">Note for the reviewer<textarea data-ev="note" rows="3" placeholder="What the source says and why it applies"></textarea></label></div>
      <div id="corr-msg" style="margin-top:8px"></div>
      <div style="display:flex;gap:8px;justify-content:flex-end;margin-top:12px"><button class="more" data-x="mclose" style="margin:0">Cancel</button><button class="more" data-x="csend" style="margin:0;background:var(--accent);color:#fff;border-color:var(--accent)" ${OV.length ? '' : 'disabled'}>Submit for review</button></div></div>`;
    document.body.appendChild(m);
  }
  async function sendCorrection() {
    const msg = document.getElementById('corr-msg');
    if (!(await detect())) { msg.innerHTML = noSvc('Submitting a correction'); return; }
    if (!SVC.user) { msg.innerHTML = `<div class="note">Sign in first: <a class="lnk" href="${esc(SVC.base + '/auth/google/start?return=' + encodeURIComponent(location.href))}">Sign in with Google</a></div>`; return; }
    const ev = {}; document.querySelectorAll('[data-ev]').forEach(i => { ev[i.dataset.ev] = i.value; });
    if (!ev.url && !ev.doc) { msg.innerHTML = '<div class="note" style="color:var(--bad)">Give a source URL or document.</div>'; return; }
    try {
      const r = await fetch(SVC.base + '/corrections', {method: 'POST', credentials: 'include', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({layout: {arch: (L.architecture || {}).id, request: L.request || null}, overrides: OV.map(aTarget), changes: OV, evidence: ev})});
      msg.innerHTML = r.ok ? '<div class="st ok">✓ submitted for review</div>' : `<div class="st bad">✕ ${r.status} ${esc(await r.text())}</div>`;
    } catch (e) { msg.innerHTML = `<div class="st bad">✕ ${esc(e.message)}</div>`; }
  }

  /* ---------- clicks ---------- */
  const prev = X.click;
  X.click = function (t, ds) {
    const x = ds.x;
    if (x === 'est') { document.body.classList.toggle('show-est'); document.querySelectorAll('.pv-v').forEach(n => n.classList.toggle('pv-hl', document.body.classList.contains('show-est'))); C.rerender(); C.rerenderPanel(); return true; }
    if (x === 'ovpanel') { C.closePanel(); C.setTab('overrides'); return true; }
    if (x === 'ovedit') { const host = t.closest('[data-ovk]'); popover(t, ds.k, host ? host.dataset.orig : (ds.orig || ''), host ? host.dataset.unit : ''); return true; }
    if (x === 'ovdel') { OV = OV.filter(o => keyOf(o) !== ds.k); save(OV); document.querySelectorAll('.ov-pop').forEach(p => p.remove()); refresh(); return true; }
    if (x === 'signin') { detect().then(ok => { const el = document.getElementById('svc-msg'); if (!ok) { if (el) el.innerHTML = noSvc('Saving to the database'); return; }
      if (SVC.user) { fetch(SVC.base + '/overrides', {method: 'PUT', credentials: 'include', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({key: LKEY, overrides: OV})}).then(r => { if (el) el.innerHTML = r.ok ? '<div class="st ok">✓ saved to your account</div>' : `<div class="st bad">✕ ${r.status}</div>`; }); }
      else location.href = SVC.base + '/auth/google/start?return=' + encodeURIComponent(location.href); }); return true; }
    if (x === 'correct') { correctionDialog(); return true; }
    if (x === 'ovexport') { const a = document.createElement('a'); a.href = URL.createObjectURL(new Blob([JSON.stringify({key: LKEY, layout: (L.architecture || {}).id, overrides: OV}, null, 1)], {type: 'application/json'})); a.download = 'overrides.json'; a.click(); return true; }
    return prev ? prev(t, ds) : false;
  };
  document.addEventListener('click', ev => {
    const b = ev.target.closest('[data-x]'); if (!b) return;
    const x = b.dataset.x;
    if (x === 'ovsave') { const p = b.closest('.ov-pop'), v = p.querySelector('[data-ovf=v]').value, n = p.querySelector('[data-ovf=n]').value, [target, id, path] = b.dataset.k.split('|');
      if (v === '' || isNaN(+v)) return;
      OV = OV.filter(o => keyOf(o) !== b.dataset.k); OV.push({target, id, path, value: +v, original: p.dataset.orig === '' ? null : +p.dataset.orig, note: n, conf: 'user', ts: new Date().toISOString()});
      save(OV); p.remove(); refresh(); }
    if (x === 'ovclose') b.closest('.ov-pop').remove();
    if (x === 'mclose') b.closest('.ov-modal').remove();
    if (x === 'csend') sendCorrection();
    if (x === 'ovdel' && !root.contains(b)) { OV = OV.filter(o => keyOf(o) !== b.dataset.k); save(OV); b.closest('.ov-pop') && b.closest('.ov-pop').remove(); refresh(); }
  });
  document.addEventListener('change', ev => {
    const i = ev.target; if (i.dataset.x !== 'ovimport' || !i.files[0]) return;
    i.files[0].text().then(t => { try { const j = JSON.parse(t); const l = Array.isArray(j) ? j : j.overrides || []; l.forEach(o => { OV = OV.filter(x => keyOf(x) !== keyOf(o)); OV.push(o); }); save(OV); refresh(); } catch (e) { alert('Not an overrides JSON: ' + e.message); } });
  });
  setTimeout(setN, 0);
  detect();
});
})();
