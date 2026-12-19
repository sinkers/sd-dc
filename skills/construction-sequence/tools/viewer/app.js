// Construction sequence: the model as it stands on any date of the plan.
//
// Reads plan-<mode>.json (sequence.py), overlays.json (extract_overlays.py) and
// the model GLB (model-review), all beside this page. Choose the opening mode
// with ?mode=ground_up or #ground_up. FreeCAD is millimetres,
// z up; the GLB root carries scale 0.001 and a z-up to y-up turn, so overlays
// and zones go through the same mapping: (x, y, z) mm -> (x, z, -y) m.

import * as THREE from 'three';
import { OrbitControls } from 'three/addons/controls/OrbitControls.js';
import { GLTFLoader } from 'three/addons/loaders/GLTFLoader.js';

const $ = (id) => document.getElementById(id);
const MODES = { refit: 'Refit', ground_up: 'Ground-up' };
const LIFT_M = 14;                       // height a lifted item is lowered from
const CONTEXT_COLOUR = 0x9aa5b1;

const v3 = (p) => new THREE.Vector3(p[0] / 1000, p[2] / 1000, -p[1] / 1000);
const day = (iso) => Date.parse(iso + 'T00:00:00Z') / 864e5;
const isoOf = (d) => new Date(Math.floor(d) * 864e5).toISOString().slice(0, 10);
const fmt = (iso) => new Date(iso + 'T00:00:00Z').toLocaleDateString('en-AU',
  { day: 'numeric', month: 'short', year: 'numeric', timeZone: 'UTC' });

// ---------------------------------------------------------------- scene
const renderer = new THREE.WebGLRenderer({ antialias: true });
renderer.setPixelRatio(Math.min(devicePixelRatio, 2));
renderer.setSize(innerWidth, innerHeight);
$('scene').appendChild(renderer.domElement);
const scene = new THREE.Scene();
scene.background = new THREE.Color(0x0f1317);
const camera = new THREE.PerspectiveCamera(40, innerWidth / innerHeight, 0.5, 5000);
const controls = new OrbitControls(camera, renderer.domElement);
controls.enableDamping = true;
controls.maxPolarAngle = Math.PI * 0.49;
scene.add(new THREE.HemisphereLight(0xdfe8f2, 0x3a3328, 1.1));
const sun = new THREE.DirectionalLight(0xffffff, 1.6);
sun.position.set(-60, 120, 80);
scene.add(sun);
// Centre the scene in the open area: right of the side panel on a wide
// screen, above the timeline.
function fitView() {
  camera.aspect = innerWidth / innerHeight;
  const left = innerWidth > 900 ? 354 : 0;
  camera.setViewOffset(innerWidth, innerHeight, -left / 2, 55, innerWidth, innerHeight);
  camera.updateProjectionMatrix();
  renderer.setSize(innerWidth, innerHeight);
}
addEventListener('resize', fitView);
fitView();

// ---------------------------------------------------------------- state
let plan, overlays, model, t0, t1, current = 0, playing = false;
const parts = new Map();     // FreeCAD name -> {node, base, mats:[{m, colour}], box}
const lines = new Map();     // overlay name -> THREE.Group
const tasks = new Map();
const layerOf = new Map();
let zoneGroup;

async function json(url) {
  const r = await fetch(url);
  if (!r.ok) throw new Error(`${url}: ${r.status}`);
  return r.json();
}

const plans = {};           // mode -> compiled plan

async function main() {
  // Every plan the build wrote; a mode with no tasks has no file.
  for (const m of Object.keys(MODES)) {
    try { plans[m] = await json(`plan-${m}.json`); } catch {}
  }
  const modes = Object.keys(plans);
  if (!modes.length) throw new Error('no plan-*.json beside this page');
  const hash = location.hash.slice(1);
  const want = new URLSearchParams(location.search).get('mode') || hash;
  const first = modes.includes(want) ? want : modes[0];
  overlays = (await json('overlays.json').catch(() => ({ overlays: [] }))).overlays;
  for (const m of modes) {
    const b = document.createElement('button');
    b.textContent = MODES[m];
    b.dataset.mode = m;
    b.onclick = () => usePlan(m);
    $('modes').appendChild(b);
  }

  // The plan's GLBs (one, or a list: the main export and any exploded
  // components), or model.glb. The meshopt decoder is only attached when a
  // file needs it: it compiles WebAssembly, which some hosts refuse.
  const named = plans[first].model && plans[first].model.glb;
  const files = (Array.isArray(named) ? named : [named || 'model.glb'])
    .map((f) => f.split('/').pop());
  const loader = new GLTFLoader();
  model = new THREE.Group();
  for (const glb of files) {
    // A host that will not serve .glb gets the model as base64 text
    // (model.glb.txt), decoded here.
    const head = await fetch(glb).then(async (r) => {
      if (!r.ok) throw new Error(`${glb}: ${r.status}`);
      if (!glb.endsWith('.txt')) return r.arrayBuffer();
      const bin = atob((await r.text()).trim());
      const out = new Uint8Array(bin.length);
      for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
      return out.buffer;
    });
    if (new TextDecoder().decode(new Uint8Array(head, 0, Math.min(head.byteLength, 200000)))
      .includes('EXT_meshopt_compression')) {
      const { MeshoptDecoder } = await import('three/addons/libs/meshopt_decoder.module.js');
      loader.setMeshoptDecoder(MeshoptDecoder);
    }
    model.add((await loader.parseAsync(head, '')).scene);
  }
  scene.add(model);
  model.updateMatrixWorld(true);
  model.traverse((o) => {
    const name = o.userData && o.userData.name;
    if (!name || parts.has(name)) return;
    // a container (the GLB's root) is not a part; the parts under it are
    let container = false;
    o.traverse((c) => { if (c !== o && c.userData && c.userData.name) container = true; });
    if (container) return;
    const mats = [];
    o.traverse((m) => {
      if (!m.isMesh) return;
      m.material = m.material.clone();
      m.material.transparent = true;
      mats.push({ m: m.material, colour: m.material.color.clone() });
    });
    parts.set(name, { node: o, base: o.position.clone(), mats,
      box: new THREE.Box3().setFromObject(o), label: o.userData.label || name,
      path: o.userData.path || [] });
  });

  buildGround();
  frame();
  usePlan(first);
  $('loading').remove();
  animate();
}

// Switch the page to one mode's plan: the model stays, everything the plan
// decides (states, linework, cranes, zones, panels) is rebuilt.
function usePlan(mode) {
  plan = plans[mode];
  for (const b of $('modes').children) b.className = b.dataset.mode === mode ? 'on' : '';
  for (const g of lines.values()) scene.remove(g);
  if (crane.group) scene.remove(crane.group);
  for (const [name] of crane.items) {
    const p = parts.get(name);
    if (p) p.node.position.copy(p.base);
  }
  Object.assign(crane, { tasks: [], items: new Map(), group: null, tagText: null });
  if (zoneGroup) scene.remove(zoneGroup);
  lines.clear(); tasks.clear(); layerOf.clear();
  for (const l of plan.layers) layerOf.set(l.id, l);
  for (const t of plan.tasks) {
    t.s = day(t.start);
    t.f = day(t.finish) + 1;                       // exclusive
    tasks.set(t.id, t);
  }
  t0 = day(plan.start);
  t1 = day(plan.finish) + 1;
  $('site').textContent = plan.site;
  $('span').textContent = `${MODES[plan.mode]}: ${fmt(plan.start)} to ${fmt(plan.finish)}, ` +
    `${plan.working_days} working days`;
  $('slider').max = t1 - t0;
  $('slider').step = 0.05;
  buildOverlays();
  buildCranes();
  buildZones();
  buildNotes();
  buildDeliveries();
  buildLaying();
  $('bar').innerHTML = '';
  $('checks').innerHTML = '';
  buildPanels();
  playing = false;
  $('play').textContent = 'Play';
  setDate(Math.min(current, t1 - t0));
}

// ---------------------------------------------------------------- builders
function buildGround() {
  const box = new THREE.Box3().setFromObject(model);
  const size = box.getSize(new THREE.Vector3());
  const ground = new THREE.Mesh(
    new THREE.PlaneGeometry(size.x * 1.6, size.z * 2.2),
    new THREE.MeshLambertMaterial({ color: 0x3b3a33 }));
  ground.rotation.x = -Math.PI / 2;
  const c = box.getCenter(new THREE.Vector3());
  ground.position.set(c.x, -0.16, c.z);
  ground.material.transparent = true;
  scene.add(ground);
  lay.ground = ground;
}

// ---------------------------------------------------------------- laying
// Buried services go in piece by piece over their task: each piece in its
// open trench, the trench backfilled when the task ends, and the ground
// see-through while it happens.
const lay = { tasks: [], ground: null, group: null };

function buildLaying() {
  if (lay.group) scene.remove(lay.group);
  lay.group = new THREE.Group();
  scene.add(lay.group);
  const trenchMat = new THREE.MeshBasicMaterial({ color: 0x6b4a2b, transparent: true,
    opacity: 0.35, depthWrite: false });
  lay.tasks = plan.tasks.filter((t) => t.lay && t.lay.parts.length).map((t) => {
    const w = t.lay.trench_m;
    const how = t.lay.order === 'downstream_first' ? 'from the outfall upstream, ' : '';
    const msg = label(`${t.id} ${t.name}: laid ${how}piece by piece in open trench, backfilled behind`,
      new THREE.Vector3(), '#c08a52');
    msg.visible = false;
    lay.group.add(msg);
    const pieces = t.lay.parts.map((name) => {
      const p = parts.get(name);
      if (!p) return null;
      // the trench: the piece's plan widened by the working width, ground
      // level down to just below it
      const b = p.box;
      const size = [b.max.x - b.min.x + w, Math.max(-b.min.y + 0.15, 0.3), b.max.z - b.min.z + w];
      const trench = new THREE.Mesh(new THREE.BoxGeometry(...size), trenchMat);
      trench.position.set((b.min.x + b.max.x) / 2, -size[1] / 2 + 0.01, (b.min.z + b.max.z) / 2);
      trench.visible = false;
      lay.group.add(trench);
      return { name, part: p, trench };
    }).filter(Boolean);
    return { task: t, pieces, msg };
  });
}

function updateLaying(d) {
  let digging = false;
  for (const { task: t, pieces, msg } of lay.tasks) {
    const on = d >= t.s && d < t.f;
    msg.visible = on;
    const n = pieces.length;
    const k = on ? Math.floor((d - t.s) / (t.f - t.s) * n) : (d >= t.f ? n : 0);
    pieces.forEach((pc, i) => {
      pc.trench.visible = on && i <= k;
      if (on) pc.part.node.visible = i < k || (i === k && ((d - t.s) / (t.f - t.s) * n) % 1 > 0.5);
    });
    digging = digging || on;
  }
  if (lay.ground) {
    lay.ground.material.opacity = digging ? 0.35 : 1;
    lay.ground.material.depthWrite = !digging;
  }
}

function lineGroup(o, colour) {
  const g = new THREE.Group();
  const mat = new THREE.LineBasicMaterial({ color: colour });
  for (const pl of o.lines) {
    const pts = pl.map((p) => v3(p).add(new THREE.Vector3(0, 0.06, 0)));
    g.add(new THREE.Line(new THREE.BufferGeometry().setFromPoints(pts), mat));
  }
  g.userData = { label: o.label, path: o.path, overlay: o.name };
  return g;
}

function colourOfTask(id) {
  const t = tasks.get(id);
  return t ? new THREE.Color(layerOf.get(t.layer).colour) : new THREE.Color(CONTEXT_COLOUR);
}

function buildOverlays() {
  for (const o of overlays) {
    const st = plan.overlays[o.name];
    if (!st) continue;
    const id = (st.temp && st.temp[0]) || st.build;
    const g = lineGroup(o, id ? colourOfTask(id) : CONTEXT_COLOUR);
    g.userData.state = st;
    lines.set(o.name, g);
    scene.add(g);
  }
}

// ---------------------------------------------------------------- the crane
// One mobile crane for the plan's lifting tasks (those with `crane:`). It
// drives in along logistics.crane.route_in, travels along the lane between
// set-ups, puts out its outriggers at the set-up the model's lift plan draws,
// and makes each lift: a truck arrives on the lane, the load is hoisted off
// it, slewed round and lowered onto its place. Removals run the other way.
const crane = { tasks: [], items: new Map() };
const fcToWorld = (x, y, z = 0) => new THREE.Vector3(x / 1000, z / 1000, -y / 1000);

function clusters(names) {
  // Parts whose footprints overlap are one load (a unit and its sub-parts).
  const boxes = names.map((n) => ({ n, b: parts.get(n) && parts.get(n).box })).filter((x) => x.b);
  const groups = [];
  for (const it of boxes) {
    const g = groups.find((gr) => gr.some((o) => o.b.min.x < it.b.max.x && o.b.max.x > it.b.min.x
      && o.b.min.z < it.b.max.z && o.b.max.z > it.b.min.z));
    if (g) g.push(it); else groups.push([it]);
  }
  return groups.map((g) => {
    const box = new THREE.Box3();
    for (const it of g) box.union(it.b);
    return { names: g.map((it) => it.n), box, centre: box.getCenter(new THREE.Vector3()),
      height: box.max.y - box.min.y };
  }).sort((p, q) => p.centre.x - q.centre.x);
}

// A message about something in the scene. It is not drawn over the model:
// while it (and everything above it) is visible, the banner at the bottom
// shows its text.
function label(text, at, colour = '#e8c547') {
  const o = new THREE.Object3D();
  o.position.copy(at);
  o.userData.msg = { text, colour };
  return o;
}

let bannerText = null;
function updateBanner() {
  const seen = new Map();
  scene.traverseVisible((o) => {
    const m = o.userData && o.userData.msg;
    if (m && !seen.has(m.text)) seen.set(m.text, m.colour);
  });
  const key = [...seen.keys()].join('|');
  if (key === bannerText) return;
  bannerText = key;
  const el = $('banner');
  el.innerHTML = '';
  el.hidden = !seen.size;
  for (const [text, colour] of seen) {
    const s = document.createElement('span');
    s.className = 'msg';
    s.style.borderColor = colour;
    s.textContent = text;
    el.appendChild(s);
  }
  // the panels above make room for the bar as it grows
  document.documentElement.style.setProperty('--time-h', `${$('time').offsetHeight}px`);
}

function solidBox(size, colour) {
  return new THREE.Mesh(new THREE.BoxGeometry(...size),
    new THREE.MeshLambertMaterial({ color: colour }));
}

function buildCranes() {
  for (const t of plan.tasks) if (t.crane) crane.tasks.push(t);
  crane.tasks.sort((p, q) => p.s - q.s);
  if (!crane.tasks.length) return;
  const cfg = (plan.logistics && plan.logistics.crane) || {};
  crane.cfg = cfg;
  // Visits: crane tasks close together are one stay on site. The crane
  // drives in for each visit and out at its end, on the visit's mobilise and
  // demobilise tasks (crane: {role: ...}) where it has them, otherwise at the
  // start of its first lift and the end of its last.
  const idle = (cfg.max_idle_days || 5) * 7 / 5 + 1;          // working -> calendar
  crane.visits = [];
  for (const t of crane.tasks) {
    const v = crane.visits[crane.visits.length - 1];
    if (v && t.s - v.tasks[v.tasks.length - 1].f <= idle) v.tasks.push(t);
    else crane.visits.push({ tasks: [t] });
  }
  const [L, W] = cfg.carrier_m || [15.5, 2.75];
  const [SX, SY] = cfg.outriggers_m || [8, 7.6];
  crane.pivotH = cfg.pivot_height_m || 3.2;
  crane.laneZ = cfg.lane_y != null ? -cfg.lane_y / 1000 : null;
  crane.route = (cfg.route_in || []).map((p) => fcToWorld(p[0], p[1]));
  crane.truckOff = cfg.truck_offset_m || 16;
  const yellow = 0xe8c547;

  // Set-up of each lifting task: the centre of its outrigger linework.
  for (const t of crane.tasks) {
    if (t.crane.role) { t.loads = []; continue; }
    // The set-up the compiler checked (crane.py), so the view shows what passed.
    t.setupAt = t.setup ? fcToWorld(t.setup.at[0], t.setup.at[1]) : null;
    const lifted = [], removed = [];
    for (const [name, st] of Object.entries(plan.parts)) {
      if (st.build === t.id) lifted.push(name);
      if (st.remove === t.id) removed.push(name);
    }
    t.loads = [...clusters(lifted).map((c) => ({ ...c, out: false })),
               ...clusters(removed).map((c) => ({ ...c, out: true }))];
    for (const ld of t.loads) for (const n of ld.names) crane.items.set(n, t.id);
  }

  // Carrier with cab, turret, boom, hook line, outriggers, delivery truck.
  const g = new THREE.Group();
  const carrier = new THREE.Group();
  const body = solidBox([L, 1.5, W], yellow); body.position.y = 1.35; carrier.add(body);
  const cab = solidBox([2.2, 1.6, W], 0xd9b43c); cab.position.set(L / 2 - 1.1, 2.9, 0); carrier.add(cab);
  for (let i = 0; i < 5; i++) for (const side of [-1, 1]) {
    const w = new THREE.Mesh(new THREE.CylinderGeometry(0.62, 0.62, 0.5, 14),
      new THREE.MeshLambertMaterial({ color: 0x22262a }));
    w.rotation.x = Math.PI / 2;
    w.position.set(-L / 2 + 2 + i * (L - 4) / 4, 0.62, side * (W / 2 - 0.1));
    carrier.add(w);
  }
  const rigs = new THREE.Group();
  for (const sx of [-1, 1]) for (const sz of [-1, 1]) {
    const beam = solidBox([0.35, 0.35, SY / 2], 0x9a8a3a);
    beam.position.set(sx * SX / 2, 0.9, sz * SY / 4); rigs.add(beam);
    const pad = solidBox([1.0, 0.25, 1.0], 0x6b5b24);
    pad.position.set(sx * SX / 2, 0.13, sz * SY / 2); rigs.add(pad);
  }
  carrier.add(rigs);
  g.add(carrier);
  const turret = solidBox([4.2, 1.8, 2.6], yellow);
  g.add(turret);
  const boom = new THREE.Mesh(new THREE.CylinderGeometry(0.32, 0.45, 1, 10),
    new THREE.MeshLambertMaterial({ color: yellow }));
  g.add(boom);
  const hook = new THREE.Line(new THREE.BufferGeometry().setFromPoints(
    [new THREE.Vector3(), new THREE.Vector3()]), new THREE.LineBasicMaterial({ color: 0xeeeeee }));
  g.add(hook);
  const truck = new THREE.Group();
  const bed = solidBox([11, 1.2, 2.5], 0x5d6670); bed.position.y = 0.9; truck.add(bed);
  const tcab = solidBox([2.4, 2.6, 2.5], 0x8aa2b8); tcab.position.set(6.7, 1.6, 0); truck.add(tcab);
  g.add(truck);
  for (const v of crane.visits) {
    v.lifts = v.tasks.filter((t) => !t.crane.role && t.setupAt);
    v.mob = v.tasks.find((t) => t.crane.role === 'mobilise');
    v.demob = v.tasks.find((t) => t.crane.role === 'demobilise');
    v.s = v.tasks[0].s;
    v.f = v.tasks[v.tasks.length - 1].f;
  }
  crane.visits = crane.visits.filter((v) => v.lifts.length);
  const tag = label(cfg.model || 'Crane', new THREE.Vector3());
  g.add(tag);
  g.visible = false;
  scene.add(g);
  Object.assign(crane, { group: g, carrier, rigs, turret, boom, hook, truck, tag });
}

function along(path, f) {
  // Point and heading at fraction f of a polyline.
  const segs = [];
  let total = 0;
  for (let i = 1; i < path.length; i++) {
    const l = path[i].distanceTo(path[i - 1]);
    segs.push(l); total += l;
  }
  let d = Math.max(0, Math.min(f, 1)) * total;
  for (let i = 0; i < segs.length; i++) {
    if (d <= segs[i] || i === segs.length - 1) {
      const a = path[i], b = path[i + 1];
      const p = a.clone().lerp(b, segs[i] ? Math.min(d / segs[i], 1) : 1);
      return { p, heading: Math.atan2(-(b.z - a.z), b.x - a.x), leg: i };
    }
    d -= segs[i];
  }
  return { p: path[0].clone(), heading: 0 };
}

function lanePath(from, to) {
  if (crane.laneZ == null) return [from, to];
  return [from, new THREE.Vector3(from.x, 0, crane.laneZ),
          new THREE.Vector3(to.x, 0, crane.laneZ), to];
}

function placeBoom(pivot, tip) {
  const dir = tip.clone().sub(pivot);
  crane.boom.scale.set(1, dir.length(), 1);
  crane.boom.position.copy(pivot).addScaledVector(dir, 0.5);
  crane.boom.quaternion.setFromUnitVectors(new THREE.Vector3(0, 1, 0), dir.normalize());
}

function setTag(text, at) {
  if (crane.tagText !== text) {
    crane.group.remove(crane.tag);
    crane.tag = label(text, new THREE.Vector3());
    crane.group.add(crane.tag);
    crane.tagText = text;
  }
  crane.tag.position.copy(at);
}

function moveLoad(load, centre, visible) {
  const d = centre.clone().sub(load.centre);
  for (const n of load.names) {
    const p = parts.get(n);
    if (!p) continue;
    p.node.visible = visible;
    p.node.position.set(p.base.x + d.x * 1000, p.base.y - d.z * 1000, p.base.z + d.y * 1000);
  }
}

function liftFrame(task, pos, w) {
  // One frame of the task's lifts at progress w (0..1). Each load gets an
  // equal slot: the truck comes up the lane (loaded for a delivery, empty for
  // a removal), the load is hoisted, slewed round the turret and lowered, and
  // the truck drives off (empty, or loaded with what came out).
  const n = task.loads.length;
  if (!n) return null;
  const k = Math.min(Math.floor(w * n), n - 1);
  for (let i = 0; i < n; i++) {
    const ld = task.loads[i];
    if (i < k) moveLoad(ld, ld.centre, !ld.out);
    if (i > k) moveLoad(ld, ld.centre, ld.out);
  }
  const ld = task.loads[k];
  const v = w * n - k;
  const pivot = pos.clone().setY(crane.pivotH);
  const side = ld.centre.x >= pos.x ? 1 : -1;
  const lane = crane.laneZ != null ? crane.laneZ : pos.z + 6;
  const parked = pos.x + side * crane.truckOff;
  const onTruck = new THREE.Vector3(parked, 2.1 + ld.height / 2, lane);
  const placed = ld.centre.clone();
  const high = Math.max(ld.box.max.y, crane.pivotH) + 3 + ld.height / 2;
  const [a, b] = ld.out ? [placed, onTruck] : [onTruck, placed];
  const slew = (f) => {
    const pa = a.clone().sub(pivot), pb = b.clone().sub(pivot);
    const ra = Math.hypot(pa.x, pa.z), rb = Math.hypot(pb.x, pb.z);
    const ta = Math.atan2(pa.z, pa.x);
    let tb = Math.atan2(pb.z, pb.x);
    if (tb - ta > Math.PI) tb -= 2 * Math.PI;
    if (ta - tb > Math.PI) tb += 2 * Math.PI;
    const r = ra + (rb - ra) * f, th = ta + (tb - ta) * f;
    return new THREE.Vector3(pivot.x + r * Math.cos(th), high, pivot.z + r * Math.sin(th));
  };
  let truckX = parked, c, loaded;          // loaded: the load rides the truck
  if (v < 0.15) {                          // truck arrives
    truckX = parked + side * 40 * (1 - v / 0.15);
    c = ld.out ? placed.clone() : onTruck.clone().setX(truckX);
    loaded = !ld.out;
  } else if (v < 0.3) {                    // hoist
    c = a.clone().lerp(a.clone().setY(high), (v - 0.15) / 0.15);
  } else if (v < 0.75) {                   // slew
    c = slew((v - 0.3) / 0.45);
  } else if (v < 0.9) {                    // lower
    c = b.clone().setY(high).lerp(b, (v - 0.75) / 0.15);
  } else {                                 // truck leaves
    truckX = parked + side * 40 * ((v - 0.9) / 0.1);
    c = ld.out ? onTruck.clone().setX(truckX) : placed.clone();
    loaded = ld.out;
  }
  moveLoad(ld, c, true);
  crane.truck.visible = true;
  crane.truck.position.set(truckX, 0, lane);
  crane.truck.rotation.y = side > 0 ? Math.PI : 0;
  const hooked = v >= 0.15 && v < 0.9;
  const hookAt = c.clone().setY(c.y + ld.height / 2 + 0.4);
  const tip = hooked ? hookAt.clone().setY(Math.max(hookAt.y + 4, crane.pivotH + 3))
    : new THREE.Vector3(parked, high + 4, lane);
  crane.hook.visible = hooked;
  crane.hook.geometry.setFromPoints([tip, hooked ? hookAt : tip]);
  const name = parts.get(ld.names[0]) ? parts.get(ld.names[0]).label : '';
  let text = ` · ${ld.out ? 'removing' : 'lifting'} ${name}`;
  if (hooked) {
    const radius = Math.hypot(hookAt.x - pivot.x, hookAt.z - pivot.z);
    text += ` · radius ${(Math.round(radius * 2) / 2).toFixed(1)} m`;
  }
  return { tip, text, loaded };
}

function updateCrane(d) {
  if (!crane.group) return;
  const cfg = crane.cfg;
  const g = crane.group;
  const visit = crane.visits.find((v) => d >= v.s && d < v.f);
  if (!visit) { g.visible = false; return; }
  g.visible = true;
  crane.truck.visible = false;
  crane.hook.visible = false;

  const lifts = visit.lifts;
  const first = lifts[0], last = lifts[lifts.length - 1];
  const span = (t) => t.f - t.s;
  // Arrival and departure windows: their own tasks, or a fifth of the first
  // and last lifting tasks.
  const arrive = visit.mob ? [visit.mob.s, visit.mob.f] : [first.s, first.s + 0.2 * span(first)];
  const leave = visit.demob ? [visit.demob.s, visit.demob.f] : [last.f - 0.2 * span(last), last.f];
  const route = crane.route;
  let pos, heading = Math.PI, deployed = false, boomTip = null, text = cfg.model || 'Crane';

  if (d >= arrive[0] && d < arrive[1]) {
    const path = route.length
      ? [...route, ...lanePath(route[route.length - 1], first.setupAt).slice(1)]
      : [first.setupAt];
    const at = along(path, (d - arrive[0]) / (arrive[1] - arrive[0]));
    pos = at.p; heading = at.heading; text += ' · driving in';
  } else if (d >= leave[0] && d < leave[1]) {
    const back = [...route].reverse();
    const path = back.length ? [...lanePath(last.setupAt, back[0]), ...back.slice(1)]
      : [last.setupAt];
    const at = along(path, (d - leave[0]) / (leave[1] - leave[0]));
    pos = at.p; heading = at.heading; text += ' · leaving site';
  } else {
    const cur = [...lifts].reverse().find((t) => t.s <= d) || first;
    const prev = lifts[lifts.indexOf(cur) - 1];
    // The part of this task's window left for work, after any arrival or
    // before any departure that falls inside it.
    const ws = cur === first && !visit.mob ? arrive[1] : cur.s;
    const wf = cur === last && !visit.demob ? leave[0] : cur.f;
    if (d >= wf || d < ws) {
      pos = cur.setupAt.clone(); deployed = true;
      text += ` · ${cur.crane.setup || ''} · idle`;
    } else {
      const u = (d - ws) / (wf - ws);
      const moving = prev && prev.setupAt.distanceTo(cur.setupAt) > 0.5;
      const tf = moving ? 0.25 : 0;
      if (u < tf) {
        const at = along(lanePath(prev.setupAt, cur.setupAt), u / tf);
        pos = at.p; heading = at.heading; text += ` · to ${cur.crane.setup || ''}`;
      } else {
        pos = cur.setupAt.clone(); deployed = true;
        text += ` · ${cur.crane.setup || ''}`;
        const lift = liftFrame(cur, pos, (u - tf) / (1 - tf));
        if (lift) { boomTip = lift.tip; text += lift.text; }
      }
    }
  }
  crane.carrier.position.copy(pos);
  crane.carrier.rotation.y = deployed ? Math.PI : heading;
  crane.rigs.visible = deployed;
  const pivot = pos.clone().setY(crane.pivotH);
  if (!boomTip) {
    // Stowed over the carrier's front.
    const fwd = new THREE.Vector3(Math.cos(crane.carrier.rotation.y), 0,
      -Math.sin(crane.carrier.rotation.y));
    boomTip = pivot.clone().addScaledVector(fwd, 10).setY(crane.pivotH + 0.8);
  }
  crane.turret.position.copy(pivot);
  crane.turret.rotation.y = Math.atan2(-(boomTip.z - pivot.z), boomTip.x - pivot.x);
  placeBoom(pivot.clone().setY(crane.pivotH + 0.8), boomTip);
  setTag(text, pos);
}

// Fence sections taken down for the crane, and overhead lines isolated for
// the lifts: shown while they apply.
const notes = { openings: [], isolated: [] };
function buildNotes() {
  for (const o of notes.openings) scene.remove(o.group);
  notes.openings = [];
  notes.isolated = [];
  for (const o of plan.openings || []) {
    const [x0, y0, x1, y1] = o.box;
    const pts = [[x0, y0], [x1, y0], [x1, y1], [x0, y1], [x0, y0]]
      .map(([x, y]) => fcToWorld(x, y, 80));
    const line = new THREE.Line(new THREE.BufferGeometry().setFromPoints(pts),
      new THREE.LineDashedMaterial({ color: 0xff9f43, dashSize: 1.2, gapSize: 0.8 }));
    line.computeLineDistances();
    const g = new THREE.Group();
    g.add(line);
    // Label on the outer (lower y) edge, at ground level, clear of the crane.
    g.add(label(`Fence down: ${o.name || 'section'}`, fcToWorld((x0 + x1) / 2, y0, 300), '#ff9f43'));
    g.visible = false;
    scene.add(g);
    const a = tasks.get(o.open), b = tasks.get(o.close);
    notes.openings.push({ group: g, from: a ? a.s : Infinity, to: b ? b.f : Infinity });
  }
  for (const iso of plan.isolations || []) {
    const a = tasks.get(iso.from), b = tasks.get(iso.to);
    if (a && b) notes.isolated.push({ from: a.s, to: b.f, overlays: iso.overlays });
  }
}

function updateNotes(d) {
  let down = false;
  for (const o of notes.openings) {
    o.group.visible = d >= o.from && d < o.to;
    down = down || o.group.visible;
  }
  // The fence is one mesh, so while any section is down it is hidden and
  // its set-out line, with the open sections dashed, stands for it.
  for (const n of plan.fence_solids || []) {
    const p = parts.get(n);
    if (p && down) p.node.visible = false;
  }
  const dead = new Set();
  for (const iso of notes.isolated) {
    if (d >= iso.from && d < iso.to) for (const n of iso.overlays) dead.add(n);
  }
  for (const [name, g] of lines) {
    const off = dead.has(name);
    for (const ln of g.children) ln.material.opacity = off ? 0.35 : 1;
    for (const ln of g.children) ln.material.transparent = off;
    if (off && !g.userData.state.always) g.visible = true;
  }
}

// ---------------------------------------------------------------- deliveries
// A delivery task (delivery: {door, unit}) parks a truck and runs a forklift
// along the path the compiler checked: from the truck, through the door, to
// each load's place. Items are carried and set down; a pallet group arrives
// as a crate and is then put up piece by piece.
const fork = { tasks: [] };

function buildDeliveries() {
  if (fork.group) scene.remove(fork.group);
  fork.tasks = plan.tasks.filter((t) => t.delivery && t.delivery.loads.length);
  for (const t of fork.tasks) {
    for (const ld of t.delivery.loads) {
      ld.pts = ld.path.map((p) => fcToWorld(p[0], p[1]));
      ld.parts = ld.names.map((n) => parts.get(n)).filter(Boolean);
      const box = new THREE.Box3();
      for (const p of ld.parts) box.union(p.box);
      ld.box = box;
      ld.centre = box.getCenter(new THREE.Vector3());
      ld.height = box.max.y - box.min.y;
      // put up from the bottom, then along the run
      ld.order = [...ld.parts].sort((a, b) => (a.box.min.y - b.box.min.y)
        || (a.box.min.x - b.box.min.x));
    }
  }
  fork.rigs = [];
  fork.group = new THREE.Group();
  scene.add(fork.group);
  // a truck that backs in: say so over where it stands
  for (const t of fork.tasks) {
    const dl = t.delivery;
    if (!dl.truck_at || (!dl.note && (dl.truck_in || []).length < 2)) continue;
    t.tx = label(dl.note || 'Delivery truck comes in; unloaded on the hardstand',
      fcToWorld(dl.truck_at[0], dl.truck_at[1]).setY(8.5), '#e0e6ec');
    t.tx.visible = false;
    fork.group.add(t.tx);         // rebuilt with the plan
  }
  // a dry-days-only delivery: the leg in the open, truck to door, in rain blue
  for (const t of fork.tasks) {
    if (t.weather !== 'dry' || !t.delivery.outside.length) continue;
    const g = new THREE.Group();
    const pts = t.delivery.outside.map((p) => fcToWorld(p[0], p[1]).setY(0.08));
    // dashes as flat bars, wide enough to read from across the site
    const mat = new THREE.MeshBasicMaterial({ color: WET, depthTest: false,
      transparent: true, opacity: 0.9 });
    for (let k = 1; k < pts.length; k++) {
      const a = pts[k - 1], b = pts[k];
      const len = a.distanceTo(b);
      const dir = b.clone().sub(a).normalize();
      for (let u = 0.4; u < len; u += 1.4) {
        const w = Math.min(0.9, len - u);
        const dash = new THREE.Mesh(new THREE.BoxGeometry(w, 0.02, 0.45), mat);
        dash.position.copy(a).addScaledVector(dir, u + w / 2);
        dash.rotation.y = Math.atan2(-dir.z, dir.x);
        dash.renderOrder = 9;           // drawn over the plant it passes
        g.add(dash);
      }
    }
    g.add(label('Dry days only: no rack moves in rain', pts[0].clone().setY(5.5), '#7cc4f5'));
    g.visible = false;
    fork.group.add(g);
    t.wx = g;
  }
}
const WET = 0x5aa9e6;

// one forklift, crate and truck per delivery under way at the same time
function rig(i) {
  while (fork.rigs.length <= i) {
    const g = new THREE.Group();
    const lift = new THREE.Group();
    const body = solidBox([2.0, 1.4, 1.2], 0xe07b22); body.position.set(-0.6, 0.9, 0); lift.add(body);
    const cage = solidBox([1.0, 0.9, 1.1], 0x30363c); cage.position.set(-0.8, 2.0, 0); lift.add(cage);
    const mast = solidBox([0.15, 2.4, 1.0], 0x30363c); mast.position.set(0.5, 1.2, 0); lift.add(mast);
    for (const z of [-0.35, 0.35]) {
      const tine = solidBox([1.1, 0.06, 0.12], 0x9aa5b1); tine.position.set(1.1, 0.12, z); lift.add(tine);
    }
    g.add(lift);
    const crate = solidBox([1.2, 1.0, 1.0], 0xb08b55);
    g.add(crate);
    const truck = new THREE.Group();
    const bed = solidBox([11, 1.2, 2.5], 0x5d6670); bed.position.y = 0.9; truck.add(bed);
    const tcab = solidBox([2.4, 2.6, 2.5], 0x7f9cb3); tcab.position.set(6.7, 1.6, 0); truck.add(tcab);
    g.add(truck);
    fork.group.add(g);
    fork.rigs.push({ group: g, lift, crate, truck });
  }
  return fork.rigs[i];
}

function placeLoad(ld, at, raise) {
  const d = at.clone().sub(ld.centre);
  for (const p of ld.parts) {
    p.node.visible = true;
    p.node.position.set(p.base.x + d.x * 1000, p.base.y - d.z * 1000,
      p.base.z + (d.y + raise) * 1000);
  }
}

function updateDeliveries(d) {
  if (!fork.group) return;
  const active = fork.tasks.filter((x) => d >= x.s && d < x.f);
  for (const t of fork.tasks) {
    if (t.wx) t.wx.visible = active.includes(t);
    if (t.tx) t.tx.visible = active.includes(t) && active.find((x) => x.tx) === t;
  }
  fork.rigs.forEach((r, i) => { r.group.visible = i < active.length; });
  active.forEach((t, i) => updateDelivery(t, d, rig(i)));
  if (!active.length) return;
  // see inside while it happens
  for (const name of plan.roof_parts || []) {
    const p = parts.get(name);
    if (p) for (const { m } of p.mats) { m.opacity = 0.12; m.depthWrite = false; }
  }
}

const FACE = { east: [1, 0], west: [-1, 0], north: [0, 1], south: [0, -1] };

// The truck's way in: driven forwards, the last leg reversed when it runs
// against the way the truck ends up facing.
function placeTruck(t, fk, u) {
  const dl = t.delivery;
  const f = FACE[dl.truck_facing || 'east'];
  const parked = Math.atan2(f[1], f[0]);
  const route = dl.truck_in || [];
  if (u >= 1 || route.length < 2) {
    fk.truck.position.copy(fcToWorld(dl.truck_at[0], dl.truck_at[1]));
    fk.truck.rotation.y = parked;
    return;
  }
  const a = along(route.map((p) => fcToWorld(p[0], p[1])), u);
  fk.truck.position.copy(a.p);
  const last = route.length - 2;
  const lx = route[last + 1][0] - route[last][0], ly = route[last + 1][1] - route[last][1];
  const reversing = a.leg === last && (lx * f[0] + ly * f[1]) < 0;
  fk.truck.rotation.y = reversing ? parked : a.heading;
}

function updateDelivery(t, d, fk) {
  const loads = t.delivery.loads;
  const n = loads.length;
  // the first part of the task: the truck arrives and backs in
  const arrive = (t.delivery.truck_in || []).length > 1 ? Math.min(0.06, 0.4 / n) : 0;
  const w0 = (d - t.s) / (t.f - t.s);
  if (t.delivery.truck_at) placeTruck(t, fk, arrive ? w0 / arrive : 1);
  if (w0 < arrive) {
    fk.truck.visible = true;
    fk.crate.visible = false;
    for (const ld of loads) for (const p of ld.parts) p.node.visible = false;
    const a = along(loads[0].pts, 0);
    fk.lift.position.copy(a.p);
    fk.lift.rotation.y = a.heading;
    return;
  }
  const w = (w0 - arrive) / (1 - arrive);
  const k = Math.min(Math.floor(w * n), n - 1);
  const v = w * n - k;
  for (let i = 0; i < n; i++) {
    const ld = loads[i];
    if (i > k) for (const p of ld.parts) p.node.visible = false;   // not delivered yet
  }
  const ld = loads[k];
  fk.truck.visible = !!t.delivery.truck_at;
  fk.crate.visible = false;
  // the forklift's leg: out loaded (0-0.7), set down (0.7-0.8), back (0.8-1)
  let at, heading = 0, loaded = false;
  // with a hand-off the forklift stops there and the load goes on on skates
  const h = ld.handoff;
  const go = h != null ? ld.pts.slice(0, h + 1) : ld.pts;
  if (h != null && v >= 0.45 && v < 0.7) {
    const a = along(go, 1); at = a.p; heading = a.heading;
    const s = along(ld.pts.slice(h), (v - 0.45) / 0.25);
    placeLoad(ld, s.p.clone().setY(ld.centre.y), 0.05);
  } else if (v < 0.7) {
    const a = along(go, v / (h != null ? 0.45 : 0.7)); at = a.p; heading = a.heading; loaded = true;
  } else if (v < 0.8) {
    const a = along(go, 1); at = a.p; heading = a.heading;
  } else {
    const a = along([...go].reverse(), (v - 0.8) / 0.2); at = a.p; heading = a.heading + Math.PI;
  }
  fk.lift.position.copy(at);
  fk.lift.rotation.y = heading;
  // the load rides ahead of the mast
  const ahead = new THREE.Vector3(Math.cos(heading), 0, -Math.sin(heading));
  if (ld.crate) {
    for (const p of ld.parts) p.node.visible = false;
    if (v < 0.7) {
      fk.crate.visible = true;
      fk.crate.position.copy(at).addScaledVector(ahead, 1.4).setY(0.65);
    } else {
      // crate set down; the group goes up piece by piece
      fk.crate.visible = v < 0.9;
      fk.crate.position.copy(go[go.length - 1]).setY(0.5);
      const shown = Math.floor(ld.order.length * Math.min((v - 0.7) / 0.3, 1));
      for (let i = 0; i < shown; i++) ld.order[i].node.visible = true;
    }
  } else if (h != null && v >= 0.45 && v < 0.7) {
    // on skates: placed above
  } else if (loaded) {
    placeLoad(ld, at.clone().addScaledVector(ahead, 0.4 + (ld.box.max.x - ld.box.min.x) / 2)
      .setY(ld.centre.y), 0.15);
  } else {
    placeLoad(ld, ld.centre, 0);
  }
}

function buildZones() {
  zoneGroup = new THREE.Group();
  const blocked = new Set(plan.checks.filter((c) => c.check === 'access').map((c) => c.part));
  for (const z of plan.access_zones) {
    const a = v3([z.box[0], z.box[1], z.box[2]]);
    const b = v3([z.box[3], z.box[4], z.box[5]]);
    const box = new THREE.Box3().setFromPoints([a, b]);
    const size = box.getSize(new THREE.Vector3());
    const colour = blocked.has(z.part) ? 0xe06a5a : 0x2ec4a0;
    const mesh = new THREE.Mesh(new THREE.BoxGeometry(size.x, size.y, size.z),
      new THREE.MeshBasicMaterial({ color: colour, transparent: true, opacity: 0.13,
        depthWrite: false }));
    mesh.position.copy(box.getCenter(new THREE.Vector3()));
    const edges = new THREE.LineSegments(new THREE.EdgesGeometry(mesh.geometry),
      new THREE.LineBasicMaterial({ color: colour }));
    edges.position.copy(mesh.position);
    mesh.userData = { zone: z };
    zoneGroup.add(mesh, edges);
  }
  zoneGroup.visible = false;
  scene.add(zoneGroup);
}

function frame() {
  const box = new THREE.Box3().setFromObject(model);
  const c = box.getCenter(new THREE.Vector3());
  const r = box.getSize(new THREE.Vector3()).length() / 2;
  controls.target.copy(c);
  camera.far = r * 12;
  camera.updateProjectionMatrix();
  // Back off until the whole model sits in the screen the panels leave
  // clear: right of the layers panel, above the timeline.
  const free = { l: 16, t: 16, r: innerWidth - 16, b: innerHeight - 16 };
  const left = $('left').getBoundingClientRect(), time = $('time').getBoundingClientRect();
  if (innerWidth > 900) free.l = left.right + 16;
  free.b = time.top - 16;
  const dir = new THREE.Vector3(-0.55, 0.75, 0.95).normalize();
  const corners = [];
  for (const x of [box.min.x, box.max.x]) for (const y of [box.min.y, box.max.y])
    for (const z of [box.min.z, box.max.z]) corners.push(new THREE.Vector3(x, y, z));
  const fits = (dist) => {
    camera.position.copy(c).addScaledVector(dir, dist);
    camera.lookAt(c);
    camera.updateMatrixWorld();
    return corners.every((p) => {
      const q = p.clone().project(camera);
      const x = (q.x + 1) / 2 * innerWidth, y = (1 - q.y) / 2 * innerHeight;
      return x >= free.l && x <= free.r && y >= free.t && y <= free.b;
    });
  };
  let lo = r * 0.2, hi = r * 6;
  for (let i = 0; i < 30; i++) {
    const mid = (lo + hi) / 2;
    if (fits(mid)) hi = mid; else lo = mid;
  }
  fits(hi);
}

// ---------------------------------------------------------------- the date
function windowOf(id, d) {
  const t = tasks.get(id);
  if (!t) return null;
  if (d < t.s) return 'before';
  if (d >= t.f) return 'after';
  return (d - t.s) / Math.max(t.f - t.s, 1e-6);    // 0..1 progress
}

function setPart(p, visible, tint, opacity, lift) {
  p.node.visible = visible;
  p.node.position.copy(p.base);
  if (lift) p.node.position.z += lift * 1000;       // local mm, z up
  for (const { m, colour } of p.mats) {
    m.color.copy(colour);
    if (tint) m.color.lerp(tint, 0.65);
    m.opacity = opacity;
    m.depthWrite = opacity > 0.5;
  }
}

function setDate(offset) {
  current = Math.max(0, Math.min(offset, t1 - t0));
  const d = t0 + current;
  const ghost = $('ghost').checked;
  // A part the plan does not use (excluded, or a link its exploded parts
  // replace) is not drawn.
  for (const [name, p] of parts) if (!(name in plan.parts)) p.node.visible = false;
  for (const [name, st] of Object.entries(plan.parts)) {
    const p = parts.get(name);
    if (!p) continue;
    let visible = true, tint = null, opacity = 1, lift = 0;
    if (st.build && st.build !== 'existing') {
      const w = windowOf(st.build, d);
      const t = tasks.get(st.build);
      if (w === 'before') { visible = ghost; opacity = 0.08; }
      else if (w !== 'after') {
        tint = new THREE.Color(layerOf.get(t.layer).colour);
        if (t.lift && !t.crane) lift = LIFT_M * (1 - Math.min(w * 1.25, 1));
      }
    }
    if (st.remove) {
      const w = windowOf(st.remove, d);
      if (w === 'after') visible = false;
      else if (w !== 'before') {
        tint = new THREE.Color(0xe06a5a);
        const r = tasks.get(st.remove);
        if (r.lift && !r.crane) lift = LIFT_M * Math.min(w * 1.25, 1);
      }
    }
    if (st.temp && st.temp.length) {
      visible = st.temp.some((id) => typeof windowOf(id, d) === 'number');
    }
    setPart(p, visible, tint, opacity, lift);
  }
  const showContext = $('context').checked;
  for (const g of lines.values()) {
    const st = g.userData.state;
    let on = false;
    if (st.always) on = showContext;
    if (st.build) on = on || windowOf(st.build, d) !== 'before';
    if (st.temp) on = on || st.temp.some((id) => typeof windowOf(id, d) === 'number');
    g.visible = on;
  }
  updateCrane(d);
  updateNotes(d);
  updateDeliveries(d);
  updateLaying(d);
  const last = plan.layers[plan.layers.length - 1];
  zoneGroup.visible = $('zones').checked && last.start && d >= day(last.start);

  const iso = isoOf(Math.min(d, t1 - 1));        // the slider's end is the day after
  $('date').textContent = fmt(iso);
  $('week').textContent = `week ${Math.floor(current / 7) + 1}`;
  $('slider').value = current;
  updatePanels(d);
}

// ---------------------------------------------------------------- panels
function buildPanels() {
  const bar = $('bar');
  const span = t1 - t0;
  for (const l of plan.layers) {
    if (!l.start) continue;
    const s = document.createElement('span');
    s.style.left = `${(day(l.start) - t0) / span * 100}%`;
    s.style.width = `${Math.max((day(l.finish) + 1 - day(l.start)) / span * 100, 0.4)}%`;
    s.style.background = l.colour;
    s.title = `${l.name}: ${fmt(l.start)} to ${fmt(l.finish)}`;
    bar.appendChild(s);
  }
  for (const t of plan.tasks.filter((x) => x.weather === 'dry')) {
    const s = document.createElement('span');
    s.className = 'wx';
    s.style.left = `${(day(t.start) - t0) / span * 100}%`;
    s.style.width = `${Math.max((day(t.finish) + 1 - day(t.start)) / span * 100, 0.4)}%`;
    s.title = `${t.id} ${t.name}: dry days only`;
    bar.appendChild(s);
  }
  const checks = $('checks');
  if (!plan.checks.length) checks.innerHTML = '<div class="sub">None.</div>';
  for (const c of plan.checks.slice(0, 12)) {
    const div = document.createElement('div');
    div.className = `check ${c.level}`;
    div.textContent = `${c.level === 'error' ? '✕' : '!'} ${c.text}`;
    checks.appendChild(div);
  }
  if (plan.checks.length > 12) {
    checks.insertAdjacentHTML('beforeend',
      `<div class="sub">and ${plan.checks.length - 12} more in plan-${plan.mode}.md</div>`);
  }
}

function updatePanels(d) {
  const layers = $('layers');
  layers.innerHTML = '';
  for (const l of plan.layers) {
    if (!l.start) continue;
    const s = day(l.start), f = day(l.finish) + 1;
    const state = d < s ? '' : d >= f ? 'done' : 'now';
    const row = document.createElement('div');
    row.className = `layer ${state}`;
    row.innerHTML = `<span class="sw" style="background:${l.colour}"></span>` +
      `<span class="nm"></span><span class="st"></span>`;
    row.querySelector('.nm').textContent = l.name;
    row.querySelector('.st').textContent = state === 'done' ? 'done'
      : state === 'now' ? `${Math.round((d - s) / (f - s) * 100)}%` : fmt(l.start);
    layers.appendChild(row);
  }
  const now = $('now');
  now.innerHTML = '';
  const active = plan.tasks.filter((t) => d >= t.s && d < t.f && t.days);
  if (!active.length) now.innerHTML = '<div class="sub">Nothing on this day.</div>';
  for (const t of active) {
    const div = document.createElement('div');
    div.className = 'task';
    div.style.borderColor = layerOf.get(t.layer).colour;
    div.innerHTML = '<b></b><small></small>';
    div.querySelector('b').textContent = `${t.id} ${t.name}`;
    div.querySelector('small').textContent =
      `${fmt(t.start)} to ${fmt(t.finish)} · ${t.days} d${t.critical ? ' · critical' : ''}`;
    if (t.weather === 'dry') {
      const wx = document.createElement('span');
      wx.className = 'wxchip';
      wx.textContent = t.wet_days ? `Dry days only · ${t.wet_days} wet days allowed`
        : 'Dry days only · no wet-day allowance';
      div.appendChild(wx);
    }
    now.appendChild(div);
  }
}

// ---------------------------------------------------------------- picking
// The operational spacing a part is held to: its service clearance rule,
// what stands in it, and the requirement rows the rule cites.
function spacingHtml(name, esc) {
  let zones = (plan.access_zones || []).filter((z) => z.part === name);
  if (!zones.length) {
    // a piece of a unit (its enclosure, its radiator): the unit's rule
    const path = ((parts.get(name) || {}).path || []).join('/');
    zones = (plan.access_zones || []).filter((z) => {
      const q = (parts.get(z.part) || {}).path || [];
      return path && q.join('/') === path;
    });
  }
  if (!zones.length) return '';
  const reqs = plan.requirements || {};
  const rows = reqs.rows || {};
  const src = reqs.source || {};
  let html = '<h3>Operational spacing</h3>';
  for (const z of zones) {
    const r = (plan.service_rules || [])[z.rule] || { name: z.name, basis: [], ignore: [] };
    html += `<div class="rule"><b>${esc(r.name)}</b>: ${z.clearance_m} m clear on every side, ` +
      'its full height (a box round its plan)</div>';
    if (r.ignore && r.ignore.length) html += `<div class="sub">Not counted: ${esc(r.ignore.join('; '))}</div>`;
    if (r.note) html += `<div class="sub">${esc(r.note)}</div>`;
    const c = plan.checks.find((x) => x.check === 'access' && x.part === name);
    html += c ? `<div class="check">In the way: ${esc(c.text.split(': ').slice(1).join(': ') || c.text)}</div>`
      : '<div class="sub">Clear once built.</div>';
    if (!r.basis.length) html += '<div class="check">No requirement cited: an allowance.</div>';
    for (const id of r.basis) {
      const q = rows[id];
      if (q && q.min_m != null && z.clearance_m < q.min_m)
        html += `<div class="check">Less than ${esc(id)} asks: ${q.min_m} m</div>`;
    }
    for (const id of r.basis) {
      const q = rows[id];
      if (!q) continue;
      const short = q.value.length > 220 ? `${q.value.slice(0, 220)}…` : q.value;
      html += `<div class="req"><span class="rid">${esc(id)}</span> ${esc(q.text)}` +
        `<div>${esc(short)}</div>` +
        `<div class="sub">${esc(q.treatment)}${q.min_m != null ? ` · at least ${q.min_m} m` : ''}` +
        ` · ${esc(q.basis)}</div></div>`;
    }
  }
  if (src.doc) {
    const name = `${src.doc}${src.rev ? ` Rev ${src.rev}` : ''}`;
    html += `<div class="sub">From ${src.url ? `<a href="${esc(src.url)}" target="_blank" rel="noopener">${esc(name)}</a>`
      : esc(name)}${src.date ? `, ${esc(src.date)}` : ''}</div>`;
  }
  return html;
}

const ray = new THREE.Raycaster();
renderer.domElement.addEventListener('click', (e) => {
  const m = new THREE.Vector2((e.clientX / innerWidth) * 2 - 1, -(e.clientY / innerHeight) * 2 + 1);
  ray.setFromCamera(m, camera);
  const hit = ray.intersectObjects(model.children, true).find((h) => {
    let o = h.object; while (o && !(o.userData && o.userData.name)) o = o.parent;
    return o && o.visible;
  });
  const pick = $('pick');
  if (!hit) { pick.style.display = 'none'; return; }
  let o = hit.object; while (!(o.userData && o.userData.name)) o = o.parent;
  const st = plan.parts[o.userData.name] || {};
  const row = (k, v) => `<div><span class="k">${k}</span> ${v}</div>`;
  const esc = (s) => String(s).replace(/[&<>"]/g, (c) => `&#${c.charCodeAt(0)};`);
  let html = `<b>${esc(o.userData.label || o.userData.name)}</b>`;
  html += row('In', esc((o.userData.path || []).join(' / ') || '-'));
  if (st.build === 'existing') html += row('State', 'existing');
  for (const key of ['build', 'remove']) {
    const t = tasks.get(st[key]);
    if (!t) continue;
    html += row(key === 'build' ? 'Built by' : 'Removed by', esc(`${t.id} ${t.name}`));
    html += row('When', `${fmt(t.start)} to ${fmt(t.finish)}`);
    html += row('Layer', esc(layerOf.get(t.layer).name));
    html += row('Duration source', esc(t.source));
  }
  if (!st.build && !st.remove) html += row('State', 'not in any task');
  html += spacingHtml(o.userData.name, esc);
  pick.innerHTML = html;
  pick.style.display = 'block';
});

// ---------------------------------------------------------------- controls
$('slider').addEventListener('input', (e) => { playing = false; $('play').textContent = 'Play';
  setDate(parseFloat(e.target.value)); });
$('play').addEventListener('click', () => {
  if (current >= t1 - t0) setDate(0);
  playing = !playing;
  $('play').textContent = playing ? 'Pause' : 'Play';
});
for (const id of ['ghost', 'context', 'zones', 'follow']) $(id).addEventListener('change', () => setDate(current));
addEventListener('keydown', (e) => {
  if (e.target.tagName === 'INPUT' && e.target.type !== 'checkbox') return;
  if (e.key === ' ') { e.preventDefault(); $('play').click(); }
  if (e.key === 'ArrowRight') setDate(Math.floor(current) + 1);
  if (e.key === 'ArrowLeft') setDate(Math.ceil(current) - 1);
});

let last = performance.now();
function animate(now = performance.now()) {
  const dt = Math.min((now - last) / 1000, 0.1);
  last = now;
  if (playing) {
    // Six days a second, slowing to half a day a second while a crane lifts.
    const d = t0 + current;
    const lifting = crane.tasks.some((t) => !t.crane.role && d >= t.s && d < t.f);
    const carrying = fork.tasks.some((t) => d >= t.s && d < t.f);
    setDate(current + dt * (lifting ? 0.5 : carrying ? 1.5 : 6));
    if (current >= t1 - t0) { playing = false; $('play').textContent = 'Play'; }
  }
  if ($('follow').checked && crane.group && crane.group.visible) {
    const at = crane.carrier.position;
    const shift = new THREE.Vector3(at.x, 0, at.z).sub(controls.target).multiplyScalar(0.06);
    controls.target.add(shift);
    camera.position.add(shift);
  }
  controls.update();
  renderer.render(scene, camera);
  updateBanner();
  requestAnimationFrame(animate);
}

// For scripted checks and screenshots: step the view to a date offset.
window.sequenceView = { setDate, crane, camera, controls, parts, get plan() { return plan; } };

main().catch((err) => {
  $('loading').textContent = `Could not load the sequence: ${err.message}`;
  console.error(err);
});
