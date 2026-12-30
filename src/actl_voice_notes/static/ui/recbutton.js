// The big record button of the Notes page: the same recorder as the small button in the status
// place, which shows the pill while a note runs.

import { h, icon } from '../host.js';
import { R, subscribe } from '../services/state.js';
import { canRecord, stop, toggle } from '../services/controls.js';

/** @returns {{el: HTMLElement, destroy: () => void}} */
export function recordHero() {
  const ok = canRecord();
  const label = h('span', { class: 'nrec-t', text: 'Record a note' });
  const btn = h(
    'button',
    {
      class: 'nrec',
      type: 'button',
      'data-testid': 'notes-record',
      disabled: !ok.ok,
      'aria-label': 'Record a note',
      'aria-pressed': 'false',
    },
    icon('mic'),
    label,
  );
  const sub = h('small', {
    class: 'muted nrec-s',
    'data-testid': 'notes-record-hint',
    text: ok.ok
      ? 'Tap to start, tap again to finish. Long recordings are cut into parts and kept on this device until uploaded.'
      : ok.why,
  });
  const sync = () => {
    const rec = R.state.s === 'recording' || R.state.s === 'paused';
    label.textContent = rec ? 'Stop recording' : 'Record a note';
    btn.setAttribute('aria-label', label.textContent);
    btn.setAttribute('aria-pressed', String(rec));
    btn.classList.toggle('live', rec);
  };
  btn.addEventListener('click', () =>
    R.state.s === 'recording' || R.state.s === 'paused' ? stop() : toggle(),
  );
  const off = subscribe({ render: sync });
  sync();
  return { el: h('div', { class: 'nrec-wrap' }, btn, sub), destroy: off };
}
