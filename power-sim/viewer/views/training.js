// Training run to grid. Fetches the simulation's description, builds a settings
// panel from the component schemas, and re-runs on every change. With no
// service behind it (a static copy), it reads pre-computed runs from
// data/training-grid/ and the settings are shown but fixed.

import { controls, resolve } from '../ui/controls.js';
import { fix, mmss, plot } from '../ui/plot.js';

const $ = (s) => document.querySelector(s);
const SIM = 'training-grid';
const COL = {
  demand_kw: '#9aa5aa', rack_kw: '#e39b3d', shelf_in_kw: '#4ea6e3', grid_kw: '#2c5a85',
  none: '#ea5a4b', gpu: '#e39b3d', shelf: '#4ea6e3', ups: '#2c5a85', store_pct: '#4ea6e3', ups_soc_pct: '#4fbf7e',
};
const state = { desc: null, scenario: null, params: {}, result: null, live: true };


async function getJSON(url, body) {
  const res = await fetch(url, body ? { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) } : {});
  const data = await res.json();
  if (!res.ok) throw new Error(data.error || res.statusText);
  return data;
}

function status(msg, err = false) {
  const el = $('#status');
  el.textContent = msg;
  el.style.color = err ? 'var(--alarm)' : 'var(--muted)';
}

// ── render ──────────────────────────────────────────────────────────────────

function render() {
  const r = state.result;
  const L = Object.fromEntries(r.layers.map((x) => [x.id, x]));
  const s = r.summary, base = L.none, last = L.ups;
  $('#current-scenario').textContent = r.scenario.label;
  $('#desc').textContent = r.scenario.description;
  const cut = base.swing_kw > 0 ? (1 - last.swing_kw / base.swing_kw) * 100 : 0;
  $('#answer').innerHTML =
    `${fix(s.racks)} × ${s.rack} racks (${fix(s.fleet_max_kw)} kW maximum). At the grid the largest 5-second swing is ` +
    `<b>${fix(base.swing_kw)} kW</b> with no smoothing and <b>${fix(last.swing_kw)} kW</b> with the layers as set ` +
    `(${fix(cut)} % less); the steepest 1-second ramp goes from <b>${fix(Math.max(base.ramp_up_kw_s, base.ramp_down_kw_s))}</b> to ` +
    `<b>${fix(Math.max(last.ramp_up_kw_s, last.ramp_down_kw_s))} kW/s</b>. ` +
    (s.gpu_burn_kwh > 0 ? `The GPU floor burned <b>${fix(s.gpu_burn_kwh, 1)} kWh</b> to do it` +
      (s.gpu_delay_s > 0.05 ? ` and the ramp-up limit cost about <b>${fix(s.gpu_delay_s, 1)} s</b> of training.` : '.') : '') +
    (s.ups_transfers ? ` The UPS went to battery ${s.ups_transfers} time(s).` : '');

  // zoom
  const z = r.zoom;
  if (z) {
    plot($('#zoom'), {
      series: [
        { label: 'Job demand', color: COL.demand_kw, x: z.t_s, y: z.demand_kw, dash: '4 3' },
        { label: 'Rack DC busbar', color: COL.rack_kw, x: z.t_s, y: z.rack_kw },
        { label: 'Shelf AC input', color: COL.shelf_in_kw, x: z.t_s, y: z.shelf_in_kw },
        { label: 'Grid', color: COL.grid_kw, x: z.t_s, y: z.grid_kw, width: 2.2 },
      ],
    });
  }
  // whole run, grid per layer
  const S = r.series;
  plot($('#whole'), {
    series: r.layers.map((x) => ({
      label: x.label, color: COL[x.id], x: S.t_s, y: S[`grid_${x.id}`].map((b) => b[1]),
      band: S[`grid_${x.id}`].map((b) => [b[0], b[2]]), width: x.id === 'ups' ? 2.2 : 1.4,
    })),
  });
  // spectrum
  const sp = r.spectra ?? {};
  plot($('#spectrum'), {
    unit: 'kW', yMin: 0, logX: true, xFmt: (v) => `${v} Hz`,
    series: r.layers.filter((x) => sp[x.id]?.length).map((x) => ({
      label: x.label, color: COL[x.id], x: sp[x.id].map((p) => p[0]), y: sp[x.id].map((p) => p[1]),
    })),
  });
  plot($('#stores'), {
    unit: '%', yMin: 0, yMax: 100, height: 160,
    series: [
      ...(s.shelf_capacity_kj > 0 ? [{ label: `Shelf store (${fix(s.shelf_capacity_kj, 1)} kJ)`, color: COL.store_pct, x: S.t_s,
        y: S.store_pct.map((b) => b[1]), band: S.store_pct.map((b) => [b[0], b[2]]) }] : []),
      { label: 'UPS battery SoC', color: COL.ups_soc_pct, x: S.t_s, y: S.ups_soc_pct.map((b) => b[1]) },
    ],
  });

  // tables
  const head = '<tr><th>Layers on</th><th>Peak kW</th><th>Min kW</th><th>Swing 5 s, kW</th><th>% of max</th>' +
    '<th>Ramp up kW/s</th><th>Ramp down kW/s</th><th>Oscillation</th><th>Energy kWh</th></tr>';
  $('#layers').innerHTML = head + r.layers.map((x) =>
    `<tr class="${x.id === 'ups' ? 'cfg' : ''}"><td>${x.label}</td><td>${fix(x.peak_kw)}</td><td>${fix(x.min_kw)}</td>` +
    `<td>${fix(x.swing_kw)}</td><td>${fix(x.swing_pct)}</td><td>${fix(x.ramp_up_kw_s)}</td><td>${fix(x.ramp_down_kw_s)}</td>` +
    `<td>${fix(x.osc_kw)} kW at ${fix(x.osc_hz, 2)} Hz</td><td>${fix(x.energy_kwh, 1)}</td></tr>`).join('');
  $('#stages').innerHTML = '<tr><th>Stage</th><th>Peak kW</th><th>Swing 5 s, kW</th><th>Ramp up kW/s</th><th>Ramp down kW/s</th><th>Oscillation</th></tr>' +
    Object.values(r.stages).map((x) => `<tr><td>${x.label}</td><td>${fix(x.peak_kw)}</td><td>${fix(x.swing_kw)}</td>` +
      `<td>${fix(x.ramp_up_kw_s)}</td><td>${fix(x.ramp_down_kw_s)}</td><td>${fix(x.osc_kw)} kW at ${fix(x.osc_hz, 2)} Hz</td></tr>`).join('');
  $('#costs').textContent = `Shelf conversion losses ${fix(s.shelf_loss_kwh, 2)} kWh · UPS battery out ${fix(s.ups_batt_discharged_kwh, 2)} kWh, ` +
    `in ${fix(s.ups_batt_charged_kwh, 2)} kWh, lowest SoC ${fix(s.ups_min_soc_pct, 1)} % · GPU burn ${fix(s.gpu_burn_kwh, 2)} kWh · ` +
    `throttled ${fix(s.gpu_throttled_kwh, 2)} kWh. Step ${r.scenario.dt_ms} ms over ${mmss(r.scenario.window_s)}.`;
}

// ── settings and running ────────────────────────────────────────────────────

function settingsPanel() {
  const host = $('#tg-settings');
  host.replaceChildren();
  for (const id of ['TRAIN-1', 'PS-1', 'UPS-1', 'UTIL']) {
    const meta = state.desc.assets[id];
    const h = document.createElement('h3');
    h.textContent = meta.name;
    host.append(h);
    const schema = id === 'PS-1' ? meta.schema.filter((f) => f.key !== 'racks') : meta.schema;
    const c = controls(schema, state.params[id], (key, value) => {
      state.params[id][key] = value;
      rerun();
    }, { help: false });
    if (!state.live) c.el.querySelectorAll('input,select').forEach((e) => { e.disabled = true; });
    host.append(c.el);
  }
  if (!state.live) {
    const p = document.createElement('p');
    p.className = 'src';
    p.textContent = 'Static copy: these are the scenario\'s settings. Run ./serve.sh to change them.';
    host.prepend(p);
  }
}

let timer = null, ticket = 0;
function rerun(delay = 150) {
  clearTimeout(timer);
  timer = setTimeout(async () => {
    const mine = ++ticket;
    status('Running…');
    try {
      const t0 = performance.now();
      const res = state.live
        ? await getJSON(`api/sims/${SIM}/run`, { scenario: state.scenario.id, params: state.params })
        : await getJSON(`data/${SIM}/runs/${state.scenario.id}.json`);
      if (mine !== ticket) return;
      state.result = res;
      render();
      status(`${fix(performance.now() - t0)} ms`);
    } catch (e) {
      status(e.message, true);
    }
  }, delay);
}

function pick(id) {
  state.scenario = state.desc.scenarios.find((s) => s.id === id);
  state.params = {};
  for (const [aid, meta] of Object.entries(state.desc.assets)) state.params[aid] = resolve(meta.schema, state.scenario.params?.[aid] ?? {});
  settingsPanel();
  rerun(0);
}

async function main() {
  try {
    state.desc = await getJSON(`api/sims/${SIM}`);
  } catch {
    state.live = false;
    state.desc = await getJSON(`data/${SIM}/describe.json`);
  }
  const sel = $('#scenario');
  for (const s of state.desc.scenarios) {
    const o = document.createElement('option');
    o.value = s.id;
    o.textContent = s.label;
    sel.append(o);
  }
  const want = new URLSearchParams(location.search).get('scenario');
  sel.value = state.desc.scenarios.some((s) => s.id === want) ? want : state.desc.scenarios[0].id;
  sel.addEventListener('change', () => pick(sel.value));
  pick(sel.value);
  let w = 0;
  new ResizeObserver(() => { const nw = $('.stack').clientWidth; if (state.result && Math.abs(nw - w) > 4) { w = nw; render(); } }).observe($('.stack'));
}

main();
