/* dcforge saved configs (WORKFLOWS.md section 3): one list from two stores.
   - browser: localStorage key 'dcforge-configs' (works on the static site and any file share, no sign-in)
   - account: the service's saved layouts (GET /api/layouts when signed in; each row carries its request)
   A config is {id, title, kind, request, created, updated, store}. kind is 'cluster' today ('whitespace' and
   'site' are reserved for entry approaches 2 and 3, not implemented). Pure functions take the storage object
   so they run in node for tests (tests/test_configs.py). */
(function (root) {
'use strict';
const KEY = 'dcforge-configs';
const KINDS = ['cluster', 'whitespace', 'site'];

function toMs(v) {
  if (v == null || v === '') return 0;
  if (typeof v === 'number') return v < 1e12 ? v * 1000 : v;
  const n = Number(v); if (!isNaN(n)) return toMs(n);
  return Date.parse(v) || 0;
}
function load(storage) {
  try { const a = JSON.parse(storage.getItem(KEY) || '[]'); return Array.isArray(a) ? a.filter(c => c && c.id && c.request) : []; }
  catch (e) { return []; }
}
function write(storage, list) { storage.setItem(KEY, JSON.stringify(list)); return list; }
function newId(now) { return 'c' + (now || Date.now()).toString(36) + Math.random().toString(36).slice(2, 6); }
function summary(req) {
  if (!req) return '';
  const size = req.nodes != null ? `${req.nodes} nodes` : req.sus != null ? `${req.sus} SU` : '';
  return [req.arch, size, req.mgmt && req.mgmt.deploy].filter(Boolean).join(' · ');
}
function defaultTitle(req) { return summary(req) || 'Untitled config'; }

/* insert or update (same id) a browser config; returns the stored config */
function upsert(storage, cfg, now) {
  now = now || Date.now();
  if (!cfg || !cfg.request) throw new Error('a config needs a request');
  const kind = KINDS.includes(cfg.kind) ? cfg.kind : 'cluster';
  const list = load(storage), i = cfg.id ? list.findIndex(c => c.id === cfg.id) : -1;
  const out = i >= 0
    ? Object.assign({}, list[i], {title: cfg.title || list[i].title, request: cfg.request, kind, updated: now})
    : {id: cfg.id || newId(now), title: cfg.title || defaultTitle(cfg.request), kind, request: cfg.request, created: now, updated: now};
  if (i >= 0) list[i] = out; else list.push(out);
  write(storage, list);
  return Object.assign({store: 'browser'}, out);
}
function get(storage, id) { const c = load(storage).find(x => x.id === id); return c ? Object.assign({store: 'browser'}, c) : null; }
function rename(storage, id, title, now) {
  const list = load(storage), c = list.find(x => x.id === id);
  if (!c || !String(title || '').trim()) return null;
  c.title = String(title).trim(); c.updated = now || Date.now(); write(storage, list); return c;
}
function remove(storage, id) { const list = load(storage), kept = list.filter(c => c.id !== id); write(storage, kept); return kept.length !== list.length; }

/* the service's GET /api/layouts rows -> configs */
function fromServer(rows) {
  return (rows || []).map(r => ({id: 'srv-' + r.id, server_id: r.id, title: r.title || defaultTitle(r.request), kind: 'cluster',
    request: r.request, created: toMs(r.created_at), updated: toMs(r.updated_at), store: 'account', stale: !!r.stale}));
}
/* both stores, newest first */
function merged(storage, serverRows) {
  const all = load(storage).map(c => Object.assign({store: 'browser'}, c)).concat(fromServer(serverRows));
  return all.sort((a, b) => toMs(b.updated) - toMs(a.updated));
}
/* where a config opens (relative to the site folder) */
function href(cfg) {
  if (!cfg) return 'builder.html#new';
  if (cfg.kind && cfg.kind !== 'cluster') return '#' + cfg.kind;  // approaches 2 and 3: not implemented
  return cfg.store === 'account' ? 'builder.html#layout=' + encodeURIComponent(cfg.server_id) : 'builder.html#cfg=' + encodeURIComponent(cfg.id);
}

const API = {KEY, KINDS, load, upsert, get, rename, remove, fromServer, merged, href, summary, defaultTitle, toMs};
if (typeof module !== 'undefined' && module.exports) module.exports = API;
else root.DCConfigs = API;
})(typeof window !== 'undefined' ? window : this);
