/* ref-arch viewer extension: thermal status badge and Thermal tab (TOOLKIT.md section 12). The page never runs
   anything: the twin and CFD commands are shown for copying. */
(function () {
'use strict';
const RA = window.RA = window.RA || {};
(RA.ext = RA.ext || []).push(function (X, C) {
  const {L, esc, fmt, fx, pct} = C;
  const T = L.thermal; if (!T) return;
  const COL = {'not-run': 'var(--ink-3)', 'twin-estimate': '#f2a600', 'cfd-run': 'var(--good)', stale: 'var(--bad)'};
  const LAB = {'not-run': 'CFD NOT RUN', 'twin-estimate': 'TWIN ESTIMATE', 'cfd-run': 'CFD RUN', stale: 'THERMAL STALE'};
  const runs = T.runs || [], last = runs.slice().sort((a, b) => String(b.date).localeCompare(String(a.date)))[0];
  // header badge
  setTimeout(() => {
    const eb = C.root.querySelector('.eyebrow'); if (!eb || eb.querySelector('.tag.th')) return;
    const b = document.createElement('a'); b.className = 'tag th'; b.dataset.tab = 'thermal'; b.style.cssText = `color:${COL[T.status] || ''};border-color:${COL[T.status] || ''};cursor:pointer`;
    b.textContent = (LAB[T.status] || T.status) + (last ? ' · ' + String(last.date).slice(0, 10) : '');
    b.title = `${T.status_label || ''}\ninput ${T.input_hash || ''}${last ? `\nlatest: ${last.kind} ${last.date} (${last.tool || ''})` : ''}`;
    eb.appendChild(b);
  }, 0);
  const copyBtn = txt => `<button class="chip click" data-copy="${esc(txt)}" title="Copy to clipboard">copy</button>`;
  document.addEventListener('click', ev => { const b = ev.target.closest('[data-copy]'); if (!b) return; navigator.clipboard && navigator.clipboard.writeText(b.dataset.copy).then(() => { b.textContent = 'copied'; setTimeout(() => { b.textContent = 'copy'; }, 1200); }); });

  function view() {
    const lim = T.limit || {}, is = T.inputs_summary || {}, pr = T.per_rack || {};
    const rows = Object.entries(pr).sort((a, b) => (a[1].margin_c ?? 99) - (b[1].margin_c ?? 99));
    const P = T.placement, pb = P && P.before || {}, pa = P && P.after || {};
    const prow = (k, lab, d = 1) => pb[k] == null && pa[k] == null ? '' : `<tr><td>${lab}</td><td class="n">${fmt(pb[k], d)}</td><td class="n">${fmt(pa[k], d)}</td><td class="n" style="color:${pa[k] < pb[k] ? 'var(--good)' : pa[k] > pb[k] ? 'var(--bad)' : ''}">${pb[k] ? pct(pa[k] / pb[k] - 1) : '—'}</td></tr>`;
    const pods = ((T.case || {}).pods) || [];
    const cmdBlock = (lab, cmd, note) => cmd ? `<div style="margin:8px 0"><div style="display:flex;justify-content:space-between;align-items:center"><b>${lab}</b>${copyBtn(cmd)}</div><pre class="cmd">${esc(cmd)}</pre>${note ? `<div class="note">${note}</div>` : ''}</div>` : '';
    return `<div class="sec-h"><h2>Thermal</h2><span class="st" style="color:${COL[T.status]};border-color:${COL[T.status]}">${esc(LAB[T.status] || T.status)}</span><span class="note">${esc(T.status_label || '')} · inputs ${esc(T.input_hash || '')}</span></div>
      <div class="tiles">${[['Air load', fmt(is.air_kw, 0) + '<small>kW</small>', `${fmt(is.airflow_m3s, 1)} m³/s · ${fmt(is.airflow_cfm, 0)} CFM`], ['Supply', fx(is.supply_temp_c, 1) + '<small>°C</small>', `design ΔT ${fmt(is.design_delta_t_k, 0)} K`], ['Inlet limit', fx(lim.max_c, 1) + '<small>°C</small>', `${esc(lim.class || '')} ${esc(lim.basis || '')}`], ['Verdict', esc(T.verdict || '—'), (T.hot_spots || []).length ? 'hot spots ' + esc(T.hot_spots.join(', ')) : ''], ['Worst margin', rows.length ? fx(rows[0][1].margin_c, 1) + '<small>K</small>' : '—', rows.length ? esc(rows[0][0]) + (rows[0][1].stale ? ' (stale)' : '') : ''], ['Containment', esc(is.containment || ''), `${is.pods || 0} pod${is.pods === 1 ? '' : 's'} · ${(is.unpaired_rows || []).length} unpaired rows`]].map(([k, v, s]) => `<div><div class="k">${k}</div><div class="v">${v}</div><div class="s">${s}</div></div>`).join('')}</div>
      <div class="note" style="margin:-8px 0 14px">${esc(lim.source || '')}</div>
      <div class="cols"><div class="card" style="padding:0;overflow:auto"><h3 style="padding:12px 14px 0">Runs</h3><table class="t"><tr><th>Run</th><th>Kind</th><th>Date</th><th class="n">Max inlet</th><th class="n">Peak</th><th>Verdict</th><th>Inputs</th></tr>${runs.map(r => `<tr><td class="mono">${esc(r.id)}</td><td>${esc(r.kind)}</td><td class="mono">${esc(String(r.date || '').replace('T', ' ').slice(0, 16))}</td><td class="n">${fx(r.max_inlet_c, 1)}</td><td class="n">${fx(r.max_inlet_peak_c, 1)}</td><td>${esc(r.verdict || r.state || '')}</td><td>${r.current ? '<span class="st ok">✓ current</span>' : '<span class="st bad" title="' + esc(r.input_hash || '') + '">older inputs</span>'}</td></tr>${r.scenarios ? `<tr class="sub"><td colspan="7" class="note">${Object.entries(r.scenarios).map(([k, v]) => `${esc(k)}: ${fx(v.max_inlet_c, 1)} / ${fx(v.max_inlet_peak_c, 1)} °C ${esc(v.verdict || '')}`).join(' · ')}${r.note ? ' · ' + esc(r.note) : ''}</td></tr>` : ''}`).join('') || '<tr><td colspan="7" class="note">No twin or CFD run recorded for this layout.</td></tr>'}</table></div>
        <div class="card" style="padding:0;overflow:auto"><h3 style="padding:12px 14px 0">Coolers</h3><table class="t"><tr><th>Pod</th><th>Kind</th><th class="n">Modules</th><th class="n">kW total</th><th class="n">kW N-1</th><th>Redundancy</th></tr>${(is.coolers || []).map(c => `<tr><td>${esc(c.pod || '')}</td><td>${esc(c.kind)} · ${esc((c.ends || []).join('/'))}<div class="note">${esc((c.module || {}).name || '')}</div></td><td class="n">${c.modules_total}</td><td class="n">${fmt(c.capacity_kw_total, 0)}</td><td class="n">${fmt(c.capacity_kw_n_minus_1, 0)}</td><td>${esc(c.redundancy || '')}<div class="note">${esc(c.basis || '')}</div></td></tr>`).join('')}</table></div></div>
      <div class="cols" style="margin-top:16px"><div class="card" style="padding:0"><h3 style="padding:12px 14px 0">Inlet per rack (worst first)</h3><div style="max-height:360px;overflow:auto"><table class="t"><tr><th>Rack</th><th class="n">Inlet °C</th><th class="n">Peak °C</th><th class="n">Limit °C</th><th class="n">Margin K</th><th>Source</th></tr>${rows.map(([id, v]) => `<tr class="clk" data-rack="${esc(id)}"><td class="mono">${esc(id)}${(T.hot_spots || []).includes(id) ? ' <span class="chip" style="color:var(--accent)">hot spot</span>' : ''}</td><td class="n">${fx(v.inlet_c, 1)}</td><td class="n">${fx(v.inlet_peak_c, 1)}</td><td class="n">${fx(v.limit_c, 1)}</td><td class="n" style="color:${v.margin_c < 0 ? 'var(--bad)' : v.margin_c < (lim.hot_margin_k || 2) ? 'var(--warn)' : ''}">${fx(v.margin_c, 1)}</td><td class="note">${esc(v.source || '')}${v.stale ? ' · stale' : ''}</td></tr>`).join('')}</table></div></div>
        <div class="card"><h3>Air vs cable placement</h3>${P ? `<table class="pw"><tr><th></th><th>before</th><th>after</th><th>change</th></tr>${prow('cable_total_m', 'Cable total m', 0)}${prow('cable_max_m', 'Longest cable m')}${prow('air_cost_k', 'Air cost K', 2)}${prow('design_peak_rise_k', 'Design peak rise K')}${prow('n1_peak_rise_k', 'N-1 peak rise K')}${prow('max_design_inlet_peak_c', 'Max design peak inlet °C')}${prow('rack_scenarios_over_limit', 'Rack scenarios over limit', 0)}</table><div class="note" style="margin-top:6px">${(P.moved || []).length} racks moved · weights ${esc(JSON.stringify(P.weights || {}))} · ${esc(P.evaluator || '')}</div>` : '<div class="note">The air-load placement pass did not run for this layout (request thermal.placement.enabled).</div>'}</div></div>
      <div class="card" style="margin-top:16px;border-style:dashed"><h3>Run CFD <span class="note" style="text-transform:none;letter-spacing:0">· commands to copy; this page never runs anything</span></h3>
        ${pods.length ? pods.map(pd => { const c = pd.commands || {}, e = pd.estimate || {};
          return `<div style="border-top:1px solid var(--rule-2);padding-top:8px;margin-top:8px"><b>${esc(pd.pod)}</b> <span class="note mono">${esc(pd.case_dir || '')}</span>
            ${cmdBlock('1 · Twin estimate (seconds, local)', c.twin_headless, c.twin_interactive ? 'interactive: <span class="mono">' + esc(c.twin_interactive) + '</span>' : '')}
            ${cmdBlock('2 · Mesh smoke test (local)', c.cfd_mesh_smoke_local)}
            ${cmdBlock('3 · CFD on EC2', c.cfd_ec2, `≈ ${fmt(e.cells_est, 0)} cells on ${esc(e.instance || '?')}, about ${fmt(e.minutes_est, 0)} min, ≈ US$${fmt(e.usd_on_demand_est, 0)} on demand${e.basis ? ' · ' + esc(e.basis) : ''}`)}
            ${cmdBlock('4 · Register the result', c.register_after)}</div>`; }).join('')
          : `<div class="note">No CFD case has been written for this layout yet. Generate it with <span class="mono">tools/to_cfd.py out/&lt;layout&gt;/layout.json</span> ${copyBtn('python3 tools/to_cfd.py out/<layout>/layout.json')}, then run <span class="mono">tools/thermal.py twin out/&lt;layout&gt;/layout.json</span> ${copyBtn('python3 tools/thermal.py twin out/<layout>/layout.json')} for a twin estimate.</div>`}</div>`;
  }
  X.thermal = {view};
});
})();
