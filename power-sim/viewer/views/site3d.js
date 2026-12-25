// The live site in 3D: the model from tools/build_site_3d.py (the same boxes as the FreeCAD model), coloured by
// the live simulation, with drill-down from the site through buildings and blocks to a rack, its trays and GPUs.
// Data-driven: every position comes from /api/live/model3d, every number from the live API.

import * as THREE from 'three';
import { OrbitControls } from 'three/addons/controls/OrbitControls.js';
import { componentPanel } from '../ui/component.js';

const $ = (s) => document.querySelector(s);
const API = 'api/live';
const fix = (v, d = 0) => (v == null || !Number.isFinite(+v) ? '–'
  : (+v).toLocaleString('en-AU', { minimumFractionDigits: d, maximumFractionDigits: d }));
const kw = (v) => (v == null ? '–' : Math.abs(v) >= 1000 ? `${fix(v / 1000, Math.abs(v) >= 1e5 ? 0 : 2)} MW` : `${fix(v, 1)} kW`);
const esc = (s) => String(s ?? '').replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));

const KIND_COL = {
  rack: '#8fa3ad', support: '#7b8a91', ups: '#6f8fa8', generator: '#9a8f6a', transformer: '#7d8f9a', switchboard: '#8b98a0',
  utility_supply: '#5f6f78', dry_cooler: '#7fa7a0', chiller: '#86a9b8', pump: '#7f9c92', cdu: '#7a9aa8', crah: '#8aa3a0',
  structure: '#b7bdb9', shell: '#c9d1d4', pad: '#b5bbb7',
};
const KIND_LABEL = { rack: 'NVL72 racks', support: 'Network and storage racks', ups: 'UPS / power train', generator: 'Generator',
  transformer: 'Transformer', switchboard: 'Switchboard', utility_supply: 'Grid supply', dry_cooler: 'Dry cooler', chiller: 'Chiller',
  pump: 'Pump', cdu: 'CDU', crah: 'Fan wall', structure: 'Structure', shell: 'Building' };
const RAMP = [[0, [0x4e, 0x7f, 0xa8]], [60, [0xe3, 0xc1, 0x4d]], [100, [0xe0, 0x58, 0x2f]]];
const FAIL = new THREE.Color('#d6402f'), RUN = new THREE.Color('#e0a23a'), OFF = new THREE.Color('#3c4448');

function ramp(pct) {
  const p = Math.max(0, Math.min(100, pct));
  for (let i = 1; i < RAMP.length; i++) {
    const [a, ca] = RAMP[i - 1], [b, cb] = RAMP[i];
    if (p <= b) {
      const t = (p - a) / (b - a);
      return new THREE.Color(...ca.map((v, j) => (v + (cb[j] - v) * t) / 255));
    }
  }
  return new THREE.Color(...RAMP[RAMP.length - 1][1].map((v) => v / 255));
}

const S = {
  M: null, topo: null, nodes: new Map(), parent: new Map(), nodeInfo: new Map(), rackDef: new Map(),
  racks: new Map(), assets: {}, summary: null,
  path: [], sel: null,            // path: area nodes from the root; sel: {node, unit?}
  rack: null,                     // rack view: {node, unit, data, tray, gpu}
  meshes: [], refs: new Map(),    // InstancedMesh -> [{node, unit}]
  glb: null, dirty: true,
};

// ── scene ───────────────────────────────────────────────────────────────────
const stage = $('#stage');
const renderer = new THREE.WebGLRenderer({ antialias: true, preserveDrawingBuffer: true });
renderer.setPixelRatio(Math.min(2, window.devicePixelRatio || 1));
stage.prepend(renderer.domElement);
const scene = new THREE.Scene();
const camera = new THREE.PerspectiveCamera(40, 1, 0.05, 5000);
const controls = new OrbitControls(camera, renderer.domElement);
controls.enableDamping = false;
controls.screenSpacePanning = true;
controls.maxPolarAngle = Math.PI * 0.495;
controls.addEventListener('change', () => { S.dirty = true; });
scene.add(new THREE.HemisphereLight(0xffffff, 0x8a8f88, 1.6));
const sun = new THREE.DirectionalLight(0xffffff, 1.4);
sun.position.set(0.6, 1, 0.35);
scene.add(sun);
const siteGroup = new THREE.Group(), rackGroup = new THREE.Group();
scene.add(siteGroup, rackGroup);

function bg() {
  const dark = matchMedia('(prefers-color-scheme: dark)').matches;
  scene.background = new THREE.Color(dark ? '#121618' : '#e4e7e8');
}
bg();
matchMedia('(prefers-color-scheme: dark)').addEventListener('change', () => { bg(); S.dirty = true; });

function resize() {
  const r = stage.getBoundingClientRect();
  renderer.setSize(r.width, r.height, false);
  camera.aspect = r.width / Math.max(1, r.height);
  camera.updateProjectionMatrix();
  S.dirty = true;
}
new ResizeObserver(resize).observe(stage);

// plan (x east, y south, z up) -> three (x, y up, z south)
const unitBox = new THREE.BoxGeometry(1, 1, 1).translate(0.5, 0.5, 0.5);

function instanced(kind, items, opts = {}) {
  if (!items.length) return null;
  const mat = new THREE.MeshLambertMaterial({ color: 0xffffff, transparent: !!opts.opacity, opacity: opts.opacity ?? 1,
    depthWrite: !opts.opacity });
  const m = new THREE.InstancedMesh(unitBox, mat, items.length);
  const o = new THREE.Object3D();
  items.forEach((it, i) => {
    const [x, y, z, w, d, h] = it.box;
    o.position.set(x, z, y);
    o.scale.set(Math.max(w, 0.01), Math.max(h, 0.01), Math.max(d, 0.01));
    o.updateMatrix();
    m.setMatrixAt(i, o.matrix);
    m.setColorAt(i, new THREE.Color(KIND_COL[kind] || '#999'));
  });
  m.userData = { kind, pick: opts.pick !== false, boxes: items.map((it) => it.box), flat: new Uint8Array(items.length) };
  S.refs.set(m, items.map((it) => it.ref));
  siteGroup.add(m);
  S.meshes.push(m);
  return m;
}

function buildSite() {
  const byKind = {};
  const add = (kind, box, ref) => (byKind[kind] ||= []).push({ box, ref });
  const walk = (n, parent) => {
    S.nodes.set(n.id, n);
    if (parent) S.parent.set(n.id, parent);
    if (n.kind === 'area') { n.children?.forEach((c) => walk(c, n)); return; }
    if (n.kind === 'rack') {
      n.units.forEach((u, i) => add('rack', [u[0], u[1], 0, u[2], u[3], n.box[5]], { node: n, unit: i }));
      return;
    }
    if (n.pad) add('pad', [n.pad[0], n.pad[1], 0, n.pad[2], n.pad[3], 0.15], { node: n });
    add(n.kind, n.box, { node: n });
  };
  walk(S.M.root, null);
  for (const [kind, items] of Object.entries(byKind)) {
    if (kind === 'shell') {
      instanced('shell', items, { opacity: 0.22, pick: false });
      const edges = new THREE.Group();
      S.shellEdges = [];
      for (const it of items) {
        const [x, y, z, w, d, h] = it.box;
        const e = new THREE.LineSegments(new THREE.EdgesGeometry(new THREE.BoxGeometry(w, h, d)),
          new THREE.LineBasicMaterial({ color: 0x6d7a80 }));
        e.position.set(x + w / 2, z + h / 2, y + d / 2);
        e.userData.node = it.ref.node;
        S.shellEdges.push(e);
        edges.add(e);
      }
      siteGroup.add(edges);
    } else instanced(kind, items, { pick: kind !== 'pad' });
  }
  // ground and area outlines
  const [rx, ry, , rw, rd] = S.M.root.box;
  const ground = new THREE.Mesh(new THREE.PlaneGeometry(rw * 1.3, rd * 1.3),
    new THREE.MeshLambertMaterial({ color: 0xc8cdc6 }));
  ground.rotation.x = -Math.PI / 2;
  ground.position.set(rx + rw / 2, -0.02, ry + rd / 2);
  siteGroup.add(ground);
  const outl = [];
  const walkA = (n, depth) => {
    if (n.kind !== 'area') return;
    if (depth > 0) {
      const [x, y, , w, d] = n.box;
      outl.push(x, 0.03, y, x + w, 0.03, y, x + w, 0.03, y, x + w, 0.03, y + d,
        x + w, 0.03, y + d, x, 0.03, y + d, x, 0.03, y + d, x, 0.03, y);
    }
    n.children?.forEach((c) => walkA(c, depth + 1));
  };
  walkA(S.M.root, 0);
  const g = new THREE.BufferGeometry();
  g.setAttribute('position', new THREE.Float32BufferAttribute(outl, 3));
  siteGroup.add(new THREE.LineSegments(g, new THREE.LineBasicMaterial({ color: 0x8a959a })));
}

// ── hierarchy helpers ───────────────────────────────────────────────────────
function ancestors(node) {
  const out = [];
  for (let p = S.parent.get(node.id); p; p = S.parent.get(p.id)) out.unshift(p);
  return out;
}
const under = (node, area) => node === area || ancestors(node).includes(area);
function rackNodes(n) {
  if (n.kind === 'rack') return [n];
  return (n.children || []).flatMap(rackNodes);
}
function assetIds(n) {
  if (n.asset) return [n.asset];
  return (n.children || []).flatMap(assetIds);
}
const focus = () => S.path[S.path.length - 1];

// ── camera ──────────────────────────────────────────────────────────────────
let anim = null;
function fitBox(min, max, dirv = new THREE.Vector3(0.55, 0.85, 1.0)) {
  const c = min.clone().add(max).multiplyScalar(0.5);
  const size = max.clone().sub(min);
  const r = Math.max(size.x, size.z * 1.1, size.y * 2) / 2;
  const fov = THREE.MathUtils.degToRad(camera.fov);
  const fit = Math.max(r / Math.tan(fov / 2), r / (Math.tan(fov / 2) * camera.aspect)) * 1.0;
  const to = c.clone().add(dirv.normalize().multiplyScalar(fit));
  const from = camera.position.clone(), tf = controls.target.clone(), t0 = performance.now();
  anim = (now) => {
    const k = Math.min(1, (now - t0) / 450), e = 1 - (1 - k) ** 3;
    camera.position.lerpVectors(from, to, e);
    controls.target.lerpVectors(tf, c, e);
    controls.update();
    if (k >= 1) anim = null;
    S.dirty = true;
  };
}
function fitNode(n) {
  const [x, y, z, w, d, h] = n.box;
  // look across a long, thin area rather than along it
  const dir = d > 2 * w ? new THREE.Vector3(1.0, 0.75, 0.22) : w > 2 * d ? new THREE.Vector3(0.22, 0.75, 1.0)
    : new THREE.Vector3(0.55, 0.85, 1.0);
  fitBox(new THREE.Vector3(x, z, y), new THREE.Vector3(x + w, z + Math.max(h, 1), y + d), dir);
}

// ── focus: everything outside the focused area drops to its footprint ───────
function applyFocus() {
  const f = focus();
  const o = new THREE.Object3D();
  for (const m of S.meshes) {
    const { boxes, flat, kind } = m.userData;
    const refs = S.refs.get(m);
    let changed = false;
    refs.forEach((ref, i) => {
      const out = f && f !== S.M.root && !under(ref.node, f) && !(kind === 'shell' && under(f, S.parent.get(ref.node.id)));
      if (+out === flat[i]) return;
      flat[i] = +out;
      const [x, y, z, w, d, h] = boxes[i];
      o.position.set(x, out ? 0 : z, y);
      o.scale.set(Math.max(w, 0.01), out ? 0.04 : Math.max(h, 0.01), Math.max(d, 0.01));
      o.updateMatrix();
      m.setMatrixAt(i, o.matrix);
      changed = true;
    });
    if (changed) { m.instanceMatrix.needsUpdate = true; m.computeBoundingSphere(); }
  }
  for (const e of S.shellEdges || []) e.visible = !(f && f !== S.M.root && !under(e.userData.node, f) && !under(f, S.parent.get(e.userData.node.id)));
}

// ── colours ─────────────────────────────────────────────────────────────────
const fadeTo = () => scene.background;
function itemColour(ref) {
  const n = ref.node;
  if (n.kind === 'rack') {
    const r = S.racks.get(n.rack);
    if (!r) return new THREE.Color(KIND_COL.rack);
    if (r[5] === 'failed') return FAIL.clone();
    return ramp(r[3]);
  }
  const a = n.asset && S.assets[n.asset];
  if (!a) return new THREE.Color(KIND_COL[n.kind] || '#999');
  const st = String(a[6] || '');
  if (/trip|fault|failed|open|off/.test(st)) return st === 'off' ? OFF.clone() : FAIL.clone();
  if (n.kind === 'generator') return st === 'running' ? RUN.clone() : new THREE.Color(KIND_COL.generator);
  if (a[4] != null) return ramp(a[4]);
  return new THREE.Color(KIND_COL[n.kind] || '#999');
}
function recolour() {
  const f = focus();
  for (const m of S.meshes) {
    const refs = S.refs.get(m);
    const kind = m.userData.kind;
    refs.forEach((ref, i) => {
      let c = kind === 'shell' || kind === 'pad' || kind === 'structure' ? new THREE.Color(KIND_COL[kind]) : itemColour(ref);
      const inside = !f || under(ref.node, f);
      if (!inside) c = c.lerp(fadeTo(), 0.72);
      if (S.sel && S.sel.node === ref.node && (S.sel.unit == null || S.sel.unit === ref.unit)) c = c.lerp(new THREE.Color('#ffffff'), 0.45);
      m.setColorAt(i, c);
    });
    m.instanceColor.needsUpdate = true;
  }
  S.dirty = true;
}

// ── rack view: trays and GPUs (drawn on demand from the rack spec) ─────────
const U = 0.04445;
function buildRack() {
  rackGroup.clear();
  const inside = S.topo.rack_inside;
  const trays = inside.trays, sw = inside.switch_trays, gpus = inside.gpus, perTray = gpus / trays;
  const W = 0.6, D = 1.068, explode = 2.6;       // trays spread 2.6 x their 1U pitch so each can be tapped
  const below = Math.floor((trays - 1) / 2);
  const shelves = (S.rack.node && S.topo.racks.find((r) => r.id === S.rack.node.rack)?.shelves) || 8;
  const order = [];
  for (let i = 0; i < Math.floor(shelves / 2); i++) order.push({ kind: 'shelf', i });
  for (let i = 0; i < below; i++) order.push({ kind: 'compute', i });
  for (let i = 0; i < sw; i++) order.push({ kind: 'switch', i });
  for (let i = below; i < trays; i++) order.push({ kind: 'compute', i });
  for (let i = Math.floor(shelves / 2); i < shelves; i++) order.push({ kind: 'shelf', i });
  const pitch = U * explode, H = order.length * pitch + 0.2;
  const frame = new THREE.LineSegments(new THREE.EdgesGeometry(new THREE.BoxGeometry(W + 0.04, H, D + 0.04)),
    new THREE.LineBasicMaterial({ color: 0x6d7a80 }));
  frame.position.set(0, H / 2, 0);
  rackGroup.add(frame);
  const slabs = [], gp = [];
  order.forEach((o, k) => {
    const y = 0.1 + k * pitch;
    slabs.push({ o, box: [-W / 2, y, -D / 2, W, U, D] });
    if (o.kind === 'compute') {
      for (let g = 0; g < perTray; g++) {
        const col = g % 2, row = Math.floor(g / 2);
        gp.push({ tray: o.i, g, box: [-W / 2 + 0.05 + col * 0.27, y + U, -D / 2 + 0.06 + row * 0.3, 0.23, U * 0.7, 0.26] });
      }
    }
  });
  const mk = (items, colour) => {
    const m = new THREE.InstancedMesh(unitBox, new THREE.MeshLambertMaterial({ color: 0xffffff }), items.length);
    items.forEach((it, i) => m.setColorAt(i, new THREE.Color(colour(it))));
    rackGroup.add(m);
    return m;
  };
  const slabCol = (it) => (it.o.kind === 'shelf' ? '#7f8c74' : it.o.kind === 'switch' ? '#7a8796' : '#9aa6ad');
  S.rack.slabMesh = mk(slabs, slabCol);
  S.rack.slabs = slabs;
  S.rack.gpuMesh = mk(gp, () => '#8fa3ad');
  S.rack.gpus = gp;
  S.rack.H = H;
  S.rack.D = D;
  rackLayout();
}
// the selected compute tray slides out of the front like a drawer, so its GPUs are clear of the tray above
const trayOf = (it) => (it.o ? (it.o.kind === 'compute' ? it.o.i : null) : it.tray);
function rboxOf(it) {
  const [x, y, z, w, h, d] = it.box;
  const out = S.rack.tray != null && trayOf(it) === S.rack.tray ? S.rack.D * 0.85 : 0;
  return [x, y, z + out, w, h, d];
}
function rackLayout() {
  const R = S.rack, ob = new THREE.Object3D();
  for (const [m, items] of [[R.slabMesh, R.slabs], [R.gpuMesh, R.gpus]]) {
    items.forEach((it, i) => {
      const [x, y, z, w, h, d] = rboxOf(it);
      ob.position.set(x, y, z); ob.scale.set(w, h, d); ob.updateMatrix();
      m.setMatrixAt(i, ob.matrix);
    });
    m.instanceMatrix.needsUpdate = true;
    m.computeBoundingSphere();
  }
  S.dirty = true;
}
function rackColours() {
  const R = S.rack, d = R.data;
  if (!d || !R.gpuMesh) return;
  const byTray = new Map((d.trays || []).filter((t) => t.kind === 'compute').map((t, i) => [i, t]));
  R.slabs.forEach((s, i) => {
    let c = new THREE.Color(s.o.kind === 'shelf' ? '#7f8c74' : s.o.kind === 'switch' ? '#7a8796' : '#9aa6ad');
    if (s.o.kind === 'shelf' && d.shelves?.[s.o.i]) c = ramp(d.shelves[s.o.i].load_pct);
    if (s.o.kind === 'compute' && byTray.get(s.o.i)) {
      const per = (d.gpus || []).length / S.topo.rack_inside.trays;
      const gs = (d.gpus || []).slice(s.o.i * per, (s.o.i + 1) * per);
      if (gs.length) c = c.lerp(ramp(gs.reduce((t, g) => t + g.load_pct, 0) / gs.length), 0.35);
    }
    if (R.tray === s.o.i && s.o.kind === 'compute') c = c.lerp(new THREE.Color('#ffffff'), 0.5);
    R.slabMesh.setColorAt(i, c);
  });
  R.gpus.forEach((g, i) => {
    const gd = d.gpus?.[g.tray * (d.gpus.length / S.topo.rack_inside.trays) + g.g];
    let c = !gd ? new THREE.Color('#8fa3ad') : gd.state === 'failed' ? FAIL.clone() : ramp(gd.load_pct);
    if (R.gpu === i) c = c.lerp(new THREE.Color('#ffffff'), 0.55);
    R.gpuMesh.setColorAt(i, c);
  });
  R.slabMesh.instanceColor.needsUpdate = true;
  R.gpuMesh.instanceColor.needsUpdate = true;
  S.dirty = true;
}
function setTray(t) {
  if (!S.rack || S.rack.tray === t) return;
  S.rack.tray = t;
  rackLayout();
  fitRack(t);
}
function fitRack(tray = null) {
  const R = S.rack;
  if (tray != null) {
    const s = R.slabs.find((x) => x.o.kind === 'compute' && x.o.i === tray);
    const [x, y, z, w, h, d] = rboxOf(s);
    fitBox(new THREE.Vector3(x, y - 0.05, z), new THREE.Vector3(x + w, y + 0.08, z + d), new THREE.Vector3(0.3, 1.6, 0.7));
  } else fitBox(new THREE.Vector3(-0.35, 0, -0.6), new THREE.Vector3(0.35, R.H, 0.6), new THREE.Vector3(0.9, 0.45, 1.0));
}
function enterRack(node, unit) {
  S.rack = { node, unit, data: null, tray: null, gpu: null };
  siteGroup.visible = false;
  rackGroup.visible = true;
  buildRack();
  fitRack();
  pollRack();
  render();
}
function leaveRack() {
  S.rack = null;
  rackGroup.visible = false;
  siteGroup.visible = true;
  rackGroup.clear();
  fitNode(S.sel?.node ? (S.parent.get(S.sel.node.id) || focus()) : focus());
  render();
}

// ── navigation ──────────────────────────────────────────────────────────────
function goTo(path, sel = null) {
  S.model = null;
  if (S.rack) { S.rack = null; rackGroup.visible = false; rackGroup.clear(); siteGroup.visible = true; }
  if (S.glb) toggleGlb(false);
  S.path = path;
  S.sel = sel;
  applyFocus();
  fitNode(focus());
  recolour();
  render();
  pollAssets();
}
function pick(ev) {
  const r = renderer.domElement.getBoundingClientRect();
  const v = new THREE.Vector2(((ev.clientX - r.left) / r.width) * 2 - 1, -((ev.clientY - r.top) / r.height) * 2 + 1);
  const rc = new THREE.Raycaster();
  rc.setFromCamera(v, camera);
  if (S.rack) {
    const hit = rc.intersectObjects([S.rack.gpuMesh, S.rack.slabMesh], false)[0];
    if (!hit) return null;
    if (hit.object === S.rack.gpuMesh) return { gpu: hit.instanceId };
    const s = S.rack.slabs[hit.instanceId];
    return { slab: s };
  }
  const hits = rc.intersectObjects(S.meshes.filter((m) => m.userData.pick && m.visible), false);
  for (const h of hits) {
    const ref = S.refs.get(h.object)[h.instanceId];
    if (ref) return ref;
  }
  return null;
}
function onTap(ev) {
  const hit = pick(ev);
  if (S.rack) {
    if (!hit) return;
    if (hit.gpu != null) { S.rack.gpu = hit.gpu; setTray(S.rack.gpus[hit.gpu].tray); }
    else if (hit.slab?.o.kind === 'compute') { S.rack.gpu = null; setTray(hit.slab.o.i); }
    else { S.rack.gpu = null; setTray(null); }
    rackColours(); render();
    return;
  }
  if (!hit) return;
  const node = hit.node;
  const f = focus();
  const chain = [...ancestors(node), node];
  const fi = chain.indexOf(f);
  if (fi < 0) {                                    // outside the focus: go to that part at the same depth
    goTo(chain.slice(0, Math.min(chain.length - 1, S.path.length)).filter((n) => n.kind === 'area'));
    return;
  }
  const next = chain[fi + 1];
  if (next && next.kind === 'area') { goTo([...S.path, next]); return; }
  if (node.kind === 'rack' && S.sel?.node === node && S.sel.unit === hit.unit) { enterRack(node, hit.unit); return; }
  S.sel = { node, unit: hit.unit };
  recolour();
  render();
  pollAssets();
}
let down = null;
renderer.domElement.addEventListener('pointerdown', (e) => { down = { x: e.clientX, y: e.clientY, t: performance.now() }; });
renderer.domElement.addEventListener('pointerup', (e) => {
  if (down && Math.hypot(e.clientX - down.x, e.clientY - down.y) < 8 && performance.now() - down.t < 600) onTap(e);
  down = null;
});
let tipT = 0;
renderer.domElement.addEventListener('pointermove', (e) => {
  if (e.pointerType !== 'mouse' || performance.now() - tipT < 60) return;
  tipT = performance.now();
  const tip = $('#tip');
  const h = pick(e);
  if (!h || (S.rack && !h.gpu && !h.slab)) { tip.style.display = 'none'; return; }
  let text;
  if (S.rack) text = h.gpu != null ? `GPU ${S.rack.gpus[h.gpu].g} · tray ${S.rack.gpus[h.gpu].tray + 1}` : `${h.slab.o.kind} ${h.slab.o.i + 1}`;
  else {
    const chain = [...ancestors(h.node), h.node];
    const fi = chain.indexOf(focus());
    const n = fi >= 0 && chain[fi + 1] ? chain[fi + 1] : h.node;
    text = n.kind === 'rack' ? `${n.label} · rack ${h.unit + 1} of ${n.count}` : n.label;
  }
  const r = stage.getBoundingClientRect();
  tip.textContent = text;
  tip.style.display = 'block';
  tip.style.left = `${Math.min(r.width - 160, e.clientX - r.left + 12)}px`;
  tip.style.top = `${e.clientY - r.top + 12}px`;
});
renderer.domElement.addEventListener('pointerleave', () => { $('#tip').style.display = 'none'; });

$('#up').onclick = () => {
  if (S.rack) {
    if (S.rack.gpu != null) { S.rack.gpu = null; rackColours(); return render(); }
    if (S.rack.tray != null) { setTray(null); fitRack(); rackColours(); return render(); }
    return leaveRack();
  }
  if (S.sel) { S.sel = null; recolour(); return render(); }
  if (S.path.length > 1) goTo(S.path.slice(0, -1));
};
$('#home').onclick = () => goTo([S.M.root]);

// ── FreeCAD GLB ─────────────────────────────────────────────────────────────
async function toggleGlb(on = !S.glb) {
  const b = $('#glb');
  if (!on) {
    if (S.glb) scene.remove(S.glb);
    S.glb = null;
    siteGroup.visible = !S.rack;
    b.textContent = 'FreeCAD GLB';
    S.dirty = true;
    return;
  }
  if (S.rack) leaveRack();
  b.disabled = true;
  b.textContent = 'Loading GLB…';
  try {
    const { GLTFLoader } = await import('three/addons/loaders/GLTFLoader.js');
    const g = await new GLTFLoader().loadAsync(`${API}/model3d/site.glb`);
    const mat = new THREE.MeshLambertMaterial({ color: 0x9fb0b8 });
    g.scene.traverse((o) => { if (o.isMesh) o.material = mat; });
    S.glb = g.scene;
    scene.add(S.glb);
    siteGroup.visible = false;
    b.textContent = 'Live model';
  } catch (e) {
    b.textContent = 'No GLB';
  }
  b.disabled = false;
  S.dirty = true;
}
$('#glb').onclick = () => toggleGlb();

// ── panels ──────────────────────────────────────────────────────────────────
function crumbs() {
  const host = $('#crumbs');
  const parts = S.path.map((n, i) => ({ label: i === 0 ? 'Site' : n.label, go: () => goTo(S.path.slice(0, i + 1)) }));
  if (S.sel && S.sel.node.kind !== 'area') {
    const n = S.sel.node;
    parts.push({ label: n.kind === 'rack' ? ((n.count || 1) > 1 ? `Racks · rack ${S.sel.unit + 1}` : n.label) : n.label,
      go: () => { if (S.rack) leaveRack(); } });
  }
  if (S.rack) {
    parts.push({ label: 'Inside the rack', go: () => { S.rack.gpu = null; setTray(null); fitRack(); rackColours(); render(); } });
    if (S.rack.tray != null) parts.push({ label: `Tray ${S.rack.tray + 1}`, go: () => { S.rack.gpu = null; rackColours(); render(); } });
    if (S.rack.gpu != null) parts.push({ label: `GPU ${S.rack.gpus[S.rack.gpu].g}`, go: () => {} });
  }
  host.replaceChildren();
  parts.forEach((p, i) => {
    if (i) { const s = document.createElement('span'); s.className = 'sep'; s.textContent = '›'; host.append(s); }
    const b = document.createElement('button');
    b.textContent = p.label;
    if (i === parts.length - 1) b.setAttribute('aria-current', 'location'); else b.onclick = p.go;
    host.append(b);
  });
  $('#up').disabled = S.path.length <= 1 && !S.sel && !S.rack;
}

const row = (k, v) => `<tr><td>${esc(k)}</td><td>${v}</td></tr>`;
function areaStats(n) {
  const rs = rackNodes(n);
  let racks = 0, dc = 0, max = 0, idle = 0;
  const wl = new Map(), states = new Map();
  for (const r of rs) {
    const def = S.rackDef.get(r.rack), live = S.racks.get(r.rack), c = r.count || 1;
    racks += c;
    if (def) { max += def.max_kw * c; idle += def.idle_kw * c; }
    if (live) {
      dc += live[1] * c;
      states.set(live[5], (states.get(live[5]) || 0) + c);
      if (live[6]) wl.set(live[6], (wl.get(live[6]) || 0) + c);
    }
  }
  return { racks, dc, max, wl, states, blocks: [...new Set(rs.map((r) => S.rackDef.get(r.rack)?.block).filter((b) => b != null))] };
}
// a component's electrical model, in the panel (same view as the live page's Model tab)
function openModel(id) { S.model = id; panel(); }
const liveLink = (hash, text) => `<a class="lnk" href="live.html#${hash}">${text}</a>`;
function modelPanel(P) {
  if (!P.querySelector('#cmp-host')) {
    P.innerHTML = `<p><button id="model-back">‹ Back</button> <span id="model-live"></span></p><div id="cmp-host"></div>`;
    $('#model-back').onclick = () => { S.model = null; panel(); };
    S.cp = componentPanel($('#cmp-host'), { api: API, onLink: openModel,
      onRack: (rid) => { location.href = `live.html#tab=rack&rack=${encodeURIComponent(rid)}`; } });
  }
  $('#model-live').innerHTML = liveLink(`tab=model&asset=${encodeURIComponent(S.model)}`, 'Open on the live site');
  S.cp.open(S.model);
}
function panel() {
  crumbs();
  const P = $('#panel');
  P.classList.toggle('wide', !!S.model);
  if (S.model) return modelPanel(P);
  if (S.cp?.id) S.cp.close();
  const gpr = S.topo.rack_inside.gpus;
  if (S.rack) return rackPanel(P);
  const n = S.sel?.node || focus();
  let h = '';
  if (n.kind === 'area') {
    const st = areaStats(n);
    h += `<h2>${esc(n === S.M.root ? (S.topo.view?.title || 'Site') : n.label)}</h2>`;
    if (n.note) h += `<p class="note">${esc(n.note)}</p>`;
    h += '<table>';
    if (st.racks) {
      h += row('NVL72 racks', fix(st.racks)) + row('GPUs', fix(st.racks * gpr));
      h += row('Rack power now (DC)', kw(st.dc)) + row('Of rack maximum', `${fix(st.max ? st.dc / st.max * 100 : 0, 1)} %`);
      h += row('Rack states', [...st.states].map(([k, v]) => `${esc(k)} ${fix(v)}`).join(', ') || '–');
      h += row('Workloads', [...st.wl].map(([k, v]) => `${esc(k)} (${fix(v)} racks)`).join('<br>') || '–');
    }
    if (st.blocks.length === 1 && S.summary?.blocks?.[`B${st.blocks[0]}`]) {
      const b = S.summary.blocks[`B${st.blocks[0]}`];
      h += row('Block support racks', kw(b.support_kw)) + row('Block cooling', kw(b.mech_kw))
        + row('UPS charge', `${fix(b.ups_soc_pct, 0)} %`) + row('UPS', esc((b.ups_status || []).join(', ')));
    }
    if (n === S.M.root && S.summary) {
      h += row('Grid draw', kw(S.summary.grid?.kw ?? S.summary.grid?.p_kw)) + row('PUE', fix(S.summary.pue, 3));
    }
    const kids = (n.children || []).filter((c) => c.kind === 'area');
    h += '</table>';
    if (kids.length) h += `<p class="k">Tap a part to go in (${kids.length}): ${kids.slice(0, 8).map((c) => esc(c.label)).join(', ')}${kids.length > 8 ? '…' : ''}</p>`;
    else h += '<p class="k">Tap equipment for its live readings; tap a rack twice to open it.</p>';
  } else if (n.kind === 'rack') {
    const def = S.rackDef.get(n.rack), live = S.racks.get(n.rack);
    h += (n.count || 1) > 1 ? `<h2>Rack ${fix(S.sel.unit + 1)} of ${fix(n.count)}</h2><p class="k">${esc(n.title || n.label)}</p><table>`
      : `<h2>Rack ${esc(n.label)}</h2><p class="k">${esc(n.rack)}</p><table>`;
    if (live) {
      h += row('DC power', kw(live[1])) + row('AC power', kw(live[2])) + row('Of maximum', `${fix(live[3], 1)} %`)
        + row('Lowest feed voltage', `${fix(live[4], 1)} V`) + row('State', esc(live[5])) + row('Workload', esc(live[6] || '–'));
    }
    if (def) h += row('Maximum / idle', `${fix(def.max_kw)} / ${fix(def.idle_kw, 1)} kW`) + row('Block', fix(def.block));
    h += row('GPUs', fix(gpr)) + '</table>';
    if ((n.count || 1) > 1) h += `<p class="note">The simulation lumps these ${fix(n.count)} racks: they run in lock-step, so every rack in the group shows the same readings. Positions in the group are arranged, not surveyed.</p>`;
    h += '<p><button id="open-rack">Inside this rack: trays and GPUs</button></p>'
      + `<p><button data-model="${esc(n.rack)}/shelves">Power shelf electrical model</button></p>`
      + `<p class="k">${liveLink(`tab=rack&rack=${encodeURIComponent(n.rack)}`, 'This rack on the live site: feeds, shelves, GPUs')}</p>`;
  } else {
    const a = n.asset && S.assets[n.asset];
    const t = n.asset && S.nodeInfo.get(n.asset);
    h += `<h2>${esc(t?.name || n.label)}</h2><p class="k">${esc(KIND_LABEL[n.kind] || n.kind)}${n.title ? ` · ${esc(n.title)}` : ''}</p><table>`;
    if (t?.rating) for (const [k, v] of Object.entries(t.rating)) h += row(k.replace(/_/g, ' '), fix(v, v < 10 ? 2 : 0));
    if (a) {
      h += row('Power', kw(a[0])) + row('Reactive', `${fix(a[1], 1)} kvar`) + row('Voltage', `${fix(a[2], 0)} V`)
        + row('Current', `${fix(a[3], 1)} A`) + row('Loading', a[4] == null ? '–' : `${fix(a[4], 1)} %`)
        + row('Losses', kw(a[5])) + row('Status', esc(a[6] || 'in service'));
      if (a[7] != null) h += row('Battery charge', `${fix(a[7], 1)} %`);
    } else if (n.asset) h += row('Live data', 'waiting…');
    h += '</table>';
    if (t) h += `<p><button data-model="${esc(n.asset)}">Electrical model: equations, curve, trace</button></p>`;
  }
  if (n.h_src) h += `<p class="est">Height: ${esc(n.h_src)}</p>`;
  h += `<p class="note">${esc(S.M.basis)}</p>`;
  h += `<p class="k">Model files (FreeCAD): <a href="${API}/model3d/site.FCStd">FCStd</a> · <a href="${API}/model3d/site.step">STEP</a> · <a href="${API}/model3d/site.glb">GLB</a></p>`;
  P.innerHTML = h;
  P.querySelectorAll('[data-model]').forEach((b) => { b.onclick = () => openModel(b.dataset.model); });
  const ob = $('#open-rack');
  if (ob) ob.onclick = () => enterRack(S.sel.node, S.sel.unit);
}
function rackPanel(P) {
  const R = S.rack, d = R.data, inside = S.topo.rack_inside;
  let h = (R.node.count || 1) > 1 ? `<h2>Rack ${fix(R.unit + 1)} of ${fix(R.node.count)}</h2><p class="k">${esc(R.node.rack)}</p>`
    : `<h2>Rack ${esc(R.node.label)}</h2>`;
  if (!d) { P.innerHTML = `${h}<p class="k">Loading…</p>`; return; }
  const perTray = inside.gpus / inside.trays;
  if (R.gpu != null) {
    const g = R.gpus[R.gpu];
    const gd = d.gpus[g.tray * perTray + g.g];
    h += `<p class="k">Tray ${g.tray + 1}, GPU ${g.g} · ${esc(gd?.id)}</p><table>`
      + row('Power', `${fix(gd?.kw, 3)} kW`) + row('Of GPU maximum', `${fix(gd?.load_pct, 1)} %`) + row('Voltage', `${fix(gd?.v, 2)} V`)
      + row('Current', `${fix(gd?.a, 1)} A`) + row('State', esc(gd?.state)) + '</table>';
  } else if (R.tray != null) {
    const t = d.trays.filter((x) => x.kind === 'compute')[R.tray];
    h += `<p class="k">Compute tray ${R.tray + 1} · ${esc(t?.id)}</p><table>`
      + row('Tray power', kw(t?.kw)) + row('GPUs', `${fix(t?.gpu_kw, 2)} kW`) + row('CPUs', `${fix(t?.cpu_kw, 2)} kW`)
      + row('Voltage', `${fix(t?.v, 2)} V`) + row('Current', `${fix(t?.a, 1)} A`) + '</table>';
  } else {
    h += '<table>' + row('DC power', kw(d.dc_kw)) + row('AC power', kw(d.ac_kw)) + row('Shelf losses', kw(d.loss_kw))
      + (Math.abs(d.store_kw || 0) > 0.05 ? row(d.store_kw > 0 ? 'Shelf store giving' : 'Shelf store taking', kw(Math.abs(d.store_kw))) : '')
      + row('Busbar', `${fix(d.busbar_v, 1)} V, ${fix(d.busbar_a)} A`) + row('Phase', esc(d.phase))
      + row('Workload', esc(d.workload?.label || d.workload?.id || '–'))
      + Object.entries(d.parts_kw || {}).map(([k, v]) => row(`  ${k.replace('_', ' ')}`, kw(v))).join('') + '</table>';
    h += `<p class="k">Tap a compute tray to zoom in, then a GPU. ${fix(inside.trays)} compute trays, ${fix(inside.switch_trays)} switch trays, ${fix(d.shelves?.length)} power shelves.</p>`;
    h += `<h3 class="sub">Power shelves <button data-model="${esc(R.node.rack)}/shelves">model</button></h3><table>`
      + (d.shelves || []).map((x) => row(x.id.split('-').pop(), `${fix(x.in_kw, 2)} → ${fix(x.out_kw, 2)} kW · ${fix(x.eff_pct, 2)} %`)).join('') + '</table>';
    h += '<h3 class="sub">AC feeds</h3><table>'
      + (d.feeds || []).map((f) => `<tr><td><a class="lnk" data-model="${esc(f.busway_node)}">${esc(f.id.split('-').pop())} · ${esc(f.busway)}</a></td><td>${fix(f.v, 1)} V · ${fix(f.a, 1)} A · ${fix(f.load_pct, 0)} %</td></tr>`).join('') + '</table>';
    h += `<h3 class="sub">Fed from</h3><p class="k">${(d.upstream || []).map((u) => `<a class="lnk" data-model="${esc(u)}">${esc(u)}</a>`).join(' · ')}</p>`;
    h += `<p class="k">${liveLink(`tab=rack&rack=${encodeURIComponent(R.node.rack)}`, 'This rack on the live site')}</p>`;
  }
  const tray = R.tray ?? (R.gpu != null ? R.gpus[R.gpu].tray : null);
  if (tray != null) {
    h += '<div class="gpus">';
    for (let g = 0; g < perTray; g++) {
      const i = R.gpus.findIndex((x) => x.tray === tray && x.g === g);
      const gd = d.gpus[tray * perTray + g];
      const c = gd?.state === 'failed' ? '#d6402f' : `#${ramp(gd?.load_pct ?? 0).getHexString()}`;
      h += `<button data-gpu="${i}" aria-pressed="${R.gpu === i}" style="background:${c}">GPU ${g}<br>${fix(gd?.kw, 2)} kW</button>`;
    }
    h += '</div>';
  }
  h += `<p class="est">Tray layout and exploded spacing are drawn for reading, not to scale. ${esc(inside.basis)}</p>`;
  if ((R.node.count || 1) > 1) h += `<p class="note">One of ${fix(R.node.count)} lumped racks: all show the simulated rack ${esc(R.node.rack)}.</p>`;
  P.innerHTML = h;
  P.querySelectorAll('[data-model]').forEach((b) => { b.onclick = () => openModel(b.dataset.model); });
  P.querySelectorAll('[data-gpu]').forEach((b) => { b.onclick = () => { R.gpu = +b.dataset.gpu; setTray(R.gpus[R.gpu].tray); rackColours(); render(); }; });
}

// ── live data ───────────────────────────────────────────────────────────────
async function getJSON(u) {
  const r = await fetch(u, { cache: 'no-store' });
  if (!r.ok) throw new Error(`${u}: ${r.status}`);
  return r.json();
}
async function pollRacks() {
  try {
    const [rows, sum] = await Promise.all([getJSON(`${API}/racks`), getJSON(`${API}/summary`)]);
    S.racks = new Map(rows.map((r) => [r[0], r]));
    S.summary = sum;
    $('#clock').textContent = sum.t != null ? `t ${fix(sum.t, 0)} s` : '';
    if (!S.rack) { recolour(); panel(); }
  } catch (e) { $('#clock').textContent = 'offline'; }
}
let assetBusy = false;
async function pollAssets() {
  if (assetBusy || S.rack) return;
  const n = S.sel?.node?.asset ? S.sel.node : focus();
  const ids = [...new Set(assetIds(n))];
  if (!ids.length) return;
  assetBusy = true;
  try {
    for (let i = 0; i < ids.length; i += 300) Object.assign(S.assets, await getJSON(`${API}/assets?ids=${ids.slice(i, i + 300).map(encodeURIComponent).join(',')}`));
    recolour(); panel();
  } catch (e) { /* next tick */ }
  assetBusy = false;
}
async function pollRack() {
  if (!S.rack) return;
  try {
    S.rack.data = await getJSON(`${API}/rack/${encodeURIComponent(S.rack.node.rack)}`);
    rackColours();
  } catch (e) { /* next tick */ }
  render();
}

function render() { panel(); S.dirty = true; }
function loop(now) {
  if (anim) anim(now);
  if (S.dirty) { renderer.render(scene, camera); S.dirty = false; }
  requestAnimationFrame(loop);
}

async function main() {
  try {
    const [topo, M] = await Promise.all([getJSON(`${API}/topology`), getJSON(`${API}/model3d`)]);
    S.topo = topo; S.M = M;
  } catch (e) {
    $('#msg').textContent = 'No 3D model for this site yet: run power-sim/tools/build_site_3d.py, then reload.';
    return;
  }
  $('#msg').remove();
  for (const n of S.topo.nodes) S.nodeInfo.set(n.id, n);
  for (const r of S.topo.racks) S.rackDef.set(r.id, r);
  const v = S.topo.view || {};
  $('#title').textContent = v.title ? v.title.replace(/, live$/, ', in 3D') : `${S.M.root.label || 'Site'}, in 3D`;
  document.title = `Power Sim: ${$('#title').textContent}`;
  rackGroup.visible = false;
  buildSite();
  resize();
  S.path = [S.M.root];
  applyFocus();
  const [x, y, , w, d, h] = S.M.root.box;
  camera.position.set(x + w / 2, Math.max(w, d) * 0.6, y + d * 1.6);
  controls.target.set(x + w / 2, 0, y + d / 2);
  controls.update();
  fitNode(S.M.root);
  recolour();
  render();
  requestAnimationFrame(loop);
  await pollRacks();
  pollAssets();
  setInterval(pollRacks, 1500);
  setInterval(pollAssets, 3000);
  setInterval(pollRack, 1000);
  // for tests: where a node, a rack unit, a tray or a GPU is on screen (client px)
  const toScreen = (v) => {
    const r = renderer.domElement.getBoundingClientRect(), p = v.project(camera);
    return { x: r.left + (p.x + 1) / 2 * r.width, y: r.top + (1 - p.y) / 2 * r.height };
  };
  window.__site3d = {
    S, busy: () => !!anim,
    node(id, unit) {
      const n = S.nodes.get(id);
      const b = unit != null ? [n.units[unit][0], n.units[unit][1], 0, n.units[unit][2], n.units[unit][3], n.box[5]] : n.box;
      return toScreen(new THREE.Vector3(b[0] + b[3] / 2, b[2] + b[5], b[1] + b[4] / 2));
    },
    tray(i) { const s = rboxOf(S.rack.slabs.find((x) => x.o.kind === 'compute' && x.o.i === i)); return toScreen(new THREE.Vector3(s[0] + 0.02, s[1] + s[4], s[2] + s[5] - 0.05)); },
    gpu(tray, g) { const b = rboxOf(S.rack.gpus.find((x) => x.tray === tray && x.g === g)); return toScreen(new THREE.Vector3(b[0] + b[3] / 2, b[1] + b[4], b[2] + b[5] / 2)); },
  };
}
main();
