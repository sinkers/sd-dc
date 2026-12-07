/* ref-arch viewer extensions: the cable tree (Cables tab) and power cabling (rack, device, Power tab).
   Registers through RA.ext; app.js hands each extension its context. */
(function () {
'use strict';
const RA = window.RA = window.RA || {};
(RA.ext = RA.ext || []).push(function (X, C) {
  const {L, S, dev, devs, racks, rackBy, cablesBy, eqOf, esc, fmt, fx, pct, by} = C;
  const cables = L.cables || [];

  /* =================== cable tree =================== */
  const FAB = [
    ['compute', 'Compute E-W', f => /^(ew|ib|compute|east-west)$/.test(f)],
    ['converged', 'Converged / N-S', f => /^(conv|inband|ns|frontend|north-south)$/.test(f)],
    ['storage', 'Storage', f => /^stor/.test(f)],
    ['oob', 'OOB / BMC', f => /^(oob|bmc)$/.test(f)],
    ['nvlink', 'NVLink', f => f === 'nvlink'],
    ['power', 'PSU → PDU cords', f => f === 'power' || f === 'busbar'],
    ['feed', 'PDU → busway tap-off', f => f === 'feed'],
    ['liquid', 'Liquid', f => f === 'liquid'],
  ];
  const fabOf = c => { const f = c.fabric || c.kind || ''; const g = FAB.find(x => x[2](f)); return g ? g[0] : f; };
  const present = [...new Set(cables.map(fabOf))];
  const groups = FAB.filter(g => present.includes(g[0])).concat(present.filter(p => !FAB.some(g => g[0] === p)).map(p => [p, RA.fabLabel(p)]));
  const FCOL = {compute: 'var(--gpu)', converged: 'var(--eth)', storage: 'var(--stor)', oob: 'var(--oob)', nvlink: 'var(--ib)', power: 'var(--pwr)', feed: 'var(--pwr)', liquid: 'var(--cool)'};
  const RAIL = ['var(--gpu)', 'var(--c2)', 'var(--eth)', 'var(--oob)', 'var(--stor)', 'var(--srv)', 'var(--ib)', 'var(--pwr)'];
  const T = S.tree = S.tree || {fab: groups[0] ? groups[0][0] : null, open: new Set(), sel: null, edge: null, colour: 'rail'};

  function tierOf(role) {
    role = role || '';
    if (/border|core|router|firewall|-agg|super-spine|cdu/.test(role)) return 3;
    if (/spine|busway/.test(role)) return 2;
    if (/leaf|switch-tray|pdu|manifold|busbar/.test(role)) return 1;
    return 0;
  }
  const SWROLE = {compute: /^(ew|ib|compute)-|spine|leaf/, converged: /^(conv|inband|ns|eth|border|frontend)-|-agg|router|firewall/, storage: /^stor-/, oob: /^oob/,
    nvlink: /nvlink-switch/, power: /pdu|busbar|busway/, feed: /pdu|busway/, liquid: /manifold|cdu/};
  const tierIn = role => { const re = SWROLE[T.fab]; return re && !re.test(role || '') ? 0 : tierOf(role); };
  const rowOf = rid => (rackBy[rid] && rackBy[rid].position && rackBy[rid].position.row) || '?';
  function build() {
    const cs = cables.filter(c => fabOf(c) === T.fab && dev[c.a] && dev[c.b]);
    const tierDevs = [new Set(), new Set(), new Set(), new Set()];
    cs.forEach(c => [c.a, c.b].forEach(id => tierDevs[tierIn(dev[id].role)].add(id)));
    // keep the two ends of every link on different tiers when roles collide (e.g. leaf to leaf)
    const level = tierDevs.map(s => s.size > 40 ? (new Set([...s].map(id => dev[id].rack)).size > 40 ? 'row' : 'rack') : 'dev');
    const keyOf = id => {
      const d = dev[id], t = tierIn(d.role), lv = level[t], rk = d.rack || d.row || 'hall';
      if (lv === 'dev' || !d.rack) return id;
      const kr = 'R:' + t + ':' + rk, kw = 'W:' + t + ':' + rowOf(rk);
      if (lv === 'row' && !T.open.has(kw)) return kw;
      if (!T.open.has(kr)) return kr;
      return id;
    };
    const nodes = {}, edges = {};
    cs.forEach(c => {
      let a = c.a, b = c.b;
      if (tierIn(dev[a].role) > tierIn(dev[b].role)) [a, b] = [b, a];
      const ka = keyOf(a), kb = keyOf(b);
      [[ka, a], [kb, b]].forEach(([k, id]) => { const n = nodes[k] = nodes[k] || {k, tier: tierIn(dev[id].role), devs: new Set(), links: 0, roles: new Set()}; n.devs.add(id); n.links++; n.roles.add(dev[id].role); });
      if (ka === kb) { nodes[ka].internal = (nodes[ka].internal || 0) + 1; return; }
      const col = T.colour === 'rail' && c.rail ? 'r' + c.rail : 'f';
      const ek = ka + '|' + kb + '|' + col + '|' + (c.plane || '');
      const e = edges[ek] = edges[ek] || {k: ek, a: ka, b: kb, col, rail: c.rail, plane: c.plane, n: 0, cables: []};
      e.n++; e.cables.push(c);
    });
    return {cs, nodes, edges: Object.values(edges), level};
  }
  function label(n) {
    const k = n.k;
    if (k.startsWith('R:')) return k.split(':')[2];
    if (k.startsWith('W:')) return 'row ' + k.split(':')[2];
    return k;
  }
  let G = null;
  function view() {
    G = build();
    const tiers = [3, 2, 1, 0].filter(t => Object.values(G.nodes).some(n => n.tier === t));
    const byT = {}; Object.values(G.nodes).forEach(n => (byT[n.tier] = byT[n.tier] || []).push(n));
    Object.values(byT).forEach(l => l.sort((a, b) => label(a).localeCompare(label(b), undefined, {numeric: true})));
    const maxN = Math.max(1, ...Object.values(byT).map(l => l.length));
    const W = Math.max(1360, maxN * 30 + 170), rowH = 180, top = 96;
    const pos = {};
    tiers.forEach((t, i) => { const l = byT[t]; l.forEach((n, j) => { pos[n.k] = [120 + (W - 170) * (l.length === 1 ? .5 : j / (l.length - 1)), top + i * rowH]; }); });
    const H = top + (tiers.length - 1) * rowH + 110;
    // highlight: from the selected node, follow links upward (and one hop down from a switch)
    let hiN = null, hiE = null;
    if (T.sel && G.nodes[T.sel]) {
      hiN = new Set([T.sel]); hiE = new Set();
      const adj = {}; G.edges.forEach(e => { (adj[e.a] = adj[e.a] || []).push(e); (adj[e.b] = adj[e.b] || []).push(e); });
      const st = [T.sel];
      while (st.length) { const k = st.pop(); (adj[k] || []).forEach(e => { const o = e.a === k ? e.b : e.a; if (G.nodes[o].tier > G.nodes[k].tier) { hiE.add(e.k); if (!hiN.has(o)) { hiN.add(o); st.push(o); } } }); }
      if (G.nodes[T.sel].tier > 0) (adj[T.sel] || []).forEach(e => { const o = e.a === T.sel ? e.b : e.a; if (G.nodes[o].tier < G.nodes[T.sel].tier) { hiE.add(e.k); hiN.add(o); } });
    }
    const showCounts = G.edges.length <= 500;
    let s = `<svg class="tree" viewBox="0 0 ${W} ${H}" width="${W}" height="${H}">`;
    tiers.forEach((t, i) => { s += `<text class="tl" x="6" y="${top + i * rowH - 18}">${['ENDPOINTS', 'LEAF / ACCESS', 'SPINE', 'CORE / BORDER'][t]}</text><line x1="0" x2="${W}" y1="${top + i * rowH}" y2="${top + i * rowH}" class="tg"/>`; });
    const colOf = e => e.col.startsWith('r') ? RAIL[(e.rail - 1) % RAIL.length] : (FCOL[T.fab] || 'var(--ink-3)');
    G.edges.sort((x, y) => (hiE && hiE.has(x.k) ? 1 : 0) - (hiE && hiE.has(y.k) ? 1 : 0)).forEach(e => {
      const [x1, y1] = pos[e.a], [x2, y2] = pos[e.b], my = (y1 + y2) / 2;
      const w = Math.min(9, 1 + 1.4 * Math.log2(e.n)), on = !hiE || hiE.has(e.k);
      s += `<g class="edge${T.edge === e.k ? ' sel' : ''}" data-x="edge" data-k="${esc(e.k)}"><path d="M${x1} ${y1}C${x1} ${my} ${x2} ${my} ${x2} ${y2}" stroke="${colOf(e)}" stroke-width="${w}" ${e.plane > 1 ? 'stroke-dasharray="6 3"' : ''} opacity="${on ? (hiE ? .95 : .55) : .06}" fill="none"/><path d="M${x1} ${y1}C${x1} ${my} ${x2} ${my} ${x2} ${y2}" stroke="transparent" stroke-width="${w + 8}" fill="none"/>`;
      if (showCounts && e.n > 1 && on) s += `<text class="cnt" x="${(x1 + x2) / 2}" y="${my + 3}">${e.n}</text>`;
      s += `<title>${esc(label(G.nodes[e.a]))} ↔ ${esc(label(G.nodes[e.b]))}: ${e.n} links${e.rail ? ' · rail ' + e.rail : ''}${e.plane ? ' · plane ' + e.plane : ''}</title></g>`;
    });
    const many = maxN > 16;
    Object.values(G.nodes).forEach(n => {
      const [x, y] = pos[n.k], grp = !G.nodes[n.k].devs.has(n.k), d = grp ? null : dev[n.k];
      const k = d ? C.catKey(eqOf(d.equipment).category) : (n.tier ? 'eth' : 'gpu');
      const on = !hiN || hiN.has(n.k), w = grp ? 22 : 14, h = grp ? 14 : 12;
      const lab = label(n) + (grp ? ` ×${n.devs.size}` : '');
      s += `<g class="tnode${T.sel === n.k ? ' sel' : ''}" data-x="node" data-k="${esc(n.k)}" opacity="${on ? 1 : .25}"><rect x="${x - w / 2}" y="${y - h / 2}" width="${w}" height="${h}" rx="${grp ? 7 : 2}" fill="${C.cv(k)}" stroke="var(--ink)" stroke-width="${T.sel === n.k ? 2.5 : .8}"/>`;
      const tierMany = Object.values(G.nodes).filter(z => z.tier === n.tier).length > 16;
      s += tierMany || n.tier === 0 ? `<text class="nl" transform="translate(${x + 3} ${y + (n.tier === 0 ? 14 : -11)}) rotate(${n.tier === 0 ? 55 : -55})" text-anchor="start">${esc(lab)}</text>`
        : `<text class="nl" x="${x}" y="${y - 12}" text-anchor="middle">${esc(lab)}</text>`;
      s += `<title>${esc(lab)}${grp ? ' (click to expand)' : ' · ' + esc(d.role)} · ${n.links} link ends${n.internal ? ' · ' + n.internal + ' inside' : ''}</title></g>`;
    });
    s += '</svg>';
    const railLeg = T.colour === 'rail' && G.cs.some(c => c.rail) ? [...new Set(G.cs.map(c => c.rail).filter(Boolean))].sort((a, b) => a - b).map(r => `<span><i class="sw" style="background:${RAIL[(r - 1) % RAIL.length]}"></i>rail ${r}</span>`).join('') + (G.cs.some(c => c.plane > 1) ? '<span>dashed = plane 2</span>' : '') : `<span><i class="sw" style="background:${FCOL[T.fab] || 'var(--ink-3)'}"></i>${esc((groups.find(g => g[0] === T.fab) || [0, T.fab])[1])}</span>`;
    return `<div class="filters">${groups.map(([k, n]) => `<button class="chip click${T.fab === k ? ' on' : ''}" data-x="fab" data-k="${esc(k)}" style="height:30px;padding:0 10px"><i class="sw" style="background:${FCOL[k] || 'var(--ink-3)'}"></i>${esc(n)} <span class="note">${cables.filter(c => fabOf(c) === k).length}</span></button>`).join('')}
      <span style="flex:1"></span><span class="seg" style="display:inline-flex;border:1px solid var(--rule);border-radius:3px;overflow:hidden">${[['rail', 'Colour by rail'], ['fabric', 'by fabric']].map(([k, n]) => `<button data-x="tcol" data-k="${k}" class="${T.colour === k ? 'on' : ''}">${n}</button>`).join('')}</span>
      ${T.open.size ? `<button class="chip click" data-x="collapse" style="height:30px;padding:0 10px">Collapse all</button>` : ''}</div>
      <div class="legend" style="margin-bottom:8px">${railLeg}<span class="note">${fmt(G.cs.length, 0)} links in ${G.edges.length} bundles · line weight = links in the bundle · groups (rounded) aggregate by ${G.level.includes('row') ? 'row / rack' : 'rack'}; click one to expand · click a node to trace its paths, a bundle for its cables</span></div>
      <div class="treewrap">${s}</div><div id="tree-insp">${inspector()}</div>`;
  }
  function inspector() {
    if (!G) return '';
    if (T.edge) {
      const e = G.edges.find(x => x.k === T.edge); if (!e) return '';
      return `<div class="card" style="margin-top:12px;padding:0"><h3 style="padding:12px 14px 0">${esc(label(G.nodes[e.a]))} ↔ ${esc(label(G.nodes[e.b]))} · ${e.n} cables${e.rail ? ' · rail ' + e.rail : ''}${e.plane ? ' · plane ' + e.plane : ''}</h3>${cabTable(e.cables)}</div>`;
    }
    if (T.sel && G.nodes[T.sel]) {
      const n = G.nodes[T.sel], ids = [...n.devs];
      const cs = G.cs.filter(c => n.devs.has(c.a) || n.devs.has(c.b));
      const d = ids.length === 1 && ids[0] === n.k ? dev[n.k] : null;
      return `<div class="card" style="margin-top:12px;padding:0"><h3 style="padding:12px 14px 0">${esc(label(n))}${d ? ` · ${esc(d.role)} · ${esc(eqOf(d.equipment).model || '')} · <a class="lnk" data-dev="${esc(d.id)}">open detail</a>` : ` · ${ids.length} devices`} · ${cs.length} cables on ${esc((groups.find(g => g[0] === T.fab) || [0, T.fab])[1])}</h3>${cabTable(cs)}</div>`;
    }
    return '';
  }
  function cabTable(l) {
    return `<div style="max-height:360px;overflow:auto"><table class="t"><tr><th>Cable</th><th>A end</th><th>A port</th><th>B end</th><th>B port</th><th>Rail / plane</th><th class="n">Speed</th><th>Medium</th><th class="n">m</th></tr>${l.slice(0, 400).map(c => `<tr><td class="mono">${(c.route || []).length ? `<a class="lnk" data-route="${esc(c.id)}">${esc(c.id)}</a>` : esc(c.id)}</td><td><a class="lnk" data-dev="${esc(c.a)}">${esc(c.a)}</a> <span class="note">${esc(dev[c.a]?.rack || '')}</span></td><td class="mono">${esc(c.a_port)}</td><td><a class="lnk" data-dev="${esc(c.b)}">${esc(c.b)}</a> <span class="note">${esc(dev[c.b]?.rack || '')}</span></td><td class="mono">${esc(c.b_port)}</td><td class="mono">${c.rail ? 'r' + c.rail : ''}${c.plane ? ' p' + c.plane : ''}</td><td class="n">${c.speed_gbps ? c.speed_gbps + 'G' : ''}</td><td>${esc(c.medium || '')}</td><td class="n">${fmt(c.length_m, 1)}</td></tr>`).join('')}${l.length > 400 ? `<tr><td colspan="9" class="note">${l.length - 400} more: use the table view</td></tr>` : ''}</table></div>`;
  }
  X.tree = {view, wire() {}};

  /* =================== power cabling =================== */
  const pcab = cables.filter(c => c.kind === 'power' && c.fabric !== 'feed' && c.fabric !== 'busbar');
  const feeds = cables.filter(c => c.fabric === 'feed');
  const feedOf = {}; feeds.forEach(c => { feedOf[c.a] = c; });
  const sideOf = id => (feedOf[id] && feedOf[id].side) || (dev[id] && dev[id].side) || '?';
  const cordSide = c => c.side || sideOf(c.b);
  const isPdu = id => dev[id] && /pdu|busway|busbar/.test(dev[id].role);
  function parseActive(n, red) {
    if (!n || red == null) return null;
    const s = String(red), g = [...s.matchAll(/(\d+)\s*\+\s*(\d+)/g)].map(m => [+m[1], +m[2]]);
    if (g.length) { const [a, b] = g[0]; if (a + b === n) return a; if (n % (a + b) === 0) return n * a / (a + b); return null; }
    const m = s.match(/\bN\s*\+\s*(N|\d+)\b/i); if (m) return m[1].toUpperCase() === 'N' ? n / 2 : n - +m[1];
    return null;
  }
  // outlet details: A's fields when present, else derived (marked)
  function outletInfo(c) {
    const o = c.b_port || '', n = +(o.match(/\d+/) || [0])[0];
    const fixture = c.phase == null;
    return {outlet: c.outlet ?? o, n, phase: c.phase ?? (n ? 'L' + ((n - 1) % 3 + 1) : '?'), group: c.breaker ?? c.branch ?? c.outlet_group ?? (n ? 'B' + Math.ceil(n / 8) : '?'),
      cord: c.cord ?? c.medium ?? '', fixture};
  }
  const psuOf = port => { const m = String(port || '').match(/psu\s*(\d+)/i); return m ? +m[1] : String(port); };
  const PDD = Object.fromEntries(((L.power_distribution || {}).devices || []).map(x => [x.device, x]));
  function devicePower(id) {
    const d = dev[id], e = eqOf(d.equipment), cords = pcab.filter(c => c.a === id && isPdu(c.b));
    const psu = (e.electrical && e.electrical.psu) || (e.power && e.power.psu) || {};
    const psus = [...new Set(cords.map(c => psuOf(c.psu || c.a_port)))];
    const count = psu.count || psus.length;
    const need = parseActive(count, psu.redundancy);
    const kw = (d.power && (d.power.design_kw ?? d.power.nameplate_kw)) || 0;
    const per = cords.length ? kw / cords.length : 0;
    const survive = side => psus.filter(p => cords.some(c => psuOf(c.psu || c.a_port) === p && cordSide(c) !== side)).length;
    const okSide = side => need == null ? null : survive(side) >= need;
    const pd = PDD[id], fl = (pd && pd.feed_loss) || {};
    const surv = {}, ok = {};
    TRAINS.forEach(t => { const f = fl[t]; surv[t] = f && f.surviving_psus != null ? f.surviving_psus : survive(t); ok[t] = f && f.ok != null ? f.ok : okSide(t); });
    const nd = pd && pd.active_needed != null ? pd.active_needed : need;
    return {d, e, cords, psus, count, need: nd, red: (pd && pd.redundancy) || psu.redundancy, kw, per, surv, ok};
  }
  function rackPower(rid) {
    const r = rackBy[rid];
    const ids = [...new Set(pcab.filter(c => dev[c.a] && dev[c.a].rack === rid && isPdu(c.b)).map(c => c.a))];
    const D = ids.map(devicePower);
    const pdus = {};
    D.forEach(x => x.cords.forEach(c => {
      const p = pdus[c.b] = pdus[c.b] || {id: c.b, side: cordSide(c), feed: feedOf[c.b], out: [], ph: {L1: 0, L2: 0, L3: 0}, phLoss: {L1: 0, L2: 0, L3: 0}};
      const oi = outletInfo(c); p.out.push({c, oi, x});
      p.ph[oi.phase] = (p.ph[oi.phase] || 0) + (c.load_kw ?? x.per);
      const sameSide = x.cords.filter(k => cordSide(k) === p.side).length;
      p.phLoss[oi.phase] = (p.phLoss[oi.phase] || 0) + (c.load_kw_feed_loss ?? (sameSide ? x.kw / sameSide : 0));
    }));
    const P = Object.values(pdus).sort((a, b) => (a.side + a.id).localeCompare(b.side + b.id, undefined, {numeric: true}));
    const kwT = Object.fromEntries(TRAINS.map(t => [t, P.filter(p => p.side === t).reduce((a, p) => a + p.ph.L1 + p.ph.L2 + p.ph.L3, 0)]));
    const fails = D.filter(x => Object.values(x.ok).some(v => v === false)), unk = D.filter(x => x.need == null);
    const failsLose = t => D.filter(x => x.ok[t] === false);
    return {r, D, P, kwT, fails, failsLose, unk, fixture: pcab.some(c => c.phase == null)};
  }
  const short = id => { const d = dev[id]; const m = String(id).match(/pdu-?(\d+)$/); return m ? 'PDU ' + m[1] : d && d.rack && id.startsWith(d.rack + '-') ? id.slice(d.rack.length + 1) : id; };
  const PH = {L1: 'var(--ph1)', L2: 'var(--ph2)', L3: 'var(--ph3)'};
  const TPAL = ['var(--gpu)', 'var(--ib)', 'var(--c2)', 'var(--eth)', 'var(--stor)', 'var(--oob)', 'var(--srv)', 'var(--pwr)'];
  const TRAINS = [...new Set(pcab.map(c => c.side || sideOf(c.b)).concat(feeds.map(c => c.side)).filter(x => x && x !== '?'))].sort();
  const SIDE = Object.fromEntries(TRAINS.map((t, i) => [t, TPAL[i % TPAL.length]]));
  const PT = S.ptrain = S.ptrain || {lose: null};
  const trainChips = () => TRAINS.length ? `<div class="filters" style="margin:0 0 8px"><span class="note">Lose train:</span><button class="chip click${!PT.lose ? ' on' : ''}" data-x="lose" data-k="">none</button>${TRAINS.map(t => `<button class="chip click${PT.lose === t ? ' on' : ''}" data-x="lose" data-k="${esc(t)}"><i class="sw" style="background:${SIDE[t]}"></i>${esc(t)}</button>`).join('')}</div>` : '';
  const trainLegend = () => TRAINS.map(t => `<span><i class="sw" style="background:${SIDE[t]}"></i>train ${esc(t)}</span>`).join('');
  function inletPositions(x, W, Hh) {
    // inlet positions from the rear-face features: psuN-inlet[-a|-b] or psuN; fall back to an even spread
    const f = ((x.e.faces || {}).rear || {}).features || [], env = x.e.envelope_mm || {};
    const fw = env.w || 440, fh = env.h || (x.d.ru || 1) * 44.45;
    return x.cords.map((c, i) => {
      const m = String(c.psu || c.a_port).match(/psu\s*(\d+)(?:[.-]([12ab]))?/i);
      let ft = null;
      if (m) { const ab = m[2] ? (/^(1|a)$/i.test(m[2]) ? 'a' : 'b') : ''; ft = f.find(z => z.id === `psu${m[1]}-inlet${ab ? '-' + ab : ''}`) || f.find(z => z.id === `psu${m[1]}-inlet`) || f.find(z => z.id === `psu${m[1]}`); }
      if (ft && ft.x_mm != null) return {c, x: ft.x_mm / fw * W, y: Hh - ft.y_mm / fh * Hh, real: true};
      return {c, x: W * (.15 + .7 * (i + .5) / x.cords.length), y: Hh / 2, real: false};
    });
  }
  function rackSVG(R) {
    const r = R.r, U = r.rack_u || 48, px = 11, W = 150, top = 70, Hr = U * px;
    const half = new Set(TRAINS.slice(0, Math.ceil(TRAINS.length / 2))), left = R.P.filter(p => half.has(p.side) || !TRAINS.includes(p.side)), right = R.P.filter(p => !left.includes(p));
    const bw = 34, gap = 70, xr = 40 + left.length * (bw + 16) + gap, xBR = xr + W + gap;
    const Wt = xBR + right.length * (bw + 16) + 30;
    let s = `<svg class="pw-svg" viewBox="0 0 ${Wt} ${top + Hr + 40}" width="${Wt}" height="${top + Hr + 40}">`;
    s += `<rect x="${xr - 6}" y="${top - 6}" width="${W + 12}" height="${Hr + 12}" rx="2" fill="var(--frame)"/><rect x="${xr}" y="${top}" width="${W}" height="${Hr}" fill="var(--paper)"/>`;
    s += `<text class="tl" x="${xr + W / 2}" y="${top + Hr + 26}" text-anchor="middle">REAR VIEW · ${esc(r.id)}</text>`;
    const inl = {};
    R.D.forEach(x => {
      const sl = (r.slots || []).find(z => C.slotDevice(r.id, z) === x.d.id);
      const u = sl ? sl.u : x.d.u || 1, ru = sl ? sl.ru : x.d.ru || 1, y = top + (U - (u + ru - 1)) * px, h = ru * px;
      s += `<g data-dev="${esc(x.d.id)}" style="cursor:pointer"><rect x="${xr + 1}" y="${y + .5}" width="${W - 2}" height="${h - 1}" rx="1" fill="var(--sheet-2)" stroke="var(--ink-3)" stroke-width=".7"/>`;
      if (h >= 14) s += `<text class="nl" x="${xr + 4}" y="${y + 10}">${esc(x.d.id)}</text>`;
      inletPositions(x, W - 2, h - 1).forEach(p => { inl[p.c.id] = [xr + 1 + p.x, y + .5 + p.y]; s += `<rect x="${xr + p.x - 3}" y="${y + p.y - 2.5}" width="6" height="5" rx="1" fill="${SIDE[cordSide(p.c)] || 'var(--ink-3)'}" stroke="var(--ink)" stroke-width=".5"><title>${esc(x.d.id)} ${esc(p.c.a_port)}${p.real ? '' : ' (position not in face data)'}</title></rect>`; });
      s += `<title>${esc(x.d.id)} · ${x.psus.length} PSUs ${esc(x.red || '')} · ${fx(x.kw, 2)} kW</title></g>`;
    });
    const drawPdu = (p, x) => {
      const maxO = Math.max(...p.out.map(o => o.oi.n), 6), step = (Hr - 20) / maxO;
      s += `<g><rect x="${x}" y="${top}" width="${bw}" height="${Hr}" rx="3" fill="var(--pwr)" opacity=".18" stroke="${SIDE[p.side] || 'var(--ink-3)'}" stroke-width="1.5"/><text class="nl" x="${x + bw / 2}" y="${top - 30}" text-anchor="middle" style="font-weight:600">${esc(short(p.id))}</text><text class="nl" x="${x + bw / 2}" y="${top - 19}" text-anchor="middle">train ${esc(p.side)}</text>${PT.lose === p.side ? `<line x1="${x}" y1="${top}" x2="${x + bw}" y2="${top + Hr}" stroke="var(--bad)" stroke-width="2"/><line x1="${x + bw}" y1="${top}" x2="${x}" y2="${top + Hr}" stroke="var(--bad)" stroke-width="2"/>` : ''}`;
      if (p.feed) s += `<line x1="${x + bw / 2}" x2="${x + bw / 2}" y1="${top - 14}" y2="${top}" stroke="${SIDE[p.side] || 'var(--ink-3)'}" stroke-width="3"/><text class="nl" x="${x + bw / 2}" y="${top - 52}" text-anchor="middle">${esc(p.feed.b)} ${esc(p.feed.b_port || '')}</text><rect x="${x + bw / 2 - 8}" y="${top - 47}" width="16" height="7" fill="${SIDE[p.side]}"><title>tap-off ${esc(p.feed.b_port || '')} on ${esc(p.feed.b)}</title></rect><line x1="${x + bw / 2}" x2="${x + bw / 2}" y1="${top - 40}" y2="${top - 34}" stroke="${SIDE[p.side]}" stroke-width="2"/>`;
      p.out.forEach(o => {
        const oy = top + 10 + (o.oi.n - .5) * step, ox = x + bw / 2;
        s += `<rect x="${ox - 6}" y="${oy - 4}" width="12" height="8" rx="1.5" fill="${PH[o.oi.phase] || 'var(--ink-3)'}"><title>outlet ${esc(o.oi.outlet)} · ${esc(o.oi.phase)} · group ${esc(o.oi.group)}${o.oi.fixture ? ' (phase and group derived)' : ''} ← ${esc(o.c.a)} ${esc(o.c.a_port)}</title></rect>`;
        const a = inl[o.c.id]; if (a) { const toRight = x > xr; const sx = toRight ? x : x + bw;
          s += `<path class="cord" d="M${a[0]} ${a[1]}C${toRight ? xr + W + 30 : xr - 30} ${a[1]} ${toRight ? sx - 20 : sx + 20} ${oy} ${toRight ? ox - 6 : ox + 6} ${oy}" stroke="${SIDE[p.side] || 'var(--ink-3)'}" fill="none" stroke-width="1.1" opacity="${PT.lose === p.side ? .08 : .75}" ${PT.lose === p.side ? 'stroke-dasharray="3 3"' : ''}><title>${esc(o.c.a)} ${esc(o.c.a_port)} → ${esc(p.id)} ${esc(o.oi.outlet)} (${esc(o.oi.phase)}) · ${esc(o.oi.cord)} · ${fmt(o.c.length_m, 1)} m</title></path>`; }
      });
      s += '</g>';
    };
    left.forEach((p, i) => drawPdu(p, 40 + i * (bw + 16)));
    right.forEach((p, i) => drawPdu(p, xBR + i * (bw + 16)));
    return s + '</svg>';
  }
  function phaseTable(R) {
    const rows = R.P.map(p => {
      const cap = ((eqOf(dev[p.id].equipment).capacity || {}).power_kw) || null, per = cap ? cap / 3 : null;
      const cell = (v, lv) => `<td class="n" style="white-space:nowrap">${fx(v, 2)} <span class="note">/ ${fx(lv, 2)}</span>${per ? `<div class="meter" style="margin-top:2px;height:5px"><i style="width:${Math.min(100, 100 * v / per)}%;background:${v > per ? 'var(--bad)' : 'var(--gpu)'}"></i></div>` : ''}</td>`;
      const t = p.ph.L1 + p.ph.L2 + p.ph.L3, mx = Math.max(p.ph.L1, p.ph.L2, p.ph.L3), mean = t / 3;
      return `<tr><td style="white-space:nowrap"><a class="lnk" data-dev="${esc(p.id)}">${esc(short(p.id))}</a> <span class="chip" style="color:${SIDE[p.side] || ''}">${esc(p.side)}</span><div class="note">${p.feed ? `${esc(p.feed.b)} · ${esc(p.feed.b_port || '')}` : 'no feed recorded'}</div></td><td class="n">${p.out.length}</td>${['L1', 'L2', 'L3'].map(l => cell(p.ph[l] || 0, p.phLoss[l] || 0)).join('')}<td class="n">${fx(t, 2)}</td><td class="n">${mean ? pct(mx / mean - 1) : '—'}</td><td class="n">${cap ? fmt(cap, 1) : '—'}</td></tr>`;
    }).join('');
    return `<table class="t"><tr><th>PDU · feed</th><th class="n">Outlets</th><th class="n"><i class="sw" style="background:var(--ph1);display:inline-block"></i> L1</th><th class="n"><i class="sw" style="background:var(--ph2);display:inline-block"></i> L2</th><th class="n"><i class="sw" style="background:var(--ph3);display:inline-block"></i> L3</th><th class="n">Total</th><th class="n">Imbal.</th><th class="n">Rating</th></tr>${rows}</table><div class="note" style="margin-top:4px">kW per phase: normal / with the other feed lost</div>`;
  }
  function checkTable(D) {
    const st = v => v == null ? '<span class="st warn">? redundancy unknown</span>' : v ? '<span class="st ok">✓ OK</span>' : '<span class="st bad">✕ FAIL</span>';
    return `<table class="t"><tr><th>Device</th><th>PSU redundancy</th><th class="n">PSUs cabled</th><th class="n">Need</th>${TRAINS.map(t => `<th style="${PT.lose === t ? 'color:var(--accent)' : ''}">Lose ${esc(t)}</th>`).join('')}<th class="n">kW</th></tr>${D.map(x => `<tr><td><a class="lnk" data-dev="${esc(x.d.id)}">${esc(x.d.id)}</a> <span class="note">${esc(x.e.model || '')}</span></td><td class="mono">${esc(x.red || '—')}</td><td class="n">${x.psus.length}${x.count && x.count !== x.psus.length ? ' / ' + x.count : ''}</td><td class="n">${x.need ?? '—'}</td>${TRAINS.map(t => `<td style="${PT.lose === t ? 'background:var(--accent-soft)' : ''}">${st(x.ok[t])} <span class="note">${x.surv[t]} left</span></td>`).join('')}<td class="n">${fx(x.kw, 2)}</td></tr>`).join('')}</table>`;
  }
  function rackBlock(r) {
    const R = rackPower(r.id);
    if (!R.D.length) return '';
    const tot = Object.values(R.kwT).reduce((a, b) => a + b, 0) || 1;
    return `<div class="blk"><h3>Power cabling · ${R.D.length} devices · ${R.P.length} PDUs · ${TRAINS.length} trains</h3>${trainChips()}
      <div class="pgrid" style="margin-bottom:10px">${TRAINS.filter(t => R.kwT[t]).map(t => `<div><div class="k"><i class="sw" style="background:${SIDE[t]};display:inline-block"></i> Train ${esc(t)}</div><div class="v">${fx(R.kwT[t], 1)}<small>kW · ${Math.round(100 * R.kwT[t] / tot)}%</small></div>${PT.lose && PT.lose !== t ? `<div class="b">${R.failsLose(PT.lose).length ? '' : 'carries the load if ' + esc(PT.lose) + ' is lost'}</div>` : ''}</div>`).join('')}<div><div class="k">${PT.lose ? 'Lose ' + esc(PT.lose) : 'N-1 check'}</div>${(() => { const f = PT.lose ? R.failsLose(PT.lose) : R.fails; return `<div class="v" style="color:${f.length ? 'var(--bad)' : 'var(--good)'}">${f.length ? f.length + ' drop' : 'all stay up'}</div>`; })()}${R.unk.length ? `<div class="b">${R.unk.length} without redundancy data</div>` : ''}</div></div>
      <div class="pw-wrap">${rackSVG(R)}</div>
      <div class="legend" style="margin:6px 0 10px">${trainLegend()}<span><i class="sw" style="background:var(--ph1)"></i>L1</span><span><i class="sw" style="background:var(--ph2)"></i>L2</span><span><i class="sw" style="background:var(--ph3)"></i>L3</span><span class="note">inlets placed from each device's rear-face PSU features where recorded${R.fixture ? '; phase and breaker group derived from the outlet number until the layout carries them' : ''}</span></div>
      <div style="overflow:auto">${phaseTable(R)}</div><div style="overflow:auto;margin-top:10px">${checkTable(R.D)}</div></div>`;
  }
  function deviceBlock(d) {
    if (!pcab.some(c => c.a === d.id && isPdu(c.b))) {
      if (isPdu(d.id)) { const l = pcab.filter(c => c.b === d.id); return `<div class="blk"><h3>Outlets · ${l.length} cords · side ${esc(sideOf(d.id))}</h3><div style="max-height:300px;overflow:auto"><table class="t"><tr><th>Outlet</th><th>Phase</th><th>Group</th><th>Device</th><th>PSU</th><th>Cord</th><th class="n">m</th></tr>${l.sort((a, b) => outletInfo(a).n - outletInfo(b).n).map(c => { const o = outletInfo(c); return `<tr><td class="mono">${esc(o.outlet)}</td><td><i class="sw" style="background:${PH[o.phase]};display:inline-block"></i> ${esc(o.phase)}</td><td class="mono">${esc(o.group)}</td><td><a class="lnk" data-dev="${esc(c.a)}">${esc(c.a)}</a></td><td class="mono">${esc(c.a_port)}</td><td>${esc(o.cord)}</td><td class="n">${fmt(c.length_m, 1)}</td></tr>`; }).join('')}</table></div>${feedOf[d.id] ? `<div class="note" style="margin-top:6px">Fed from <a class="lnk" data-dev="${esc(feedOf[d.id].b)}">${esc(feedOf[d.id].b)}</a> ${esc(feedOf[d.id].b_port || '')} (${esc(feedOf[d.id].medium || '')})</div>` : ''}</div>`; }
      return '';
    }
    const x = devicePower(d.id), W = 300, Hh = Math.max(40, Math.min(150, W * ((x.e.envelope_mm || {}).h || 88) / ((x.e.envelope_mm || {}).w || 440)));
    const pts = inletPositions(x, W, Hh);
    let svg = `<svg viewBox="-4 -4 ${W + 8} ${Hh + 8}" width="${W + 8}" height="${Hh + 8}" class="pw-svg"><rect x="0" y="0" width="${W}" height="${Hh}" rx="2" fill="var(--sheet-2)" stroke="var(--ink-3)"/>`;
    (((x.e.faces || {}).rear || {}).features || []).filter(f => f.kind === 'psu' && f.x_mm != null).forEach(f => { const fw = (x.e.envelope_mm || {}).w || 440, fh = (x.e.envelope_mm || {}).h || 88;
      svg += `<rect x="${(f.x_mm - f.w_mm / 2) / fw * W}" y="${Hh - (f.y_mm + f.h_mm / 2) / fh * Hh}" width="${f.w_mm / fw * W}" height="${f.h_mm / fh * Hh}" fill="none" stroke="var(--ink-3)" stroke-dasharray="2 2"/><text class="nl" x="${f.x_mm / fw * W}" y="${Hh - f.y_mm / fh * Hh + 3}" text-anchor="middle" opacity=".6" dy="${-f.h_mm / fh * Hh / 2 + 9}">${esc(f.id)}</text>`; });
    pts.forEach(p => { svg += `<rect x="${p.x - 4}" y="${p.y - 3.5}" width="8" height="7" rx="1" fill="${SIDE[cordSide(p.c)] || 'var(--ink-3)'}" stroke="var(--ink)" stroke-width=".6"><title>${esc(p.c.a_port)} → ${esc(p.c.b)} ${esc(p.c.b_port)}</title></rect>`; });
    svg += `<text class="tl" x="${W / 2}" y="${Hh - 4}" text-anchor="middle">REAR</text></svg>`;
    const st = v => v == null ? '<span class="st warn">? unknown</span>' : v ? '<span class="st ok">✓ stays up</span>' : '<span class="st bad">✕ goes down</span>';
    return `<div class="blk"><h3>Power cords · ${x.cords.length} · PSUs ${esc(x.red || '')}</h3><div style="display:flex;gap:16px;flex-wrap:wrap;align-items:flex-start"><div>${svg}</div><div class="kv" style="min-width:220px">${TRAINS.filter(t => x.cords.some(c => cordSide(c) === t) || x.ok[t] != null).map(t => `<div>Lose train ${esc(t)}</div><div>${st(x.ok[t])} <span class="note">${x.surv[t]} of ${x.psus.length} PSUs left, need ${x.need ?? '?'}</span></div>`).join('')}<div>Load per cord</div><div class="mono">${fx(x.per, 2)} kW (normal)</div></div></div>
      <table class="t" style="margin-top:8px"><tr><th>PSU inlet</th><th>PDU</th><th>Train</th><th>Outlet</th><th>Phase</th><th>Group</th><th>Cord</th><th class="n">m</th></tr>${x.cords.map(c => { const o = outletInfo(c); return `<tr><td class="mono">${esc(c.a_port)}</td><td><a class="lnk" data-dev="${esc(c.b)}">${esc(c.b)}</a></td><td style="color:${SIDE[cordSide(c)] || ''}">${esc(cordSide(c))}</td><td class="mono">${esc(o.outlet)}</td><td><i class="sw" style="background:${PH[o.phase]};display:inline-block"></i> ${esc(o.phase)}${o.fixture ? '*' : ''}</td><td class="mono">${esc(o.group)}${o.fixture ? '*' : ''}</td><td>${esc(o.cord)}</td><td class="n">${fmt(c.length_m, 1)}</td></tr>`; }).join('')}</table>${x.cords.some(c => c.phase == null) ? '<div class="note">* derived from the outlet number until the layout carries phase and breaker group</div>' : ''}</div>`;
  }
  function n1Table() {
    const TL = (L.power_distribution || {}).train_loads; if (!TL || !TL.n_minus_1) return '';
    const PD = L.power_distribution, nm = TL.n_minus_1, rat = TL.rating_kw, norm = (TL.normal || {}).cluster || {};
    return `<div class="card" style="margin-bottom:16px;padding:0;overflow:auto"><h3 style="padding:12px 14px 0">Trains · ${esc(PD.topology || '')} · rack feed ${esc(PD.rack_feed || '')}${rat ? ' · rating ' + fmt(rat, 0) + ' kW per train' : ''}</h3>
      <table class="t"><tr><th>Lost train</th>${TRAINS.map(t => `<th class="n"><i class="sw" style="background:${SIDE[t]};display:inline-block"></i> ${esc(t)} kW</th>`).join('')}<th>Worst surviving train</th><th>vs rating</th></tr>
      <tr class="sub"><td>none (normal)</td>${TRAINS.map(t => `<td class="n">${fmt(norm[t], 0)}</td>`).join('')}<td></td><td></td></tr>
      ${Object.entries(nm).map(([lt, v]) => { const c = v.cluster || {}; const over = rat && v.worst_kw > rat; return `<tr class="clk" data-x="lose" data-k="${esc(lt)}" style="${PT.lose === lt ? 'background:var(--accent-soft)' : ''}"><td><b>${esc(lt)}</b></td>${TRAINS.map(t => `<td class="n" style="${t === lt ? 'opacity:.35' : t === v.worst_train ? 'font-weight:600' : ''}">${t === lt ? '—' : fmt(c[t], 0)}</td>`).join('')}<td>${esc(v.worst_train || '')} · ${fmt(v.worst_kw, 0)} kW</td><td>${rat ? (over ? '<span class="st bad">✕ over</span>' : '<span class="st ok">✓ within</span>') : '<span class="note">no rating given</span>'}</td></tr>`; }).join('')}</table></div>`;
  }
  function tabView() {
    const rs = racks.map(r => rackPower(r.id)).filter(R => R.D.length);
    if (!rs.length) return `<div class="empty">No power cords in this layout.</div>`;
    const kwT = Object.fromEntries(TRAINS.map(t => [t, rs.reduce((a, R) => a + (R.kwT[t] || 0), 0)]));
    const tot = {f: rs.reduce((a, R) => a + (PT.lose ? R.failsLose(PT.lose) : R.fails).length, 0), u: rs.reduce((a, R) => a + R.unk.length, 0)};
    return `<div class="sec-h"><h2>Power cabling</h2><span class="note">${rs.length} racks · ${pcab.length} cords · ${feeds.length} PDU feeds · click a rack for its cord drawing</span></div>
      ${trainChips()}<div class="tiles">${TRAINS.map(t => `<div><div class="k"><i class="sw" style="background:${SIDE[t]};display:inline-block"></i> Train ${esc(t)}</div><div class="v">${fmt(kwT[t], 0)}<small>kW</small></div></div>`).join('')}<div><div class="k">${PT.lose ? 'Drop if ' + esc(PT.lose) + ' lost' : 'N-1 failures'}</div><div class="v" style="color:${tot.f ? 'var(--bad)' : 'var(--good)'}">${tot.f}</div><div class="s">${PT.lose ? 'devices that lose power with train ' + esc(PT.lose) + ' out' : 'devices that drop when any one train is lost'}</div></div><div><div class="k">Redundancy unknown</div><div class="v">${tot.u}</div><div class="s">no PSU redundancy in the catalogue</div></div></div>
      ${n1Table()}
      <div class="tscroll"><table class="t"><tr><th>Rack</th><th class="n">Devices</th><th class="n">PDUs</th>${TRAINS.map(t => `<th class="n">${esc(t)} kW</th>`).join('')}<th>Split</th><th class="n">Worst phase imbalance</th><th>${PT.lose ? 'Lose ' + esc(PT.lose) : 'N-1 check'}</th></tr>${rs.map(R => {
        const imb = Math.max(0, ...R.P.map(p => { const t = p.ph.L1 + p.ph.L2 + p.ph.L3; return t ? Math.max(p.ph.L1, p.ph.L2, p.ph.L3) / (t / 3) - 1 : 0; }));
        const f = PT.lose ? R.failsLose(PT.lose) : R.fails;
        return `<tr class="clk" data-rack="${esc(R.r.id)}"><td class="mono">${esc(R.r.id)}</td><td class="n">${R.D.length}</td><td class="n">${R.P.length}</td>${TRAINS.map(t => `<td class="n">${R.kwT[t] ? fx(R.kwT[t], 1) : ''}</td>`).join('')}<td><div style="display:flex;height:8px;width:120px;gap:1px">${TRAINS.filter(t => R.kwT[t]).map(t => `<i style="flex:${R.kwT[t]};background:${SIDE[t]};opacity:${PT.lose === t ? .2 : 1}"></i>`).join('')}</div></td><td class="n">${pct(imb)}</td><td>${f.length ? `<span class="st bad">✕ ${f.length} drop</span>` : '<span class="st ok">✓ OK</span>'}${R.unk.length ? ` <span class="st warn">? ${R.unk.length}</span>` : ''}</td></tr>`;
      }).join('')}</table></div>`;
  }
  X.power = {rackBlock, deviceBlock, tabView};

  /* clicks owned by the extensions */
  X.click = function (t, ds) {
    if (!ds.x) return false;
    if (ds.x === 'lose') { PT.lose = ds.k || null; C.rerender(); if (S.rack) C.select(S.rack, S.dev); return true; }
    if (ds.x === 'fab') { T.fab = ds.k; T.sel = T.edge = null; T.open.clear(); C.rerender(); return true; }
    if (ds.x === 'tcol') { T.colour = ds.k; C.rerender(); return true; }
    if (ds.x === 'collapse') { T.open.clear(); T.sel = T.edge = null; C.rerender(); return true; }
    if (ds.x === 'edge') { T.edge = T.edge === ds.k ? null : ds.k; T.sel = null; C.rerender(); return true; }
    if (ds.x === 'node') {
      const k = ds.k;
      if (k.startsWith('R:') || k.startsWith('W:')) { T.open.add(k); T.sel = null; T.edge = null; }
      else { T.sel = T.sel === k ? null : k; T.edge = null; }
      C.rerender(); return true;
    }
    return false;
  };
});
})();
