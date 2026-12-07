/* ref-arch viewer extension: Trays (TOOLKIT.md section 10): tray plan, row section, cable routes, media mix,
   structured cabling and placement before/after. */
(function () {
'use strict';
const RA = window.RA = window.RA || {};
(RA.ext = RA.ext || []).push(function (X, C) {
  const {L, S, dev, racks, rackBy, esc, fmt, fx, pct, by, seqColor} = C;
  if (!L.trays) return;
  const trays = L.trays, tiers = L.tray_tiers || [], hall = L.hall || {}, cab = L.cabling || {}, ST = L.structured || {}, PL = L.placement || null;
  const cableBy = Object.fromEntries((L.cables || []).map(c => [c.id, c]));
  const segBy = {}; trays.forEach(t => (t.segments || []).forEach(sg => { segBy[sg.id] = Object.assign({tray: t}, sg); }));
  const fabrics = [...new Set(trays.flatMap(t => (t.segments || []).flatMap(sg => Object.keys(sg.by_fabric || {}))))];
  const FC = f => /^(ew|ib)/.test(f) ? 'var(--gpu)' : /conv|inband|ns/.test(f) ? 'var(--eth)' : /stor/.test(f) ? 'var(--stor)' : /oob/.test(f) ? 'var(--oob)' : /nvlink/.test(f) ? 'var(--ib)' : 'var(--ink-3)';
  const MEDIA = {dac: 'var(--gpu)', acc: 'var(--c2)', aec: 'var(--eth)', aoc: 'var(--oob)', mmf: 'var(--stor)', smf: 'var(--srv)', cat6a: 'var(--ib)', 'nvlink-copper': 'var(--pwr)'};
  const TS = S.trays = S.trays || {tiers: new Set(tiers.map(t => t.tier)), fab: null, seg: null, route: null, trunk: null, moves: false, row: (hall.rows || [])[0] && hall.rows[0].id};
  const routeSet = () => {
    if (TS.route && cableBy[TS.route]) return new Set(cableBy[TS.route].route || []);
    if (TS.trunk) { const t = (ST.trunks || []).find(x => x.id === TS.trunk); return new Set((t && t.route) || []); }
    return null;
  };

  /* ---------- plan ---------- */
  function slotPos(row, index) {
    const r = racks.find(x => x.position && x.position.row === row && x.position.index === index);
    if (r) return [r.position.x_mm + (r.position.w_mm || 600) / 2, r.position.y_mm + (r.position.d_mm || 1200) / 2];
    const rw = (hall.rows || []).find(x => x.id === row); if (!rw) return null;
    const w = hall.rack_w_mm || 600; return [rw.x0 + (index - .5) * w, (rw.y0 + rw.y1) / 2];
  }
  function plan() {
    const ext = hall.extent_mm || {w: 10000, d: 10000}, pad = 700, rs = routeSet();
    let s = `<svg id="trayplan" viewBox="${-pad} ${-pad} ${ext.w + 2 * pad} ${ext.d + 2 * pad}" preserveAspectRatio="xMidYMid meet" style="width:100%;height:100%;display:block">`;
    s += `<rect x="-80" y="-80" width="${ext.w + 160}" height="${ext.d + 160}" fill="var(--frame)" rx="16"/><rect x="0" y="0" width="${ext.w}" height="${ext.d}" fill="var(--sheet)"/><rect x="0" y="0" width="${ext.w}" height="${ext.d}" fill="url(#tiles)"/>`;
    (hall.aisles || []).forEach(a => { s += `<rect x="${a.x0}" y="${a.y0}" width="${a.x1 - a.x0}" height="${a.y1 - a.y0}" fill="var(--${a.kind === 'hot' ? 'hot' : 'cold'})" opacity=".6"/>`; });
    const ends = rs && TS.route ? new Set([dev[cableBy[TS.route].a]?.rack, dev[cableBy[TS.route].b]?.rack]) : null;
    racks.forEach(r => { const p = r.position; if (!p) return; const w = p.w_mm || 600, d = p.d_mm || 1200, on = ends && ends.has(r.id);
      s += `<g data-rack="${esc(r.id)}" style="cursor:pointer"><rect x="${p.x_mm + 15}" y="${p.y_mm + 15}" width="${w - 30}" height="${d - 30}" rx="14" fill="${on ? 'var(--accent)' : 'var(--sheet-2)'}" stroke="var(--ink-3)" stroke-width="10"/><text x="${p.x_mm + w / 2}" y="${p.y_mm + d / 2 + 40}" text-anchor="middle" style="font:600 120px var(--f-num);fill:${on ? '#fff' : 'var(--ink-3)'}">${esc(r.id)}</text></g>`; });
    const order = ['power', 'copper', 'fibre'];
    const fmax = TS.fab ? Math.max(1, ...Object.values(segBy).map(sg => (sg.by_fabric || {})[TS.fab] || 0)) : 1;
    trays.slice().sort((a, b) => order.indexOf(a.tier) - order.indexOf(b.tier)).forEach(t => {
      if (!TS.tiers.has(t.tier)) return;
      const W = (t.width_mm || 150) * (t.parallel || 1), pts = (t.path || []).map(p => p.join(' ')).join(' L');
      if (t.kind === 'power') { s += `<path d="M${pts}" stroke="var(--pwr)" stroke-width="${t.depth_mm || 150}" stroke-dasharray="260 90" opacity=".55" fill="none"><title>${esc(t.id)} busway ${esc(t.busway || '')} · underside ${fmt(t.z_mm, 0)} mm</title></path>`; return; }
      s += `<path d="M${pts}" stroke="var(--rule)" stroke-width="${W}" fill="none" opacity=".9"><title>${esc(t.id)} ${esc(t.type)} ${esc(t.size || '')} (no cables on this stretch)</title></path>`;
      (t.segments || []).forEach(sg => {
        const lim = t.fill_limit_pct || 50, ratio = (sg.fill_pct || 0) / lim;
        let col = ratio > 1 ? 'var(--bad)' : seqColor(.15 + .85 * ratio), w = W * (t.tier === 'fibre' ? .8 : 1), op = 1;
        if (TS.fab) { const n = (sg.by_fabric || {})[TS.fab] || 0; col = FC(TS.fab); w = n ? Math.max(30, W * n / fmax) : 0; op = n ? 1 : 0; }
        if (rs) op = rs.has(sg.id) ? 1 : .15;
        if (!w) return;
        s += `<g class="seg${TS.seg === sg.id ? ' sel' : ''}" data-tx="seg" data-k="${esc(sg.id)}"><line x1="${sg.x0}" y1="${sg.y0}" x2="${sg.x1}" y2="${sg.y1}" stroke="${col}" stroke-width="${w}" opacity="${op}" stroke-linecap="butt"/>${rs && rs.has(sg.id) ? `<line x1="${sg.x0}" y1="${sg.y0}" x2="${sg.x1}" y2="${sg.y1}" stroke="var(--accent)" stroke-width="${Math.max(40, w * .35)}"/>` : ''}<line x1="${sg.x0}" y1="${sg.y0}" x2="${sg.x1}" y2="${sg.y1}" stroke="transparent" stroke-width="${Math.max(w, 220)}"/>
          <title>${esc(sg.id)} · ${esc(t.tier)} ${esc(t.type)} ${esc(t.size || '')} · ${sg.n} cables · fill ${fx(sg.fill_pct, 1)}% of ${fmt(lim, 0)}% limit · ${fx(sg.kg_m, 1)} kg/m${sg.kg_unknown ? ' + ' + sg.kg_unknown + ' cables of unknown weight' : ''}\n${Object.entries(sg.by_fabric || {}).map(([f, n]) => RA.fabLabel(f) + ' ' + n).join(' · ')}</title></g>`;
      });
    });
    if (TS.moves && PL) (PL.moved || []).forEach(m => {
      const a = slotPos(m.from.row, m.from.index), r = rackBy[m.rack]; if (!a || !r || !r.position) return;
      const b = [r.position.x_mm + (r.position.w_mm || 600) / 2, r.position.y_mm + (r.position.d_mm || 1200) / 2];
      s += `<path d="M${a[0]} ${a[1]}L${b[0]} ${b[1]}" stroke="var(--accent)" stroke-width="28" marker-end="url(#arr)" opacity=".85"><title>${esc(m.rack)}: ${esc(m.from.row)}-${m.from.index} → ${esc(m.to.row)}-${m.to.index}</title></path>`;
    });
    return s + `<defs><marker id="arr" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="5" markerHeight="5" orient="auto"><path d="M0 0L10 5L0 10z" fill="var(--accent)"/></marker></defs></svg>`;
  }

  /* ---------- section across a row ---------- */
  function section() {
    const rw = (hall.rows || []).find(r => r.id === TS.row); if (!rw) return '';
    const rU = Math.max(...racks.filter(r => r.position && r.position.row === rw.id).map(r => r.rack_u || 48), 42);
    const plinth = ((L.request || {}).hall || {}).plinth_mm ?? 100, top = rU * 44.45 + plinth;
    const aisles = (hall.aisles || []).filter(a => (a.rows || []).includes(rw.id));
    const y0 = Math.min(rw.y0, ...aisles.map(a => a.y0)), y1 = Math.max(rw.y1, ...aisles.map(a => a.y1));
    const ceil = hall.ceiling_mm || (cab.hall || {}).ceiling_mm || null, spr = hall.sprinkler_mm || null;
    const tz = trays.filter(t => t.row === rw.id && t.run === 'row');
    const zMax = Math.max(top + 600, ...tz.map(t => (t.z_mm || 0) + (t.depth_mm || 100) + 400), ceil || 0);
    const k = .11, W = (y1 - y0) * k + 420, H = zMax * k + 50, X = y => 60 + (y - y0) * k, Z = z => H - 30 - z * k;
    let s = `<svg viewBox="0 0 ${W} ${H}" width="${W}" height="${H}" class="pw-svg">`;
    s += `<line x1="20" x2="${W - 10}" y1="${Z(0)}" y2="${Z(0)}" stroke="var(--ink)" stroke-width="2"/>`;
    aisles.forEach(a => { s += `<rect x="${X(a.y0)}" y="${Z(top)}" width="${(a.y1 - a.y0) * k}" height="${top * k}" fill="var(--${a.kind === 'hot' ? 'hot' : 'cold'})" opacity=".7"/><text class="tl" x="${X((a.y0 + a.y1) / 2)}" y="${Z(0) - 6}" text-anchor="middle">${a.kind.toUpperCase()} ${esc(a.id)}</text>`;
      if (a.contained) s += `<rect x="${X(a.y0)}" y="${Z(top) - 4}" width="${(a.y1 - a.y0) * k}" height="5" fill="var(--contain)"><title>containment roof at the rack top, ${fmt(top, 0)} mm</title></rect><text class="nl" x="${X((a.y0 + a.y1) / 2)}" y="${Z(top) - 8}" text-anchor="middle" style="fill:var(--contain)">containment roof</text>`; });
    s += `<rect x="${X(rw.y0)}" y="${Z(top)}" width="${(rw.y1 - rw.y0) * k}" height="${top * k}" fill="var(--sheet-2)" stroke="var(--ink)" stroke-width="1.5"/><text class="tl" x="${X((rw.y0 + rw.y1) / 2)}" y="${Z(top / 2)}" text-anchor="middle">ROW ${esc(rw.id)} · ${rU}U · front ${esc(rw.front || '')}</text>`;
    const frontY = rw.front === 'N' ? rw.y0 : rw.y1;
    s += `<rect x="${X(frontY) - 2}" y="${Z(top)}" width="4" height="${top * k}" fill="var(--frame)"/>`;
    const dim = (x, za, zb, lab, col = 'var(--ink-3)') => `<line x1="${x}" x2="${x}" y1="${Z(za)}" y2="${Z(zb)}" stroke="${col}" stroke-width="1" marker-start="url(#da)" marker-end="url(#da)"/><text class="nl" x="${x + 4}" y="${(Z(za) + Z(zb)) / 2 + 3}" style="fill:${col}">${lab}</text>`;
    s += `<defs><marker id="da" viewBox="0 0 10 10" refX="5" refY="5" markerWidth="5" markerHeight="5" orient="auto-start-reverse"><path d="M0 0L10 5L0 10z" fill="var(--ink-3)"/></marker></defs>`;
    s += dim(30, 0, top, `${fmt(top, 0)}`);
    const seenTier = new Set();
    tz.sort((a, b) => a.z_mm - b.z_mm).forEach((t, i) => {
      const yc = t.kind === 'power' ? ((hall.busways || []).find(b => b.id === t.busway) || {}).y_mm ?? (t.path && t.path[0] && t.path[0][1]) : (tiers.find(x => x.tier === t.tier)?.y_by_row || {})[rw.id] ?? (t.path && t.path[0] && t.path[0][1]);
      const w = (t.width_mm || 150) * (t.parallel || 1), d = t.depth_mm || 100;
      const col = t.kind === 'power' ? 'var(--pwr)' : t.kind === 'fibre' ? 'var(--oob)' : 'var(--gpu)';
      s += `<rect x="${X(yc - w / 2)}" y="${Z(t.z_mm + d)}" width="${w * k}" height="${d * k}" fill="${col}" opacity=".8" stroke="var(--ink)" stroke-width=".8"><title>${esc(t.id)} ${esc(t.type)} ${esc(t.size || '')} · underside ${fmt(t.z_mm, 0)} mm · ${t.width_mm ? fmt(t.width_mm, 0) + ' x ' : ''}${fmt(d, 0)} mm${t.fill_pct != null ? ' · fill ' + fx(t.fill_pct, 1) + '%' : ''}</title></rect>`;
      if (!seenTier.has(t.tier)) { seenTier.add(t.tier);
        const lx = X(y1) + 70 + seenTier.size * 0;
        s += `<line x1="${X(yc + w / 2)}" x2="${lx - 4}" y1="${Z(t.z_mm + d / 2)}" y2="${Z(t.z_mm + d / 2)}" stroke="var(--ink-3)" stroke-width=".6" stroke-dasharray="2 2"/><text class="nl" x="${lx}" y="${Z(t.z_mm + d / 2) + 3}">${esc(t.tier)} · ${esc(t.type)} ${esc(t.size || '')}${t.fill_pct != null ? ' · fill ' + fx(t.fill_pct, 0) + '%' : ''} · underside ${fmt(t.z_mm, 0)}</text>`;
        s += dim(X(y1) + 14 + (seenTier.size - 1) * 16, top, t.z_mm, '', col);
        s += `<text class="nl" x="${X(y1) + 14 + (seenTier.size - 1) * 16 - 3}" y="${Z(t.z_mm) + 11}" text-anchor="end" style="fill:${col}">+${fmt(t.z_mm - top, 0)}</text>`; }
    });
    if (ceil) s += `<line x1="20" x2="${W - 10}" y1="${Z(ceil)}" y2="${Z(ceil)}" stroke="var(--ink)" stroke-dasharray="6 4"/><text class="nl" x="24" y="${Z(ceil) - 4}">ceiling ${fmt(ceil, 0)} mm</text>`;
    if (spr) s += `<line x1="20" x2="${W - 10}" y1="${Z(spr)}" y2="${Z(spr)}" stroke="var(--cool)" stroke-dasharray="3 3"/><text class="nl" x="24" y="${Z(spr) - 4}">sprinkler ${fmt(spr, 0)} mm</text>`;
    s += `<text class="nl" x="${W - 10}" y="${H - 8}" text-anchor="end">mm above finished floor · clearances measured from the rack top</text></svg>`;
    return s + (ceil ? '' : `<div class="note">No ceiling or sprinkler height in the layout (rules.hall.ceiling_mm); clearance to them is not checked.</div>`);
  }

  /* ---------- side cards ---------- */
  function mediaMix() {
    const mm = cab.media_mix || {}, tot = Object.values(mm).reduce((a, b) => a + b, 0) || 1;
    const bf = cab.by_fabric || {};
    return `<div style="display:flex;height:22px;gap:2px;border-radius:3px;overflow:hidden">${Object.entries(mm).map(([m, n]) => `<div style="flex:${n};background:${MEDIA[m] || 'var(--ink-3)'}" title="${esc(m)} ${n}"></div>`).join('')}</div>
      <div class="legend" style="margin:6px 0 10px">${Object.entries(mm).map(([m, n]) => `<span><i class="sw" style="background:${MEDIA[m] || 'var(--ink-3)'}"></i>${esc(m.toUpperCase())} <b class="mono">&nbsp;${n}</b> <span class="note">${pct(n / tot)}</span></span>`).join('')}</div>
      <table class="t"><tr><th>Fabric</th><th class="n">Links</th><th class="n">Total m</th><th class="n">Max m</th><th>Media</th></tr>${Object.entries(bf).sort((x, y) => RA.fabSort(x[0], y[0])).map(([f, v]) => `<tr><td>${esc(RA.fabLabel(f))}</td><td class="n">${fmt(v.n, 0)}</td><td class="n">${fmt(v.total_m, 0)}</td><td class="n">${fx(v.max_m, 1)}</td><td class="mono">${Object.entries(v.media || {}).map(([m, n]) => `${m} ${n}`).join(' · ')}</td></tr>`).join('')}</table>
      <div class="note" style="margin-top:6px">${fmt(cab.total_m, 0)} m routed · longest ${fx(cab.max_m, 1)} m · ${cab.over_reach || 0} over reach</div>`;
  }
  function structured() {
    const mode = ST.mode || 'point-to-point';
    let h = `<div class="kv"><div>Mode</div><div><b>${esc(mode)}</b></div><div>Why</div><div class="note">${esc(ST.reason || '')}</div>${ST.threshold ? `<div>Threshold</div><div class="note">${esc(ST.threshold.rule || '')} ${esc(ST.threshold.value ?? '')}</div>` : ''}${ST.loss ? `<div>Loss</div><div class="mono">worst ${fx(ST.loss.worst_db, 2)} dB of ${fx(ST.loss.budget_db, 2)} dB${ST.loss.worst_cable ? ' · ' + esc(ST.loss.worst_cable) : ''}</div>` : ''}</div>`;
    if ((ST.trunks || []).length) h += `<div style="max-height:240px;overflow:auto;margin-top:8px"><table class="t"><tr><th>Trunk</th><th>Racks</th><th class="n">Fibres</th><th class="n">Links</th><th class="n">m</th></tr>${ST.trunks.map(t => `<tr class="clk" data-tx="trunk" data-k="${esc(t.id)}" style="${TS.trunk === t.id ? 'background:var(--accent-soft)' : ''}"><td class="mono">${esc(t.id)}</td><td class="mono">${esc(t.a_rack)} ↔ ${esc(t.b_rack)}</td><td class="n">${t.fibres}</td><td class="n">${(t.cables || []).length}</td><td class="n">${fx(t.length_m, 1)}</td></tr>`).join('')}</table></div>`;
    if ((ST.panels || []).length) h += `<table class="t" style="margin-top:8px"><tr><th>Rack</th><th class="n">MPO ports</th><th class="n">RU needed</th><th class="n">RU patch</th><th class="n">RU free</th><th>OK</th></tr>${ST.panels.map(p => `<tr><td class="mono">${esc(p.rack)}</td><td class="n">${p.ports}</td><td class="n">${p.ru_needed}</td><td class="n">${p.ru_patch_existing}</td><td class="n">${p.ru_free}</td><td>${p.ok ? '<span class="st ok">✓</span>' : '<span class="st bad">✕</span>'}</td></tr>`).join('')}</table>`;
    return h;
  }
  function placement() {
    if (!PL) return '<div class="note">No placement step in this layout.</div>';
    const b = PL.before || {}, a = PL.after || {};
    const row = (k, lab, d = 0) => `<tr><td>${lab}</td><td class="n">${fmt(b[k], d)}</td><td class="n">${fmt(a[k], d)}</td><td class="n" style="color:${a[k] < b[k] ? 'var(--good)' : a[k] > b[k] ? 'var(--bad)' : ''}">${b[k] ? pct(a[k] / b[k] - 1) : '—'}</td></tr>`;
    return `<table class="pw"><tr><th></th><th>before</th><th>after</th><th>change</th></tr>${row('total_m', 'Total length m')}${row('max_m', 'Longest link m', 1)}${row('over_reach', 'Links over reach')}${row('energy', 'Objective')}</table>
      <div class="note" style="margin-top:6px">${esc(PL.method || '')}, ${fmt(PL.iters, 0)} iterations, seed ${esc(PL.seed)} · ${(PL.moved || []).length} racks moved · ${esc((PL.constraints || []).join('; '))}</div>
      <label class="note" style="display:flex;gap:6px;align-items:center;margin-top:6px"><input type="checkbox" data-tx="moves" ${TS.moves ? 'checked' : ''}> show moves on the plan (old slot → new)</label>`;
  }
  function routeCard() {
    const c = TS.route && cableBy[TS.route]; if (!c) return '';
    const sx = c.structured;
    return `<div class="card" style="border-color:var(--accent)"><h3>Cable ${esc(c.id)} · ${esc(RA.fabLabel(c.fabric, c))} <a class="lnk" data-tx="clear" style="float:right">clear</a></h3><div class="kv">
      <div>Ends</div><div><a class="lnk" data-dev="${esc(c.a)}">${esc(c.a)}</a> ${esc(c.a_port)} → <a class="lnk" data-dev="${esc(c.b)}">${esc(c.b)}</a> ${esc(c.b_port)}</div>
      <div>Media</div><div><span class="chip" style="color:${MEDIA[c.media] || ''}">${esc((c.media || '').toUpperCase())}</span> ${esc(c.media_form || '')}</div>
      <div>Length</div><div class="mono">${fx(c.length_m, 1)} m routed · ${fx(c.length_m_direct, 1)} m direct · reach ${fmt(c.reach_m, 0)} m ${c.over_reach ? '<span class="st bad">over reach</span>' : ''}</div>
      <div>Tier</div><div>${esc(c.tier || '')} · ${(c.route || []).length} segments</div>
      ${sx ? `<div>Structured</div><div class="mono">trunk ${esc(sx.trunk)} · panels ${esc(sx.panel_a)} / ${esc(sx.panel_b)} · cords ${fx(sx.cord_a_m, 1)} + ${fx(sx.cord_b_m, 1)} m · ${sx.mated_pairs} mated pairs · ${fx(sx.loss_db, 2)} of ${fx(sx.budget_db, 2)} dB</div>` : ''}
      </div><div class="note mono" style="margin-top:6px">${(c.route || []).map(esc).join(' → ')}</div></div>`;
  }
  function segCard() {
    const sg = TS.seg && segBy[TS.seg]; if (!sg) return '';
    const cs = (L.cables || []).filter(c => (c.route || []).includes(sg.id) && (!TS.fab || c.fabric === TS.fab));
    return `<div class="card"><h3>${esc(sg.id)} · ${esc(sg.tray.type)} ${esc(sg.tray.size || '')} <a class="lnk" data-tx="clear" style="float:right">clear</a></h3>
      <div class="kv"><div>Cables</div><div class="mono">${sg.n} · ${Object.entries(sg.by_fabric || {}).map(([f, n]) => RA.fabLabel(f) + ' ' + n).join(' · ')}</div><div>Fill</div><div class="mono">${fx(sg.fill_pct, 1)}% of ${fmt(sg.tray.fill_limit_pct, 0)}% (${fmt(sg.area_mm2, 0)} of ${fmt(sg.tray.area_mm2, 0)} mm²)</div><div>Load</div><div class="mono">${fx(sg.kg_m, 2)} kg/m${sg.kg_unknown ? ` + ${sg.kg_unknown} cables of unknown weight` : ''}</div><div>Height</div><div class="mono">underside ${fmt(sg.tray.z_mm, 0)} mm</div></div>
      <div style="max-height:260px;overflow:auto;margin-top:8px"><table class="t"><tr><th>Cable</th><th>Fabric</th><th>Media</th><th>Ends</th><th class="n">m</th></tr>${cs.slice(0, 300).map(c => `<tr class="clk" data-route="${esc(c.id)}"><td class="mono">${esc(c.id)}</td><td>${esc(RA.fabLabel(c.fabric, c))}</td><td>${esc(c.media || '')}</td><td class="mono">${esc(c.a)} → ${esc(c.b)}</td><td class="n">${fx(c.length_m, 1)}</td></tr>`).join('')}</table></div></div>`;
  }
  function view() {
    const tt = cab.trays || {};
    const chk = (cab.checks || []);
    return `<div class="sec-h"><h2>Cable trays</h2><span class="note">${trays.length} trays · ${Object.keys(segBy).length} loaded segments · ${esc(ST.mode || '')} · ${Object.entries(tt).map(([t, v]) => `${t} ${v.type} ${v.width_mm} mm × ${v.parallel}, max fill ${fx(v.max_fill_pct, 0)}%`).join(' · ')}</span></div>
      <div class="filters">${tiers.map(t => `<button class="chip click${TS.tiers.has(t.tier) ? ' on' : ''}" data-tx="tier" data-k="${esc(t.tier)}" style="height:30px;padding:0 10px">${esc(t.tier)} <span class="note">${esc(t.type || '')} · ${fmt(t.z_mm, 0)} mm</span></button>`).join('')}
        <span style="width:12px"></span><button class="chip click${!TS.fab ? ' on' : ''}" data-tx="fab" data-k="" style="height:30px;padding:0 10px">Fill %</button>${fabrics.map(f => `<button class="chip click${TS.fab === f ? ' on' : ''}" data-tx="fab" data-k="${esc(f)}" style="height:30px;padding:0 10px"><i class="sw" style="background:${FC(f)}"></i>${esc(RA.fabLabel(f))}</button>`).join('')}</div>
      <div class="trays-wrap"><div style="min-width:0">
        <div class="plan" style="height:min(70vh,640px)">${plan()}</div>
        <div class="legend" style="margin-top:6px">${TS.fab ? `<span><i class="sw" style="background:${FC(TS.fab)}"></i>${esc(RA.fabLabel(TS.fab))} cables per segment (width)</span>` : `<span style="display:flex;align-items:center;gap:6px">fill 0<i style="display:inline-block;width:110px;height:10px;border-radius:2px;background:linear-gradient(90deg,${seqColor(.15)},${seqColor(.6)},${seqColor(1)})"></i>limit</span><span><i class="sw" style="background:var(--bad)"></i>over the fill limit</span>`}<span><i class="sw" style="background:var(--pwr);opacity:.6"></i>busway</span><span><i class="sw" style="background:var(--rule)"></i>tray, no cables on that stretch</span><span><i class="sw" style="background:var(--accent)"></i>selected route</span><span class="note">tray widths to scale · click a segment for its cables</span></div>
        <div class="card" style="margin-top:14px"><h3>Section across row <span class="seg" style="display:inline-flex;border:1px solid var(--rule);border-radius:3px;overflow:hidden;margin-left:8px;vertical-align:middle">${(hall.rows || []).map(r => `<button data-tx="row" data-k="${esc(r.id)}" class="${TS.row === r.id ? 'on' : ''}" style="padding:2px 9px">${esc(r.id)}</button>`).join('')}</span></h3><div style="overflow:auto">${section()}</div></div>
      </div><div style="display:flex;flex-direction:column;gap:12px">${routeCard()}${segCard()}
        <div class="card"><h3>Media mix</h3>${mediaMix()}</div>
        <div class="card"><h3>Placement before / after</h3>${placement()}</div>
        <div class="card"><h3>Structured cabling</h3>${structured()}</div>
        <div class="card" style="padding:0"><h3 style="padding:12px 14px 0">Cabling checks</h3><table class="t">${chk.map(c => `<tr><td><span class="st ${C.statusCls(c.status === 'INFO' ? 'OK' : c.status === 'FAIL' ? 'SHORT' : c.status)}">${esc(c.status)}</span></td><td>${esc(c.check)}<div class="note">${esc(c.detail || '')}</div></td></tr>`).join('')}</table></div>
      </div></div>`;
  }
  function wire() {
    const svg = document.getElementById('trayplan'); if (!svg) return;
    let vb = svg.getAttribute('viewBox').split(' ').map(Number);
    svg.addEventListener('wheel', ev => { ev.preventDefault(); const f = ev.deltaY < 0 ? 1 / 1.15 : 1.15; const pt = svg.createSVGPoint(); pt.x = ev.clientX; pt.y = ev.clientY; const p = pt.matrixTransform(svg.getScreenCTM().inverse());
      vb = [p.x - (p.x - vb[0]) * f, p.y - (p.y - vb[1]) * f, vb[2] * f, vb[3] * f]; svg.setAttribute('viewBox', vb.join(' ')); }, {passive: false});
  }
  X.trays = {view, wire};

  const prev = X.click;
  X.click = function (t, ds) {
    if (ds.route) { TS.route = ds.route; TS.seg = null; TS.trunk = null; C.closePanel(); C.setTab('trays'); return true; }
    if (ds.tx) {
      const k = ds.k;
      if (ds.tx === 'tier') { TS.tiers.has(k) ? TS.tiers.delete(k) : TS.tiers.add(k); }
      else if (ds.tx === 'fab') TS.fab = k || null;
      else if (ds.tx === 'seg') { TS.seg = TS.seg === k ? null : k; TS.route = null; TS.trunk = null; }
      else if (ds.tx === 'trunk') { TS.trunk = TS.trunk === k ? null : k; TS.route = null; }
      else if (ds.tx === 'row') TS.row = k;
      else if (ds.tx === 'moves') TS.moves = !TS.moves;
      else if (ds.tx === 'clear') { TS.route = TS.seg = TS.trunk = null; }
      C.rerender(); return true;
    }
    return prev ? prev(t, ds) : false;
  };
});
})();
