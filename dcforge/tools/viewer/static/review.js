/* Reviewer queue: lists corrections from the ref-arch service (TOOLKIT.md section 13) and accepts or rejects them. */
(function () {
'use strict';
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]));
const meta = document.querySelector('meta[name="ra-service"]');
const BASE = window.RA_SERVICE || (meta && meta.content) || (location.protocol.startsWith('http') ? location.origin + '/api' : null);
const q = document.getElementById('q');
try { const t = localStorage.getItem('ra-theme'); if (t) document.documentElement.dataset.theme = t; } catch (e) {}
async function j(path, opt) { const r = await fetch(BASE + path, Object.assign({credentials: 'include'}, opt || {})); if (!r.ok) throw new Error(r.status + ' ' + await r.text()); return r.json(); }
async function load() {
  if (!BASE) return none();
  try { await j('/health'); } catch (e) { return none(); }
  let me = null; try { me = await j('/me'); } catch (e) {}
  document.getElementById('who').textContent = me ? (me.email || me.name || '') + (me.reviewer ? ' · reviewer' : '') : 'not signed in';
  if (!me) { q.innerHTML = `<div class="empty">Sign in to review: <a class="lnk" href="${esc(BASE + '/auth/google/start?return=' + encodeURIComponent(location.href))}">Sign in with Google</a></div>`; return; }
  const st = document.getElementById('st').value;
  let l = []; try { l = await j('/corrections?status=' + st); } catch (e) { q.innerHTML = `<div class="empty">${esc(e.message)}</div>`; return; }
  l = Array.isArray(l) ? l : l.items || [];
  q.innerHTML = l.length ? l.map(c => `<div class="card" style="margin-bottom:12px"><h3>#${esc(c.id)} · ${esc(c.user || c.submitted_by || '')} · ${esc((c.created || c.ts || '').slice(0, 16))} · ${esc(c.status || st)}</h3>
    <table class="t"><tr><th>Item</th><th>Field</th><th class="n">From</th><th class="n">To</th><th>Note</th></tr>${(c.changes || []).map(o => `<tr><td class="mono">${esc(o.target)} ${esc(o.id)}</td><td class="mono">${esc(o.path)}</td><td class="n">${esc(o.original ?? '—')}</td><td class="n"><b>${esc(o.value)}</b></td><td class="note">${esc(o.note || '')}</td></tr>`).join('')}</table>
    <div class="kv" style="margin-top:8px"><div>Source</div><div>${c.evidence && c.evidence.url ? `<a href="${esc(c.evidence.url)}" target="_blank" rel="noopener">${esc(c.evidence.doc || c.evidence.url)}</a>` : esc((c.evidence || {}).doc || '')} ${esc((c.evidence || {}).page || '')} ${esc((c.evidence || {}).date || '')}</div><div>Note</div><div>${esc((c.evidence || {}).note || '')}</div></div>
    ${me.reviewer && st === 'pending' ? `<div style="display:flex;gap:8px;margin-top:10px"><input type="text" placeholder="Reviewer note" data-note="${esc(c.id)}" style="flex:1;height:32px;border:1px solid var(--rule);border-radius:3px;padding:0 8px;background:var(--sheet);color:var(--ink)"><button class="more" style="margin:0" data-act="accept" data-id="${esc(c.id)}">Accept</button><button class="more" style="margin:0" data-act="reject" data-id="${esc(c.id)}">Reject</button></div>` : ''}</div>`).join('') : '<div class="empty">Nothing in this queue.</div>';
}
function none() { q.innerHTML = `<div class="empty"><b>The review queue needs the live ref-arch service.</b><br>This is a static copy; corrections are submitted and reviewed on the service (Google sign-in). Viewers keep overrides in the browser and can export them as JSON.</div>`; }
document.addEventListener('click', async ev => {
  const b = ev.target.closest('[data-act]'); if (!b) return;
  const note = (document.querySelector(`[data-note="${b.dataset.id}"]`) || {}).value || '';
  try { await j(`/corrections/${encodeURIComponent(b.dataset.id)}/${b.dataset.act}`, {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({note})}); load(); } catch (e) { alert(e.message); }
});
document.getElementById('st').addEventListener('change', load);
load();
})();
