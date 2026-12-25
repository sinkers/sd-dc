// The whole site on one screen: grid supplies, intake transformers, MV boards, the blocks each board
// feeds (with their transformers, generators, UPS and racks) and any site-level (house) generators.
//
//   import { siteOverview } from './ui/overview.js';
//   const ov = siteOverview(el, topo);    // topo = /api/live/topology
//   ov.ids                                 // the asset ids to stream for live values
//   ov.update(assets, summary)             // assets: {id: [kW, kvar, V, A, % rating, loss, state]}
//   opts.onAsset(id)                       // a supply, transformer or board clicked
//   opts.onBlock(block)                    // a block chip clicked (block number)
//
// Everything is traced from the site graph, so any site file draws: site-level nodes are those with no
// block; a block hangs under the MV board its feeders trace back to; dashed lines are normally open
// paths (bus couplers, alternative incomers), drawn from where they come from to the board they close onto.

const esc = (s) => String(s).replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' })[c]);
const kv = (v) => `${+(v / 1000).toFixed(1)} kV`;
const mva = (kva) => (kva >= 1000 ? `${+(kva / 1000).toFixed(1)} MVA` : `${Math.round(kva)} kVA`);
const heatOv = (p) => {
  const stops = [[0, [200, 214, 229]], [40, [107, 174, 214]], [70, [33, 113, 181]], [85, [253, 141, 60]], [100, [214, 39, 40]]];
  const x = Math.max(0, Math.min(110, p));
  let i = stops.findIndex(([v]) => v >= x);
  if (i <= 0) i = i === 0 ? 1 : stops.length - 1;
  const [a, ca] = stops[i - 1], [b, cb] = stops[i];
  const w = Math.min(1, (x - a) / (b - a || 1));
  return `rgb(${ca.map((c, k) => Math.round(c + w * (cb[k] - c))).join(',')})`;
};
const mw = (kw) => (Math.abs(kw) >= 1000 ? `${(kw / 1000).toFixed(1)} MW` : `${Math.round(kw)} kW`);

export function siteOverview(el, topo, { onAsset = null, onBlock = null } = {}) {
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

  // short board names: drop the prefix all boards share (MV-SWBD-A1 -> A1)
  let pre = boards[0].id;
  for (const b of boards) while (!b.id.startsWith(pre)) pre = pre.slice(0, -1);
  if (boards.length < 2) pre = '';
  const sh = (id) => id.slice(pre.length) || id;
  const byBoard = (a, b) => a.localeCompare(b, undefined, { numeric: true });

  // blocks: what each holds, and how many feeders it takes from each site-level MV board
  const hallOf = new Map(topo.racks.map((r) => [r.block, r.hall]));
  const blocks = new Map();
  for (const n of topo.nodes) {
    if (n.block == null) continue;
    const b = blocks.get(n.block) || { tx: 0, gen: 0, gen_kva: 0, ups: 0, ups_kw: 0, feeds: new Map(), racks: 0, kw: 0 };
    if (n.kind === 'transformer') b.tx += 1;
    if (n.kind === 'generator') { b.gen += 1; b.gen_kva += n.rating?.power_kva || 0; }
    if (n.kind === 'ups') { b.ups += 1; b.ups_kw += n.rating?.power_kw || 0; }
    for (const s of n.sources) { const sn = N.get(s.id); if (sn && sn.block == null && !s.standby) { const bd = boardOf(sn.id); if (bd) b.feeds.set(bd, (b.feeds.get(bd) || 0) + 1); } }
    blocks.set(n.block, b);
  }
  for (const r of topo.racks) { const b = blocks.get(r.block); if (b) { b.racks += r.count ?? 1; b.kw += (r.count ?? 1) * r.max_kw; } }
  // a block's feeder pattern: total feeders, and the boards it takes more than one from (or all its boards)
  const pattern = (b) => {
    const ks = [...b.feeds.keys()].sort(byBoard), c = ks.map((k) => b.feeds.get(k));
    const tot = c.reduce((a, x) => a + x, 0), mx = Math.max(...c, 0), mn = Math.min(...c, mx);
    const heavy = mx > mn ? ks.filter((k) => b.feeds.get(k) === mx) : ks;
    return { key: `${tot}|${mx > mn ? mx : ''}|${heavy}`, tot, label: mx > mn ? `${tot} feeders · ${mx}× ${heavy.map(sh).join(' ')}` : `${tot} feeders${mx > 1 ? ` · ${mx}×` : ' ·'} ${ks.map(sh).join(' ')}`,
      text: ks.map((k) => `${b.feeds.get(k)} from ${k}`).join(', ') };
  };
  // groups: one per hall (building), so each box is a physical place; its lines show which boards feed
  // it and its chips sit in rows by feeder pattern, so the electrical split inside the hall is visible
  const groups = new Map();
  for (const id of [...blocks.keys()].sort((a, b) => a - b)) {
    const b = blocks.get(id), key = hallOf.get(id) ?? 'site';
    const g = groups.get(key) || { hall: key, ids: [], feeds: new Map(), pats: new Map(), tx: 0, gen: 0, gen_kva: 0, ups: 0, ups_kw: 0, racks: 0, kw: 0 };
    g.ids.push(id);
    for (const k of ['tx', 'gen', 'gen_kva', 'ups', 'ups_kw', 'racks', 'kw']) g[k] += b[k];
    for (const [bd, c] of b.feeds) g.feeds.set(bd, (g.feeds.get(bd) || 0) + c);
    const p = pattern(b);
    b.pat = p;
    (g.pats.get(p.key) || g.pats.set(p.key, { ...p, ids: [] }).get(p.key)).ids.push(id);
    groups.set(key, g);
  }

  // positions: boards across the page, each transformer above the board it normally feeds
  const houseGens = site.filter((n) => n.kind === 'generator');
  const cols = boards.length;
  const W = Math.max(1000, cols * 170);     // room for a readable box per column; house generators sit on the supply row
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
  const spanW = W - (houseGens.length ? 190 : 0);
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

  const box = (id, x, y, title, lines, cls = '', w = boxW, h = 18 + 14 * lines.length) => `<g class="ov-node ${cls}" data-id="${esc(id)}" transform="translate(${x - w / 2},${y - 22})">
      <rect width="${w}" height="${h}" rx="5"/>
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
  // hall groups across the page under the boards, wrapping to a new row when a row is full
  const G = [...groups.values()].sort((a, b) => String(a.hall).localeCompare(String(b.hall), undefined, { numeric: true }));
  const perRow = Math.max(1, Math.min(G.length, Math.floor((W - 8) / 242)));
  const gw = (W - 8 - 12 * (perRow - 1)) / perRow;
  const inline = gw >= 360;                       // pattern label beside its chips, else above them
  const labW = inline ? 170 : 0, chipX = 8 + labW;
  const per = Math.max(1, Math.floor((gw - chipX - 6) / 40));
  const HEAD = 18 + 14 * 5;
  for (const g of G) {
    g.rows = [];
    for (const p of [...g.pats.values()].sort((a, b) => b.tot - a.tot || a.label.localeCompare(b.label))) {
      for (let i = 0; i < p.ids.length; i += per) g.rows.push({ label: i ? '' : p.label, ids: p.ids.slice(i, i + per) });
    }
    g.h = HEAD + 4 + g.rows.reduce((a, r) => a + 20 + (!inline && r.label ? 14 : 0), 0) + 4;
  }
  let yRow = Y.grp;
  for (let i = 0; i < G.length; i += perRow) {
    const r = G.slice(i, i + perRow);
    r.forEach((g, j) => { g.x = 4 + gw / 2 + j * (gw + 12); g.y = yRow; });
    yRow += Math.max(...r.map((g) => g.h)) + 30;
  }
  // each board runs along its own level and drops into every hall it feeds, at its own entry point
  boards.forEach((bd, i) => {
    const fed = G.filter((g) => g.feeds.has(bd.id));
    if (!fed.length) return;
    const yb = Y.board + 26 + 10 + 7 * i, x0 = bx.get(bd.id);
    const ent = fed.map((g) => [g, g.x - gw / 2 + 14 + i * Math.min(26, (gw - 28) / boards.length)]);
    const xs = [x0, ...ent.map(([, x]) => x)];
    svg += `<path class="ov-edge" d="M${x0},${Y.board + 26} V${yb} M${Math.min(...xs)},${yb} H${Math.max(...xs)}"/>`;
    for (const [g, x] of ent) svg += `<path class="ov-edge" d="M${x},${yb} V${g.y - 22}"><title>${esc(bd.id)}: ${g.feeds.get(bd.id)} feeders into ${esc(g.hall)}</title></path>`
      + `<text class="ov-fdr" x="${x + 2}" y="${g.y - 25}">${g.feeds.get(bd.id)}</text>`;
  });
  for (const [id, xs] of sups) {
    const n = N.get(id);
    svg += box(id, sx.get(id), Y.sup, n.name || id, [`${kv(n.v_nom)} supply`, '–'], 'sup');
  }
  for (const t of txs) {
    svg += box(t.id, tx.get(t.id), Y.tx, t.id, [`${+((N.get(t.sources[0]?.id)?.v_nom || 0) / 1000).toFixed(1)}/${kv(t.v_nom)} · ${mva(t.rating?.power_kva || 0)}`, '–'], 'tx');
  }
  for (const b of boards) svg += box(b.id, bx.get(b.id), Y.board, b.id, [`${kv(b.v_nom)} board`, '–'], 'board');
  const span = (ids) => { const s = [...ids].sort((a, b) => a - b); return s.length > 3 ? `B${s[0]}–B${s.at(-1)}` : s.map((i) => `B${i}`).join(', '); };
  for (const g of G) {
    const fb = [...g.feeds.keys()].sort(byBoard);
    svg += box(`grp:${g.hall}`, g.x, g.y, `${g.hall === 'site' ? 'Blocks' : g.hall} · ${g.ids.length} block${g.ids.length > 1 ? 's' : ''} · ${span(g.ids)}`, [
      `${g.racks.toLocaleString()} racks · ${mw(g.kw)} max IT`,
      `${g.tx} block transformers`,
      `${g.ups} UPS · ${mw(g.ups_kw)}`,
      g.gen ? `${g.gen} generators · ${mva(g.gen_kva)}` : 'no generators in the site file',
      `fed from ${fb.map(sh).join(' ')} · ${[...g.feeds.values()].reduce((a, x) => a + x, 0)} feeders`,
    ], 'grp', gw, g.h).replace('</g>', '');
    // the blocks themselves, one row per feeder pattern: coloured by live rack load, click to open its racks
    let y = HEAD + 4;
    for (const r of g.rows) {
      if (r.label) svg += `<text class="ov-pat" x="8" y="${y + (inline ? 12 : 10)}">${esc(r.label)}</text>`;
      if (!inline && r.label) y += 14;
      r.ids.forEach((b, i) => {
        svg += `<g class="ov-blk" data-block="${b}" transform="translate(${chipX + i * 40},${y})"><rect width="36" height="16" rx="3"/><text x="18" y="12" text-anchor="middle">B${b}</text><title>Block ${b}</title></g>`;
      });
      y += 20;
    }
    svg += '</g>';
  }
  if (houseGens.length) {
    const gw0 = 186, x = W - gw0 / 2 - 4;
    const kva = houseGens.reduce((a, n) => a + (n.rating?.power_kva || 0), 0);
    svg += box('house-gens', x, Y.sup, 'House generators', [`${houseGens.length} × ${mva(houseGens[0].rating?.power_kva || 0)} = ${mva(kva)}`, 'site services only', 'standby'], 'gen', gw0);
  }
  const height = yRow - 10;
  el.innerHTML = `<svg class="ov" viewBox="0 0 ${W} ${height}" role="img" aria-label="Site one-line overview">${svg}</svg>
    <p class="note">Blocks are grouped by hall; the small number where a board's line enters a hall is the feeders it supplies there, and each row of blocks shares a feeder pattern (for example "2× C1 C2": two feeders each from C1 and C2, one from each other board). Click a supply, transformer or board for its electrical model; click a block for its racks. Block colour is its racks' load. Solid: normally closed. Dashed: normally open (bus coupler or alternative incomer), closed by a transformer trip. Live MW and loading per asset; block figures from the site file.</p>`;

  for (const g of el.querySelectorAll('.ov-node:not(.grp):not(.gen)')) if (onAsset) { g.style.cursor = 'pointer'; g.onclick = () => onAsset(g.dataset.id); }
  for (const g of el.querySelectorAll('.ov-blk')) if (onBlock) g.onclick = (e) => { e.stopPropagation(); onBlock(+g.dataset.block); };
  const maxKw = new Map();
  for (const r of topo.racks) maxKw.set(r.block, (maxKw.get(r.block) || 0) + (r.count ?? 1) * r.max_kw);
  const ids = [...sx.keys(), ...txs.map((t) => t.id), ...boards.map((b) => b.id), ...houseGens.map((n) => n.id)];
  return {
    ids,
    update(assets, summary) {
      const tripped = new Set(summary?.grid?.tripped || []);
      for (const c of el.querySelectorAll('.ov-blk')) {
        const b = summary?.blocks?.[`B${c.dataset.block}`];
        if (!b) continue;
        const pct = 100 * b.rack_dc_kw / (maxKw.get(+c.dataset.block) || 1);
        c.querySelector('rect').style.fill = heatOv(pct);
        c.querySelector('title').textContent = `Block ${c.dataset.block}: ${mw(b.rack_dc_kw)} racks DC (${Math.round(pct)} % of max) · UPS ${(b.ups_status || []).join(', ')} · feeders: ${blocks.get(+c.dataset.block)?.pat?.text || '–'}`;
      }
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
