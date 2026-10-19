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
addEventListener('resize', () => {
  camera.aspect = innerWidth / innerHeight;
  camera.updateProjectionMatrix();
  renderer.setSize(innerWidth, innerHeight);
});

// ---------------------------------------------------------------- state
let plan, overlays, model, t0, t1, current = 0, playing = false;
const parts = new Map();     // FreeCAD name -> {node, base, mats:[{m, colour}], box}
const lines = new Map();     // overlay name -> THREE.Group
const tasks = new Map();
const layerOf = new Map();
const cranes = [];           // {task, group}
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

  // model.glb, or the plan's own GLB name. The meshopt decoder is only
  // attached when the file needs it: it compiles WebAssembly, which some
  // hosts refuse.
  const glb = plans[first].model && plans[first].model.glb
    ? plans[first].model.glb.split('/').pop() : 'model.glb';
  const loader = new GLTFLoader();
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
  model = (await loader.parseAsync(head, '')).scene;
  scene.add(model);
  model.updateMatrixWorld(true);
  model.traverse((o) => {
    const name = o.userData && o.userData.name;
    if (!name || parts.has(name)) return;
    const mats = [];
    o.traverse((m) => {
      if (!m.isMesh) return;
      m.material = m.material.clone();
      m.material.transparent = true;
      mats.push({ m: m.material, colour: m.material.color.clone() });
    });
    parts.set(name, { node: o, base: o.position.clone(), mats,
      box: new THREE.Box3().setFromObject(o), label: o.userData.label || name });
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
  for (const c of cranes) scene.remove(c.group);
  if (zoneGroup) scene.remove(zoneGroup);
  lines.clear(); cranes.length = 0; tasks.clear(); layerOf.clear();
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
  scene.add(ground);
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

function centreOf(names, wanted) {
  return names.map((n) => wanted.get(n)).filter(Boolean)
    .map((p) => p.box.getCenter(new THREE.Vector3()));
}

function buildCranes() {
  // A crane appears at the outriggers of its set-up, with a boom to each item
  // it lifts on that task. The model draws the set-up and the radii; this
  // only makes the crane legible.
  const byTask = new Map();
  for (const [name, st] of Object.entries(plan.parts)) {
    for (const key of ['build', 'remove']) {
      const id = st[key];
      const t = id && tasks.get(id);
      if (t && t.lift && (key === 'build' || plan.mode === 'refit')) {
        if (!byTask.has(id)) byTask.set(id, []);
        byTask.get(id).push(name);
      }
    }
  }
  for (const t of plan.tasks) {
    if (!t.crane) continue;
    const rig = overlays.find((o) => /Outriggers/i.test(o.label) &&
      plan.overlays[o.name] && (plan.overlays[o.name].temp || []).includes(t.id));
    if (!rig) continue;
    const b = rig.bbox;
    const base = v3([(b[0] + b[3]) / 2, (b[1] + b[4]) / 2, 0]);
    const colour = colourOfTask(t.id);
    const g = new THREE.Group();
    const body = new THREE.Mesh(new THREE.BoxGeometry(13, 3, 3),
      new THREE.MeshLambertMaterial({ color: 0xe8c547 }));
    body.position.copy(base).add(new THREE.Vector3(0, 1.5, 0));
    g.add(body);
    const top = base.clone().add(new THREE.Vector3(0, 3.5, 0));
    const mat = new THREE.LineBasicMaterial({ color: colour });
    for (const c of centreOf(byTask.get(t.id) || [], parts)) {
      const tip = new THREE.Vector3(c.x, Math.max(c.y + LIFT_M + 6, 20), c.z);
      g.add(new THREE.Line(new THREE.BufferGeometry().setFromPoints([top, tip]),
        new THREE.LineBasicMaterial({ color: 0xe8c547 })));
      g.add(new THREE.Line(new THREE.BufferGeometry().setFromPoints(
        [tip, new THREE.Vector3(c.x, c.y + 2, c.z)]), mat));
    }
    g.visible = false;
    scene.add(g);
    cranes.push({ task: t, group: g });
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
  camera.position.set(c.x - r * 0.55, r * 0.75, c.z + r * 0.95);
  camera.far = r * 12;
  camera.updateProjectionMatrix();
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
        if (t.lift) lift = LIFT_M * (1 - Math.min(w * 1.25, 1));
      }
    }
    if (st.remove) {
      const w = windowOf(st.remove, d);
      if (w === 'after') visible = false;
      else if (w !== 'before') {
        tint = new THREE.Color(0xe06a5a);
        if (tasks.get(st.remove).lift) lift = LIFT_M * Math.min(w * 1.25, 1);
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
  for (const c of cranes) c.group.visible = typeof windowOf(c.task.id, d) === 'number';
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
    now.appendChild(div);
  }
}

// ---------------------------------------------------------------- picking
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
for (const id of ['ghost', 'context', 'zones']) $(id).addEventListener('change', () => setDate(current));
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
    const lifting = cranes.some((c) => d >= c.task.s && d < c.task.f);
    setDate(current + dt * (lifting ? 0.5 : 6));
    if (current >= t1 - t0) { playing = false; $('play').textContent = 'Play'; }
  }
  controls.update();
  renderer.render(scene, camera);
  requestAnimationFrame(animate);
}

main().catch((err) => {
  $('loading').textContent = `Could not load the sequence: ${err.message}`;
  console.error(err);
});
