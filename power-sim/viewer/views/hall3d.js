// One AI hall in 3D with the live load on it. Every position comes from /api/live/model3d (the same boxes as the
// site model), every number from /api/live/stream?hall=: jobs and power from the simulation, coolant, heat and
// network from dtpower/live/hall.py (estimates, labelled there). Nothing here is specific to one site: the hall,
// its racks, busways, CDUs and fan walls are read from the model.

import * as THREE from 'three';
import { OrbitControls } from 'three/addons/controls/OrbitControls.js';
import { RoomEnvironment } from 'three/addons/environments/RoomEnvironment.js';

const $ = (s) => document.querySelector(s);
const API = 'api/live';
const qs = new URLSearchParams(location.search);
const fix = (v, d = 0) => (v == null || !Number.isFinite(+v) ? '–'
  : (+v).toLocaleString('en-AU', { minimumFractionDigits: d, maximumFractionDigits: d }));
const kw = (v) => (v == null ? '–' : Math.abs(v) >= 1000 ? `${fix(v / 1000, 2)} MW` : `${fix(v, 1)} kW`);
const esc = (s) => String(s ?? '').replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
const clamp = (v, a, b) => Math.max(a, Math.min(b, v));
// one clock for every animation: real time normally; with ?capture=1 it only moves when a recorder calls
// hallCapture.frame(dt), so a tour renders frame by frame at any speed
const CAPTURE = qs.get('capture') === '1';
const VT = { t: 0, timers: [] };
const after = (sec, fn) => { const x = { at: VT.t + sec, fn }; VT.timers.push(x); return x; };

// ── rack internals: the rack front (U positions of shelves, compute and switch trays) comes from the hall view's
// `spec.elevation`, which is the site profile's rack block or a plain layout from the rack model ──────────────────
const U = 0.04445, PLINTH = 0.1;
let SHELF_U = [], COMPUTE_U = [], SWITCH_U = [];
function busLetters() {
  const L = S.frame?.hall?.racks?.[0]?.busway_letters?.filter(Boolean) || [];
  return L.length > 1 ? `, ${L[0]} to ${L[L.length - 1]}` : '';
}
function useSpec(spec) {
  const e = spec?.elevation || {};
  SHELF_U = e.shelf_u || []; COMPUTE_U = e.compute_u || []; SWITCH_U = e.switch_u || [];
}
const spec = () => S.frame?.hall?.spec || {};
const WORDS = ['no', 'one', 'two', 'three', 'four', 'five', 'six', 'seven', 'eight'];
const count = (n) => WORDS[n] ?? fix(n);

const WL_COL = ['#36b37e', '#4c9aff', '#ff8b00', '#b07cf0', '#e8c547', '#ff5c8a'];
const PHASE_LVL = { compute: 1, comm: 0.8, optimizer: 0.65, serving: 0.9, init: 0.5, ckpt: 0.55, draining: 0.45,
  idle: 0.22, halted: 0.3, failed: 1 };
const RAMP = [[0, [0x3d, 0x7b, 0xd9]], [0.55, [0xe3, 0xc1, 0x4d]], [1, [0xe0, 0x48, 0x2f]]];
function ramp(f) {
  const p = clamp(f, 0, 1);
  for (let i = 1; i < RAMP.length; i++) {
    const [a, ca] = RAMP[i - 1], [b, cb] = RAMP[i];
    if (p <= b) {
      const t = (p - a) / (b - a);
      return new THREE.Color().setRGB(...ca.map((v, j) => (v + (cb[j] - v) * t) / 255), THREE.SRGBColorSpace);
    }
  }
  return new THREE.Color().setRGB(...RAMP[2][1].map((v) => v / 255), THREE.SRGBColorSpace);
}
const COOL_MIN = 30, COOL_MAX = 42;
const coolCol = (c) => ramp((c - COOL_MIN) / (COOL_MAX - COOL_MIN));

// ── state ─────────────────────────────────────────────────────────────────────────────────────────────────────
const S = {
  hall: (qs.get('hall') || 'H1').toUpperCase(), model: null, hallNode: null, origin: [0, 0],
  frame: null, summary: null, racks: [], rackIdx: new Map(), selected: null, rackDetail: null, opened: null,
  layers: { jobs: true, power: true, coolant: true, network: true, air: false, building: true },
  colourBy: 'jobs', groups: {}, pick: [], anim: [], wlColour: new Map(), focusWl: null, hist: [], es: null,
  tour: null, busway: new Map(), cdu: new Map(), fan: new Map(), pulses: [], air: null,
};

// ── scene ─────────────────────────────────────────────────────────────────────────────────────────────────────
const stage = $('#stage');
const renderer = new THREE.WebGLRenderer({ antialias: true, preserveDrawingBuffer: true });
renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
renderer.outputColorSpace = THREE.SRGBColorSpace;
renderer.toneMapping = THREE.ACESFilmicToneMapping;
renderer.toneMappingExposure = 1.05;
renderer.shadowMap.enabled = true;
renderer.shadowMap.type = THREE.PCFSoftShadowMap;
stage.prepend(renderer.domElement);
const scene = new THREE.Scene();
scene.background = new THREE.Color('#e4e8ea');
scene.fog = new THREE.Fog('#e4e8ea', 60, 140);
const pmrem = new THREE.PMREMGenerator(renderer);
scene.environment = pmrem.fromScene(new RoomEnvironment(), 0.04).texture;
const camera = new THREE.PerspectiveCamera(42, 1, 0.05, 400);
const controls = new OrbitControls(camera, renderer.domElement);
controls.enableDamping = true;
controls.maxPolarAngle = Math.PI * 0.49;
controls.minDistance = 0.8;
controls.maxDistance = 90;
scene.add(new THREE.HemisphereLight('#ffffff', '#8a9196', 0.9));
const sun = new THREE.DirectionalLight('#ffffff', 1.6);
sun.position.set(-18, 30, -12);
sun.castShadow = true;
sun.shadow.mapSize.set(2048, 2048);
Object.assign(sun.shadow.camera, { left: -22, right: 22, top: 22, bottom: -22, near: 1, far: 90 });
sun.shadow.bias = -0.0004;
scene.add(sun);
const world = new THREE.Group();
scene.add(world);

function resize() {
  const r = stage.getBoundingClientRect();
  renderer.setSize(r.width, r.height, false);
  camera.aspect = r.width / Math.max(1, r.height);
  camera.updateProjectionMatrix();
}
new ResizeObserver(resize).observe(stage);

// model coordinates (x east, y south, z up, metres) to three (x, y up, z)
const P = (x, y, z = 0) => new THREE.Vector3(x - S.origin[0], z, y - S.origin[1]);

// ── textures ──────────────────────────────────────────────────────────────────────────────────────────────────
function canvasTex(w, h, draw, repeat) {
  const c = document.createElement('canvas');
  c.width = w; c.height = h;
  draw(c.getContext('2d'), w, h);
  const t = new THREE.CanvasTexture(c);
  t.colorSpace = THREE.SRGBColorSpace;
  t.anisotropy = 8;
  if (repeat) { t.wrapS = t.wrapT = THREE.RepeatWrapping; }
  return t;
}
const TEX = {
  tile: canvasTex(256, 256, (g, w, h) => {
    g.fillStyle = '#c9ced1'; g.fillRect(0, 0, w, h);
    g.strokeStyle = '#a9b0b4'; g.lineWidth = 3; g.strokeRect(1.5, 1.5, w - 3, h - 3);
    g.fillStyle = '#b8bec2';
    for (let i = 0; i < 12; i++) for (let j = 0; j < 12; j++) g.fillRect(24 + i * 18, 24 + j * 18, 7, 7);
  }, true),
  grille: canvasTex(256, 32, (g, w, h) => {
    g.fillStyle = '#ffffff'; g.fillRect(0, 0, w, h);
    g.fillStyle = '#9aa1a6';
    for (let x = 8; x < w - 40; x += 6) g.fillRect(x, 6, 3, h - 12);
    g.fillStyle = '#5d6469'; g.fillRect(w - 34, 8, 26, h - 16);
  }),
  shelf: canvasTex(256, 32, (g, w, h) => {
    g.fillStyle = '#ffffff'; g.fillRect(0, 0, w, h);
    g.fillStyle = '#7f878c';
    for (let i = 0; i < 6; i++) { g.fillRect(6 + i * 41, 5, 36, h - 10); }
    g.fillStyle = '#ffffff';
    for (let i = 0; i < 6; i++) for (let k = 0; k < 5; k++) g.fillRect(10 + i * 41 + k * 6, 9, 3, h - 18);
  }),
  flow: canvasTex(128, 16, (g, w, h) => {
    g.fillStyle = 'rgba(255,255,255,0)'; g.clearRect(0, 0, w, h);
    g.fillStyle = 'rgba(255,255,255,0.95)';
    g.beginPath(); g.moveTo(20, 2); g.lineTo(56, 8); g.lineTo(20, 14); g.lineTo(30, 8); g.closePath(); g.fill();
  }, true),
  stripe: canvasTex(64, 8, (g, w, h) => {
    g.fillStyle = '#ffffff'; g.fillRect(0, 0, w, h);
    g.fillStyle = 'rgba(255,255,255,0.35)'; g.fillRect(32, 0, 32, h);
  }, true),
};

const MAT = {
  frame: new THREE.MeshStandardMaterial({ color: '#1c2125', metalness: 0.55, roughness: 0.42 }),
  frameLight: new THREE.MeshStandardMaterial({ color: '#d7dbde', metalness: 0.3, roughness: 0.5 }),
  tray: new THREE.MeshStandardMaterial({ map: TEX.grille, metalness: 0.45, roughness: 0.38 }),
  shelf: new THREE.MeshStandardMaterial({ map: TEX.shelf, metalness: 0.45, roughness: 0.4 }),
  led: new THREE.MeshBasicMaterial({ toneMapped: false }),
  busway: new THREE.MeshStandardMaterial({ color: '#3a4146', metalness: 0.6, roughness: 0.35 }),
  tapoff: new THREE.MeshStandardMaterial({ color: '#59636a', metalness: 0.4, roughness: 0.45 }),
  tray_y: new THREE.MeshStandardMaterial({ color: '#e8c02e', metalness: 0.25, roughness: 0.45 }),
  cdu: new THREE.MeshStandardMaterial({ color: '#d9dde0', metalness: 0.3, roughness: 0.45 }),
  wall: new THREE.MeshStandardMaterial({ color: '#eef0f1', roughness: 0.9, transparent: true, opacity: 0.55, side: THREE.DoubleSide }),
  pcb: new THREE.MeshStandardMaterial({ color: '#1f5a3a', roughness: 0.6 }),
  copper: new THREE.MeshStandardMaterial({ color: '#c8834a', metalness: 0.9, roughness: 0.28 }),
  chip: new THREE.MeshStandardMaterial({ color: '#202428', metalness: 0.3, roughness: 0.35 }),
  hose: new THREE.MeshStandardMaterial({ color: '#2b3034', roughness: 0.6 }),
};

// ── build ─────────────────────────────────────────────────────────────────────────────────────────────────────
function findHall(node) {
  if (node.kind === 'area' && (node.children || []).some((c) => c.kind === 'rack' && c.id.startsWith(`${S.hall}-`))) return node;
  for (const c of node.children || []) { const r = findHall(c); if (r) return r; }
  return null;
}
const boxCentre = (b) => P(b[0] + b[3] / 2, b[1] + b[4] / 2, b[2] + b[5] / 2);

function layer(name) {
  const g = new THREE.Group();
  g.name = name;
  world.add(g);
  S.groups[name] = g;
  return g;
}

function tube(points, r, mat, segs) {
  const path = new THREE.CurvePath();
  for (let i = 1; i < points.length; i++) path.add(new THREE.LineCurve3(points[i - 1], points[i]));
  const geo = new THREE.TubeGeometry(path, segs || Math.max(8, points.length * 12), r, 10, false);
  const m = new THREE.Mesh(geo, mat);
  m.castShadow = true;
  m.userData.length = path.getLength();
  return m;
}

function flowMaterial(colour, length, spacing = 0.6) {
  const t = TEX.flow.clone();
  t.needsUpdate = true;
  t.repeat.set(Math.max(1, length / spacing), 1);
  return new THREE.MeshBasicMaterial({ map: t, color: colour, transparent: true, depthWrite: false, toneMapped: false });
}

function build() {
  world.clear();
  S.groups = {}; S.pick = []; S.anim = []; S.busway.clear(); S.cdu.clear(); S.fan.clear(); S.pulses = [];
  const hallNode = S.hallNode;
  const shell = hallNode.children.find((c) => c.kind === 'shell') || { box: hallNode.box };
  const [hx, hy, , hw, hd, hh] = shell.box;
  S.origin = [hx + hw / 2, hy + hd / 2];
  S.shell = shell.box;

  // ground and floor
  const ground = new THREE.Mesh(new THREE.PlaneGeometry(400, 400), new THREE.MeshStandardMaterial({ color: '#3b4247', roughness: 0.95 }));
  ground.rotation.x = -Math.PI / 2; ground.position.y = -0.31; ground.receiveShadow = true;
  world.add(ground);
  const slab = new THREE.Mesh(new THREE.BoxGeometry(hw + 4, 0.3, hd + 4), new THREE.MeshStandardMaterial({ color: '#4a5258', roughness: 0.9 }));
  slab.position.set(0, -0.16, 0); slab.receiveShadow = true;
  world.add(slab);
  const ft = TEX.tile.clone(); ft.needsUpdate = true; ft.repeat.set(hw / 0.6, hd / 0.6);
  const floor = new THREE.Mesh(new THREE.PlaneGeometry(hw, hd), new THREE.MeshStandardMaterial({ map: ft, roughness: 0.75, metalness: 0.1 }));
  floor.rotation.x = -Math.PI / 2; floor.position.y = 0.002; floor.receiveShadow = true;
  world.add(floor);

  // building: the two far walls, cut low so the hall reads from above
  const bld = layer('building');
  const wallH = Math.min(hh, 4.2);
  const wN = new THREE.Mesh(new THREE.PlaneGeometry(hw, wallH), MAT.wall);
  wN.position.copy(P(hx + hw / 2, hy, wallH / 2));
  const wE = new THREE.Mesh(new THREE.PlaneGeometry(hd, wallH), MAT.wall);
  wE.position.copy(P(hx + hw, hy + hd / 2, wallH / 2)); wE.rotation.y = Math.PI / 2;
  bld.add(wN, wE);
  const edge = new THREE.LineSegments(new THREE.EdgesGeometry(new THREE.BoxGeometry(hw, wallH, hd)),
    new THREE.LineBasicMaterial({ color: '#8d969b', transparent: true, opacity: 0.6 }));
  edge.position.set(0, wallH / 2, 0);
  bld.add(edge);

  buildRacks();
  buildSupport();
  buildPower();
  buildCoolant();
  buildNetwork();
  buildAir();
  applyLayers();
}

// racks as instanced meshes: one body, trays, shelves and LEDs per rack
function buildRacks() {
  const racks = S.hallNode.children.filter((c) => c.kind === 'rack');
  const live = new Map((S.frame?.hall?.racks || []).map((r) => [r.id, r]));
  S.racks = racks.map((n) => ({ id: n.id, box: n.box, front: live.get(n.id)?.front || 'N', live: live.get(n.id) }));
  S.rackIdx = new Map(S.racks.map((r, i) => [r.id, i]));
  const N = S.racks.length;
  const unit = new THREE.BoxGeometry(1, 1, 1);
  const bodies = new THREE.InstancedMesh(unit, MAT.frame, N);
  const comp = new THREE.InstancedMesh(unit, MAT.tray, N * COMPUTE_U.length);
  const sw = new THREE.InstancedMesh(unit, MAT.tray, N * SWITCH_U.length);
  const sh = new THREE.InstancedMesh(unit, MAT.shelf, N * SHELF_U.length);
  const led = new THREE.InstancedMesh(new THREE.PlaneGeometry(1, 1), MAT.led, N * (COMPUTE_U.length + SWITCH_U.length));
  const m = new THREE.Matrix4(), q = new THREE.Quaternion(), s = new THREE.Vector3(), p = new THREE.Vector3();
  const white = new THREE.Color('#cfd5d9');
  S.racks.forEach((r, i) => {
    const [x, y, z, w, d, h] = r.box;
    const sgn = r.front === 'S' ? 1 : -1;                // front face toward -y (N) or +y (S)
    r.sgn = sgn;
    r.frontY = r.front === 'S' ? y + d : y;
    r.centre = P(x + w / 2, y + d / 2, h / 2);
    // the cabinet stops 6 cm behind the front plane so the tray fronts show, as with the doors off
    const rearY = r.front === 'S' ? y : y + d;
    m.compose(P(x + w / 2, (r.frontY - sgn * 0.06 + rearY) / 2, h / 2), q, s.set(w, h, d - 0.06)); bodies.setMatrixAt(i, m);
    const fy = r.frontY - sgn * 0.012;
    const place = (mesh, k, u, th, depth) => {
      p.copy(P(x + w / 2, fy - sgn * depth / 2, PLINTH + (u - 1) * U + U / 2));
      m.compose(p, q, s.set(w - 0.06, th, depth)); mesh.setMatrixAt(k, m); mesh.setColorAt(k, white);
    };
    COMPUTE_U.forEach((u, k) => place(comp, i * COMPUTE_U.length + k, u, U * 0.92, 0.9));
    SWITCH_U.forEach((u, k) => place(sw, i * SWITCH_U.length + k, u, U * 0.92, 0.85));
    SHELF_U.forEach((u, k) => place(sh, i * SHELF_U.length + k, u, U * 0.92, 0.8));
    [...COMPUTE_U, ...SWITCH_U].forEach((u, k) => {
      p.copy(P(x + w / 2, fy + sgn * 0.003, PLINTH + (u - 1) * U + U * 0.22));
      q.setFromAxisAngle(new THREE.Vector3(0, 1, 0), sgn > 0 ? 0 : Math.PI);
      m.compose(p, q, s.set(w - 0.12, U * 0.16, 1)); led.setMatrixAt(i * (COMPUTE_U.length + SWITCH_U.length) + k, m);
      led.setColorAt(i * (COMPUTE_U.length + SWITCH_U.length) + k, white);
      q.identity();
    });
  });
  for (const mesh of [bodies, comp, sw, sh]) { mesh.castShadow = true; mesh.receiveShadow = true; }
  bodies.userData.kind = 'rack';
  const g = layer('racks');
  g.add(bodies, comp, sw, sh, led);
  S.inst = { bodies, comp, sw, sh, led };
  S.pick.push(bodies);
}

function buildSupport() {
  const g = layer('support');
  const sup = S.hallNode.children.filter((c) => c.kind === 'support');
  const unit = new THREE.BoxGeometry(1, 1, 1);
  const body = new THREE.InstancedMesh(unit, MAT.frame, sup.length);
  const face = new THREE.InstancedMesh(new THREE.PlaneGeometry(1, 1), new THREE.MeshStandardMaterial({ map: TEX.grille, color: '#8fb8d6', roughness: 0.5 }), sup.length);
  const m = new THREE.Matrix4(), q = new THREE.Quaternion(), s = new THREE.Vector3();
  sup.forEach((n, i) => {
    const [x, y, z, w, d, h] = n.box;
    m.compose(P(x + w / 2, y + d / 2, h / 2), q, s.set(w, h, d)); body.setMatrixAt(i, m);
    q.setFromAxisAngle(new THREE.Vector3(0, 1, 0), Math.PI);
    m.compose(P(x + w / 2, y - 0.003, h / 2), q, s.set(w - 0.08, h - 0.2, 1)); face.setMatrixAt(i, m);
    q.identity();
  });
  body.castShadow = true;
  g.add(body, face);
  S.support = sup;
}

// power: the row's busways (as many as feed its racks), from the west wall over the row, a tap-off and drop to each rack
function buildPower() {
  const g = layer('power');
  const live = S.frame?.hall;
  const rows = new Map();
  for (const r of S.racks) {
    const l = r.live || {};
    const key = l.row || r.box[1].toFixed(1);
    if (!rows.has(key)) rows.set(key, []);
    rows.get(key).push(r);
  }
  const westX = S.shell[0] + 0.25;
  const tapGeo = new THREE.BoxGeometry(0.16, 0.14, 0.12);
  const cordGeo = new THREE.CylinderGeometry(0.012, 0.012, 1, 6);
  for (const [row, rs] of rows) {
    const xs = rs.map((r) => r.box[0]), x1 = Math.max(...xs) + rs[0].box[3] + 0.3;
    const y0 = rs[0].box[1], d = rs[0].box[4];
    const nodes = rs[0].live?.busways || [];
    const letters = rs[0].live?.busway_letters || [];
    const nb = nodes.length;
    nodes.forEach((node, k) => {
      const L = letters[k] || String.fromCharCode(65 + k);
      const yy = y0 + d * (k + 1) / (nb + 1);
      const zz = 2.55 + (k % 2) * 0.16;
      const a = P(westX, yy, zz), b = P(x1, yy, zz);
      const len = a.distanceTo(b);
      const bar = new THREE.Mesh(new THREE.BoxGeometry(len, 0.12, 0.15), MAT.busway);
      bar.position.copy(a).lerp(b, 0.5); bar.castShadow = true;
      const glow = new THREE.Mesh(new THREE.PlaneGeometry(len, 0.07), flowMaterial('#ffffff', len, 0.9));
      glow.rotation.x = -Math.PI / 2; glow.position.copy(bar.position); glow.position.y += 0.062;
      const band = new THREE.Mesh(new THREE.BoxGeometry(len, 0.03, 0.152), new THREE.MeshBasicMaterial({ color: '#666', toneMapped: false }));
      band.position.copy(bar.position); band.position.y -= 0.03;
      const riser = new THREE.Mesh(new THREE.BoxGeometry(0.15, zz, 0.12), MAT.busway);
      riser.position.copy(P(westX, yy, zz / 2));
      bar.userData = { kind: 'busway', id: node, letter: L, row };
      g.add(bar, glow, band, riser);
      S.pick.push(bar);
      const taps = [];
      for (const r of rs) {
        const tp = new THREE.Mesh(tapGeo, MAT.tapoff);
        tp.position.copy(P(r.box[0] + r.box[3] / 2, yy, zz - 0.13));
        const top = 2.25;
        const cord = new THREE.Mesh(cordGeo, new THREE.MeshBasicMaterial({ color: '#888', toneMapped: false }));
        const h = zz - 0.2 - top;
        cord.scale.y = h; cord.position.copy(P(r.box[0] + r.box[3] / 2 + (k - (nb - 1) / 2) * 0.08, yy, top + h / 2));
        g.add(tp, cord);
        taps.push({ rack: r.id, cord });
      }
      if (nodes[k]) S.busway.set(nodes[k], { bar, glow, band, taps, row, letter: L });
    });
  }
  S.rows = rows;
}

// coolant: each CDU group's supply and return headers to its two rows' hot aisle, a drop to every rack's rear
function buildCoolant() {
  const g = layer('coolant');
  const cdus = S.hallNode.children.filter((c) => c.kind === 'cdu');
  const live = new Map((S.frame?.hall?.cdus || []).map((c) => [c.id, c]));
  const body = new THREE.BoxGeometry(1, 1, 1);
  for (const n of cdus) {
    const [x, y, z, w, d, h] = n.box;
    const m = new THREE.Mesh(body, MAT.cdu.clone());
    m.scale.set(w, h, d); m.position.copy(P(x + w / 2, y + d / 2, h / 2)); m.castShadow = true;
    const panel = new THREE.Mesh(new THREE.PlaneGeometry(w * 0.5, h * 0.25), new THREE.MeshBasicMaterial({ color: '#3d7bd9', toneMapped: false }));
    panel.position.copy(P(x + w / 2, y - 0.004, h * 0.72)); panel.rotation.y = Math.PI;
    m.userData = { kind: 'cdu', id: n.asset || n.id };
    g.add(m, panel);
    S.pick.push(m);
    S.cdu.set(n.asset || n.id, { mesh: m, panel, box: n.box, rows: live.get(n.asset || n.id)?.rows || [] });
  }
  // groups of CDUs by the rows they serve
  const groups = new Map();
  for (const [id, c] of S.cdu) {
    const key = c.rows.join('');
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(c);
  }
  S.pipes = [];
  const hdrSupply = 3.15, hdrReturn = 3.42;
  for (const [key, cs] of groups) {
    const rows = (cs[0].rows || []).map((r) => S.rows.get(r)).filter(Boolean);
    if (!rows.length) continue;
    // hot aisle between the two rows' rear faces, or behind a single row
    const rearY = rows.map((rs) => (rs[0].front === 'S' ? rs[0].box[1] : rs[0].box[1] + rs[0].box[4]));
    const aisleY = rearY.reduce((a, b) => a + b, 0) / rearY.length;
    const xs = rows.flat().map((r) => r.box[0]);
    const xa = Math.min(...xs) - 0.3, xb = Math.max(...xs) + 0.9;
    const cx = cs.reduce((a, c) => a + c.box[0] + c.box[3] / 2, 0) / cs.length;
    const cy = cs[0].box[1] + cs[0].box[4] / 2;
    for (const [kind, H, dy] of [['supply', hdrSupply, -0.14], ['return', hdrReturn, 0.14]]) {
      const pts = [P(cx + dy, cy, 2.2), P(cx + dy, cy, H), P(cx + dy, aisleY + dy, H), P(xb, aisleY + dy, H), P(xa, aisleY + dy, H)];
      const mat = new THREE.MeshStandardMaterial({ color: kind === 'supply' ? '#3d7bd9' : '#e0482f', metalness: 0.0, roughness: 0.6, envMapIntensity: 0.15 });
      const t = tube(pts, 0.08, mat, 160);
      const shell = tube(pts, 0.084, flowMaterial('#ffffff', t.userData.length, 0.7), 160);
      g.add(t, shell);
      S.pipes.push({ kind, group: key, mesh: t, flow: shell, rows: cs[0].rows, dir: kind === 'supply' ? 1 : -1 });
      // CDU branches to every CDU in the group
      for (const c of cs) {
        const bx = c.box[0] + c.box[3] / 2 + dy;
        g.add(tube([P(bx, cy, 2.2), P(bx, cy, 2.6), P(cx + dy, cy, 2.6)], 0.05, mat, 24));
      }
    }
    // rack drops: supply and return from the headers to the top of each rack's rear
    for (const rs of rows) {
      for (const r of rs) {
        const rx = r.box[0] + r.box[3] / 2;
        const ry = r.front === 'S' ? r.box[1] + 0.12 : r.box[1] + r.box[4] - 0.12;
        const s = tube([P(rx - 0.1, aisleY - 0.14, hdrSupply), P(rx - 0.1, ry, hdrSupply - 0.25), P(rx - 0.1, ry, 2.24)], 0.022,
          new THREE.MeshStandardMaterial({ color: '#3d7bd9', roughness: 0.6, envMapIntensity: 0.15 }), 24);
        const rt = tube([P(rx + 0.1, aisleY + 0.14, hdrReturn), P(rx + 0.1, ry, hdrReturn - 0.35), P(rx + 0.1, ry, 2.24)], 0.022,
          new THREE.MeshStandardMaterial({ color: '#e0482f', roughness: 0.6, envMapIntensity: 0.15 }), 24);
        g.add(s, rt);
        r.drops = { s, rt };
      }
    }
  }
}

// network: a yellow ladder tray over each row's cold aisle, running on over the network racks; pulses are traffic
function buildNetwork() {
  const g = layer('network');
  const supX = S.support.length ? Math.max(...S.support.map((n) => n.box[0] + n.box[3])) + 0.3 : S.shell[0] + S.shell[3] - 2;
  const supX0 = S.support.length ? Math.min(...S.support.map((n) => n.box[0])) - 0.2 : supX - 3;
  const rungGeo = new THREE.BoxGeometry(0.02, 0.015, 0.3);
  const railGeo = new THREE.BoxGeometry(1, 0.06, 0.012);
  const H = 2.92;
  let rungs = 0;
  const specs = [];
  for (const [row, rs] of S.rows) {
    const xa = Math.min(...rs.map((r) => r.box[0])) - 0.2;
    const fy = rs[0].front === 'S' ? rs[0].box[1] + rs[0].box[4] + 0.25 : rs[0].box[1] - 0.25;
    specs.push({ row, xa, xb: supX, y: fy, rs });
    rungs += Math.ceil((supX - xa) / 0.3);
  }
  const rung = new THREE.InstancedMesh(rungGeo, MAT.tray_y, rungs);
  const m = new THREE.Matrix4(), q = new THREE.Quaternion(), s = new THREE.Vector3(1, 1, 1);
  let k = 0;
  const pulseGeo = new THREE.BoxGeometry(0.22, 0.035, 0.05);
  for (const sp of specs) {
    const len = sp.xb - sp.xa;
    for (const off of [-0.15, 0.15]) {
      const rail = new THREE.Mesh(railGeo, MAT.tray_y);
      rail.scale.x = len; rail.position.copy(P(sp.xa + len / 2, sp.y + off, H));
      rail.castShadow = true;
      g.add(rail);
    }
    for (let x = sp.xa; x < sp.xb && k < rungs; x += 0.3) { m.compose(P(x, sp.y, H - 0.02), q, s); rung.setMatrixAt(k++, m); }
    // drops into each rack top front
    for (const r of sp.rs) {
      const c = new THREE.Mesh(new THREE.CylinderGeometry(0.03, 0.03, H - 2.24, 8), MAT.tray_y);
      c.position.copy(P(r.box[0] + r.box[3] / 2, sp.y, (H + 2.24) / 2));
      g.add(c);
    }
    const max = 40;
    const pulses = new THREE.InstancedMesh(pulseGeo, new THREE.MeshBasicMaterial({ color: '#9ff3ff', toneMapped: false }), max);
    pulses.count = 0;
    pulses.frustumCulled = false;
    g.add(pulses);
    S.pulses.push({ row: sp.row, xa: sp.xa, xb: sp.xb, y: sp.y, H, mesh: pulses, max, phase: Math.random() * 10, n: 0 });
  }
  rung.count = k;
  g.add(rung);
  // trunk along the network racks
  const ys = specs.map((sp) => sp.y);
  if (ys.length) {
    const t0 = Math.min(...ys) - 0.2, t1 = Math.max(...ys) + 0.2;
    for (const off of [-0.15, 0.15]) {
      const rail = new THREE.Mesh(new THREE.BoxGeometry(0.012, 0.06, t1 - t0), MAT.tray_y);
      rail.position.copy(P(supX0 + off, (t0 + t1) / 2, H + 0.12));
      g.add(rail);
    }
  }
}

// air: fan walls whose fans turn with the heat they remove; contained hot aisles tinted by their heat
function buildAir() {
  const g = layer('air');
  const walls = S.hallNode.children.filter((c) => c.kind === 'crah');
  const fanGeo = new THREE.CylinderGeometry(0.28, 0.28, 0.04, 24);
  const bladeGeo = new THREE.BoxGeometry(0.5, 0.01, 0.07);
  for (const n of walls) {
    const [x, y, z, w, d, h] = n.box;
    const box = new THREE.Mesh(new THREE.BoxGeometry(w, h, d), MAT.cdu);
    box.position.copy(P(x + w / 2, y + d / 2, h / 2)); box.castShadow = true;
    box.userData = { kind: 'fan', id: n.asset || n.id };
    S.pick.push(box);
    world.add(box);                      // the plant itself stays visible; only the fans' motion is the layer
    const fans = [];
    for (let i = 0; i < 2; i++) for (let j = 0; j < 3; j++) {
      const f = new THREE.Group();
      const ring = new THREE.Mesh(fanGeo, MAT.frame);
      ring.rotation.z = Math.PI / 2;
      f.add(ring);
      for (let b = 0; b < 3; b++) {
        const bl = new THREE.Mesh(bladeGeo, MAT.frameLight);
        bl.rotation.x = (b * Math.PI * 2) / 3;
        bl.rotation.z = Math.PI / 2;
        bl.position.x = -0.03;
        f.add(bl);
      }
      f.position.copy(P(x - 0.01, y + d * (0.25 + 0.5 * i), h * (0.25 + 0.25 * j)));
      g.add(f);
      fans.push(f);
    }
    S.fan.set(n.asset || n.id, { box, fans, speed: 0 });
  }
  // hot-aisle containment between paired rows' rear faces
  S.aisles = [];
  const rowList = [...S.rows.values()];
  for (let i = 0; i + 1 < rowList.length; i += 2) {
    const a = rowList[i], b = rowList[i + 1];
    const ya = a[0].front === 'S' ? a[0].box[1] : a[0].box[1] + a[0].box[4];
    const yb = b[0].front === 'S' ? b[0].box[1] : b[0].box[1] + b[0].box[4];
    if (Math.abs(yb - ya) > 2) continue;
    const xs = [...a, ...b].map((r) => r.box[0]);
    const xa = Math.min(...xs), xb = Math.max(...xs) + a[0].box[3];
    const mat = new THREE.MeshBasicMaterial({ color: '#e0482f', transparent: true, opacity: 0.18, depthWrite: false, side: THREE.DoubleSide });
    const box = new THREE.Mesh(new THREE.BoxGeometry(xb - xa, 2.2, Math.abs(yb - ya)), mat);
    box.position.copy(P((xa + xb) / 2, (ya + yb) / 2, 1.2));
    g.add(box);
    S.aisles.push({ mesh: box, rows: [a, b] });
  }
  // air particles: cold along the floor from the fan walls, warm back at ceiling height
  const n = 700;
  const pos = new Float32Array(n * 3), col = new Float32Array(n * 3);
  const geo = new THREE.BufferGeometry();
  geo.setAttribute('position', new THREE.BufferAttribute(pos, 3));
  geo.setAttribute('color', new THREE.BufferAttribute(col, 3));
  const pts = new THREE.Points(geo, new THREE.PointsMaterial({ size: 0.09, vertexColors: true, transparent: true, opacity: 0.8, depthWrite: false }));
  pts.frustumCulled = false;
  g.add(pts);
  const [hx, hy, , hw, hd] = S.shell;
  S.air = { pts, n, seed: Array.from({ length: n }, () => [Math.random(), Math.random(), Math.random()]), hx, hy, hw, hd, t: 0, speed: 0.3 };
}

function applyLayers() {
  for (const [k, on] of Object.entries(S.layers)) if (S.groups[k]) S.groups[k].visible = on;
}

// ── live update ───────────────────────────────────────────────────────────────────────────────────────────────
function wlColour(id) {
  if (!S.wlColour.has(id)) {
    const ids = (S.summary?.workloads || []).map((w) => w.id);
    const i = Math.max(0, ids.indexOf(id));
    S.wlColour.set(id, new THREE.Color(WL_COL[i % WL_COL.length]));
  }
  return S.wlColour.get(id);
}

function rackColour(l) {
  if (!l) return new THREE.Color('#888');
  if (l.phase === 'failed') return new THREE.Color('#d6402f');
  switch (S.colourBy) {
    case 'power': return ramp(l.load_pct / 100);
    case 'coolant': return coolCol(l.return_c);
    case 'network': return ramp(l.scaleout_gbps / (1000 * spec().scaleout_tbps || 1));
    default: {
      const base = wlColour(l.workload).clone();
      const lvl = PHASE_LVL[l.phase] ?? 0.3;
      return base.lerp(new THREE.Color('#2a3034'), 1 - lvl);
    }
  }
}

function update(f) {
  S.frame = f;
  S.summary = f.summary;
  const h = f.hall;
  if (!h || !S.inst) return;
  const live = new Map(h.racks.map((r) => [r.id, r]));
  const { comp, sw, sh, led } = S.inst;
  const nC = COMPUTE_U.length, nS = SWITCH_U.length, nL = nC + nS;
  const dim = new THREE.Color('#4b5359');
  for (const [i, r] of S.racks.entries()) {
    const l = live.get(r.id);
    r.live = l;
    if (!l) continue;
    const focused = !S.focusWl || S.focusWl === l.workload;
    const c = rackColour(l);
    const trayCol = focused ? new THREE.Color('#ffffff').lerp(c, 0.55) : dim;
    for (let k = 0; k < nC; k++) comp.setColorAt(i * nC + k, trayCol);
    for (let k = 0; k < nS; k++) sw.setColorAt(i * nS + k, focused ? new THREE.Color('#d9dee2') : dim);
    const shelfCol = S.layers.power ? new THREE.Color('#ffffff').lerp(ramp(l.load_pct / 100), 0.45) : new THREE.Color('#e3e6e8');
    for (let k = 0; k < SHELF_U.length; k++) sh.setColorAt(i * SHELF_U.length + k, focused ? shelfCol : dim);
    const ledC = focused ? c.clone().multiplyScalar(1.6) : dim;
    const nv = l.nvlink_tbps / (spec().nvlink_tbps || 1);
    for (let k = 0; k < nL; k++) {
      led.setColorAt(i * nL + k, k < nC ? ledC : (S.layers.network && nv > 0.01 && focused
        ? new THREE.Color('#5ff2ff').multiplyScalar(0.4 + 1.4 * nv) : new THREE.Color('#33404a')));
    }
    if (r.drops) {
      r.drops.rt.material.color.copy(coolCol(l.return_c));
      r.drops.rt.material.emissive.copy(coolCol(l.return_c)).multiplyScalar(0.35);
      r.drops.s.material.color.copy(coolCol(l.supply_c));
      r.drops.s.material.emissive.copy(coolCol(l.supply_c)).multiplyScalar(0.35);
    }
  }
  for (const m of [comp, sw, sh, led]) if (m.instanceColor) m.instanceColor.needsUpdate = true;
  // busways
  for (const b of h.busways) {
    const v = S.busway.get(b.id);
    if (!v) continue;
    const pct = b.load_pct ?? 0;
    v.band.material.color.copy(ramp(pct / 100)).multiplyScalar(1.3);
    v.glow.material.color.copy(ramp(pct / 100)).multiplyScalar(1.2);
    v.speed = 0.15 + (b.rating_a ? b.a / b.rating_a : 0) * 3.0;
    v.data = b;
    for (const t of v.taps) {
      const rl = live.get(t.rack);
      t.cord.material.color.copy(ramp((rl?.load_pct ?? 0) / 100));
    }
  }
  // coolant headers
  const cdus = new Map(h.cdus.map((c) => [c.id, c]));
  for (const [id, c] of S.cdu) {
    const l = cdus.get(id);
    if (!l) continue;
    c.data = l;
    c.panel.material.color.copy(ramp(l.load_pct / 100)).multiplyScalar(1.2);
  }
  for (const p of S.pipes || []) {
    const c = h.cdus.find((x) => x.rows.join('') === p.group);
    if (!c) continue;
    const temp = p.kind === 'supply' ? c.supply_c : c.return_c;
    p.mesh.material.color.copy(coolCol(temp));
    p.mesh.material.emissive.copy(coolCol(temp)).multiplyScalar(0.35);
    p.speed = 0.6 + c.flow_lpm / 1500;     // m/s on screen, scaled with flow
  }
  // network pulses: count by the row's scale-out traffic
  const byRow = {};
  for (const r of h.racks) byRow[r.row] = (byRow[r.row] || 0) + r.scaleout_gbps;
  for (const p of S.pulses) {
    const rowMax = (S.rows.get(p.row)?.length || 8) * 1000 * (spec().scaleout_tbps || 1);
    p.n = Math.round(p.max * clamp((byRow[p.row] || 0) / rowMax, 0, 1));
    if ((byRow[p.row] || 0) > 0 && p.n < 2) p.n = 2;
  }
  // fans and hot aisles
  const fw = new Map(h.fan_walls.map((x) => [x.id, x]));
  const fwMax = Math.max(1, ...h.fan_walls.map((x) => x.kw));
  for (const [id, v] of S.fan) {
    const l = fw.get(id);
    v.data = l;
    v.speed = l ? 2 + 14 * (l.kw / Math.max(fwMax, 300)) : 0;
  }
  for (const a of S.aisles || []) {
    const ids = new Set(a.rows.flat().map((r) => r.id));
    const air = h.racks.filter((r) => ids.has(r.id)).reduce((s, r) => s + r.air_kw, 0);
    const max = ids.size * spec().max_kw * (1 - spec().liquid_share);
    a.mesh.material.color.copy(ramp(air / max));
    a.mesh.material.opacity = 0.1 + 0.22 * clamp(air / max, 0, 1);
  }
  if (S.air) S.air.speed = 0.4 + 1.6 * clamp(h.totals.air_kw / (h.racks.length * spec().max_kw * (1 - spec().liquid_share) + h.totals.support_kw), 0, 1);
  S.hist.push([f.summary.t, h.totals.dc_kw, h.totals.liquid_kw, h.totals.scaleout_tbps,
    h.cdus.length ? h.cdus.reduce((s, c) => s + c.return_c, 0) / h.cdus.length : null]);
  if (S.hist.length > 900) S.hist.shift();
  if (f.rack && S.selected?.type === 'rack') S.rackDetail = f.rack;
  if (S.opened) updateOpened();
  renderPanel();
  renderLegend();
}

// ── an opened rack: trays slide out, compute trays show their boards ──────────────────────────────────────────
function openRack(id) {
  closeRack();
  const i = S.rackIdx.get(id);
  if (i == null) return;
  const r = S.racks[i];
  const g = new THREE.Group();
  const [x, y, , w] = r.box;
  const sgn = r.sgn;
  const trays = [];
  const hideM = new THREE.Matrix4().makeScale(0, 0, 0);
  const saved = [];
  const { comp, sw, sh } = S.inst;
  const save = (mesh, k) => { const m = new THREE.Matrix4(); mesh.getMatrixAt(k, m); saved.push([mesh, k, m]); mesh.setMatrixAt(k, hideM); };
  COMPUTE_U.forEach((u, k) => save(comp, i * COMPUTE_U.length + k));
  SWITCH_U.forEach((u, k) => save(sw, i * SWITCH_U.length + k));
  for (const m of [comp, sw]) m.instanceMatrix.needsUpdate = true;
  const fy = r.frontY - sgn * 0.012;
  const mk = (u, kind, idx) => {
    const t = new THREE.Group();
    const depth = 0.88, th = U * 0.92;
    const pan = new THREE.Mesh(new THREE.BoxGeometry(w - 0.06, th * 0.25, depth), MAT.frameLight);
    pan.position.y = -th * 0.38;
    const face = new THREE.Mesh(new THREE.BoxGeometry(w - 0.06, th, 0.02), new THREE.MeshStandardMaterial({ map: TEX.grille, color: '#e6eaec', metalness: 0.4, roughness: 0.4 }));
    face.position.z = sgn * depth / 2;
    t.add(pan, face);
    if (kind === 'compute') {
      const pcb = new THREE.Mesh(new THREE.BoxGeometry(w - 0.1, 0.004, depth - 0.12), MAT.pcb);
      pcb.position.y = -th * 0.22;
      t.add(pcb);
      const gpus = [];
      // a compute tray: its GPUs and CPUs (counts from the hall spec), each under a cold plate (layout illustrative)
      const nG = spec().gpus_per_tray || 0, nCpu = spec().cpus_per_tray || 0, cols = 2, gRows = Math.ceil(nG / cols);
      for (let gI = 0; gI < nG; gI++) {
        const pkg = new THREE.Group();
        const die = new THREE.Mesh(new THREE.BoxGeometry(0.1, 0.006, 0.1), MAT.chip);
        const plate = new THREE.Mesh(new THREE.BoxGeometry(0.085, 0.012, 0.085), MAT.copper);
        plate.position.y = 0.009;
        const glow = new THREE.Mesh(new THREE.PlaneGeometry(0.11, 0.11), new THREE.MeshBasicMaterial({ color: '#36b37e', toneMapped: false, transparent: true, opacity: 0.9 }));
        glow.rotation.x = -Math.PI / 2; glow.position.y = 0.0035;
        pkg.add(glow, die, plate);
        pkg.position.set((gI % 2 ? 0.12 : -0.12), -th * 0.22 + 0.006, sgn * (0.06 + Math.floor(gI / cols) * 0.32 / Math.max(gRows, 2)) - sgn * 0.05);
        t.add(pkg);
        gpus.push(glow);
      }
      for (let c = 0; c < nCpu; c++) {
        const cpu = new THREE.Mesh(new THREE.BoxGeometry(0.07, 0.014, 0.07), MAT.copper);
        cpu.position.set(nCpu === 1 ? 0 : -0.12 + 0.24 * c / (nCpu - 1), -th * 0.22 + 0.01, -sgn * 0.24);
        t.add(cpu);
      }
      const hoseS = new THREE.Mesh(new THREE.CylinderGeometry(0.006, 0.006, depth - 0.2, 6), new THREE.MeshStandardMaterial({ color: '#3d7bd9' }));
      hoseS.rotation.x = Math.PI / 2; hoseS.position.set(-0.03, -th * 0.1, 0);
      const hoseR = new THREE.Mesh(new THREE.CylinderGeometry(0.006, 0.006, depth - 0.2, 6), new THREE.MeshStandardMaterial({ color: '#e0482f' }));
      hoseR.rotation.x = Math.PI / 2; hoseR.position.set(0.03, -th * 0.1, 0);
      t.add(hoseS, hoseR);
      t.userData.gpus = gpus;
      t.userData.hoseR = hoseR;
    } else {
      const asic = new THREE.Mesh(new THREE.BoxGeometry(0.12, 0.012, 0.12), MAT.copper);
      asic.position.y = -th * 0.2;
      const glow = new THREE.Mesh(new THREE.PlaneGeometry(0.4, 0.5), new THREE.MeshBasicMaterial({ color: '#5ff2ff', toneMapped: false, transparent: true, opacity: 0.3 }));
      glow.rotation.x = -Math.PI / 2; glow.position.y = -th * 0.25;
      t.add(asic, glow);
      t.userData.nv = glow;
    }
    const base = P(x + w / 2, fy - sgn * depth / 2, PLINTH + (u - 1) * U + U / 2);
    t.position.copy(base);
    t.userData.base = base.clone();
    t.userData.kind = kind;
    t.userData.idx = idx;
    t.userData.out = 0;
    const order = kind === 'compute' ? idx : 18 + idx;
    t.userData.delay = order * 0.04;
    t.userData.target = kind === 'compute' ? 0.42 + 0.06 * (idx % 3) : 0.18;
    g.add(t);
    trays.push(t);
  };
  COMPUTE_U.forEach((u, k) => mk(u, 'compute', k));
  SWITCH_U.forEach((u, k) => mk(u, 'switch', k));
  world.add(g);
  S.opened = { id, group: g, trays, saved, t0: VT.t, sgn, rack: r };
  $('#explode').setAttribute('aria-pressed', 'true');
  updateOpened();
}

function closeRack() {
  if (!S.opened) return;
  for (const [mesh, k, m] of S.opened.saved) mesh.setMatrixAt(k, m);
  for (const m of [S.inst.comp, S.inst.sw]) m.instanceMatrix.needsUpdate = true;
  world.remove(S.opened.group);
  S.opened = null;
  $('#explode').setAttribute('aria-pressed', 'false');
}

function updateOpened() {
  const d = S.rackDetail;
  if (!S.opened || !d || d.id !== S.opened.id) return;
  const gpus = d.gpus || [];
  for (const t of S.opened.trays) {
    if (t.userData.kind === 'compute') {
      const mine = gpus.filter((x) => x.tray === t.userData.idx + 1);
      t.userData.gpus.forEach((gl, k) => {
        const gp = mine[k];
        gl.material.color.copy(gp?.state === 'failed' ? new THREE.Color('#d6402f') : ramp((gp?.load_pct ?? 0) / 100)).multiplyScalar(1.3);
      });
      const l = S.opened.rack.live;
      if (l) t.userData.hoseR.material.color.copy(coolCol(l.return_c));
    } else if (t.userData.nv) {
      const l = S.opened.rack.live;
      t.userData.nv.material.opacity = 0.15 + 0.7 * clamp((l?.nvlink_tbps || 0) / (spec().nvlink_tbps || 1), 0, 1);
    }
  }
}

// ── camera ────────────────────────────────────────────────────────────────────────────────────────────────────
let fly = null;
function flyTo(pos, target, dur = 1.6) {
  // a flight that starts or ends below the overhead services rises over them on the way
  const low = Math.min(camera.position.y, pos.y) < 3.6;
  const lift = low ? clamp(camera.position.distanceTo(pos) * 0.35, 0, 6) : 0;
  fly = { p0: camera.position.clone(), t0: controls.target.clone(), p1: pos, t1: target, s: VT.t, d: dur, lift };
}
function views() {
  const [hx, hy, , hw, hd] = S.shell;
  const racks = S.racks;
  const xs = racks.map((r) => r.box[0]), ys = racks.map((r) => r.box[1]);
  const rx = (Math.min(...xs) + Math.max(...xs)) / 2 + 0.3, ry = (Math.min(...ys) + Math.max(...ys)) / 2 + 0.6;
  const firstRow = [...S.rows.values()][0];
  const fr = firstRow[0];
  const cdu = [...S.cdu.values()][0];
  return {
    overview: [P(hx - 3, hy + hd + 5, 13), P(hx + hw * 0.45, hy + hd * 0.5, 0)],
    row: [P(Math.min(...xs) - 1.8, fr.front === 'S' ? fr.box[1] + fr.box[4] + 1.0 : fr.box[1] - 1.0, 1.75),
      P(Math.max(...xs) + 0.6, fr.front === 'S' ? fr.box[1] + fr.box[4] : fr.box[1], 1.2)],
    overhead: [P(rx - 6, ry + 7, 7.5), P(rx, ry, 2.6)],
    plant: cdu ? [P(cdu.box[0] - 3, cdu.box[1] - 8, 6.5), P(cdu.box[0] + 7, cdu.box[1] + 0.8, 1.6)] : null,
  };
}
function rackView(r) {
  const fx = r.box[0] + r.box[3] / 2;
  const fy = r.frontY;
  return [P(fx - 2.4, fy + r.sgn * 0.95, 1.85), P(fx + 0.2, fy, 1.15)];      // in the cold aisle, looking along it
}

// ── picking ───────────────────────────────────────────────────────────────────────────────────────────────────
const ray = new THREE.Raycaster(), mouse = new THREE.Vector2();
function pickAt(ev) {
  const r = renderer.domElement.getBoundingClientRect();
  mouse.set(((ev.clientX - r.left) / r.width) * 2 - 1, -((ev.clientY - r.top) / r.height) * 2 + 1);
  ray.setFromCamera(mouse, camera);
  const vis = S.pick.filter((o) => { let p = o; while (p) { if (!p.visible) return false; p = p.parent; } return true; });
  const hit = ray.intersectObjects(vis, false)[0];
  if (!hit) return null;
  if (hit.object === S.inst?.bodies) return { type: 'rack', id: S.racks[hit.instanceId].id };
  const u = hit.object.userData;
  return u.kind ? { type: u.kind, id: u.id } : null;
}
function tipFor(p) {
  const h = S.frame?.hall;
  if (!p || !h) return '';
  if (p.type === 'rack') {
    const l = S.racks[S.rackIdx.get(p.id)]?.live;
    return l ? `${p.id} · ${l.workload} ${l.phase} · ${kw(l.dc_kw)} · return ${fix(l.return_c, 1)} °C · ${fix(l.scaleout_gbps / 1000, 1)} Tb/s` : p.id;
  }
  if (p.type === 'busway') {
    const b = h.busways.find((x) => x.id === p.id);
    return b ? `${p.id} · ${kw(b.kw)} · ${fix(b.a)} A · ${fix(b.load_pct, 0)} % of ${fix(b.rating_a)} A` : p.id;
  }
  if (p.type === 'cdu') {
    const c = h.cdus.find((x) => x.id === p.id);
    return c ? `${p.id} · ${kw(c.kw)} heat · ${fix(c.supply_c, 0)}→${fix(c.return_c, 1)} °C · ${fix(c.flow_lpm)} L/min` : p.id;
  }
  if (p.type === 'fan') {
    const c = h.fan_walls.find((x) => x.id === p.id);
    return c ? `${p.id} · ${kw(c.kw)} heat to air` : p.id;
  }
  return p.id;
}
let down = null;
renderer.domElement.addEventListener('pointerdown', (e) => { down = [e.clientX, e.clientY]; });
renderer.domElement.addEventListener('pointermove', (e) => {
  const p = pickAt(e);
  const tip = $('#tip');
  if (p) {
    tip.textContent = tipFor(p);
    const r = stage.getBoundingClientRect();
    tip.style.left = `${e.clientX - r.left + 14}px`; tip.style.top = `${e.clientY - r.top + 10}px`;
    tip.style.display = 'block';
    renderer.domElement.style.cursor = 'pointer';
  } else { tip.style.display = 'none'; renderer.domElement.style.cursor = ''; }
});
renderer.domElement.addEventListener('pointerup', (e) => {
  if (!down || Math.hypot(e.clientX - down[0], e.clientY - down[1]) > 5) return;
  const p = pickAt(e);
  if (p) select(p);
});

function select(p, flyCam = true) {
  S.selected = p;
  S.rackDetail = null;
  if (S.opened && S.opened.id !== p.id) closeRack();
  if (p.type === 'rack') {
    const r = S.racks[S.rackIdx.get(p.id)];
    if (flyCam && r) { const [a, b] = rackView(r); flyTo(a, b); }
  }
  connect();
  renderPanel();
}

// ── panel ─────────────────────────────────────────────────────────────────────────────────────────────────────
async function cmd(body) {
  await fetch(`${API}/command`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
}
function hallOfPod(pod) { return `H${pod}`; }
function spark() {
  const c = document.createElement('canvas');
  c.className = 'spark'; c.width = 640; c.height = 120;
  const g = c.getContext('2d');
  const hs = S.hist;
  if (hs.length > 2) {
    const series = [[1, '#36b37e', 'IT power'], [2, '#e0482f', 'heat to liquid']];
    const max = Math.max(1, ...hs.map((r) => r[1]));
    for (const [k, col] of series) {
      g.strokeStyle = col; g.lineWidth = 3; g.beginPath();
      hs.forEach((r, i) => { const x = (i / (hs.length - 1)) * c.width, y = c.height - 8 - (r[k] / max) * (c.height - 44); i ? g.lineTo(x, y) : g.moveTo(x, y); });
      g.stroke();
    }
    g.fillStyle = '#5d6469'; g.font = '18px JetBrains Mono, monospace';
    g.fillText(`${kw(hs[hs.length - 1][1])} IT power (green), ${kw(hs[hs.length - 1][2])} heat to liquid (red)`, 10, 26);
  }
  return c;
}
function renderPanel() {
  const panel = $('#panel');
  const act = document.activeElement;
  if (act && panel.contains(act) && act.tagName === 'SELECT') return;     // don't close a menu the user has open
  const h = S.frame?.hall, sm = S.summary;
  if (!h || !sm) return;
  const t = h.totals;
  const wls = sm.workloads || [];
  const sel = S.selected;
  let selHtml = '';
  if (sel?.type === 'rack') {
    const l = S.racks[S.rackIdx.get(sel.id)]?.live || {};
    const d = S.rackDetail;
    const gp = d?.gpus || [];
    selHtml = `<h2>Rack ${esc(sel.id)}</h2>
      <table class="t">
        <tr><td>Job</td><td>${esc(l.workload)} · ${esc(l.phase)}</td></tr>
        <tr><td>Power, DC / AC</td><td>${kw(l.dc_kw)} / ${kw(l.ac_kw)}</td></tr>
        <tr><td>Of rack maximum</td><td>${fix(l.load_pct, 0)} %</td></tr>
        <tr><td>Heat to liquid / air <span class="est">est.</span></td><td>${kw(l.liquid_kw)} / ${kw(l.air_kw)}</td></tr>
        <tr><td>Coolant <span class="est">est.</span></td><td>${fix(l.supply_c, 0)} → ${fix(l.return_c, 1)} °C · ${fix(l.flow_lpm)} L/min</td></tr>
        <tr><td>NVLink <span class="est">est.</span></td><td>${fix(l.nvlink_tbps, 1)} TB/s</td></tr>
        <tr><td>Scale-out <span class="est">est.</span></td><td>${fix(l.scaleout_gbps / 1000, 1)} Tb/s</td></tr>
        ${d ? `<tr><td>Rack busbar</td><td>${fix(d.busbar_v, 1)} V · ${fix(d.busbar_a)} A</td></tr>` : ''}
      </table>
      ${gp.length ? `<div class="note">${fix(gp.length)} GPUs, % of ${fix(spec().gpu_board_kw, 1)} kW board power</div><div class="gpus">${gp.map((g) => `<i title="${esc(g.id)} ${fix(g.load_pct)} %" style="background:${g.state === 'failed' ? '#d6402f' : `#${ramp(g.load_pct / 100).getHexString()}`}"></i>`).join('')}</div>` : ''}
      <div class="ctl"><button id="b-open">${S.opened ? 'Close rack' : 'Open rack'}</button><button id="b-failhere">Fail a GPU here</button><button id="b-clear">Back to hall</button></div>`;
  } else if (sel) {
    const pick = sel.type === 'busway' ? h.busways.find((x) => x.id === sel.id) : sel.type === 'cdu' ? h.cdus.find((x) => x.id === sel.id)
      : h.fan_walls.find((x) => x.id === sel.id);
    selHtml = `<h2>${esc(sel.id)}</h2><table class="t">${Object.entries(pick || {}).filter(([k]) => k !== 'id')
      .map(([k, v]) => `<tr><td>${esc(k.replace(/_/g, ' '))}</td><td>${esc(Array.isArray(v) ? v.join(', ') : typeof v === 'number' ? fix(v, 1) : v)}</td></tr>`).join('')}</table>
      <div class="ctl"><button id="b-clear">Back to hall</button></div>`;
  }
  const scen = (sm.scenarios || []).map((s) => `<option value="${esc(s.id)}" ${s.id === sm.scenario ? 'selected' : ''}>${esc(s.label)}</option>`).join('');
  panel.innerHTML = `
    <h2>Hall ${esc(h.hall)} now</h2>
    <div class="kpis">
      <div class="kpi"><b>${kw(t.dc_kw)}</b><span>GPU racks, DC</span></div>
      <div class="kpi"><b>${kw(t.liquid_kw)}</b><span>heat to liquid <span class="est">est.</span></span></div>
      <div class="kpi"><b>${fix(t.nvlink_tbps / 1000, 2)} PB/s</b><span>NVLink in racks <span class="est">est.</span></span></div>
      <div class="kpi"><b>${fix(t.scaleout_tbps, 1)} Tb/s</b><span>scale-out <span class="est">est.</span></span></div>
    </div>
    <div id="spark"></div>
    ${selHtml}
    <h2>What's running on the site</h2>
    <div class="halls">${[1, 2, 3, 4].map((n) => {
      const w = wls.find((x) => (x.pods || []).includes(n));
      return `<button data-hall="H${n}" aria-pressed="${S.hall === `H${n}`}" style="--c:${w ? `#${wlColour(w.id).getHexString()}` : '#ccc'}">H${n}<br>${esc(w ? w.id : '–')}</button>`;
    }).join('')}</div>
    <div style="margin-top:8px">${wls.map((w) => `
      <div class="job" data-wl="${esc(w.id)}" aria-pressed="${S.focusWl === w.id}" style="--c:#${wlColour(w.id).getHexString()}">
        <div class="top"><span class="name">${esc(w.label || w.id)}</span><span class="ph">${esc(w.phase || w.state)}</span></div>
        <div class="meta">${esc(w.id)} · ${esc(w.type)} · halls ${(w.pods || []).map(hallOfPod).join(', ')} · ${fix(w.racks)} racks · ${fix(w.gpus)} GPUs · ${kw(w.dc_kw)}${w.iteration ? ` · iteration ${fix(w.iteration)}` : ''}</div>
        <div class="bar"><i style="width:${clamp(100 * w.dc_kw / (w.racks * (spec().max_kw || 1)), 0, 100)}%"></i></div>
        <div class="ctl">${w.type === 'training'
          ? `<button data-c="start">Start</button><button data-c="checkpoint">Checkpoint</button><button data-c="fail">Fail a GPU</button><button data-c="stop">Stop</button>`
          : w.type === 'inference' ? `<button data-c="serve-on">Serve</button><button data-c="surge">Surge +50 %</button><button data-c="serve-off">Drain</button>` : ''}</div>
      </div>`).join('')}</div>
    <div class="ctl"><select id="scen">${scen}</select><button id="b-scen">Load scenario</button></div>
    <h2>How the numbers are made</h2>
    <p class="note">${Object.entries(h.basis).map(([k, v]) => `<b>${esc(k)}</b>: ${esc(v)}`).join('<br>')}</p>
    <p class="note"><a class="lnk" href="live.html">Live site</a> · <a class="lnk" href="3d.html">Site in 3D</a></p>`;
  $('#spark').append(spark());
  panel.querySelectorAll('.halls button').forEach((b) => b.onclick = () => switchHall(b.dataset.hall));
  panel.querySelectorAll('.job').forEach((el) => {
    el.onclick = (e) => {
      if (e.target.closest('button')) return;
      S.focusWl = S.focusWl === el.dataset.wl ? null : el.dataset.wl;
      if (S.frame) update(S.frame);
    };
    el.querySelectorAll('button[data-c]').forEach((b) => b.onclick = () => {
      const c = b.dataset.c, workload = el.dataset.wl;
      if (c === 'serve-on') return cmd({ cmd: 'serve', workload, on: true });
      if (c === 'serve-off') return cmd({ cmd: 'serve', workload, on: false });
      if (c === 'surge') return cmd({ cmd: 'surge', workload, pct: 50, duration_s: 60 });
      return cmd({ cmd: c, workload });
    });
  });
  const bs = $('#b-scen');
  if (bs) bs.onclick = () => cmd({ cmd: 'scenario', name: $('#scen').value });
  const bo = $('#b-open');
  if (bo) bo.onclick = () => (S.opened ? closeRack() : openRack(sel.id));
  const bf = $('#b-failhere');
  if (bf) bf.onclick = () => cmd({ cmd: 'fail', rack: sel.id, workload: S.racks[S.rackIdx.get(sel.id)]?.live?.workload });
  const bc = $('#b-clear');
  if (bc) bc.onclick = () => { closeRack(); S.selected = null; connect(); setView('overview'); renderPanel(); };
}

function renderLegend() {
  const el = $('#legend');
  const k = S.colourBy;
  const rampCss = 'linear-gradient(90deg,#3d7bd9,#e3c14d 55%,#e0482f)';
  let body = '';
  if (k === 'jobs') {
    body = `<div>Racks: job colour, brighter = busier phase</div><div class="keys">${(S.summary?.workloads || []).map((w) => `<span><i style="background:#${wlColour(w.id).getHexString()}"></i>${esc(w.id)}</span>`).join('')}<span><i style="background:#d6402f"></i>failed</span></div>`;
  } else if (k === 'power') body = `<div>Racks: % of rack maximum (${fix(spec().max_kw, 0)} kW)</div><div class="ramp" style="background:${rampCss}"></div><div class="row"><span>0</span><span>55</span><span>100</span></div>`;
  else if (k === 'coolant') body = `<div>Racks: coolant return, °C (estimate)</div><div class="ramp" style="background:${rampCss}"></div><div class="row"><span>${COOL_MIN}</span><span>${(COOL_MIN + COOL_MAX) / 2}</span><span>${COOL_MAX}</span></div>`;
  else body = `<div>Racks: scale-out traffic, % of ${fix(spec().scaleout_tbps, 1)} Tb/s</div><div class="ramp" style="background:${rampCss}"></div><div class="row"><span>0</span><span>55</span><span>100</span></div>`;
  el.innerHTML = `${body}<div class="note" style="color:#9fb0b9;margin-top:6px">Busways: % of rating · Pipes: °C · Cyan: NVLink and network traffic</div>`;
}

// ── stream ────────────────────────────────────────────────────────────────────────────────────────────────────
async function poll() {
  const rack = S.selected?.type === 'rack' ? `&rack=${encodeURIComponent(S.selected.id)}` : '';
  const [hall, summary, rk] = await Promise.all([fetch(`${API}/hall/${S.hall}`).then((r) => r.json()),
    fetch(`${API}/summary`).then((r) => r.json()),
    rack ? fetch(`${API}/rack/${encodeURIComponent(S.selected.id)}`).then((r) => r.json()) : null]);
  update({ hall, summary, rack: rk });
}
window.hallCapture = {
  frame: (dt = 1 / 30, draw = true) => { tick(dt, draw); return VT.t; },
  poll,
  ready: () => !!S.inst,
  tourDone: () => !S.tour,
};

function connect() {
  if (CAPTURE) return;
  if (S.es) S.es.close();
  const rack = S.selected?.type === 'rack' ? `&rack=${encodeURIComponent(S.selected.id)}` : '';
  S.es = new EventSource(`${API}/stream?hz=2&hall=${encodeURIComponent(S.hall)}${rack}`);
  S.es.onmessage = (e) => update(JSON.parse(e.data));
  S.es.onerror = () => { $('#msg').textContent = 'Lost the live site; retrying…'; };
}

async function switchHall(h) {
  if (h === S.hall && S.inst) return;
  closeRack();
  S.hall = h;
  S.selected = null;
  S.hist = [];
  const u = new URL(location.href); u.searchParams.set('hall', h); history.replaceState(null, '', u);
  S.hallNode = findHall(S.model.root);
  if (!S.hallNode) { $('#msg').textContent = `No hall ${h} in the model`; return; }
  const [hall, summary] = await Promise.all([fetch(`${API}/hall/${h}`).then((r) => r.json()), fetch(`${API}/summary`).then((r) => r.json())]);
  S.frame = { hall, summary };
  S.summary = S.frame.summary;
  useSpec(hall.spec);
  $('#subtitle').textContent = `${hall.racks.length} ${hall.spec?.name || 'GPU'} racks with the live load on them: what each rack runs, the power it draws, where its heat goes and the traffic it sends.`;
  build();
  renderHallPick();
  setView('overview', false);
  update(S.frame);
  connect();
}

function renderHallPick() {
  const halls = [];
  const walk = (n) => { for (const c of n.children || []) { if (c.kind === 'rack') { const h = c.id.split('-')[0]; if (!halls.includes(h)) halls.push(h); } walk(c); } };
  walk(S.model.root);
  $('#hallpick').innerHTML = halls.sort().map((h) => `<button class="chip" data-h="${h}" aria-pressed="${h === S.hall}">${h}</button>`).join('');
  $('#hallpick').querySelectorAll('button').forEach((b) => b.onclick = () => switchHall(b.dataset.h));
  $('#title').textContent = `AI hall ${S.hall}, live`;
}

function setView(name, animate = true) {
  const v = views()[name];
  if (!v) return;
  if (animate) flyTo(v[0], v[1]);
  else { camera.position.copy(v[0]); controls.target.copy(v[1]); }
  document.querySelectorAll('#toolbar [data-view]').forEach((b) => b.setAttribute('aria-pressed', String(b.dataset.view === name)));
}

// ── tour ──────────────────────────────────────────────────────────────────────────────────────────────────────
function tourSteps() {
  const h = () => S.frame?.hall || { totals: {}, racks: [] };
  const first = () => S.racks[Math.floor(S.racks.length / 2) - 4] || S.racks[0];
  return [
    { view: 'overview', layers: { jobs: true, power: false, coolant: false, network: false, air: false }, colour: 'jobs', dur: 7,
      text: () => `<b>Hall ${S.hall}</b>: ${S.racks.length} ${esc(spec().name)} racks, ${fix(S.racks.length * spec().gpus)} GPUs, drawing ${kw(h().totals.dc_kw)} right now.` },
    { view: 'row', colour: 'jobs', dur: 8,
      text: () => `Each rack shows the <b>job</b> it runs. ${esc(h().workloads?.[0]?.id || '')} is in its <b>${esc(h().racks[0]?.phase || '')}</b> phase: the trays light by how busy it is.` },
    { view: 'overhead', layers: { power: true }, colour: 'power', dur: 9,
      text: () => `<b>Power</b>: ${count(spec().busways_per_rack)} busways per row${busLetters()}, each from its own UPS line-up. Arrows move with the current; colour is % of the ${fix(spec().busway_rating_a, 0)} A rating.` },
    { view: 'plant', layers: { coolant: true }, colour: 'coolant', dur: 9,
      text: () => `<b>Coolant</b>: the CDUs send ${fix(h().cdus?.[0]?.supply_c, 0)} °C coolant to the racks. It comes back at ${fix(h().cdus?.[0]?.return_c, 1)} °C, carrying ${kw(h().totals.liquid_kw)} of heat (estimate).` },
    { view: 'overview', layers: { network: true }, colour: 'network', dur: 9,
      text: () => `<b>Network</b>: NVLink inside each rack, scale-out to the network racks: ${fix(h().totals.scaleout_tbps, 1)} Tb/s now. A training job's comm phase floods it.` },
    { view: 'overview', layers: { air: true }, colour: 'coolant', dur: 8,
      text: () => `<b>Air</b>: the rest of the heat, ${kw(h().totals.air_kw)}, goes to the contained hot aisles and the fan walls.` },
    { rack: true, colour: 'jobs', dur: 9,
      text: () => `Into one rack: <b>${esc(first().id)}</b>. Eighteen compute trays, nine NVLink switch trays, eight power shelves.` },
    { rack: true, open: true, dur: 10,
      text: () => `Opened: each compute tray's ${count(spec().gpus_per_tray)} GPUs coloured by their live load, under their cold plates.` },
    { view: 'overview', close: true, layers: { jobs: true, power: true, coolant: true, network: true, air: false }, colour: 'jobs', dur: 6,
      text: () => `Every number comes from the live simulation; coolant, heat and traffic are labelled estimates.` },
  ];
}
function runTour() {
  if (S.tour) { stopTour(); return; }
  const steps = tourSteps();
  S.tour = { i: -1, steps, next: 0 };
  $('#tour').setAttribute('aria-pressed', 'true');
  $('#caption').style.display = 'block';
  stepTour();
}
function stepTour() {
  if (!S.tour) return;
  S.tour.i++;
  const st = S.tour.steps[S.tour.i];
  if (!st) { stopTour(); return; }
  if (st.layers) { Object.assign(S.layers, st.layers); syncLayerInputs(); applyLayers(); }
  if (st.colour) { S.colourBy = st.colour; $('#colourby').value = st.colour; }
  if (st.close) { closeRack(); S.selected = null; S.rackDetail = null; }
  if (st.view) setView(st.view);
  if (st.rack) {
    const r = S.racks[Math.floor(S.racks.length / 2) - 4] || S.racks[0];
    if (S.selected?.id !== r.id) select({ type: 'rack', id: r.id });
    if (st.open) after(0.6, () => openRack(r.id));
  }
  $('#caption').innerHTML = st.text();
  if (S.frame) update(S.frame);
  S.tour.timer = after(st.dur, stepTour);
}
function stopTour() {
  if (S.tour?.timer) S.tour.timer.cancel = true;
  S.tour = null;
  $('#tour').setAttribute('aria-pressed', 'false');
  $('#caption').style.display = 'none';
}
window.hallState = S;
window.hallTour = { start: () => { if (!S.tour) runTour(); }, running: () => !!S.tour };

// ── controls ──────────────────────────────────────────────────────────────────────────────────────────────────
function syncLayerInputs() {
  document.querySelectorAll('#layers input[data-layer]').forEach((i) => { i.checked = !!S.layers[i.dataset.layer]; });
}
document.querySelectorAll('#layers input[data-layer]').forEach((i) => i.addEventListener('change', () => {
  S.layers[i.dataset.layer] = i.checked;
  applyLayers();
  if (S.frame) update(S.frame);
}));
$('#colourby').addEventListener('change', (e) => { S.colourBy = e.target.value; if (S.frame) update(S.frame); });
document.querySelectorAll('#toolbar [data-view]').forEach((b) => b.addEventListener('click', () => { stopTour(); setView(b.dataset.view); }));
$('#explode').addEventListener('click', () => {
  if (S.opened) return closeRack();
  let id = S.selected?.type === 'rack' ? S.selected.id : null;
  if (!id) { id = S.racks[0]?.id; select({ type: 'rack', id }); }
  after(0.4, () => openRack(id));
});
$('#tour').addEventListener('click', runTour);
$('#layers h2').addEventListener('click', () => $('#layers').classList.toggle('open'));

// ── animation ─────────────────────────────────────────────────────────────────────────────────────────────────
const clock = new THREE.Clock();
function loop() {
  requestAnimationFrame(loop);
  tick(Math.min(0.05, clock.getDelta()));
}
function tick(dt, draw = true) {
  VT.t += dt;
  const now = VT.t;
  const due = VT.timers.filter((x) => x.at <= now);
  VT.timers = VT.timers.filter((x) => x.at > now);
  for (const x of due) if (!x.cancel) x.fn();
  if (fly) {
    const k = clamp((now - fly.s) / fly.d, 0, 1), e = k < 0.5 ? 4 * k * k * k : 1 - (-2 * k + 2) ** 3 / 2;
    camera.position.lerpVectors(fly.p0, fly.p1, e);
    camera.position.y += fly.lift * Math.sin(Math.PI * e);
    controls.target.lerpVectors(fly.t0, fly.t1, e);
    if (k >= 1) fly = null;
  }
  controls.update();
  for (const v of S.busway.values()) if (v.glow.material.map) v.glow.material.map.offset.x -= (v.speed || 0) * dt / 0.9;
  for (const p of S.pipes || []) {
    const m = p.flow.material.map;
    if (m) m.offset.x -= p.dir * (p.speed || 1) * dt / 0.7;      // one arrow per 0.7 m
  }
  // network pulses travel out to the network racks and back
  const mm = new THREE.Matrix4();
  for (const p of S.pulses) {
    p.mesh.count = p.n;
    const len = p.xb - p.xa;
    for (let i = 0; i < p.n; i++) {
      const out = i % 2 === 0;
      const f = ((now * 3.2 / len) + i / p.n + p.phase) % 1;
      const x = out ? p.xa + f * len : p.xb - f * len;
      mm.makeTranslation(...P(x, p.y + (out ? -0.07 : 0.07), p.H + 0.03).toArray());
      p.mesh.setMatrixAt(i, mm);
    }
    p.mesh.instanceMatrix.needsUpdate = true;
  }
  for (const v of S.fan.values()) for (const f of v.fans) f.rotation.x += (v.speed || 0) * dt;
  if (S.air && S.groups.air?.visible) {
    const a = S.air, pos = a.pts.geometry.attributes.position, col = a.pts.geometry.attributes.color;
    a.t += dt * a.speed;
    for (let i = 0; i < a.n; i++) {
      const [s0, s1, s2] = a.seed[i];
      const f = (s0 + a.t * (0.05 + 0.05 * s2)) % 1;
      const warm = s2 > 0.5;
      const x = warm ? a.hx + f * a.hw : a.hx + a.hw - f * a.hw;
      const z = warm ? 3.0 + s1 * 0.8 : 0.3 + s1 * 0.7;
      const y = a.hy + 1 + s1 * (a.hd - 2) + Math.sin((f + s0) * 12) * 0.2;
      const v = P(x, y, z);
      pos.setXYZ(i, v.x, v.y, v.z);
      const c = warm ? [0.95, 0.45, 0.3] : [0.35, 0.6, 0.95];
      col.setXYZ(i, ...c);
    }
    pos.needsUpdate = true; col.needsUpdate = true;
  }
  if (S.opened) {
    const t = now - S.opened.t0;
    for (const tr of S.opened.trays) {
      const k = clamp((t - tr.userData.delay) / 0.7, 0, 1), e = 1 - (1 - k) ** 3;
      tr.position.copy(tr.userData.base);
      tr.position.z += S.opened.sgn * tr.userData.target * e;
    }
  }
  if (draw) renderer.render(scene, camera);
}

// ── start ─────────────────────────────────────────────────────────────────────────────────────────────────────
async function start() {
  try {
    S.model = await (await fetch(`${API}/model3d`)).json();
    resize();
    await switchHall(S.hall);
    $('#msg').style.display = 'none';
    if (qs.get('tour') === '1') after(1.5, runTour);
    if (!CAPTURE) loop();
  } catch (e) {
    $('#msg').textContent = `Could not load the hall: ${e.message}`;
    console.error(e);
  }
}
start();
