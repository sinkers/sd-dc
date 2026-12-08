/* ref-arch viewer extension: the Software section (TOOLKIT.md section 11.1). The MANAGEMENT stack only: overview
   diagram, physical management servers, the hypervisor cluster and the management services that run on them. The
   cluster (workload) stack (Slurm, user Kubernetes / Run:ai) is not defined yet and is shown as such. Reads
   layout.mgmt.{physical, clusters, hypervisor_hosts, vms, cluster_stack} as written by core.plan_clusters; draws
   nothing it cannot read from the layout. */
(function () {
'use strict';
const RA = window.RA = window.RA || {};
(RA.ext = RA.ext || []).push(function (X, C) {
  const {L, S, dev, esc, fmt, by} = C;
  const M = L.mgmt || null;
  const HH = M && M.hypervisor_hosts;
  const VIRT = !!HH;
  const CS = (M && M.cluster_stack) || null;
  const VIEWS = [['overview', 'Overview'], ['physical', 'Physical servers'], ['hv', 'Hypervisor cluster'], ['services', 'Management services'], ['stack', 'Stack']];
  const ALIAS = {clusters: 'services', vms: 'services'};
  const norm = k => { k = ALIAS[k] || k; return VIEWS.some(v => v[0] === k) ? k : 'overview'; };
  S.swv = norm(S.swv);
  const PAL = ['var(--gpu)', 'var(--c2)', 'var(--eth)', 'var(--oob)', 'var(--stor)', 'var(--srv)', 'var(--ib)', 'var(--pwr)'];
  const clusters = (M && M.clusters) || [];
  // VM services take the colours views4's hypervisor drawing gives their role (same palette, same order); the rest follow
  const vmKeys = Object.keys(by((M && M.vms) || [], v => v.tool + '/' + v.role));
  const ccol = {}; vmKeys.forEach((k, i) => { ccol[k] = PAL[i % PAL.length]; });
  clusters.filter(c => !(c.id in ccol)).forEach((c, i) => { ccol[c.id] = PAL[(vmKeys.length + i) % PAL.length]; });
  const vmCluster = {}; clusters.forEach(c => (c.members || []).forEach(m => { if (m.vm) vmCluster[m.vm] = c.id; }));
  // short names: catalogue names without their parenthesised detail; VMs without the umbrella tool prefix
  const short = n => String(n || '').split(' (')[0];
  const vmName = n => { const v = ((M && M.vms) || []).find(x => x.name === n); return v && n.startsWith(v.tool + '-') ? n.slice(v.tool.length + 1) : n; };
  const clName = c => `${short((c.tools[0] || {}).name || c.tool)} · ${c.role}`;
  const dlink = d => d && dev[d] ? `<a class="lnk" data-dev="${esc(d)}">${esc(d)}</a>` : esc(d || '—');
  const NP = '<span class="note" title="not published">not published</span>';
  const num = (v, u, d = 0) => v == null ? NP : `${fmt(v, d)}${u ? ' ' + u : ''}`;
  const disk = v => v == null ? NP : v >= 2000 ? `${fmt(v / 1000, 1)} TB` : `${fmt(v, 0)} GB`;
  const spec = s => !s ? NP : `<span class="mono">${s.cpu_cores == null ? 'CPU ' + NP : num(s.cpu_cores, 'cores')} · ${num(s.ram_gb, 'GB RAM')} · ${disk(s.disk_gb)}</span>`;
  const chk = c => `<tr><td><span class="st ${C.statusCls(c.status)}">${C.statusIcon(c.status)} ${esc(c.status)}</span></td><td>${esc(c.check)}<div class="note">${esc(c.detail || '')}</div></td></tr>`;
  const KIND = {k8s: ['Kubernetes', 'var(--gpu)'], 'ha-pair': ['HA pair', 'var(--eth)'], 'active-standby': ['active / standby', 'var(--eth)'],
    'quorum-set': ['quorum set', 'var(--c2)'], 'independent-replicas': ['independent replicas', 'var(--ink-2)'], replicas: ['replicas (HA model n/p)', 'var(--warn)'],
    standalone: ['standalone', 'var(--ink-3)']};
  const kindChip = k => { const [n, c] = KIND[k] || [k, 'var(--ink-2)']; return `<span class="chip" style="color:${c};border-color:${c}">${esc(n)}</span>`; };
  const pmark = (conf, basis) => RA.provMark ? RA.provMark(conf, {conf, note: basis}) : '';
  // wraps a figure so the EST switch can highlight it (app.css .pv-v); the glyph shows the same provenance inline
  const PCONF = {not_published: 'not published', partial: 'partly published', copied: 'copied from another reference architecture',
    estimate: 'estimate', derived: 'derived from published figures', published: 'published', allowance: 'allowance'};
  const pv = (conf, html, why) => !conf ? html : `<span class="pv-v pv-${esc(conf)}" title="${esc(PCONF[conf] || conf)}${why ? ': ' + esc(why) : ''}">${html}</span>${conf !== 'published' && conf !== 'not_published' ? ' ' + pmark(conf, [PCONF[conf], why].filter(Boolean).join(': ')) : ''}`;
  const tabs = () => VIEWS.filter(([k]) => k !== 'hv' || VIRT).map(([k, n]) => `<button data-x="swv" data-k="${k}" class="${S.swv === k ? 'on' : ''}">${esc(n)}</button>`).join('');
  const TOOLN = {}; clusters.forEach(c => (c.tools || []).forEach(t => { if (t.name) TOOLN[t.tool] = t.name; }));
  const runChip = r => `<span class="chip" title="${esc([r.tool, r.layer, r.via].filter(Boolean).join(' · '))}">${r.as === 'hypervisor' ? 'hypervisor: ' : ''}${esc(short(r.name || TOOLN[r.tool]) || String(r.tool).replace(/_/g, ' '))}${r.role && r.role !== r.tool ? ' · ' + esc(r.role) : ''}${r.of > 1 ? ` <span class="note">${r.n}/${r.of}</span>` : ''}</span>`;
  const clChip = id => { const c = clusters.find(x => x.id === id); return `<a class="chip click" data-x="swc" data-k="${esc(id)}" style="border-color:${ccol[id] || ''}" title="${esc(id)}: open in Management services">${esc(c ? c.role : id)}</a>`; };
  const gpuN = (L.sizing || {}).nodes;

  /* ---------- the cluster (workload) stack: not defined yet ---------- */
  function clusterStack(compact) {
    if (!CS) return '';
    const cands = CS.candidates || [], hosts = CS.ra_hosts || [];
    const head = `<b>Cluster stack (workload scheduling: Slurm / Kubernetes / Run:ai): not defined yet</b>`;
    if (compact) return `<div class="card cstack" style="margin-bottom:14px">${head} <span class="note">This section plans the management stack only. <a class="lnk" data-x="swv" data-k="overview">Details</a></span></div>`;
    return `<div class="card cstack" style="margin-bottom:16px"><div style="font-size:14px;margin-bottom:6px">${head}</div>
      <div class="note" style="margin-bottom:6px">This layout plans the management stack only. What schedules and runs work on the ${gpuN ? fmt(gpuN, 0) + ' ' : ''}GPU nodes is not chosen: nothing below is sized or placed for it, and the hypervisor capacity covers management VMs only.</div>
      ${cands.length ? `<div class="note">The reference architecture names these as candidates (a note, not a plan): ${cands.map(c => `<span class="chip" title="${esc(c.tool + '/' + c.role + (c.layer ? ' · ' + c.layer : ''))}">${esc(c.role)}${c.services.length ? ': ' + esc(c.services.join(', ')) : ''}</span>`).join(' ')}</div>` : ''}
      ${hosts.length ? `<div class="note" style="margin-top:6px">The RA draws ${hosts.length} server${hosts.length > 1 ? 's' : ''} for it (${hosts.map(h => `${dlink(h.device)} ${esc(h.host_role || '')}`).join(', ')}). They stay in the rack with nothing planned on them.</div>` : ''}
      <div class="note" style="margin-top:6px">Rule: ${esc(CS.rule || '')}</div></div>`;
  }

  /* ---------- 0. overview diagram: physical servers -> VMs -> management services -> tools ---------- */
  function overview() {
    const P = ((M && M.physical) || []).slice();
    if (!P.length) return `<div class="empty">No management servers in this layout (layout.mgmt; TOOLKIT.md section 11.1).</div>`;
    const ord = {hypervisor: 0, 'bare-metal': 1, appliance: 2, 'cluster-stack': 3};
    P.sort((a, b) => (ord[a.kind] ?? 9) - (ord[b.kind] ?? 9) || String(a.device).localeCompare(String(b.device)));
    const vms = (M.vms || []);
    const RH = 30, GAP = 10, W1 = 270, W2 = VIRT ? 190 : 0, W3 = 300, W4 = 300, G = 70;
    const x1 = 10, x2 = x1 + W1 + (VIRT ? 40 : 0), x3 = (VIRT ? x2 + W2 : x1 + W1) + G, x4 = x3 + W3 + 40;
    const top = 34;
    let y = top; const pos = {}, vpos = {};
    P.forEach(p => {
      const vl = vms.filter(v => v.host_device === p.device);
      const h = Math.max(1, vl.length) * RH + (vl.length > 1 ? (vl.length - 1) * 4 : 0);
      pos[p.device] = {y, h};
      vl.forEach((v, i) => { vpos[v.name] = {y: y + i * (RH + 4), h: RH}; });
      y += h + GAP;
    });
    const yEnd1 = y;
    // management services: placed near the mean of their members, then pushed down so none overlap
    const cy = c => { const ys = c.members.map(m => m.vm && vpos[m.vm] ? vpos[m.vm].y + RH / 2 : m.device && pos[m.device] ? pos[m.device].y + RH / 2 : null).filter(v => v != null); return ys.length ? ys.reduce((a, b) => a + b, 0) / ys.length : yEnd1; };
    const toolsOf = c => c.tools.filter(t => t.tool !== c.tool || c.tools.length === 1).map(t => short(t.name || t.tool));
    const CL = clusters.map(c => ({c, want: cy(c), tl: toolsOf(c)})).sort((a, b) => a.want - b.want);
    let yy = top;
    CL.forEach(o => { o.h = Math.max(44, 16 + o.tl.length * 15); o.y = Math.max(yy, o.want - o.h / 2); yy = o.y + o.h + GAP; });
    const H = Math.max(yEnd1, yy) + 10;
    const trunc = (t, w, mono) => { t = String(t); const n = Math.floor(w / (mono ? 6.7 : 6.1)); return t.length > n ? t.slice(0, n - 1) + '…' : t; };
    let s = '';
    s += `<text class="h" x="${x1}" y="18">PHYSICAL MANAGEMENT SERVERS</text>`;
    if (VIRT) s += `<text class="h" x="${x2}" y="18">VMs (${esc(short(HH.hypervisor_name || HH.hypervisor))})</text>`;
    s += `<text class="h" x="${x3}" y="18">MANAGEMENT SERVICES</text><text class="h" x="${x4}" y="18">TOOLS</text>`;
    // edges first
    CL.forEach(o => {
      const col = ccol[o.c.id], ty = o.y + o.h / 2;
      o.c.members.forEach(m => {
        let sx, sy;
        if (m.vm && vpos[m.vm]) { sx = x2 + W2; sy = vpos[m.vm].y + RH / 2; }
        else if (m.device && pos[m.device]) { sx = x1 + W1; sy = pos[m.device].y + RH / 2; }
        else return;
        const mx = (sx + x3) / 2;
        s += `<path d="M${sx} ${sy} C${mx} ${sy} ${mx} ${ty} ${x3} ${ty}" fill="none" stroke="${col}" stroke-width="1.6" opacity=".75"/>`;
      });
      s += `<line x1="${x3 + W3}" y1="${ty}" x2="${x4}" y2="${ty}" stroke="${col}" stroke-width="1.6"/>`;
    });
    P.forEach(p => {
      const {y, h} = pos[p.device], d = dev[p.device] || {};
      const cs = p.kind === 'cluster-stack';
      const label = p.kind === 'hypervisor' ? 'hypervisor host' : cs ? 'reserved: cluster stack' : p.kind === 'appliance' ? 'appliance' : (p.host_role || 'bare metal');
      s += `<g class="click" data-dev="${esc(p.device)}" style="cursor:pointer"><rect class="${cs ? 'cs' : 'bx'}" x="${x1}" y="${y}" width="${W1}" height="${h}" rx="3"/>
        <text x="${x1 + 8}" y="${y + 13}"><tspan font-weight="600">${esc(p.device)}</tspan>${String(p.device).startsWith(d.rack || p.rack || '\u0000') ? '' : ` <tspan class="m">${esc(d.rack || p.rack || '')} U${p.u ?? ''}</tspan>`} <tspan class="m">· ${esc(label)}</tspan></text>
        <text class="m" x="${x1 + 8}" y="${y + 25}">${esc(trunc(p.model || '', W1 - 16, true))}</text></g>`;
      if (VIRT && p.kind === 'hypervisor') s += `<line x1="${x1 + W1}" y1="${y + h / 2}" x2="${x2}" y2="${y + h / 2}" stroke="var(--ink-3)"/>`;
    });
    vms.forEach(v => {
      const q = vpos[v.name]; if (!q) return;
      const col = ccol[vmCluster[v.name]] || 'var(--ink-3)';
      s += `<rect class="bx pv-svg pv-${esc(v.spec_conf || '')}" x="${x2}" y="${q.y}" width="${W2}" height="${RH}" rx="3" style="stroke:${col}"><title>VM size: ${esc(PCONF[v.spec_conf] || v.spec_conf || '')}</title></rect><rect x="${x2}" y="${q.y}" width="4" height="${RH}" fill="${col}"/>
        <text x="${x2 + 10}" y="${q.y + 13}" font-weight="600">${esc(trunc(vmName(v.name), W2 - 16))}</text><text class="m" x="${x2 + 10}" y="${q.y + 25}">${v.vcpu == null ? 'vCPU n/p' : fmt(v.vcpu, 0) + ' vCPU'} · ${fmt(v.ram_gb, 0)} GB</text>`;
    });
    CL.forEach(o => {
      const c = o.c, col = ccol[c.id], h = c.ha || {};
      const kind = (KIND[c.kind] || [c.kind])[0];
      s += `<g class="click" data-x="swc" data-k="${esc(c.id)}" style="cursor:pointer"><rect class="bx" x="${x3}" y="${o.y}" width="${W3}" height="${o.h}" rx="3" style="stroke:${col};stroke-width:1.5"/><rect x="${x3}" y="${o.y}" width="5" height="${o.h}" fill="${col}"/>
        <text x="${x3 + 12}" y="${o.y + 15}" font-weight="600">${esc(trunc(c.role, W3 - 20))}</text>
        <text class="m" x="${x3 + 12}" y="${o.y + 29}">${esc(trunc(`${kind} · ${c.members.length} ${c.placement === 'vm' ? 'VM' : 'server'}${c.members.length > 1 ? 's' : ''}${h.tolerates != null ? ' · tolerates ' + h.tolerates : ''}`, W3 - 20, true))}</text></g>`;
      o.tl.forEach((t, i) => { s += `<text x="${x4 + 6}" y="${o.y + 15 + i * 15}">${esc(trunc(t, W4 - 10))}</text>`; });
    });
    const Wt = x4 + W4;
    return `<div class="sec-h"><h2>Management stack</h2><span class="note">${P.filter(p => p.kind !== 'cluster-stack').length} physical servers${VIRT ? ` · ${vms.length} VMs on ${fmt(HH.count, 0)} ${esc(short(HH.hypervisor_name || HH.hypervisor))} hosts` : ' · bare metal'} · ${clusters.length} management services · click a box for detail</span></div>
      ${clusterStack(false)}
      <div class="card" style="padding:10px;overflow:auto"><svg class="swd" width="${Wt}" height="${H}" viewBox="0 0 ${Wt} ${H}">${s}</svg></div>
      <div class="note" style="margin-top:8px">Lines join each server (or VM) to the management service it is a member of; the service's tools are listed to its right. Colours match the Management services and Hypervisor cluster views.</div>`;
  }

  /* ---------- 1. physical servers ---------- */
  function physicalView() {
    const P = (M && M.physical) || [];
    if (!P.length) return `<div class="empty">No physical management servers in this layout (layout.mgmt.physical; TOOLKIT.md section 11.1).</div>`;
    const mg = P.filter(p => p.kind !== 'cluster-stack');
    const kinds = by(mg, p => p.kind);
    const kw = mg.reduce((a, p) => a + (p.power_kw || 0), 0), np = mg.filter(p => !p.power_kw).length;
    const loose = ((M && M.servers) || []).filter(s => s.not_placed);
    const rows = P.slice().sort((a, b) => (a.kind === 'cluster-stack') - (b.kind === 'cluster-stack') || String(a.rack).localeCompare(String(b.rack)) || (b.u || 0) - (a.u || 0)).map(p => {
      const sp = p.spec || {}, nd = sp.needed, ce = sp.ceiling, cs = p.kind === 'cluster-stack';
      const specTxt = cs ? '<span class="note">not planned</span>' : `${sp.published ? `<div class="note" style="max-width:300px">${esc(sp.published)}</div>` : ''}${nd ? `<div>needs ${pv(nd.conf, spec(nd), nd.basis)}${(nd.unpublished || []).length ? ` <span class="note" title="${esc(nd.unpublished.join(', '))}">+${nd.unpublished.length} not published</span>` : ''}</div>` : ''}${ce ? `<div class="note">model max ${spec(ce)}</div>` : ''}${!nd && !ce && !sp.published ? NP : ''}`;
      return `<tr style="${cs ? 'opacity:.6' : ''}"><td style="white-space:nowrap">${dlink(p.device)}</td><td>${esc(p.model)}</td><td class="mono">${esc(p.rack || '')} U${p.u ?? ''}</td><td>${esc(p.host_role || p.device_role)}</td><td><span class="chip">${esc(cs ? 'cluster stack' : p.kind)}</span></td><td>${specTxt}</td><td class="n">${pv(p.power_conf, p.power_kw ? fmt(p.power_kw, 2) : '<span class="note">n/p</span>', p.power_basis || '')}</td>
        <td>${cs ? '<span class="note">reserved for the cluster stack (not defined yet)</span>' : (p.runs || []).map(runChip).join(' ')}${(p.vms || []).length ? `<div class="note">${p.vms.length} VMs: ${p.vms.map(v => esc(vmName(v))).join(', ')}</div>` : ''}</td><td>${(p.clusters || []).map(clChip).join(' ')}</td></tr>`;
    }).join('');
    return `<div class="sec-h"><h2>Physical management servers</h2><span class="note">${mg.length} servers · ${Object.entries(kinds).map(([k, l]) => `${l.length} ${esc(k)}`).join(' · ')} · ${esc(M.deploy || '')}${HH ? ' on ' + esc(short(HH.hypervisor_name || HH.hypervisor)) : ''}</span></div>
      ${clusterStack(true)}
      <div class="tiles">${[['Servers', fmt(mg.length, 0)], ['Rack units', fmt(mg.reduce((a, p) => a + (p.ru || 1), 0), 0) + '<small>U</small>'], ['Nameplate', fmt(kw, 1) + `<small>kW${np ? ' + ' + np + ' n/p' : ''}</small>`], ...Object.entries(kinds).map(([k, l]) => [k, fmt(l.length, 0)])].map(([k, v]) => `<div><div class="k">${esc(k)}</div><div class="v">${v}</div></div>`).join('')}</div>
      <div class="card" style="padding:0;overflow:auto"><table class="t"><tr><th>Device</th><th>Model</th><th>Rack / U</th><th>Role</th><th>Kind</th><th>Spec</th><th class="n">kW np</th><th>Runs on its own OS</th><th>Services</th></tr>${rows}</table></div>
      ${loose.length ? `<div class="card" style="margin-top:16px;padding:0"><h3 style="padding:12px 14px 0">Listed, not placed in a rack</h3><table class="t"><tr><th>Role</th><th>Needs</th><th>Why</th></tr>${loose.map(s => `<tr><td>${esc(s.role)}</td><td>${spec(s.spec_needed)}</td><td class="note">${esc(s.not_placed)}</td></tr>`).join('')}</table></div>` : ''}
      <div class="note" style="margin-top:8px">Spec: "needs" = the management instances (or VMs plus hypervisor overhead) placed on that server; "model max" = the server model's ceiling from catalogue/software/mgmt-servers.yaml. Appliances show the RA's published spec. Click a device for its rack, cabling and 3D model.</div>`;
  }

  /* ---------- 2. hypervisor cluster ---------- */
  function hvView() {
    if (!HH) return `${clusterStack(true)}<div class="empty">No hypervisor cluster: this layout deploys the management stack on bare metal (request <span class="mono">mgmt.deploy: virtualised</span> and a hypervisor to get one).</div>`;
    const vms = (M.vms || []), vmBy = Object.fromEntries(vms.map(v => [v.name, v]));
    const ph = HH.per_host || {}, ov = HH.overhead || {}, d = HH.demand || {}, cf = HH.capacity_after_failure || {}, q = HH.quorum || {};
    const hosts = HH.hosts || [];
    const unplaced = vms.filter(v => !v.host_device);
    const over = hosts.filter(h => !h.fits);
    const warns = (M.checks || []).filter(x => /hypervisor|anti-affinity|VM size|virtualised/.test(x.check) && x.status !== 'OK');
    const bar = (v, max) => { const r = max ? v / max : 0; return `<div style="height:7px;width:120px;background:var(--rule-2);border-radius:2px;position:relative;display:inline-block;vertical-align:middle"><i style="position:absolute;left:0;top:0;bottom:0;width:${Math.min(100, 100 * r)}%;background:${r > 1 ? 'var(--bad)' : r > .8 ? 'var(--warn)' : 'var(--gpu)'};border-radius:2px"></i></div> <span class="mono">${Math.round(100 * r)}%</span>`; };
    const hostRows = hosts.map(h => {
      const l = (h.vms || []).map(n => vmBy[n]).filter(Boolean), dv = dev[h.device] || {};
      return `<tr style="border-top:2px solid var(--rule)"><td style="white-space:nowrap"><b>${esc(h.host)}</b><div>${dlink(h.device)} <span class="note">${esc(dv.rack || '')} U${dv.u ?? ''}</span></div></td><td colspan="4">${l.length} VMs</td><td>${h.fits ? '<span class="st ok">✓ fits</span>' : '<span class="st bad">✕ over capacity</span>'}</td></tr>
        ${l.map(v => `<tr class="sub"><td style="padding-left:22px"><i class="sw" style="background:${ccol[vmCluster[v.name]] || 'var(--ink-3)'};display:inline-block"></i> ${esc(vmName(v.name))}</td><td>${vmCluster[v.name] ? clChip(vmCluster[v.name]) : '<span class="st warn">? no service</span>'}</td><td class="n">${pv(v.spec_conf, num(v.vcpu))}</td><td class="n">${pv(v.spec_conf, num(v.ram_gb))}</td><td class="n">${pv(v.spec_conf, disk(v.disk_gb))}</td><td></td></tr>`).join('')}
        <tr class="sub"><td style="padding-left:22px" class="note">sum vs usable (host − overhead)</td><td></td><td class="n mono">${fmt(h.load.vcpu, 0)} / ${fmt(h.usable.vcpu, 0)}<div>${bar(h.load.vcpu, h.usable.vcpu)}</div></td><td class="n mono">${fmt(h.load.ram_gb, 0)} / ${fmt(h.usable.ram_gb, 0)}<div>${bar(h.load.ram_gb, h.usable.ram_gb)}</div></td><td class="n mono">${disk(h.load.disk_gb)}</td><td></td></tr>`;
    }).join('');
    const reps = clusters.filter(x => (x.members || []).length > 1 && x.placement === 'vm');
    const vcpuNP = vms.filter(v => v.vcpu == null).length;
    return `<div class="sec-h"><h2>${esc(short(HH.name) || 'Hypervisor cluster')}</h2><span class="note">${fmt(HH.count, 0)} × ${esc(HH.server)} · ${esc(short(HH.hypervisor_name || HH.hypervisor))} · ${vms.length} management VMs</span></div>
      <div class="card cstack" style="margin-bottom:12px"><b>Management VMs only.</b> <span class="note">${esc(HH.scope || 'The cluster stack is not defined yet and is not sized onto these hosts.')}${vcpuNP ? ` · ${vcpuNP} VM(s) have no published vCPU figure and count as 0 in the sums` : ''}</span></div>
      ${unplaced.length || over.length ? `<div class="card" style="border-color:var(--bad);margin-bottom:12px"><b style="color:var(--bad)">${unplaced.length ? unplaced.length + ' VM(s) not placed on a host' : ''}${unplaced.length && over.length ? ' · ' : ''}${over.length ? over.length + ' host(s) over capacity: ' + over.map(h => esc(h.host)).join(', ') : ''}</b></div>` : ''}
      <div class="tiles">${[['Hosts', fmt(HH.count, 0), `quorum min ${q.min_hosts ?? '—'} ${q.ok ? '✓' : '✕'}`], ['Per host', `${fmt(ph.cores, 0)}<small>c</small> ${fmt(ph.ram_gb, 0)}<small>GB</small>`, esc(HH.server)], ['Overhead', pv(ov.conf, `${fmt(ov.cpu_cores, 0)}<small>c</small> ${fmt(ov.ram_gb, 0)}<small>GB</small>`, ov.basis), esc(ov.conf || '')], ['Mgmt demand', `${vcpuNP ? pv('partial', fmt(d.vcpu, 0) + '<small>vCPU</small>', vcpuNP + ' VM(s) have no published vCPU figure') : fmt(d.vcpu, 0) + '<small>vCPU</small>'} ${fmt((d.ram_gb || 0) / 1024, 1)}<small>TB</small>`, 'management VMs only'], ['After a failure', `${fmt(cf.vcpu, 0)}<small>vCPU</small> ${fmt((cf.ram_gb || 0) / 1024, 1)}<small>TB</small>`, 'capacity of N−1 hosts']].map(([k, v, s2]) => `<div><div class="k">${k}</div><div class="v">${v}</div><div class="s">${s2}</div></div>`).join('')}</div>
      <div class="card" style="margin-bottom:16px"><h3>Quorum, failover and host count</h3><div class="kv"><div>Quorum</div><div>${esc(q.rule || '—')} · min ${q.min_hosts ?? '—'} hosts ${q.ok ? '<span class="st ok">✓</span>' : '<span class="st bad">✕</span>'}</div>${q.witness ? `<div>Witness</div><div>${esc(q.witness)}</div>` : ''}<div>Failover</div><div class="note">${esc(HH.failover_rule || '—')}</div><div>Overhead</div><div class="note">${pmark(ov.conf, ov.basis)} ${esc(ov.basis || '')}</div><div>Host count rule</div><div class="note mono">${esc(String(HH.basis || '').replace(/\s+/g, ' '))}</div></div></div>
      ${X.mgmt && X.mgmt.hv ? X.mgmt.hv(HH) : ''}
      <div class="card" style="margin-top:16px;padding:0;overflow:auto"><h3 style="padding:12px 14px 0">VMs per host</h3><table class="t"><tr><th>Host / VM</th><th>Service</th><th class="n">vCPU</th><th class="n">RAM GB</th><th class="n">Disk</th><th></th></tr>${hostRows}</table></div>
      <div class="card" style="margin-top:16px;padding:0;overflow:auto"><h3 style="padding:12px 14px 0">Anti-affinity: replicas on distinct hosts</h3><table class="t"><tr><th>Service</th><th class="n">Replicas</th><th>Hosts</th><th></th></tr>${reps.map(x => `<tr><td>${clChip(x.id)}</td><td class="n">${x.members.length}</td><td>${x.members.map(m => `${esc(m.host || '—')} <span class="note">${esc(m.device || '')}</span>`).join(' · ')}</td><td>${x.anti_affinity && x.anti_affinity.ok ? '<span class="st ok">✓ distinct</span>' : '<span class="st bad">✕ shared host</span>'}</td></tr>`).join('') || '<tr><td colspan="4" class="note">no replicated VM roles</td></tr>'}</table></div>
      ${warns.length ? `<div class="card" style="margin-top:16px;padding:0"><h3 style="padding:12px 14px 0">Checks</h3><table class="t">${warns.map(chk).join('')}</table></div>` : ''}`;
  }

  /* ---------- 3. management services (VM or server clusters) ---------- */
  function servicesView() {
    if (!clusters.length) return `${clusterStack(true)}<div class="empty">No management services in this layout (layout.mgmt.clusters; TOOLKIT.md section 11.1).</div>`;
    const nvm = (M.vms || []).length, covered = clusters.reduce((a, x) => a + x.members.filter(m => m.vm).length, 0);
    const parts = VIRT ? [['On the hypervisor cluster', clusters.filter(x => x.placement === 'vm')], ['Kept physical', clusters.filter(x => x.placement !== 'vm')]].filter(p => p[1].length)
      : [['', clusters]];
    const card = x => {
      const h = x.ha || {};
      const mem = x.members.map(m => `<tr><td class="mono">${esc(m.vm ? vmName(m.vm) : ('node ' + m.n))}</td><td>${m.placement === 'vm' ? esc(m.host || '—') + ' → ' : ''}${m.device ? dlink(m.device) : `<span class="note">${esc(m.host || 'not placed')}</span>`}</td><td>${pv(m.spec_conf, spec(m.spec))}</td></tr>`).join('');
      const tl = x.tools.filter(t => t.tool !== x.tool || x.tools.length === 1);
      return `<div class="card" id="swc-${esc(x.id)}" style="border-top:3px solid ${ccol[x.id]}${S.swc === x.id ? ';box-shadow:0 0 0 2px var(--accent)' : ''}"><h3 style="color:var(--ink);text-transform:none;letter-spacing:0" title="${esc(x.id)}">${esc(clName(x))}</h3>
        <div style="display:flex;gap:6px;flex-wrap:wrap;align-items:center;margin:4px 0 6px">${kindChip(x.kind)} <span class="chip">${esc(x.layer || '')}</span> <span class="chip">${esc({vm: 'VMs', 'bare-metal': 'bare metal', appliance: 'appliance', mixed: 'mixed'}[x.placement] || x.placement)}</span>
          <span class="mono">${h.replicas} member${h.replicas > 1 ? 's' : ''}${h.quorum ? ` · quorum ${h.quorum}` : ''}${h.tolerates != null ? ` · tolerates ${h.tolerates} failure${h.tolerates === 1 ? '' : 's'}` : ' · tolerance n/p'}</span> ${pmark(h.conf, [h.basis, h.rule].filter(Boolean).join(' · '))}
          ${x.anti_affinity && x.anti_affinity.required ? (x.anti_affinity.ok ? '<span class="st ok">✓ anti-affinity</span>' : '<span class="st bad">✕ replicas share a host</span>') : ''}</div>
        ${h.basis ? `<div class="note" style="margin-bottom:6px">HA basis: ${esc(h.basis)}${h.src ? ' · src ' + esc([].concat(h.src).join(', ')) : ''}</div>` : ''}
        <table class="t"><tr><th>Member</th><th>Runs on</th><th>Spec each</th></tr>${mem}</table>
        <div style="margin-top:6px"><span class="note">Runs:</span> ${tl.map(t => `<span class="chip" title="${esc([t.tool, t.via].filter(Boolean).join(' · '))}">${esc(short(t.name || t.tool))}${t.layer ? ` <span class="note">${esc(t.layer)}</span>` : ''}</span>`).join(' ')}</div>
        ${(x.co_located_with || []).length ? `<div class="note" style="margin-top:4px">same physical servers as ${x.co_located_with.map(clChip).join(' ')}</div>` : ''}</div>`;
    };
    return `<div class="sec-h"><h2>Management services</h2><span class="note">${clusters.length} services · ${VIRT ? `${covered} of ${nvm} VMs in a service` : 'members are physical servers'} · grouping ${pmark('derived', clusters[0].grouping && clusters[0].grouping.rule)} one service per tool role</span></div>
      ${clusterStack(true)}
      ${VIRT && covered !== nvm ? `<div class="card" style="border-color:var(--warn);margin-bottom:12px"><b style="color:var(--warn)">${nvm - covered} VM(s) belong to no service</b></div>` : ''}
      <div class="legend" style="margin-bottom:10px">${Object.keys(KIND).filter(k => clusters.some(x => x.kind === k)).map(k => kindChip(k)).join(' ')}<span class="note">kind is derived from the catalogue's published HA notes (ƒ); "HA model n/p" = the catalogue gives a count only. The admin Kubernetes cluster is a management service: it hosts NetQ, NMX-M and observability.</span></div>
      ${parts.map(([title, list]) => `${title ? `<h2 style="margin:22px 0 4px">${esc(title)}</h2>` : ''}${Object.entries(by(list, x => x.layer || 'other')).map(([ly, l]) => `<h3 style="margin:14px 0 6px">${esc(ly)}</h3><div class="cols">${l.map(card).join('')}</div>`).join('')}`).join('')}
      ${(M.not_clustered || []).length ? `<div class="card" style="margin-top:16px;padding:0"><h3 style="padding:12px 14px 0">Not a management service</h3><table class="t">${M.not_clustered.map(n => `<tr><td>${esc(n.tool)} · ${esc(n.role)}</td><td class="note">${esc(n.reason)}</td></tr>`).join('')}</table></div>` : ''}`;
  }

  X.swv = {
    tabs, norm, stackNote: () => clusterStack(true),
    view: k => k === 'overview' ? overview() : k === 'physical' ? physicalView() : k === 'hv' ? hvView() : k === 'services' ? servicesView() : ''
  };
  const prev = X.click;
  X.click = function (t, ds) {
    if (ds.x === 'swv' || ds.x === 'swc') {
      S.swv = ds.x === 'swc' ? 'services' : norm(ds.k); S.swc = ds.x === 'swc' ? ds.k : null;
      C.closePanel(); C.setTab('software');
      if (S.swc) setTimeout(() => { const el = document.getElementById('swc-' + S.swc); if (el) el.scrollIntoView({block: 'center'}); }, 0);
      return true;
    }
    return prev ? prev(t, ds) : false;
  };
});
})();
