// The status place on every page: a small record button, and while a note runs the pill with its
// clock, level and controls. On a wide screen it stands in the narrow rail, on a phone in a bar.

import { h, clear, icon, isTouchOnly, isViewer } from '../host.js';
import { clockLong } from '../logic/noteslogic.js';
import { Q, R, noteElapsed, subscribe } from '../services/state.js';
import {
  canRecord,
  finishInterrupted,
  pause,
  resumeInterrupted,
  resumePaused,
  stop,
  toggle,
} from '../services/controls.js';

const isIOS = () => {
  try {
    const ua = String((globalThis.navigator && navigator.userAgent) || '');
    return (
      /iP(hone|ad|od)/.test(ua) || (/Macintosh/.test(ua) && Number(navigator.maxTouchPoints) > 1)
    );
  } catch {
    return false;
  }
};

function btn(cls, tid, label, aria, onclick) {
  return h('button', {
    class: 'btn recbtn ' + cls,
    type: 'button',
    'data-testid': tid,
    'aria-label': aria,
    text: label,
    onclick,
  });
}
function meter() {
  const b = h('span', { class: 'recmeter', 'aria-hidden': 'true' });
  for (let i = 0; i < 5; i++) b.append(h('i'));
  return b;
}
function paintMeter(bars, db) {
  const lvl = Number.isFinite(db) ? Math.max(0, Math.min(1, (db + 60) / 60)) : 0;
  for (let i = 0; i < bars.children.length; i++) {
    const v = Math.max(0, Math.min(1, lvl * (1.15 - i * 0.12)));
    bars.children[i].style.height = Math.round(4 + v * 16) + 'px';
  }
}

function smallButton() {
  const env = canRecord();
  return h(
    'button',
    {
      class: 'btn recfab',
      type: 'button',
      'data-testid': 'rec-small',
      'aria-label': 'Record a note',
      'aria-disabled': env.ok ? null : 'true',
      title: env.ok ? 'Record a note' : env.why,
      onclick: () => toggle(),
    },
    icon('mic'),
  );
}

/** The parts of a running or interrupted note; `phone` says whether there is room for words. */
function parts(phone, view) {
  const s = R.state.s;
  if (R.interrupted && s === 'idle')
    return [
      'interrupted',
      h('span', { class: 'rectext', text: phone ? 'Recording interrupted' : 'Inter\u00adrupted' }),
      btn('primary', 'rec-resume', 'Resume', 'Resume recording', () => resumeInterrupted()),
      btn('', 'rec-finish', 'Finish', 'Finish the interrupted recording', () =>
        finishInterrupted(),
      ),
    ];
  if (s === 'stopping') return ['stopping', h('span', { class: 'rectext', text: 'Finishing…' })];
  if (s !== 'recording' && s !== 'paused') return null;
  view.time = h('span', { class: 'rectime', 'data-testid': 'rec-time' });
  view.bars = meter();
  const toggler =
    s === 'paused'
      ? btn('', 'rec-resume', 'Resume', 'Resume recording', () => resumePaused())
      : btn('', 'rec-pause', 'Pause', 'Pause recording', () => pause());
  return [
    s,
    h('i', { class: 'recdot', 'aria-hidden': 'true' }),
    view.time,
    view.bars,
    toggler,
    btn('stop', 'rec-stop', 'Stop', 'Stop and finish the note', () => stop()),
  ];
}

export function mountPill(el, { phone, onNotesPage }) {
  const fab = h('div', { class: 'recfab-wrap' });
  const pill = h('div', {
    class: 'recpill',
    'data-testid': 'rec-pill',
    role: 'group',
    'aria-label': 'Note recording',
    hidden: true,
  });
  const ios = h('div', {
    class: 'rec-ios-banner',
    'data-testid': 'rec-ios',
    text: 'Keep this screen on while recording',
    hidden: true,
  });
  el.append(fab, pill, ios);
  const view = { time: null, bars: null, queue: null };
  let shown = '';

  function paint() {
    if (view.time) view.time.textContent = clockLong(noteElapsed());
    if (view.bars) paintMeter(view.bars, R.lastDb);
    if (view.queue) {
      view.queue.hidden = !Q.size;
      view.queue.textContent = Q.size ? `${Q.size} to upload` : '';
    }
    if (!shown) pill.hidden = !Q.size;
  }
  function render() {
    if (isViewer()) return;
    view.time = view.bars = null;
    const found = parts(phone, view);
    shown = found ? found[0] : '';
    view.queue = h('span', { class: 'recqueue', 'data-testid': 'rec-queue', hidden: true });
    pill.className = 'recpill ' + shown;
    pill.hidden = !found;
    clear(pill, found ? found.slice(1) : null, view.queue);
    fab.hidden = !!found || onNotesPage();
    if (!fab.firstChild) fab.append(smallButton());
    const running = shown === 'recording' || shown === 'paused';
    ios.hidden = !(running && isTouchOnly() && isIOS());
    paint();
  }
  if (isViewer()) return { update() {}, destroy() {} };
  const off = subscribe({ render, paint });
  render();
  return { update: render, destroy: off };
}
