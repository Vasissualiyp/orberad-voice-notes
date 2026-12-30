// What the recorder is doing, shared by the recorder, the queue and every view of them. Views
// subscribe: `render` after a change of what is shown, `paint` for the clock, meter and queue count.

import { MAX_NOTE_S, SEG_S } from '../logic/noteslogic.js';

export const Q = new Map(); // key -> queue item (mirror of the IndexedDB queue or the in-memory fallback)
export const R = {
  state: { s: 'idle', id: '', n: 1, t0: 0, segT0: 0 },
  inited: false,
  gen: 0,
  stream: null,
  audio: null,
  srcNode: null,
  analyser: null,
  buf: null,
  timer: null,
  seg: null,
  cutting: false,
  cutP: Promise.resolve(),
  recovering: false,
  needRecover: false,
  nextN: 1,
  noteId: '',
  startedAt: 0,
  pausedElapsed: null,
  lastDb: -Infinity,
  wake: null,
  wakeP: null,
  interrupted: null,
  ready: null,
  writeChain: Promise.resolve(),
  metaChain: Promise.resolve(),
  pumpTimer: null,
  pumping: false,
  wakeWait: null,
  seen: new Set(),
  memToast: false,
  segSeconds: SEG_S,
  pumpSoon: () => {}, // set by the upload loop
  stop: () => {}, // set by the controls
};

const views = new Set();

/** @param {{render?: () => void, paint?: () => void}} view @returns {() => void} */
export function subscribe(view) {
  views.add(view);
  return () => views.delete(view);
}

function tell(what) {
  for (const view of views) view[what]?.();
}

export const paint = () => tell('paint');

/** A note is being recorded, paused or finished right now. */
export const active = () => ['recording', 'paused', 'stopping'].includes(R.state.s);

export function render() {
  tell('render');
  try {
    if (active() && R.noteId) document.body.dataset.recNote = R.noteId;
    else delete document.body.dataset.recNote;
  } catch {
    /* no body in tests */
  }
}

export function noteElapsed() {
  if (R.state.s === 'paused' && R.pausedElapsed != null) return R.pausedElapsed;
  if (!R.startedAt) return 0;
  return Math.max(0, Math.min(MAX_NOTE_S * 1000, performance.now() - R.startedAt));
}
