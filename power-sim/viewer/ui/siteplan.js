// A block layout with drill-down, for any plan built by tools/build_site_plan.py
// (schema dtpower/plan@1: nested areas, positions in metres relative to the parent).
//
//   import { sitePlan } from './ui/siteplan.js';
//   const sp = sitePlan(host, plan, {
//     actions: [{ label: 'Open rack', when: (it) => it.rack, run: (it) => ... }],
//     onPath: (path) => ...,                // the area shown changed (ids from the root)
//   });
//   sp.ids()                                 // asset ids drawn now: ask the server for just these
//   sp.update({ assets, racks })             // live values: assets {id: [kW, kvar, V, A, %, loss, status, SoC?]},
//                                            //   racks {id: [id, DC kW, AC kW, %, feed V, state]}
//   sp.show(['SITE', 'B2', 'B2-HALL'])       // go to an area
//
// Tap an area to open it; tap an asset or a rack to see its values and the actions
// that apply. Colour is loading against rating; grey is out of service; a dashed
// outline is a standby source. Labels appear once an element is big enough to read.

const NS = 'http://www.w3.org/2000/svg';

export function heat(p) {
  if (p == null) return '#d5dbe2';
  const stops = [[0, [200, 214, 229]], [40, [107, 174, 214]], [70, [33, 113, 181]], [85, [253, 141, 60]], [100, [214, 39, 40]]];
  const x = Math.max(0, Math.min(110, p));
  let i = stops.findIndex(([v]) => v >= x);
  if (i <= 0) i = i === 0 ? 1 : stops.length - 1;
  const [a, ca] = stops[i - 1], [b, cb] = stops[i];
  const w = Math.min(1, (x - a) / (b - a || 1));
  return `rgb(${ca.map((c, k) => Math.round(c + w * (cb[k] - c))).join(',')})`;
}

const num = (v, d = 0) => (v == null ? '–' : Number(v).toLocaleString('en-AU', { maximumFractionDigits: d, minimumFractionDigits: d }));
const kw = (v) => (v == null ? '–' : Math.abs(v) >= 1000 ? `${num(v / 1000, 2)} MW` : `${num(v, Math.abs(v) >= 100 ? 0 : 1)} kW`);

function el(tag, attrs = {}, parent) {
  const e = document.createElementNS(NS, tag);
  for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, v);
  if (parent) parent.append(e);
  return e;
}

function index(root) {
  const byId = new Map(), parent = new Map();
  (function walk(a) {
    byId.set(a.id, a);
    for (const c of a.children || []) { parent.set(c.id, a.id); walk(c); }
  })(root);
  return { byId, parent };
}

function leaves(a, out = []) {
  for (const c of a.children || []) (c.kind === 'area' ? leaves(c, out) : out.push(c));
  return out;
}

export function sitePlan(host, plan, { actions = [], onPath = () => {} } = {}) {
  const { byId, parent } = index(plan.root);
  const S = { path: [plan.root.id], sel: null, vals: { assets: {}, racks: {} } };
  host.classList.add('siteplan');
  host.innerHTML = `<nav class="sp-crumbs"></nav><div class="sp-canvas"></div><div class="sp-detail"></div>
    <p class="sp-basis"></p>`;
  const crumbs = host.querySelector('.sp-crumbs'), canvas = host.querySelector('.sp-canvas');
  const detail = host.querySelector('.sp-detail');
  host.querySelector('.sp-basis').textContent = plan.basis || '';
  let shapes = [];   // [{node, rect, label?, sub?}]

  const area = () => byId.get(S.path.at(-1));

  function value(n) {
    if (n.rack) { const r = S.vals.racks[n.rack]; return r && { pct: r[3], kw: r[1], status: r[5], text: `${kw(r[1])} DC · ${num(r[3])} % · ${r[5]}` }; }
    if (n.asset) {
      const v = S.vals.assets[n.asset];
      return v && { pct: v[4], kw: v[0], status: v[6], text: `${kw(v[0])} · ${num(v[3])} A · ${v[2] >= 1000 ? `${num(v[2] / 1000, 2)} kV` : `${num(v[2], 0)} V`}${v[4] == null ? '' : ` · ${num(v[4])} %`}${v[6] ? ` · ${v[6]}` : ''}` };
    }
    return null;
  }

  function areaPeak(a) {
    let best = null;
    for (const c of leaves(a)) {
      const v = value(c);
      if (v?.pct != null && (!best || v.pct > best.pct)) best = { pct: v.pct, id: c.label };
    }
    return best;
  }

  function draw() {
    const a = area();
    const pad = Math.max(a.w, a.h) * 0.03;
    canvas.innerHTML = '';
    // Wide enough that the smallest box you can tap here is 16 px; the canvas scrolls sideways if that is wider than the screen.
    const cw = canvas.clientWidth || 800;
    const tappable = (a.children || []).filter((c) => c.kind !== 'area').map((c) => Math.min(c.w, c.h));
    const need = tappable.length ? (16 / Math.min(...tappable)) * (a.w + 2 * pad) : 0;
    const width = Math.min(Math.max(cw, need), cw * 4);
    const svg = el('svg', { viewBox: `${-pad} ${-pad} ${a.w + 2 * pad} ${a.h + 2 * pad}`, preserveAspectRatio: 'xMidYMin meet' }, canvas);
    if (width > cw) { svg.style.width = `${width}px`; svg.style.maxHeight = 'none'; }
    const pxPerM = width / (a.w + 2 * pad);
    const small = cw < 500;
    shapes = [];
    const drawNode = (n, ox, oy, depth, g) => {
      const x = ox + n.x, y = oy + n.y;
      if (n.kind === 'area') {
        const grp = el('g', { class: `sp-area d${depth}` }, g);
        const r = el('rect', { x, y, width: n.w, height: n.h, rx: Math.min(n.w, n.h) * 0.02 }, grp);
        // Titles sit just above the area, at a fixed size on screen, if the area is wide enough to carry one.
        const fs = (depth === 1 ? (small ? 10 : 12) : (small ? 8 : 10)) / pxPerM;
        let sub = null;
        if (n.w * pxPerM > 70 && depth < 3) {
          const t = el('text', { x: x + 0.2 * fs, y: y - 0.35 * fs, 'font-size': fs, class: 'sp-area-label' }, grp);
          t.textContent = n.label;
          if (n.w * pxPerM > 150) sub = el('tspan', { class: 'sp-area-sub', dx: fs * 0.6, 'font-size': fs * 0.85 }, t);
        } else if (depth === 2 && n.w * pxPerM >= 9 && n.h * pxPerM >= 40) {
          // a narrow area inside a building (a bay, a block): its short name up the middle, so the blocks
          // can be told apart and tapped from the site view
          const px = Math.min(11, n.w * pxPerM * 0.75), f = px / pxPerM;
          const cx = x + n.w / 2, cy = y + Math.min(n.h / 2, (n.label.split(' · ')[0].length * f * 0.7) + f);
          const t = el('text', { x: cx, y: cy + f * 0.35, 'font-size': f, 'text-anchor': 'middle', class: 'sp-area-tag',
            transform: `rotate(-90 ${cx} ${cy})` }, grp);
          t.textContent = n.label.split(' · ')[0];
        }
        el('title', {}, grp).textContent = `${n.label}: tap to open`;
        if (depth > 0) {
          grp.addEventListener('click', (e) => { e.stopPropagation(); show([...pathTo(n.id)]); });
        }
        shapes.push({ node: n, rect: r, sub });
        if (depth < 3) for (const c of n.children || []) drawNode(c, x, y, depth + 1, grp);
        return;
      }
      const grp = el('g', { class: `sp-item k-${n.kind}` }, g);
      const r = el('rect', { x, y, width: n.w, height: n.h, rx: Math.min(n.w, n.h) * 0.08 }, grp);
      // A label only where it reads at 8 px or more; tall narrow boxes (racks) carry it sideways.
      const len = Math.max(3, n.label.length), tall = n.h > n.w * 1.5;
      // ~0.62 em per character in the UI font, with a margin either side, so neighbours never overlap
      const fs = tall ? Math.min(n.w * 0.45, (n.h * 1.3) / len) : Math.min(n.h * 0.4, (n.w * 1.3) / len);
      if (fs * pxPerM >= 8) {
        const cx = x + n.w / 2, cy = y + n.h / 2;
        const t = el('text', { x: cx, y: cy + fs * 0.35, 'font-size': fs, 'text-anchor': 'middle',
          ...(tall ? { transform: `rotate(-90 ${cx} ${cy})` } : {}) }, grp);
        t.textContent = n.label;
      }
      const title = el('title', {}, grp);
      if (depth <= 1) grp.addEventListener('click', (e) => { e.stopPropagation(); select(n.id); });
      else grp.style.pointerEvents = 'none';   // inside a closed area: a tap opens the area
      shapes.push({ node: n, rect: r, title });
    };
    for (const c of a.children || []) drawNode(c, 0, 0, 1, svg);
    svg.addEventListener('click', () => select(null));
    paint();
  }

  function paint() {
    for (const s of shapes) {
      const n = s.node;
      if (n.kind === 'area') {
        if (s.sub) { const p = areaPeak(n); s.sub.textContent = p ? `peak ${num(p.pct)} %` : ''; }
        continue;
      }
      const v = value(n);
      const st = (v?.status || '').toLowerCase();
      s.rect.style.fill = st === 'out of service' ? '#9aa3ad' : heat(v?.pct);
      s.rect.classList.toggle('standby', st === 'standby');
      s.rect.classList.toggle('alarm', st === 'failed' || st === 'halted' || st.includes('battery'));
      s.rect.classList.toggle('sel', n.id === S.sel);
      if (s.title) s.title.textContent = `${n.label}${n.title ? ` (${n.title})` : ''}${v ? `: ${v.text}` : ''}`;
    }
    renderDetail();
  }

  function renderDetail() {
    const n = S.sel && byId.get(S.sel);
    if (!n) {
      const a = area(), p = areaPeak(a);
      detail.innerHTML = `<b>${a.label}</b>${a.note ? ` · ${a.note}` : ''}${p ? ` · highest loading ${num(p.pct)} % (${p.id})` : ''}`;
      return;
    }
    const v = value(n);
    const acts = actions.filter((x) => x.when(n));
    detail.innerHTML = `<b>${n.label}</b> <span class="sp-kind">${n.title || n.kind}</span> ${v ? v.text : '<span class="sp-kind">no live value</span>'}
      ${acts.map((x, i) => `<button type="button" data-act="${i}">${x.label}</button>`).join(' ')}`;
    for (const b of detail.querySelectorAll('[data-act]')) b.onclick = () => acts[+b.dataset.act].run(n);
  }

  function pathTo(id) {
    const out = [];
    for (let k = id; k; k = parent.get(k)) out.unshift(k);
    return out;
  }

  function renderCrumbs() {
    crumbs.replaceChildren(...S.path.flatMap((id, i) => {
      const a = document.createElement('a');
      a.textContent = byId.get(id).label;
      a.onclick = () => show(S.path.slice(0, i + 1));
      return i ? [document.createTextNode(' › '), a] : [a];
    }));
  }

  function select(id) {
    S.sel = id;
    paint();
  }

  function show(path) {
    const ok = path.filter((id) => byId.has(id));
    const last = byId.get(ok.at(-1));
    if (last && last.kind !== 'area') { S.path = pathTo(parent.get(last.id)); S.sel = last.id; }
    else { S.path = ok.length ? pathTo(ok.at(-1)) : [plan.root.id]; S.sel = null; }
    renderCrumbs();
    draw();
    onPath(S.path, S.sel);
  }

  // Asset ids drawn now: the open area and two levels of areas inside it.
  function ids() {
    const out = [];
    const take = (a, depth) => { for (const c of a.children || []) (c.kind === 'area' ? depth < 3 && take(c, depth + 1) : c.asset && out.push(c.asset)); };
    take(area(), 1);
    return out;
  }

  function update(vals) {
    if (vals.assets) S.vals.assets = vals.assets;
    if (vals.racks) S.vals.racks = Object.fromEntries(vals.racks.map((r) => [r[0], r]));
    paint();
  }

  let w = 0;
  new ResizeObserver(() => { if (Math.abs(canvas.clientWidth - w) > 20) { w = canvas.clientWidth; draw(); } }).observe(canvas);
  show(S.path);
  return { show, update, ids, select, get path() { return S.path; }, get selected() { return S.sel; } };
}
