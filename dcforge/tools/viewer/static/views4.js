/* ref-arch viewer extension: management-plane sizing and storage (TOOLKIT.md section 11), SU helpers. */
(function () {
'use strict';
const RA = window.RA = window.RA || {};
(RA.ext = RA.ext || []).push(function (X, C) {
  const {L, S, dev, racks, rackBy, esc, fmt, fx, pct, by} = C;
  const M = L.mgmt || null, ST = L.storage || null;
  const PAL = ['var(--gpu)', 'var(--c2)', 'var(--eth)', 'var(--oob)', 'var(--stor)', 'var(--srv)', 'var(--ib)', 'var(--pwr)'];
  const chk = c => `<tr><td><span class="st ${C.statusCls(c.status)}">${C.statusIcon(c.status)} ${esc(c.status)}</span></td><td>${esc(c.check)}<div class="note">${esc(c.detail || '')}</div></td></tr>`;
  const lvl = l => { l = String(l || ''); const [k, rest] = l.split(':');
    const col = k === 'recommended' ? 'var(--good)' : k === 'ra_spec' ? 'var(--gpu)' : k === 'formula' ? 'var(--eth)' : k === 'minimum' ? 'var(--warn)' : 'var(--bad)';
    const name = {recommended: 'recommended', ra_spec: 'RA spec', formula: 'formula', minimum: 'minimum', estimate: 'estimate', unpublished: 'unpublished'}[k] || k;
    return `<span class="chip" style="color:${col};border-color:${col}" title="${esc(l)}">${esc(name)}${rest ? ' · ' + esc(rest) : ''}</span>`; };
  const spec = s => !s ? '<span class="note">not published</span>' : `<span class="mono">${s.cpu_cores != null ? fmt(s.cpu_cores, 0) + ' c' : 'CPU not published'} · ${s.ram_gb != null ? fmt(s.ram_gb, 0) + ' GB' : 'RAM not published'} · ${s.disk_gb != null ? fmt(s.disk_gb / (s.disk_gb >= 2000 ? 1000 : 1), 1) + (s.disk_gb >= 2000 ? ' TB' : ' GB') : 'disk not published'}</span>`;
  const plc = p => `<span class="chip" style="${p === 'vm' ? 'color:var(--gpu)' : p === 'appliance' ? 'color:var(--c2)' : ''}">${esc({vm: 'VM', 'bare-metal': 'bare metal', appliance: 'appliance', 'on-switch': 'on switch', 'per-gpu-node': 'on each GPU node'}[p] || p)}</span>`;
  const toolName = t => (((L.software || {}).tools || {})[t] || {}).name || String(t).replace(/_/g, ' ');

  /* ---------- management plane ---------- */
  function mgmtView() {
    if (!M) return '';
    const T = M.totals || {}, inst = M.instances || [], tools = by(inst, i => i.tool);
    const tcol = {}; Object.keys(tools).forEach((t, i) => { tcol[t] = PAL[i % PAL.length]; });
    const physical = inst.filter(i => i.placement !== 'vm');
    const cards = Object.entries(tools).map(([t, l]) => {
      const roles = by(l, i => i.role);
      return `<div class="card" style="border-top:3px solid ${tcol[t]}"><h3 style="color:var(--ink)">${esc(toolName(t))} <span class="note" style="text-transform:none;letter-spacing:0">${esc(l[0].layer || '')}</span></h3>
        ${Object.entries(roles).map(([r, rl]) => { const i = rl[0];
          return `<div style="border-top:1px solid var(--rule-2);padding:6px 0"><div style="display:flex;gap:6px;flex-wrap:wrap;align-items:center"><b>${esc(r)}</b> <span class="mono">× ${rl.length}${i.of && i.of !== rl.length ? ' of ' + i.of : ''}</span> ${plc(i.placement)} ${lvl(i.level_used)}</div>
            <div style="margin-top:3px">${spec(i.spec)} <span class="note">per instance · ${i.band && i.band.min != null ? 'band ' + esc(`${i.band.by} ${i.band.min}-${i.band.max}`) : ''}</span></div>
            <div class="note">runs on ${[...new Set(rl.map(x => x.host))].map(h => dev[h] ? `<a class="lnk" data-dev="${esc(h)}">${esc(h)}</a>` : esc(h || '—')).join(', ')}${i.virtualisation ? ' · VM support: ' + esc(i.virtualisation) : ''}${i.note ? ' · ' + esc(i.note) : ''}${i.src ? ' · src ' + esc([].concat(i.src).join(', ')) : ''}</div></div>`; }).join('')}</div>`;
    }).join('');
    const hv = M.hypervisor_hosts;
    return `<div class="sec-h" style="margin-top:24px"><h2>Management plane</h2><span class="note">${esc(M.deploy || '')}${M.hypervisor ? ' on ' + esc(M.hypervisor) : ''} · sizing ${esc(M.sizing || '')} · HA ${M.ha ? 'on' : 'off'} · scale ${Object.entries(M.scale || {}).filter(([k, v]) => typeof v === 'number').map(([k, v]) => `${k.replace(/_/g, ' ')} ${fmt(v, 0)}`).join(' · ')}</span></div>
      <div class="tiles">${[['Servers', fmt(T.servers, 0)], ['Rack units', fmt(T.ru, 0) + '<small>U</small>'], ['Nameplate', T.power_kw_nameplate != null ? fx(T.power_kw_nameplate, 1) + '<small>kW</small>' : '—'], ['vCPU / cores', fmt(T.vcpu, 0)], ['RAM', fmt((T.ram_gb || 0) / 1024, 1) + '<small>TB</small>'], ['VMs', fmt((M.vms || []).length, 0)], ['Kept physical', fmt(physical.length, 0)]].map(([k, v]) => `<div><div class="k">${k}</div><div class="v">${v}</div></div>`).join('')}</div>
      ${hv ? hvView(hv, tcol) : ''}
      ${physical.length ? `<div class="card" style="margin-bottom:16px;padding:0;overflow:auto"><h3 style="padding:12px 14px 0">${M.deploy === 'virtualised' ? 'Kept physical, and why' : 'Bare-metal instances'}</h3><table class="t"><tr><th>Tool / role</th><th>Placement</th><th>Why</th><th>Spec</th><th>Host</th></tr>${physical.map(i => `<tr><td><i class="sw" style="background:${tcol[i.tool]};display:inline-block"></i> ${esc(toolName(i.tool))} · ${esc(i.role)} ${i.n ? `<span class="note">${i.n}/${i.of}</span>` : ''}</td><td>${plc(i.placement)}</td><td class="note">${M.deploy === 'virtualised' ? esc(i.virtualisation === 'unsupported' ? 'vendor does not support a VM' : i.virtualisation === 'appliance-only' ? 'sold as an appliance only' : i.placement === 'on-switch' ? 'runs on the switches' : i.placement === 'per-gpu-node' ? 'agent on every GPU node' : (i.virtualisation || '')) : 'deploy: bare metal'}</td><td>${spec(i.spec)}</td><td>${dev[i.host] ? `<a class="lnk" data-dev="${esc(i.host)}">${esc(i.host)}</a>` : esc(i.host || '')}</td></tr>`).join('')}</table></div>` : ''}
      <div class="cols">${cards}</div>
      <div class="card" style="margin-top:16px;padding:0;overflow:auto"><h3 style="padding:12px 14px 0">Management server BOM</h3><table class="t"><tr><th>Model</th><th class="n">Qty</th><th>Role</th><th>Needed per server</th><th>Server ceiling</th><th>Devices</th></tr>${(M.servers || []).map(s => { const e = (L.equipment || {})[s.model] || {};
        return `<tr><td>${esc(e.vendor ? e.vendor + ' ' + (e.model || '') : s.model)}<div class="note mono">${esc(s.model)}</div></td><td class="n">${s.count}</td><td>${esc(s.role)}</td><td>${spec(s.spec_needed)}</td><td>${spec(s.spec_ceiling)}</td><td>${(s.device_ids || []).map(d => `<a class="lnk" data-dev="${esc(d)}">${esc(d)}</a>`).join(' ')}</td></tr>`; }).join('')}</table></div>
      ${(M.checks || []).length ? `<div class="card" style="margin-top:16px;padding:0"><h3 style="padding:12px 14px 0">Management checks</h3><table class="t">${M.checks.map(chk).join('')}</table></div>` : ''}`;
  }
  function hvView(hv, tcol) {
    const vms = M.vms || [], hosts = [...new Set(vms.map(v => v.host))].sort((a, b) => a.localeCompare(b, undefined, {numeric: true}));
    for (let i = hosts.length + 1; hosts.length < (hv.count || 0); i++) hosts.push('HV' + i);
    const ph = hv.per_host || {}, ov = hv.overhead || {};
    const capR = (ph.ram_gb || 1) - (ov.ram_gb || 0), capC = (ph.cores || 1) - (ov.cpu_cores || 0);
    const W = 150, H = 260, gap = 18, roleCount = by(vms, v => v.tool + '/' + v.role);
    const rkeys = Object.keys(roleCount), rcol = k => PAL[rkeys.indexOf(k) % PAL.length];
    let s = `<svg class="pw-svg" viewBox="0 0 ${hosts.length * (W + gap) + 10} ${H + 70}" width="${hosts.length * (W + gap) + 10}" height="${H + 70}">`;
    hosts.forEach((h, i) => {
      const x = 5 + i * (W + gap), l = vms.filter(v => v.host === h);
      const ram = l.reduce((a, v) => a + (v.ram_gb || 0), 0), cpu = l.reduce((a, v) => a + (v.vcpu || 0), 0);
      s += `<rect x="${x}" y="20" width="${W}" height="${H}" rx="4" fill="var(--sheet-2)" stroke="var(--ink-3)"/><text class="nl" x="${x + W / 2}" y="13" text-anchor="middle" style="font-weight:600">${esc(h)}</text>`;
      let y = 20 + H;
      l.forEach(v => { const hh = Math.max(14, (v.ram_gb || 0) / capR * H) - 2; y -= hh + 2;
        const rep = (roleCount[v.tool + '/' + v.role] || []).length;
        s += `<g><rect x="${x + 4}" y="${y}" width="${W - 8}" height="${hh}" rx="2" fill="${rcol(v.tool + '/' + v.role)}" opacity=".85"/><text class="nl" x="${x + 8}" y="${y + 11}" style="fill:#fff;stroke:none;font-weight:600">${esc(C.esc((v.role || '').slice(0, 18)))}${rep > 1 ? ' ⧉' : ''}</text><title>${esc(v.name)} · ${fmt(v.vcpu, 0)} vCPU · ${fmt(v.ram_gb, 0)} GB · ${fmt(v.disk_gb, 0)} GB disk${rep > 1 ? ' · ' + rep + ' replicas on separate hosts' : ''}</title></g>`; });
      const bar = (yy, v, lab) => `<rect x="${x}" y="${yy}" width="${W}" height="7" rx="2" fill="var(--rule-2)"/><rect x="${x}" y="${yy}" width="${Math.min(W, W * v)}" height="7" rx="2" fill="${v > 1 ? 'var(--bad)' : v > .8 ? 'var(--warn)' : 'var(--gpu)'}"/><text class="nl" x="${x}" y="${yy + 18}">${lab} ${pct(v)}</text>`;
      s += bar(H + 28, ram / capR, 'RAM') + bar(H + 50, cpu / capC, 'vCPU');
    });
    s += '</svg>';
    const d = hv.demand || {}, c = hv.capacity || {}, cf = hv.capacity_after_failure || {};
    const head = (k, u) => `<tr><td>${k}</td><td class="n">${fmt(d[u], 0)}</td><td class="n">${fmt(c[u], 0)}</td><td class="n">${fmt(cf[u], 0)}</td><td>${cf[u] != null && d[u] != null ? (d[u] <= cf[u] ? `<span class="st ok">✓ ${pct(1 - d[u] / cf[u])} headroom</span>` : '<span class="st bad">✕ short</span>') : ''}</td></tr>`;
    return `<div class="card" style="margin-bottom:16px"><h3>Virtualisation · ${esc(hv.hypervisor)} on ${fmt(hv.count, 0)} × ${esc(hv.server)} (${fmt(ph.cores, 0)} cores, ${fmt(ph.ram_gb, 0)} GB each; overhead ${fmt(ov.cpu_cores, 0)} c / ${fmt(ov.ram_gb, 0)} GB, ${esc(ov.conf || '')})</h3>
      <div style="overflow:auto">${s}</div>
      <div class="legend" style="margin:6px 0 10px">${rkeys.map(k => `<span><i class="sw" style="background:${rcol(k)}"></i>${esc(toolName(k.split('/')[0]))} · ${esc(k.split('/')[1])} ×${roleCount[k].length}</span>`).join('')}<span class="note">block height = VM RAM against the host's usable RAM · ⧉ = role with replicas, placed on separate hosts</span></div>
      <table class="pw" style="max-width:560px"><tr><th></th><th>demand</th><th>capacity</th><th>after a host failure</th><th></th></tr>${head('vCPU', 'vcpu')}${head('RAM GB', 'ram_gb')}${d.disk_gb != null ? head('Disk GB', 'disk_gb') : ''}</table>
      <div class="note" style="margin-top:6px">quorum: min ${hv.quorum ? hv.quorum.min_hosts : '—'} hosts ${hv.quorum && hv.quorum.ok ? '✓' : ''} · ${esc(String(hv.basis || '').split('\n')[0])}</div></div>`;
  }
  X.mgmt = {view: mgmtView, hv: hvView};

  /* ---------- storage ---------- */
  function storageView() {
    if (!ST) return `<div class="empty">No storage block in this layout (section 11).</div>`;
    const n = ST.nodes || {}, rq = ST.required || {}, pv = ST.provided || {}, pn = ST.per_node || {};
    const e = (L.equipment || {})[ST.equipment] || {};
    const drivers = [['by_capacity', 'Capacity'], ['by_read', 'Read throughput'], ['by_write', 'Write throughput'], ['vendor_min', 'Vendor minimum']];
    const max = Math.max(1, n.chosen || 0, ...drivers.map(([k]) => n[k] || 0));
    const bars = drivers.map(([k, lab]) => { const v = n[k], on = n.driver && k.includes(n.driver.replace('by_', '').replace('vendor_min', 'vendor_min'));
      return `<div style="display:grid;grid-template-columns:150px 1fr 50px;gap:8px;align-items:center;margin:4px 0"><span style="${on ? 'font-weight:600' : ''}">${lab}${on ? ' ◀ decides' : ''}</span><div style="height:14px;background:var(--rule-2);border-radius:2px;position:relative">${v != null ? `<i style="position:absolute;left:0;top:0;bottom:0;width:${100 * v / max}%;background:${on ? 'var(--stor)' : 'var(--ink-3)'};border-radius:2px;opacity:${on ? 1 : .5}"></i>` : ''}<i style="position:absolute;left:${100 * (n.chosen || 0) / max}%;top:-3px;bottom:-3px;width:2px;background:var(--ink)"></i></div><span class="mono">${v == null ? 'n/a' : v}</span></div>`; }).join('');
    const vs = (lab, r, p, u) => `<tr><td>${lab}</td><td class="n">${r == null ? '<span class="note">not given</span>' : fmt(r, 1) + ' ' + u}</td><td class="n">${fmt(p, 1)} ${u}</td><td>${r == null ? '' : p >= r ? `<span class="st ok">✓ +${pct(p / r - 1)}</span>` : '<span class="st bad">✕ short</span>'}</td></tr>`;
    const sc = (L.cables || []).filter(c => (ST.device_ids || []).includes(c.a) || (ST.device_ids || []).includes(c.b));
    const byF = by(sc, c => c.fabric || c.kind);
    return `<div class="sec-h"><h2>Storage · ${esc(e.vendor ? e.vendor + ' ' + (e.model || '') : ST.system)}</h2><span class="note">${esc(ST.system)} · drive config ${esc(ST.drive_config || '')} · ${fmt(ST.gpus, 0)} GPUs</span></div>
      ${ST.tb_per_gpu && ST.tb_per_gpu.v == null ? `<div class="card" style="border-color:var(--warn);margin-bottom:12px"><b style="color:var(--warn)">Capacity not sized.</b> <span class="note">${esc(ST.tb_per_gpu.basis || 'no TB per GPU given')}. Set storage TB per GPU in the builder (request storage.tb_per_gpu).</span></div>` : ''}
      <div class="tiles">${[['Nodes', `${fmt(n.chosen, 0)}`, `decided by ${esc(String(n.driver || '').replace(/_/g, ' '))}`], ['Usable', `${fmt(pv.usable_tb, 0)}<small>TB</small>`, `${fx(pn.usable_tb, 1)} TB per node`], ['Read', `${fmt(pv.read_gbs, 0)}<small>GB/s</small>`, `${fx(pn.read_gbs, 1)} per node`], ['Write', `${fmt(pv.write_gbs, 0)}<small>GB/s</small>`, `${fx(pn.write_gbs, 1)} per node`], ['Rack space', `${fmt(ST.ru, 0)}<small>U</small>`, `racks ${(ST.racks || []).join(', ')}`], ['Power', `${fx((ST.power || {}).max_kw, 1)}<small>kW max</small>`, `${fx((ST.power || {}).typical_kw, 1)} kW typical`], ['Weight', `${fmt(ST.weight_kg, 0)}<small>kg</small>`, '']].map(([k, v, s2]) => `<div><div class="k">${k}</div><div class="v">${v}</div><div class="s">${s2}</div></div>`).join('')}</div>
      <div class="cols"><div class="card"><h3>What decides the node count</h3>${bars}<div class="note" style="margin-top:6px">black line = nodes chosen (${fmt(n.chosen, 0)}${n.spare ? ', incl. ' + n.spare + ' spare' : ''}; increment ${n.increment || 1})</div></div>
      <div class="card"><h3>Provided vs required</h3><table class="t"><tr><th></th><th class="n">Required</th><th class="n">Provided</th><th></th></tr>${vs('Usable capacity', rq.usable_tb, pv.usable_tb, 'TB')}${vs('Read', rq.read_gbs, pv.read_gbs, 'GB/s')}${vs('Write', rq.write_gbs, pv.write_gbs, 'GB/s')}</table>
        <div class="note" style="margin-top:6px">per GPU: ${ST.tb_per_gpu && ST.tb_per_gpu.v != null ? fx(ST.tb_per_gpu.v, 2) + ' TB' : 'capacity not given'} · read ${fx((ST.perf_gbs_per_gpu || {}).read, 3)} / write ${fx((ST.perf_gbs_per_gpu || {}).write, 3)} GB/s (${esc((ST.perf_gbs_per_gpu || {}).tier || '')} tier; ${esc([].concat((ST.perf_gbs_per_gpu || {}).src || []).join(', '))})</div>
        <div class="note">efficiency: ${esc((pn.efficiency || {}).basis || '')} · HA: ${esc((ST.ha || {}).failures_tolerated || '')}</div></div></div>
      <div class="cols" style="margin-top:16px"><div class="card" style="padding:0"><h3 style="padding:12px 14px 0">Fabric links</h3><table class="t"><tr><th>Fabric</th><th class="n">Links</th><th>Speed</th></tr>${Object.entries(byF).map(([f, l]) => `<tr><td>${esc(RA.fabLabel ? RA.fabLabel(f) : f)}</td><td class="n">${l.length}</td><td class="mono">${[...new Set(l.map(c => c.speed_gbps).filter(Boolean))].map(x => x + 'G').join('/')}</td></tr>`).join('')}${(ST.ports || []).map(p => `<tr class="sub"><td colspan="3">ports from the system: ${p.count} × ${p.speed_gbps}G to ${esc(p.fabric || '')}</td></tr>`).join('')}</table></div>
      <div class="card"><h3>Nodes</h3><div class="legend">${(ST.device_ids || []).map(d => `<a class="chip click" data-dev="${esc(d)}">${esc(d)}</a>`).join('')}</div></div></div>
      ${(ST.checks || []).length ? `<div class="card" style="margin-top:16px;padding:0"><h3 style="padding:12px 14px 0">Storage checks</h3><table class="t">${ST.checks.map(chk).join('')}</table></div>` : ''}`;
  }
  X.storage = {view: storageView, devices: new Set((ST && ST.device_ids) || [])};
});
})();
