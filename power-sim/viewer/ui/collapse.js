// Collapsible sections for any viewer page.
//
//   import { collapsible } from './ui/collapse.js';
//   collapsible();                          // every h2 in a section.panel, and aside > h3
//   collapsible(el, { headings: 'h2' });    // or a chosen root and heading selector
//
// Clicking a heading (or Enter/Space on it) folds everything after it up to the
// next heading of the same level, so it works for a panel with one heading and
// for a sidebar of h3 groups alike. State is kept per page in localStorage
// (key: the heading's data-key, else its first text). Content that a view
// re-renders is picked up by a MutationObserver. collapseAll(true|false) folds
// or opens every section; a "fold all" button is added where data-collapse-all
// marks a container. Opening a section fires a window resize so charts redraw.

const STORE = 'collapse:' + location.pathname;
const DEFAULT_HEADINGS = 'section.panel h2, aside > h3, .collapsible h2, .collapsible h3';

function load() {
  try { return JSON.parse(localStorage.getItem(STORE) || '{}'); } catch { return {}; }
}
function save(s) {
  try { localStorage.setItem(STORE, JSON.stringify(s)); } catch { /* private window: state is per visit */ }
}

let state = load();
const roots = [];

function keyOf(h) {
  if (h.dataset.key) return h.dataset.key;
  const first = [...h.childNodes].find(n => n.nodeType === 3 && n.textContent.trim());
  return (first ? first.textContent : h.textContent).trim();
}

function body(h) {
  const out = [];
  for (let el = h.nextElementSibling; el && el.tagName !== h.tagName; el = el.nextElementSibling) out.push(el);
  return out;
}

function paint(h) {
  const folded = !!state[keyOf(h)];
  h.classList.toggle('folded', folded);
  h.setAttribute('aria-expanded', String(!folded));
  for (const el of body(h)) el.classList.toggle('is-folded', folded);
}

function toggle(h, folded) {
  const k = keyOf(h);
  folded = folded ?? !state[k];
  if (folded) state[k] = 1; else delete state[k];
  save(state);
  paint(h);
  if (!folded) window.dispatchEvent(new Event('resize'));
}

function mark(root, sel) {
  for (const h of root.querySelectorAll(sel)) {
    if (!h.classList.contains('fold-head')) {
      h.classList.add('fold-head');
      h.tabIndex = 0;
      h.setAttribute('role', 'button');
    }
    paint(h);
  }
}

export function collapsible(root = document.body, { headings = DEFAULT_HEADINGS } = {}) {
  roots.push({ root, sel: headings });
  root.addEventListener('click', e => {
    const h = e.target.closest('.fold-head');
    if (h && root.contains(h) && !e.target.closest('a, button, input, select, label')) toggle(h);
  });
  root.addEventListener('keydown', e => {
    const h = e.target.closest?.('.fold-head');
    if (h && (e.key === 'Enter' || e.key === ' ')) { e.preventDefault(); toggle(h); }
  });
  mark(root, headings);
  let queued = false;
  new MutationObserver(() => {
    if (queued) return;
    queued = true;
    requestAnimationFrame(() => { queued = false; mark(root, headings); });
  }).observe(root, { childList: true, subtree: true });
  for (const c of root.querySelectorAll('[data-collapse-all]')) addButtons(c);
}

export function collapseAll(folded) {
  for (const { root, sel } of roots) for (const h of root.querySelectorAll(sel)) {
    const k = keyOf(h);
    if (folded) state[k] = 1; else delete state[k];
    paint(h);
  }
  save(state);
  if (!folded) window.dispatchEvent(new Event('resize'));
}

function addButtons(c) {
  for (const [label, folded] of [['Fold all', true], ['Open all', false]]) {
    const b = document.createElement('button');
    b.type = 'button';
    b.className = 'fold-all';
    b.textContent = label;
    b.addEventListener('click', () => collapseAll(folded));
    c.append(b);
  }
}
