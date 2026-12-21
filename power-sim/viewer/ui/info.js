// "i" buttons that explain how a section is simulated, for any viewer page.
//
//   <h2 data-info="How this panel is worked out…">Grid connection</h2>
//   import { infoIcons } from './ui/info.js'; infoIcons();
//
// Each element with data-info gets a small (i) button after its text; pressing it shows the note in a
// popover under the heading (Escape or a click elsewhere closes it). Clicks on the button and the popover
// do not fold a collapsible heading. Paragraph breaks: a blank line ("\n\n") in the attribute.

export function infoIcons(root = document) {
  for (const h of root.querySelectorAll('[data-info]:not([data-info-done])')) {
    h.dataset.infoDone = '1';
    const b = document.createElement('button');
    b.type = 'button';
    b.className = 'info-btn';
    b.textContent = 'i';
    b.setAttribute('aria-label', 'How this is simulated');
    b.setAttribute('aria-expanded', 'false');
    const pop = document.createElement('div');
    pop.className = 'info-pop';
    pop.hidden = true;
    pop.innerHTML = h.dataset.info.split(/\n\s*\n/).map((p) => `<p>${p}</p>`).join('');
    const stop = (e) => { e.stopPropagation(); };
    b.addEventListener('click', (e) => {
      stop(e); e.preventDefault();
      const open = pop.hidden;
      for (const o of document.querySelectorAll('.info-pop')) { o.hidden = true; o.previousSibling?.setAttribute?.('aria-expanded', 'false'); }
      pop.hidden = !open;
      b.setAttribute('aria-expanded', String(open));
    });
    b.addEventListener('keydown', stop);
    pop.addEventListener('click', stop);
    h.append(b, pop);
  }
}

document.addEventListener('click', () => { for (const o of document.querySelectorAll('.info-pop')) o.hidden = true; });
document.addEventListener('keydown', (e) => { if (e.key === 'Escape') for (const o of document.querySelectorAll('.info-pop')) o.hidden = true; });
