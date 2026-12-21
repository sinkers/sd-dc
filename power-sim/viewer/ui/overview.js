// The whole site on one screen: grid supplies, intake transformers, MV boards, the blocks each board
// feeds (with their transformers, generators, UPS and racks) and any site-level (house) generators.
//
//   import { siteOverview } from './ui/overview.js';
//   const ov = siteOverview(el, topo);    // topo = /api/live/topology
//   ov.ids                                 // the asset ids to stream for live values
//   ov.update(assets, summary)             // assets: {id: [kW, kvar, V, A, % rating, loss, state]}
//
// Everything is traced from the site graph, so any site file draws: site-level nodes are those with no
// block; a block hangs under the MV board its feeders trace back to; dashed lines are normally open
// paths (bus couplers, alternative incomers), drawn from where they come from to the board they close onto.

const W = 1000;
const esc = (s) => String(s).replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' })[c]);
const kv = (v) => `${+(v / 1000).toFixed(1)} kV`;
const mva = (kva) => (kva >= 1000 ? `${+(kva / 1000).toFixed(1)} MVA` : `${Math.round(kva)} kVA`);
const mw = (kw) => (Math.abs(kw) >= 1000 ? `${(kw / 1000).toFixed(1)} MW` : `${Math.round(kw)} kW`);

export function siteOverview(el, topo) {
  const N = new Map(topo.nodes.map((n) => [n.id, n]));
  const site = topo.nodes.filter((n) => n.block == null);
  const isBoard = (n) => n && n.kind === 'switchboard' && n.block == null && (n.v_nom || 0) > 1000;
  const boards = site.filter(isBoard);
  if (!boards.length) { el.innerHTML = '<p class="note">This site file has no site-level MV boards to draw.</p>'; return { ids: [], update() {} }; }

  // walk up through breakers to the first transformer, board or supply
  const head = (id, seen = new Set()) => {
    const n = N.get(id);
    if (!n || seen.has(id)) return null;
    seen.add(id);
    if (['transformer', 'switchboard', 'utility_supply', 'generator'].includes(n.kind)) return n;
    const s = n.sources.find((x) => !x.standby) || n.sources[0];
    return s ? head(s.id, seen) : null;
  };
  const boardOf = (id, seen = new Set()) => {
    const n = N.get(id);
    if (!n || seen.has(id)) return null;
    seen.add(id);
    if (isBoard(n)) return n.id;
    for (const s of n.sources.filter((x) => !x.standby)) { const b = boardOf(s.id, seen); if (b) return b; }
    return null;
  };

  // blocks, grouped by the set of boards that feed them
  const blocks = new Map();
  for (const n of topo.nodes) {
    if (n.block == null) continue;
    const b = blocks.get(n.block) || { tx: 0, gen: 0, gen_kva: 0, ups: 0, ups_kw: 0, boards: new Set(), racks: 0, kw: 0 };
    if (n.kind === 'transformer') b.tx += 1;
    if (n.kind === 'generator') { b.gen += 1; b.gen_kva += n.rating?.power_kva || 0; }
    if (n.kind === 'ups') { b.ups += 1; b.ups_kw += n.rating?.power_kw || 0; }
    for (const s of n.sources) { const sn = N.get(s.id); if (sn && sn.block == null && !s.standby) { const bd = boardOf(sn.id); if (bd) b.boards.add(bd); } }
    blocks.set(n.block, b);
  }
  for (const r of topo.racks) { const b = blocks.get(r.block); if (b) { b.racks += r.count ?? 1; b.kw += (r.count ?? 1) * r.max_kw; } }
  const groups = new Map();
  for (const [id, b] of blocks) {
    const key = [...b.boards].sort().join('+') || '?';
    const g = groups.get(key) || { boards: [...b.boards].sort(), ids: [], tx: 0, gen: 0, gen_kva: 0, ups: 0, ups_kw: 0, racks: 0, kw: 0 };
    g.ids.push(id);
    for (const k of ['tx', 'gen', 'gen_kva', 'ups', 'ups_kw', 'racks', 'kw']) g[k] += b[k];
    groups.set(key, g);
  }

  // positions: boards across the page, each transformer above the board it normally feeds
  const houseGens = site.filter((n) => n.kind === 'generator');
  const cols = boards.length + (houseGens.length ? 1 : 0);
  const bx = new Map(boards.map((b, i) => [b.id, (i + 0.5) * W / cols]));
  const edges = [];   // [fromId, toId, dashed]
  const txs = [], sups = new Map();
  for (const b of boards) {
    for (const s of b.sources) {
      const h = head(s.id);
      if (!h) continue;
      edges.push([h.id, b.id, !!s.normally_open, s.id]);
      if (h.kind === 'transformer' && !s.normally_open && !txs.includes(h)) txs.push(h);
    }
  }
  const tx = new Map();
  for (const t of txs) {
    const fed = edges.find(([f, , d]) => f === t.id && !d);
    tx.set(t.id, bx.get(fed[1]));
    for (const s of t.sources) { const u = head(s.id); if (u) { edges.push([u.id, t.id, !!s.normally_open, s.id]); (sups.get(u.id) || sups.set(u.id, []).get(u.id)).push(bx.get(fed[1])); } }
  }
  // supplies over the transformers they feed, spread evenly if two would sit on top of each other
  const sMean = [...sups].map(([id, xs]) => [id, xs.reduce((a, b) => a + b, 0) / xs.length]).sort((a, b) => a[1] - b[1]);
  const clash = sMean.some(([, x], i) => i && x - sMean[i - 1][1] < 200);
  const spanW = boards.length * W / (boards.length + (site.some((n) => n.kind === 'generator') ? 1 : 0));
  const sx = new Map(sMean.map(([id, x], i) => [id, clash ? (i + 0.5) * spanW / sMean.length : x]));
  const Y = { sup: 34, tx: 122, board: 232, grp: 336 };
  const pos = (id) => {
    if (sx.has(id)) return [sx.get(id), Y.sup];
    if (tx.has(id)) return [tx.get(id), Y.tx];
    if (bx.has(id)) return [bx.get(id), Y.board];
    return null;
  };
  const colW = W / cols;
  const boxW = Math.min(190, colW - 16);

  const box = (id, x, y, title, lines, cls = '') => `<g class="ov-node ${cls}" data-id="${esc(id)}" transform="translate(${x - boxW / 2},${y - 22})">
      <rect width="${boxW}" height="${18 + 14 * lines.length}" rx="5"/>
      <text x="8" y="14" class="t">${esc(title)}</text>
      ${lines.map((l, i) => `<text x="8" y="${29 + 14 * i}" class="${i === lines.length - 1 && cls !== 'grp' ? 'live' : 'l'}" ${i === lines.length - 1 ? `data-live="${esc(id)}"` : ''}>${esc(l)}</text>`).join('')}
    </g>`;

  let svg = '';
  // lines first, under the boxes; each normally open path gets its own level so they don't merge
  let k = 0;
  for (const [f, t, dashed, via] of edges) {
    const a = pos(f), b = pos(t);
    if (!a || !b) continue;
    const y1 = a[1] + 24, y2 = b[1] - 22;
    const si = sMean.findIndex(([id]) => id === f);
    const yMid = dashed && a[1] !== b[1] ? y1 + 8 + 9 * (k++ % 5)
      : si >= 0 ? y1 + 10 + (y2 - y1 - 20) * (sMean.length > 1 ? si / (sMean.length - 1) : 0.5) : (y1 + y2) / 2;
    const path = a[1] === b[1] ? `M${a[0] + (b[0] > a[0] ? boxW / 2 : -boxW / 2)},${a[1]} H${b[0] + (b[0] > a[0] ? -boxW / 2 : boxW / 2)}` : Math.abs(a[0] - b[0]) < 1 ? `M${a[0]},${y1} V${y2}` : `M${a[0]},${y1} V${yMid} H${b[0]} V${y2}`;
    svg += `<path class="ov-edge${dashed ? ' open' : ''}" d="${path}"><title>${esc(via)}${dashed ? ' (normally open)' : ''}</title></path>`;
  }
  for (const g of groups.values()) {
    const xs = g.boards.map((b) => bx.get(b)).filter((x) => x != null);
    const x = xs.reduce((a, b) => a + b, 0) / (xs.length || 1);
    const mid = (Y.board + 26 + Y.grp - 22) / 2;
    for (const b of xs) svg += `<path class="ov-edge" d="M${b},${Y.board + 26} V${mid} H${x} V${Y.grp - 22}"/>`;
    g.x = x;
  }
  for (const [id, xs] of sups) {
    const n = N.get(id);
    svg += box(id, sx.get(id), Y.sup, n.name || id, [`${kv(n.v_nom)} supply`, '–'], 'sup');
  }
  for (const t of txs) {
    svg += box(t.id, tx.get(t.id), Y.tx, t.id, [`${kv(N.get(t.sources[0]?.id)?.v_nom || 0)}/${kv(t.v_nom)} · ${mva(t.rating?.power_kva || 0)}`, '–'], 'tx');
  }
  for (const b of boards) svg += box(b.id, bx.get(b.id), Y.board, b.id, [`${kv(b.v_nom)} board`, '–'], 'board');
  const span = (ids) => { const s = [...ids].sort((a, b) => a - b); return s.length > 3 ? `B${s[0]}–B${s.at(-1)}` : s.map((i) => `B${i}`).join(', '); };
  for (const g of groups.values()) {
    svg += box(`grp:${g.boards.join('+')}`, g.x, Y.grp, `${g.ids.length} block${g.ids.length > 1 ? 's' : ''} · ${span(g.ids)}`, [
      `${g.racks.toLocaleString()} racks · ${mw(g.kw)} max IT`,
      `${g.tx} block transformers`,
      `${g.ups} UPS · ${mw(g.ups_kw)}`,
      g.gen ? `${g.gen} generators · ${mva(g.gen_kva)}` : 'no generators in the site file',
    ], 'grp');
  }
  if (houseGens.length) {
    const x = (cols - 0.5) * colW;
    const kva = houseGens.reduce((a, n) => a + (n.rating?.power_kva || 0), 0);
    svg += box('house-gens', x, Y.board, 'House generators', [`${houseGens.length} × ${mva(houseGens[0].rating?.power_kva || 0)} = ${mva(kva)}`, 'standby'], 'gen');
    svg += `<text x="${x}" y="${Y.grp - 30}" class="ov-cap" text-anchor="middle">site services: offices, workshop, plant rooms</text>`;
  }
  const height = Y.grp + 18 + 14 * 4 + 4;
  el.innerHTML = `<svg class="ov" viewBox="0 0 ${W} ${height}" role="img" aria-label="Site one-line overview">${svg}</svg>
    <p class="note">Solid: normally closed. Dashed: normally open (bus coupler or alternative incomer), closed by a transformer trip. Live MW and loading per asset; block figures from the site file.</p>`;

  const ids = [...sx.keys(), ...txs.map((t) => t.id), ...boards.map((b) => b.id), ...houseGens.map((n) => n.id)];
  return {
    ids,
    update(assets, summary) {
      const tripped = new Set(summary?.grid?.tripped || []);
      for (const t of el.querySelectorAll('[data-live]')) {
        const id = t.dataset.live;
        if (id === 'house-gens') {
          const on = houseGens.filter((n) => (assets[n.id]?.[6] || 'standby') !== 'standby').length;
          t.textContent = on ? `${on} running` : 'all on standby';
          continue;
        }
        if (id.startsWith('grp:')) continue;
        const v = assets[id];
        const g = t.closest('.ov-node');
        g.classList.toggle('trip', tripped.has(id) || v?.[6] === 'out of service');
        if (!v) continue;
        if (tripped.has(id) || v[6] === 'out of service') { t.textContent = 'tripped: out of service'; continue; }
        const load = v[4] != null ? ` · ${Math.round(v[4])} %` : '';
        g.classList.toggle('hot', v[4] != null && v[4] > 100);
        t.textContent = `${mw(v[0])}${N.get(id).kind === 'switchboard' ? ` · ${kv(v[2])}` : load}`;
      }
    },
  };
}
