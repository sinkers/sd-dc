// 40 MW site, a year on the Tasmanian grid. Settings from the simulation's schema; re-runs on every change. With
// no service behind it (a static copy) it reads pre-computed runs from data/site-40mw/ and the settings are fixed.

import { controls, resolve } from '../ui/controls.js';
import { fix, plot } from '../ui/plot.js';

const $ = (s) => document.querySelector(s);
const SIM = 'site-40mw';
const COL = { flat: '#ea5a4b', combined: '#2c5a85', price: '#e39b3d', hz: '#2c5a85', lo: '#ea5a4b', hi: '#4ea6e3',
  ffr: '#4fbf7e', none: '#ea5a4b' };
const state = { desc: null, scenario: null, params: {}, result: null, live: true, event: 0 };
const money = (v) => (v == null || !Number.isFinite(v) ? '–' : `${v < 0 ? '−' : ''}$${fix(Math.abs(v))}`);
const M = (v) => money(v);

async function getJSON(url, body) {
  const res = await fetch(url, body ? { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) } : {});
  const data = await res.json();
  if (!res.ok) throw new Error(data.error || res.statusText);
  return data;
}

function status(msg, err = false) {
  const e = $('#status');
  e.textContent = msg;
  e.style.color = err ? 'var(--alarm)' : 'var(--muted)';
}

function table(host, head, rows, cls = () => '') {
  host.replaceChildren();
  const tr = document.createElement('tr');
  for (const h of head) { const th = document.createElement('th'); th.textContent = h; tr.append(th); }
  host.append(tr);
  rows.forEach((r, i) => {
    const row = document.createElement('tr');
    const c = cls(i);
    if (c) row.className = c;
    for (const v of r) { const td = document.createElement('td'); td.textContent = v; row.append(td); }
    host.append(row);
  });
}

const dayFmt = (days) => (i) => { const d = days[Math.round(i)]; return d ? d.slice(5) : ''; };

function render() {
  const r = state.result, y = r.year, P = y.prices, S = y.strategies, it = y.it, site = r.site;
  $('#current-scenario').textContent = r.scenario.label;
  if (state.desc?.title) { $('header h1').textContent = state.desc.title; document.title = `Power Sim: ${state.desc.title}`; }
  $('#desc').textContent = r.scenario.description;

  // the answer
  const best = Object.entries(S).filter(([k]) => k !== 'flat').sort((a, b) => b[1].net - a[1].net)[0];
  const sw = r.swing.rows.find((x) => x.scenario === 'steady');
  const sws = r.swing.rows.find((x) => x.scenario === 'steady-smoothed');
  const ev = r.frequency.events;
  $('#answer').innerHTML =
    `Training flat out, the site draws <b>${fix(y.grid_at_training_kw / 1000, 1)} MW</b> and uses <b>${fix(S.flat.energy_mwh / 1000, 1)} GWh</b> ` +
    `over the year, costing <b>${M(S.flat.cost)}</b> at TAS1 spot prices (<b>$${fix(S.flat.avg_price, 1)}/MWh</b>). ` +
    `The best price response here is <b>${best[1].label.toLowerCase()}</b>: it saves <b>${M(best[1].saving)}</b> and gives up ` +
    `<b>${M(best[1].value_lost)}</b> of GPU time, net <b>${M(best[1].net)}</b>. ` +
    `In lock-step, the job swings the site's grid draw by <b>${fix(sw.layers[0].swing_mw, 1)} MW</b> in 5 s; every smoothing layer ` +
    `together leaves <b>${fix(sws.layers[3].swing_mw, 2)} MW</b>.` +
    (ev.length ? ` In the deepest recorded frequency event (${fix(ev[0].min_hz, 3)} Hz) the UPS batteries could take ` +
      `<b>${fix(ev[0].peak_mw, 1)} MW</b> off the grid using <b>${fix(ev[0].battery_pct, 1)} %</b> of their energy.` : '');

  // the site
  $('#site').textContent = site.source;
  const L = y.losses_at_training;
  table($('#site-table'), ['', 'Value'], [
    [site.block_label || 'Blocks', fix(site.blocks)],
    ['GB300 NVL72 racks / GPUs', `${fix(r.params.racks)} / ${fix(it.gpus)}`],
    ['Rack maximum, all racks', `${fix(it.max_kw / 1000, 2)} MW`],
    ['Steady training (with GPU floor if on)', `${fix(it.train_kw / 1000, 2)} MW (${fix(it.train_frac * 100, 1)} % of max)`],
    ['Network, storage, management racks', `${fix(it.support_kw / 1000, 2)} MW`],
    ['Losses at training: shelves / UPS / transformers', `${fix(L.shelf_kw)} / ${fix(L.ups_kw)} / ${fix(L.tx_kw)} kW`],
    ['Grid draw while training', `${fix(y.grid_at_training_kw / 1000, 2)} MW`],
    ['UPS: Galaxy VXL 1 MW', `${fix(site.ups_units)} units, battery ${fix(y.battery.kwh)} kWh`],
    ['Time the job is down (interruptions)', `${fix(it.down_fraction * 100, 1)} %`],
  ]);

  // strategies
  const order = ['flat', 'cap', 'pause', 'shave', 'combined'];
  table($('#strategies'),
    ['Strategy', 'Energy GWh', 'Cost', '$/MWh paid', 'Saving', 'GPU-h lost vs flat', 'Value lost', 'Net', 'Capped / paused / shaved intervals', 'Battery cycles'],
    order.map((k) => {
      const s = S[k];
      return [s.label, fix(s.energy_mwh / 1000, 2), M(s.cost), fix(s.avg_price, 1), M(s.saving),
        fix(s.lost_gpu_h - S.flat.lost_gpu_h), M(s.value_lost), M(s.net),
        `${fix(s.cap_intervals)} / ${fix(s.pause_intervals)} / ${fix(s.shave_intervals)}`, fix(s.battery_cycles, 1)];
    }), (i) => (order[i] === best[0] ? 'cfg' : ''));

  // daily cost
  const days = S.flat.daily.map((d) => d.day);
  const xi = days.map((_, i) => i);
  plot($('#daily'), {
    unit: '$/day', xFmt: dayFmt(days), height: 220, series: [
      { label: 'Train flat out', color: COL.flat, x: xi, y: S.flat.daily.map((d) => d.cost) },
      { label: 'Cap, pause and shave', color: COL.combined, x: xi, y: S.combined.daily.map((d) => d.cost) },
    ],
  });

  // ambient over the same days
  const W = y.weather;
  $('#weather-panel').hidden = !W;
  if (W) {
    const wd = W.daily.map((d) => d.day), wx = wd.map((_, i) => i);
    const h = W.hottest;
    $('#weather-note').textContent =
      `${W.label}. ${fix(W.days)} of ${fix(W.days_in_year)} price days have weather. Hottest: ${h.day}, ` +
      `${fix(h.t_max, 1)} °C, cooling ${fix(h.mech_pct, 2)} % of IT that day. ` +
      (W.used_for_cooling ? 'The cooling load uses this weather hour by hour. '
        : 'Shown for comparison: the cooling setting does not use it. ') +
      `Correlation of daily mean temperature with daily mean price ${fix(W.corr_temp_price, 2)}` +
      (W.corr_temp_demand != null ? `, with Tasmanian demand ${fix(W.corr_temp_demand, 2)}` : '') + `. Source: ${W.source}.`;
    plot($('#weather-t'), {
      unit: '°C', xFmt: dayFmt(wd), height: 200, series: [
        { label: 'Daily highest', color: COL.flat, x: wx, y: W.daily.map((d) => d.t_max) },
        { label: 'Daily mean', color: '#9aa5aa', x: wx, y: W.daily.map((d) => d.t_mean), width: 1 },
        { label: 'Daily lowest', color: COL.hi, x: wx, y: W.daily.map((d) => d.t_min) },
      ],
    });
    const fd2 = new Map(S.flat.daily.map((d) => [d.day, d.mw]));
    plot($('#weather-mw'), {
      unit: 'MW', xFmt: dayFmt(wd), height: 160, series: [
        { label: 'Site grid draw, train flat out (daily mean)', color: COL.combined, x: wx, y: W.daily.map((d) => fd2.get(d.day)) },
      ],
    });
    plot($('#weather-cool'), {
      unit: 'MW', xFmt: dayFmt(wd), height: 160, series: [
        { label: 'Site cooling power at training load (daily mean)', color: COL.hi, x: wx, y: W.daily.map((d) => d.cooling_mw) },
      ],
    });
    if (W.daily.some((d) => d.demand_mw != null)) {
      plot($('#weather-dem'), {
        unit: 'MW', xFmt: dayFmt(wd), height: 160, series: [
          { label: 'Tasmanian demand (daily mean)', color: '#7d6bb5', x: wx, y: W.daily.map((d) => d.demand_mw) },
        ],
      });
    } else $('#weather-dem').replaceChildren();
    plot($('#weather-p'), {
      unit: '$/MWh', xFmt: dayFmt(wd), height: 160, yMin: Math.min(0, ...W.daily.map((d) => d.price)), series: [
        { label: 'TAS1 daily mean price', color: COL.price, x: wx, y: W.daily.map((d) => d.price) },
      ],
    });
  }

  // price duration and months
  $('#price-note').textContent =
    `${P.first} to ${P.last} (AEST market time), ${fix(P.intervals)} intervals. Mean $${fix(P.mean, 1)}, median $${fix(P.p50, 1)}, ` +
    `95th percentile $${fix(P.p95, 1)}, highest $${fix(P.max)}, lowest $${fix(P.min)}. ${fix(P.above_300)} intervals at $300 or more, ` +
    `${fix(P.above_1000)} at $1,000 or more, ${fix(P.negative)} negative. The chart is clipped at $400; the top intervals are in the table below.`;
  plot($('#duration'), {
    unit: '$/MWh', yMax: 400, yMin: Math.max(-200, P.min), height: 200, xFmt: (v) => `${fix(v)} %`,
    series: [{ label: 'TAS1 price, sorted', color: COL.price, x: P.duration.map((d) => d.pct), y: P.duration.map((d) => Math.min(400, d.price)) }],
  });
  table($('#monthly'), ['Month', 'Mean price', 'Energy MWh', 'Cost, flat out', 'Cost, all responses'],
    P.monthly_mean.map((m, i) => [m.month, `$${fix(m.mean, 1)}`, fix(S.flat.monthly[i]?.mwh), M(S.flat.monthly[i]?.cost), M(S.combined.monthly[i]?.cost)]));

  // frequency
  const F = r.frequency, FY = F.year;
  if (FY && FY.daily) {
    $('#freq-note').textContent =
      `${FY.first} to ${FY.last}, ${fix(FY.minutes)} minutes. Lowest ${fix(FY.lowest_hz, 3)} Hz, highest ${fix(FY.highest_hz, 3)} Hz. ` +
      `${fix(FY.below_trigger_min)} minutes dipped below ${fix(r.params.ffr_trigger_hz, 2)} Hz, ${fix(FY.below_49_5_min)} below 49.5 Hz, ` +
      `${fix(FY.above_50_15_min)} rose above 50.15 Hz. Each day's lowest and highest reading.`;
    const fd = FY.daily.map((d) => d.day), fx = fd.map((_, i) => i);
    plot($('#freq-year'), {
      unit: 'Hz', xFmt: dayFmt(fd), height: 200, series: [
        { label: 'Daily lowest', color: COL.lo, x: fx, y: FY.daily.map((d) => d.min) },
        { label: 'Daily highest', color: COL.hi, x: fx, y: FY.daily.map((d) => d.max) },
      ],
    });
  } else {
    $('#freq-note').textContent = 'No frequency summary in this dataset.';
    $('#freq-year').replaceChildren();
  }
  table($('#events'), ['Event', 'Start', 'Lowest Hz', 'Highest Hz', 's below trigger', 'FFR peak MW', 'Battery used kWh', '% of battery'],
    F.events.map((e) => [e.name, e.start, fix(e.min_hz, 3), fix(e.max_hz, 3), fix(e.below_trigger_s), fix(e.peak_mw, 1), fix(e.energy_kwh, 1), fix(e.battery_pct, 2)]));
  const sel = $('#event');
  sel.replaceChildren(...F.events.map((e, i) => { const o = document.createElement('option'); o.value = i; o.textContent = `${e.name} (${fix(e.min_hz, 3)} Hz)`; return o; }));
  if (F.events.length) {
    state.event = Math.min(state.event, F.events.length - 1);
    sel.value = state.event;
    const e = F.events[state.event];
    plot($('#event-hz'), { unit: 'Hz', height: 180, series: [
      { label: 'Tasmanian frequency', color: COL.hz, x: e.t, y: e.hz },
      { label: 'FFR trigger', color: '#9aa5aa', x: [e.t[0], e.t[e.t.length - 1]], y: [r.params.ffr_trigger_hz, r.params.ffr_trigger_hz], dash: '4 3', width: 1 },
    ] });
    plot($('#event-mw'), { unit: 'MW', height: 180, yMin: 0, series: [
      { label: 'Site grid draw, no response', color: COL.none, x: [e.t[0], e.t[e.t.length - 1]], y: [F.grid_mw, F.grid_mw], dash: '4 3' },
      { label: 'Site grid draw with UPS FFR', color: COL.combined, x: e.t, y: e.grid_mw },
      { label: 'UPS battery carrying load', color: COL.ffr, x: e.t, y: e.ffr_mw },
    ] });
  } else {
    $('#event-hz').replaceChildren();
    $('#event-mw').replaceChildren();
  }

  // swing
  $('#swing-note').textContent = r.swing.note + ' Swing: largest peak-to-peak in any 5 s. Ramp: largest rise in any 1 s.';
  const lab = { none: 'No smoothing', gpu: '+ GPU floor', shelf: '+ shelf storage', ups: '+ UPS smoothing' };
  table($('#swing'), ['Scenario', ...r.swing.rows[0].layers.map((l) => `${lab[l.id] ?? l.label}: swing MW / ramp MW/s`)],
    r.swing.rows.map((row) => [row.label, ...row.layers.map((l) => `${fix(l.swing_mw, 2)} / ${fix(l.ramp_up_mw_s, 2)}`)]));

  // sources
  const D = r.data || {};
  const src = $('#sources');
  src.replaceChildren();
  const add = (t) => { const p = document.createElement('p'); p.textContent = t; src.append(p); };
  add('Prices: AEMO, TAS1 regional reference price at 5 minutes (aemo.com.au aggregated price and demand data). The latest 365 days in the dataset.');
  const fq = D.frequency || D.freq;
  if (fq) {
    add(`Frequency: AEMO ${fq.source_table ?? 'NEMweb'}, Tasmania, 4-second samples. ` +
      'Per-minute lowest and highest over the same 365 days, and the 20 largest excursions at full resolution.');
  }
  add('Site: four Schneider Electric RD110 blocks (public reference design) with an assumed 110/11 kV connection; rack layout by dcforge from the NVIDIA DGX SuperPOD GB300 reference architecture.');
  add('Training power: the TrainingJob component (GB300 NVL72 at 142 kW, 2 s iterations). Throughput under a power cap is taken as linear in power above idle, which overstates the loss.');
  add('Every other assumption is a setting on the left, with its basis in the code (power-sim/model/dtpower/sims/site_year.py).');
}

// ── settings and running ────────────────────────────────────────────────────

function settingsPanel() {
  const host = $('#tg-settings');
  host.replaceChildren();
  const c = controls(state.desc.schema, state.params, (key, value) => { state.params[key] = value; rerun(); }, { help: true });
  if (!state.live) c.el.querySelectorAll('input,select').forEach((e) => { e.disabled = true; });
  host.append(c.el);
  if (!state.live) {
    const p = document.createElement('p');
    p.className = 'src';
    p.textContent = 'Static copy: these are the scenario\'s settings. Run ./serve.sh to change them.';
    host.prepend(p);
  }
}

let timer = null, ticket = 0;
function rerun(delay = 250) {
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
      status(`${fix((performance.now() - t0) / 1000, 1)} s`);
    } catch (e) {
      status(e.message, true);
    }
  }, delay);
}

function pick(id) {
  state.scenario = state.desc.scenarios.find((s) => s.id === id);
  state.params = resolve(state.desc.schema, state.scenario.params ?? {});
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
  $('#event').addEventListener('change', (e) => { state.event = Number(e.target.value); render(); });
  pick(sel.value);
  let w = 0;
  new ResizeObserver(() => { const nw = $('.stack').clientWidth; if (state.result && Math.abs(nw - w) > 4) { w = nw; render(); } }).observe($('.stack'));
}

main();
