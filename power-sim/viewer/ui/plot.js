// SVG line charts shared by the viewer pages: seconds (or any number) on x, an optional
// min-max band per series, linear or log x.

const NS = 'http://www.w3.org/2000/svg';

export const fix = (v, d = 0) => (v == null || !Number.isFinite(v) ? '–' : v.toLocaleString('en-AU', { maximumFractionDigits: d, minimumFractionDigits: d }));

// ── charts: SVG, seconds on x ───────────────────────────────────────────────

export function el(tag, attrs = {}, parent) {
  const e = document.createElementNS(NS, tag);
  for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, v);
  if (parent) parent.append(e);
  return e;
}

export function niceStep(span, n = 5) {
  const raw = span / n, mag = 10 ** Math.floor(Math.log10(raw || 1));
  return [1, 2, 2.5, 5, 10].map((m) => m * mag).find((m) => m >= raw) ?? raw;
}

export function mmss(s) {
  if (s < 60) return `${fix(s, s % 1 ? 1 : 0)} s`;
  const m = Math.floor(s / 60), r = Math.round(s % 60);
  return `${m}:${String(r).padStart(2, '0')}`;
}

// series: [{label, color, x:[], y:[], band?:[[lo,hi]], dash?, width?}]
export function plot(host, { series, height = 220, unit = 'kW', yMin = null, yMax = null, logX = false, xFmt = mmss }) {
  host.replaceChildren();
  const legend = document.createElement('div');
  legend.className = 'legend';
  for (const s of series) {
    const sp = document.createElement('span');
    const i = document.createElement('i');
    i.style.background = s.color;
    sp.append(i, s.label);
    legend.append(sp);
  }
  host.append(legend);
  const w = Math.max(320, host.clientWidth || 800), P = { l: 56, r: 12, t: 8, b: 24 };
  const svg = el('svg', { viewBox: `0 0 ${w} ${height}`, height });
  host.append(svg);
  const xs = series.flatMap((s) => s.x), ys = series.flatMap((s) => [...s.y, ...(s.band ?? []).flat()]).filter(Number.isFinite);
  if (!xs.length || !ys.length) return;
  let x0 = Math.min(...xs), x1 = Math.max(...xs);
  let lo = yMin ?? Math.min(...ys), hi = yMax ?? Math.max(...ys);
  if (yMin == null) lo -= (hi - lo) * 0.05;
  if (yMax == null) hi += (hi - lo) * 0.05;
  if (hi - lo < 1e-9) hi = lo + 1;
  const fx = logX ? Math.log10 : (v) => v;
  const X = (v) => P.l + ((fx(v) - fx(x0)) / (fx(x1) - fx(x0) || 1)) * (w - P.l - P.r);
  const Y = (v) => P.t + (1 - (v - lo) / (hi - lo)) * (height - P.t - P.b);
  const st = niceStep(hi - lo);
  for (let v = Math.ceil(lo / st) * st; v <= hi; v += st) {
    el('line', { x1: P.l, x2: w - P.r, y1: Y(v), y2: Y(v), class: 'gridl' }, svg);
    el('text', { x: P.l - 6, y: Y(v) + 4, 'text-anchor': 'end' }, svg).textContent = fix(v, step < 1 ? Math.min(3, Math.ceil(-Math.log10(step))) : 0);
  }
  const ticks = logX ? [0.02, 0.05, 0.1, 0.2, 0.5, 1, 2, 5].filter((v) => v >= x0 && v <= x1)
    : (() => { const s = niceStep(x1 - x0, 8), out = []; for (let v = Math.ceil(x0 / s) * s; v <= x1 + 1e-9; v += s) out.push(v); return out; })();
  for (const v of ticks) {
    el('line', { x1: X(v), x2: X(v), y1: P.t, y2: height - P.b, class: 'gridl' }, svg);
    el('text', { x: X(v), y: height - 7, 'text-anchor': 'middle' }, svg).textContent = xFmt(v);
  }
  el('text', { x: 4, y: P.t + 10 }, svg).textContent = unit;
  for (const s of series) {
    if (s.band) {
      let d = '';
      s.band.forEach(([a], i) => { if (Number.isFinite(a)) d += `${d ? 'L' : 'M'}${X(s.x[i])},${Y(a)}`; });
      for (let i = s.band.length - 1; i >= 0; i--) if (Number.isFinite(s.band[i][1])) d += `L${X(s.x[i])},${Y(s.band[i][1])}`;
      el('path', { d: d + 'Z', fill: s.color, 'fill-opacity': 0.18, stroke: 'none' }, svg);
    }
    let d = '';
    s.y.forEach((v, i) => { if (Number.isFinite(v)) d += `${d && Number.isFinite(s.y[i - 1]) ? 'L' : 'M'}${X(s.x[i])},${Y(v)}`; });
    el('path', { d, fill: 'none', stroke: s.color, 'stroke-width': s.width ?? 1.6, 'stroke-linejoin': 'round',
                 ...(s.dash ? { 'stroke-dasharray': s.dash } : {}) }, svg);
  }
}

