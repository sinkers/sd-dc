/* ref-arch viewer extension: Software tab sub-views (TOOLKIT.md section 11.1): physical management servers,
   hypervisor clusters and the software (VM) clusters that run on them. Reads layout.mgmt.{physical, clusters,
   hypervisor_hosts, vms} as written by core.plan_clusters; draws nothing it cannot read from the layout. */
(function () {
'use strict';
const RA = window.RA = window.RA || {};
(RA.ext = RA.ext || []).push(function (X, C) {
  const {L, S, dev, esc, fmt, by} = C;
  const M = L.mgmt || null;
  const HH = M && M.hypervisor_hosts;
  const VIRT = !!HH;
  const VIEWS = [['stack', 'Stack'], ['physical', 'Physical servers'], ['hv', 'Hypervisor clusters'], ['clusters', VIRT ? 'VM clusters' : 'Software clusters']];
  try { const q = new URLSearchParams(location.search).get('sw'); if (q && VIEWS.some(v => v[0] === q)) S.swv = q; } catch (e) {}
  S.swv = S.swv || 'stack';
  const PAL = ['var(--gpu)', 'var(--c2)', 'var(--eth)', 'var(--oob)', 'var(--stor)', 'var(--srv)', 'var(--ib)', 'var(--pwr)'];
  const clusters = (M && M.clusters) || [];
  // VM clusters take the colours views4's hypervisor drawing gives their role (same palette, same order); the rest follow
  const vmKeys = Object.keys(by((M && M.vms) || [], v => v.tool + '/' + v.role));
  const ccol = {}; vmKeys.forEach((k, i) => { ccol[k] = PAL[i % PAL.length]; });
  clusters.filter(c => !(c.id in ccol)).forEach((c, i) => { ccol[c.id] = PAL[(vmKeys.length + i) % PAL.length]; });
  const cl = Object.fromEntries(clusters.map(c => [c.id, c]));
  const vmCluster = {}; clusters.forEach(c => (c.members || []).forEach(m => { if (m.vm) vmCluster[m.vm] = c.id; }));
  const dlink = d => d && dev[d] ? `<a class="lnk" data-dev="${esc(d)}">${esc(d)}</a>` : esc(d || '—');
  const num = (v, u, d = 0) => v == null ? '<span class="note">n/p</span>' : `${fmt(v, d)}${u ? ' ' + u : ''}`;
  const disk = v => v == null ? '<span class="note">n/p</span>' : v >= 2000 ? `${fmt(v / 1000, 1)} TB` : `${fmt(v, 0)} GB`;
  const spec = s => !s ? '<span class="note">not published</span>' : `<span class="mono">${num(s.cpu_cores, 'c')} · ${num(s.ram_gb, 'GB')} · ${disk(s.disk_gb)}</span>`;
  const chk = c => `<tr><td><span class="st ${C.statusCls(c.status)}">${C.statusIcon(c.status)} ${esc(c.status)}</span></td><td>${esc(c.check)}<div class="note">${esc(c.detail || '')}</div></td></tr>`;
  const KIND = {k8s: ['Kubernetes', 'var(--gpu)'], 'ha-pair': ['HA pair', 'var(--eth)'], 'active-standby': ['active / standby', 'var(--eth)'],
    'quorum-set': ['quorum set', 'var(--c2)'], 'independent-replicas': ['independent replicas', 'var(--ink-2)'], replicas: ['replicas (HA model n/p)', 'var(--warn)'],
    standalone: ['standalone', 'var(--ink-3)']};
  const kindChip = k => { const [n, c] = KIND[k] || [k, 'var(--ink-2)']; return `<span class="chip" style="color:${c};border-color:${c}">${esc(n)}</span>`; };
  const pmark = (conf, basis) => RA.provMark ? RA.provMark(conf, {conf, note: basis}) : '';
  const nav = () => `<div class="seg" style="display:inline-flex;border:1px solid var(--rule);border-radius:3px;overflow:hidden;margin-bottom:14px">${VIEWS.map(([k, n]) => `<button data-x="swv" data-k="${k}" class="${S.swv === k ? 'on' : ''}">${esc(n)}</button>`).join('')}</div>`;
  const runChip = r => `<span class="chip" title="${esc([r.layer, r.via].filter(Boolean).join(' · '))}">${r.as === 'hypervisor' ? 'hypervisor: ' : ''}${esc(r.name || String(r.tool).replace(/_/g, ' '))}${r.role ? ' · ' + esc(r.role) : ''}${r.of > 1 ? ` <span class="note">${r.n}/${r.of}</span>` : ''}${r.as === 'appliance' ? ' <span class="note">appliance</span>' : ''}</span>`;
  const clChip = id => `<a class="chip click" data-x="swc" data-k="${esc(id)}" style="border-color:${ccol[id] || ''}" title="open in ${VIRT ? 'VM' : 'software'} clusters">${esc(id)}</a>`;

  /* ---------- 1. physical servers ---------- */
  function physicalView() {
    const P = (M && M.physical) || [];
    if (!P.length) return `<div class="empty">No physical management servers in this layout (layout.mgmt.physical; TOOLKIT.md section 11.1).</div>`;
    const kinds = by(P, p => p.kind);
    const kw = P.reduce((a, p) => a + (p.power_kw || 0), 0), np = P.filter(p => !p.power_kw).length;
    const loose = ((M && M.servers) || []).filter(s => s.not_placed);
    const rows = P.slice().sort((a, b) => String(a.rack).localeCompare(String(b.rack)) || (b.u || 0) - (a.u || 0)).map(p => {
      const sp = p.spec || {}, nd = sp.needed, ce = sp.ceiling;
      const specTxt = `${sp.published ? `<div class="note" style="max-width:300px">${esc(sp.published)}</div>` : ''}${nd ? `<div>needs ${spec(nd)}${(nd.unpublished || []).length ? ` <span class="note" title="${esc(nd.unpublished.join(', '))}">+${nd.unpublished.length} n/p</span>` : ''}</div>` : ''}${ce ? `<div class="note">model max ${spec(ce)}</div>` : ''}${!nd && !ce && !sp.published ? '<span class="note">not published</span>' : ''}`;
      return `<tr><td style="white-space:nowrap">${dlink(p.device)}</td><td>${esc(p.model)}<div class="note mono">${esc(p.equipment)}</div></td><td class="mono">${esc(p.rack || '')} U${p.u ?? ''}</td><td>${esc(p.host_role || p.device_role)}<div class="note">${esc(p.device_role)}</div></td><td><span class="chip">${esc(p.kind)}</span></td><td>${specTxt}</td><td class="n" title="${esc(p.power_basis || '')}">${p.power_kw ? fmt(p.power_kw, 2) : '<span class="note">n/p</span>'}</td>
        <td>${(p.runs || []).map(runChip).join(' ')}${(p.vms || []).length ? `<div class="note">${p.vms.length} VMs: ${p.vms.map(v => esc(v)).join(', ')}</div>` : ''}</td><td>${(p.clusters || []).map(clChip).join(' ')}</td></tr>`;
    }).join('');
    return `<div class="sec-h"><h2>Physical management servers</h2><span class="note">${P.length} servers · ${Object.entries(kinds).map(([k, l]) => `${l.length} ${esc(k)}`).join(' · ')} · ${esc(M.deploy || '')}${HH ? ' on ' + esc(HH.hypervisor_name || HH.hypervisor) : ''}</span></div>
      <div class="tiles">${[['Servers', fmt(P.length, 0)], ['Rack units', fmt(P.reduce((a, p) => a + (p.ru || 1), 0), 0) + '<small>U</small>'], ['Nameplate', fmt(kw, 1) + `<small>kW${np ? ' + ' + np + ' n/p' : ''}</small>`], ...Object.entries(kinds).map(([k, l]) => [k, fmt(l.length, 0)])].map(([k, v]) => `<div><div class="k">${esc(k)}</div><div class="v">${v}</div></div>`).join('')}</div>
      <div class="card" style="padding:0;overflow:auto"><table class="t"><tr><th>Device</th><th>Model</th><th>Rack / U</th><th>Role</th><th>Kind</th><th>Spec</th><th class="n">kW np</th><th>Runs on its own OS</th><th>Clusters</th></tr>${rows}</table></div>
      ${loose.length ? `<div class="card" style="margin-top:16px;padding:0"><h3 style="padding:12px 14px 0">Listed, not placed in a rack</h3><table class="t"><tr><th>Role</th><th>Needs</th><th>Why</th></tr>${loose.map(s => `<tr><td>${esc(s.role)}</td><td>${spec(s.spec_needed)}</td><td class="note">${esc(s.not_placed)}</td></tr>`).join('')}</table></div>` : ''}
      <div class="note" style="margin-top:8px">Spec: "needs" = the section 11 instances (or VMs plus hypervisor overhead) placed on that server; "model max" = the server model's ceiling from catalogue/software/mgmt-servers.yaml. Appliances show the RA's published spec. Click a device for its rack, cabling and 3D model.</div>`;
  }

  /* ---------- 2. hypervisor clusters ---------- */
  function hvView() {
    if (!HH) return `<div class="empty">No hypervisor cluster: this layout deploys the management plane on bare metal (request <span class="mono">mgmt.deploy: virtualised</span> and a hypervisor to get one).</div>`;
    const vms = (M.vms || []), vmBy = Object.fromEntries(vms.map(v => [v.name, v]));
    const ph = HH.per_host || {}, ov = HH.overhead || {}, d = HH.demand || {}, c = HH.capacity || {}, cf = HH.capacity_after_failure || {}, q = HH.quorum || {};
    const hosts = HH.hosts || [];
    const unplaced = vms.filter(v => !v.host_device);
    const over = hosts.filter(h => !h.fits);
    const warns = (M.checks || []).filter(x => /hypervisor|anti-affinity|VM size|virtualised/.test(x.check) && x.status !== 'OK');
    const bar = (v, max) => { const r = max ? v / max : 0; return `<div style="height:7px;width:120px;background:var(--rule-2);border-radius:2px;position:relative;display:inline-block;vertical-align:middle"><i style="position:absolute;left:0;top:0;bottom:0;width:${Math.min(100, 100 * r)}%;background:${r > 1 ? 'var(--bad)' : r > .8 ? 'var(--warn)' : 'var(--gpu)'};border-radius:2px"></i></div> <span class="mono">${Math.round(100 * r)}%</span>`; };
    const hostRows = hosts.map(h => {
      const l = (h.vms || []).map(n => vmBy[n]).filter(Boolean), dv = dev[h.device] || {};
      return `<tr style="border-top:2px solid var(--rule)"><td style="white-space:nowrap"><b>${esc(h.host)}</b><div>${dlink(h.device)} <span class="note">${esc(dv.rack || '')} U${dv.u ?? ''}</span></div></td><td colspan="4">${l.length} VMs</td><td>${h.fits ? '<span class="st ok">✓ fits</span>' : '<span class="st bad">✕ over capacity</span>'}</td></tr>
        ${l.map(v => `<tr class="sub"><td style="padding-left:22px"><i class="sw" style="background:${ccol[vmCluster[v.name]] || 'var(--ink-3)'};display:inline-block"></i> ${esc(v.name)}</td><td>${vmCluster[v.name] ? clChip(vmCluster[v.name]) : '<span class="st warn">? no cluster</span>'}</td><td class="n">${fmt(v.vcpu, 0)}</td><td class="n">${fmt(v.ram_gb, 0)}</td><td class="n">${disk(v.disk_gb)}</td><td></td></tr>`).join('')}
        <tr class="sub"><td style="padding-left:22px" class="note">sum vs usable (host − overhead)</td><td></td><td class="n mono">${fmt(h.load.vcpu, 0)} / ${fmt(h.usable.vcpu, 0)}<div>${bar(h.load.vcpu, h.usable.vcpu)}</div></td><td class="n mono">${fmt(h.load.ram_gb, 0)} / ${fmt(h.usable.ram_gb, 0)}<div>${bar(h.load.ram_gb, h.usable.ram_gb)}</div></td><td class="n mono">${disk(h.load.disk_gb)}</td><td></td></tr>`;
    }).join('');
    const reps = clusters.filter(x => (x.members || []).length > 1 && x.placement === 'vm');
    return `<div class="sec-h"><h2>${esc(HH.name || 'Hypervisor cluster')}</h2><span class="note">${fmt(HH.count, 0)} × ${esc(HH.server)} · ${esc(HH.hypervisor_name || HH.hypervisor)} · ${vms.length} VMs</span></div>
      ${unplaced.length || over.length ? `<div class="card" style="border-color:var(--bad);margin-bottom:12px"><b style="color:var(--bad)">${unplaced.length ? unplaced.length + ' VM(s) not placed on a host' : ''}${unplaced.length && over.length ? ' · ' : ''}${over.length ? over.length + ' host(s) over capacity: ' + over.map(h => esc(h.host)).join(', ') : ''}</b></div>` : ''}
      <div class="tiles">${[['Hosts', fmt(HH.count, 0), `quorum min ${q.min_hosts ?? '—'} ${q.ok ? '✓' : '✕'}`], ['Per host', `${fmt(ph.cores, 0)}<small>c</small> ${fmt(ph.ram_gb, 0)}<small>GB</small>`, esc(HH.server)], ['Overhead', `${fmt(ov.cpu_cores, 0)}<small>c</small> ${fmt(ov.ram_gb, 0)}<small>GB</small>`, esc(ov.conf || '')], ['Demand', `${fmt(d.vcpu, 0)}<small>vCPU</small> ${fmt((d.ram_gb || 0) / 1024, 1)}<small>TB</small>`, ''], ['After a failure', `${fmt(cf.vcpu, 0)}<small>vCPU</small> ${fmt((cf.ram_gb || 0) / 1024, 1)}<small>TB</small>`, 'capacity of N−1 hosts']].map(([k, v, s2]) => `<div><div class="k">${k}</div><div class="v">${v}</div><div class="s">${s2}</div></div>`).join('')}</div>
      <div class="card" style="margin-bottom:16px"><h3>Quorum, failover and host count</h3><div class="kv"><div>Quorum</div><div>${esc(q.rule || '—')} · min ${q.min_hosts ?? '—'} hosts ${q.ok ? '<span class="st ok">✓</span>' : '<span class="st bad">✕</span>'}</div>${q.witness ? `<div>Witness</div><div>${esc(q.witness)}</div>` : ''}<div>Failover</div><div class="note">${esc(HH.failover_rule || '—')}</div><div>Overhead</div><div class="note">${pmark(ov.conf, ov.basis)} ${esc(ov.basis || '')}</div><div>Host count rule</div><div class="note mono">${esc(String(HH.basis || '').replace(/\s+/g, ' '))}</div></div></div>
      ${X.mgmt && X.mgmt.hv ? X.mgmt.hv(HH) : ''}
      <div class="card" style="margin-top:16px;padding:0;overflow:auto"><h3 style="padding:12px 14px 0">VMs per host</h3><table class="t"><tr><th>Host / VM</th><th>Cluster</th><th class="n">vCPU</th><th class="n">RAM GB</th><th class="n">Disk</th><th></th></tr>${hostRows}</table></div>
      <div class="card" style="margin-top:16px;padding:0;overflow:auto"><h3 style="padding:12px 14px 0">Anti-affinity: replicas on distinct hosts</h3><table class="t"><tr><th>Cluster</th><th class="n">Replicas</th><th>Hosts</th><th></th></tr>${reps.map(x => `<tr><td>${clChip(x.id)}</td><td class="n">${x.members.length}</td><td>${x.members.map(m => `${esc(m.host || '—')} <span class="note">${esc(m.device || '')}</span>`).join(' · ')}</td><td>${x.anti_affinity && x.anti_affinity.ok ? '<span class="st ok">✓ distinct</span>' : '<span class="st bad">✕ shared host</span>'}</td></tr>`).join('') || '<tr><td colspan="4" class="note">no replicated VM roles</td></tr>'}</table></div>
      ${warns.length ? `<div class="card" style="margin-top:16px;padding:0"><h3 style="padding:12px 14px 0">Checks</h3><table class="t">${warns.map(chk).join('')}</table></div>` : ''}`;
  }

  /* ---------- 3. VM / software clusters ---------- */
  function clustersView() {
    if (!clusters.length) return `<div class="empty">No management clusters in this layout (layout.mgmt.clusters; TOOLKIT.md section 11.1).</div>`;
    const nvm = (M.vms || []).length, covered = clusters.reduce((a, x) => a + x.members.filter(m => m.vm).length, 0);
    // virtualised: the VM clusters first, then the clusters that stay physical (appliances, no VM support)
    const parts = VIRT ? [['On the hypervisor cluster', clusters.filter(x => x.placement === 'vm')], ['Kept physical', clusters.filter(x => x.placement !== 'vm')]].filter(p => p[1].length)
      : [['', clusters]];
    const card = x => {
      const h = x.ha || {};
      const mem = x.members.map(m => `<tr><td class="mono">${esc(m.vm || ('node ' + m.n))}</td><td>${m.placement === 'vm' ? esc(m.host || '—') + ' → ' : ''}${m.device ? dlink(m.device) : `<span class="note">${esc(m.host || 'not placed')}</span>`}</td><td>${spec(m.spec)}</td></tr>`).join('');
      return `<div class="card" id="swc-${esc(x.id)}" style="border-top:3px solid ${ccol[x.id]}${S.swc === x.id ? ';box-shadow:0 0 0 2px var(--accent)' : ''}"><h3 style="color:var(--ink);text-transform:none;letter-spacing:0">${esc(x.name)}</h3>
        <div style="display:flex;gap:6px;flex-wrap:wrap;align-items:center;margin:4px 0 6px">${kindChip(x.kind)} <span class="chip">${esc(x.layer || '')}</span> <span class="chip">${esc({vm: 'VMs', 'bare-metal': 'bare metal', appliance: 'appliance', mixed: 'mixed'}[x.placement] || x.placement)}</span>
          <span class="mono">${h.replicas} member${h.replicas > 1 ? 's' : ''}${h.quorum ? ` · quorum ${h.quorum}` : ''}${h.tolerates != null ? ` · tolerates ${h.tolerates} failure${h.tolerates === 1 ? '' : 's'}` : ' · tolerance n/p'}</span> ${pmark(h.conf, [h.basis, h.rule].filter(Boolean).join(' · '))}
          ${x.anti_affinity && x.anti_affinity.required ? (x.anti_affinity.ok ? '<span class="st ok">✓ anti-affinity</span>' : '<span class="st bad">✕ replicas share a host</span>') : ''}</div>
        ${h.basis ? `<div class="note" style="margin-bottom:6px">HA basis: ${esc(h.basis)}${h.src ? ' · src ' + esc([].concat(h.src).join(', ')) : ''}</div>` : ''}
        <table class="t"><tr><th>Member</th><th>Runs on</th><th>Spec each</th></tr>${mem}</table>
        <div style="margin-top:6px"><span class="note">Runs:</span> ${x.tools.map(t => `<span class="chip" title="${esc(t.via || '')}">${esc(t.name || t.tool)}${t.layer ? ` <span class="note">${esc(t.layer)}</span>` : ''}</span>`).join(' ')}</div>
        ${(x.co_located_with || []).length ? `<div class="note" style="margin-top:4px">same physical hosts as ${x.co_located_with.map(clChip).join(' ')}</div>` : ''}</div>`;
    };
    return `<div class="sec-h"><h2>${VIRT ? 'VM clusters' : 'Software clusters (bare-metal members)'}</h2><span class="note">${clusters.length} clusters · ${VIRT ? `${covered} of ${nvm} VMs in a cluster` : 'members are physical servers'} · grouping ${pmark('derived', clusters[0].grouping && clusters[0].grouping.rule)} one cluster per tool role</span></div>
      ${VIRT && covered !== nvm ? `<div class="card" style="border-color:var(--warn);margin-bottom:12px"><b style="color:var(--warn)">${nvm - covered} VM(s) belong to no cluster</b></div>` : ''}
      <div class="legend" style="margin-bottom:10px">${Object.keys(KIND).filter(k => clusters.some(x => x.kind === k)).map(k => kindChip(k)).join(' ')}<span class="note">kind is derived from the catalogue's published HA notes (ƒ); "HA model n/p" = the catalogue gives a count only</span></div>
      ${parts.map(([title, list]) => `${title ? `<h2 style="margin:22px 0 4px">${esc(title)}</h2>` : ''}${Object.entries(by(list, x => x.layer || 'other')).map(([ly, l]) => `<h3 style="margin:14px 0 6px">${esc(ly)}</h3><div class="cols">${l.map(card).join('')}</div>`).join('')}`).join('')}
      ${(M.not_clustered || []).length ? `<div class="card" style="margin-top:16px;padding:0"><h3 style="padding:12px 14px 0">Not a management cluster</h3><table class="t">${M.not_clustered.map(n => `<tr><td>${esc(n.tool)} · ${esc(n.role)}</td><td class="note">${esc(n.reason)}</td></tr>`).join('')}</table></div>` : ''}`;
  }

  X.swv = {
    nav,
    view: k => k === 'physical' ? physicalView() : k === 'hv' ? hvView() : k === 'clusters' ? clustersView() : ''
  };
  const prev = X.click;
  X.click = function (t, ds) {
    if (ds.x === 'swv' || ds.x === 'swc') {
      S.swv = ds.x === 'swc' ? 'clusters' : ds.k; S.swc = ds.x === 'swc' ? ds.k : null;
      try { const u = new URL(location.href); u.searchParams.set('sw', S.swv); history.replaceState(null, '', u); } catch (e) {}
      C.closePanel(); C.setTab('software');
      if (S.swc) setTimeout(() => { const el = document.getElementById('swc-' + S.swc); if (el) el.scrollIntoView({block: 'center'}); }, 0);
      return true;
    }
    return prev ? prev(t, ds) : false;
  };
});
})();
