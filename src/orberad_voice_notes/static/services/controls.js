// The public controls of the recorder: record, pause, resume, stop, and what to do with a note that
// a reload interrupted.

import { toast } from '../host.js';
import { supported } from '../logic/media.js';
import { newId, next } from '../logic/noteslogic.js';
import { R, noteElapsed, render } from './state.js';
import {
  clearActive,
  enqueueFinish,
  enqueueSegment,
  initStore,
  persistActive,
  readActive,
} from './queue-db.js';
import { letGo, nobodyRecords, whenFree } from './livelock.js';
import { pumpSoon, wakeWait } from './upload.js';
import {
  clearTimer,
  closeAudio,
  flushSeg,
  releaseWake,
  requestWake,
  stopTracks,
} from './capture.js';
import { askAndStart, recoverSystemInterruption } from './recorder.js';

export function canRecord() {
  return supported({
    secure: globalThis.isSecureContext !== false,
    getUserMedia: !!(navigator.mediaDevices && navigator.mediaDevices.getUserMedia),
    MediaRecorder: typeof MediaRecorder !== 'undefined',
  });
}
function hex6() {
  try {
    const a = new Uint8Array(3);
    (globalThis.crypto || {}).getRandomValues(a);
    return [...a].map((x) => x.toString(16).padStart(2, '0')).join('');
  } catch {
    let s = '';
    for (let i = 0; i < 6; i++) s += Math.floor(Math.random() * 16).toString(16);
    return s;
  }
}
function startFresh() {
  const env = canRecord();
  if (!env.ok) {
    toast(env.why, { kind: 'bad' });
    return Promise.resolve();
  }
  const now = performance.now();
  const id = newId(new Date(), hex6());
  try {
    if (!R.persistAsked && navigator.storage && navigator.storage.persist) {
      R.persistAsked = true;
      const p = navigator.storage.persist();
      if (p && p.catch) p.catch(() => {});
    }
  } catch {
    /* optional persistence */
  }
  R.state = next(R.state, { type: 'click', id, now });
  R.noteId = id;
  R.nextN = 1;
  R.startedAt = now;
  R.pausedElapsed = null;
  R.lastDb = -Infinity;
  R.interrupted = null;
  return askAndStart(id, 1, { fresh: true });
}

/** Begin a note unless one is already running or paused (then nothing changes). */
export function startNew() {
  if (R.state.s !== 'idle' && R.state.s !== 'error') return Promise.resolve();
  return R.interrupted ? resumeInterrupted() : startFresh();
}

export function toggle() {
  if (R.state.s === 'idle' || R.state.s === 'error') {
    if (R.interrupted) return resumeInterrupted();
    return startFresh();
  }
  if (R.state.s === 'recording') return stop();
  if (R.state.s === 'paused') return resumePaused();
  return Promise.resolve();
}

export async function pause() {
  if (R.state.s !== 'recording') return;
  const gen = R.gen,
    id = R.noteId || R.state.id;
  R.state = next(R.state, { type: 'pause' });
  R.pausedElapsed = noteElapsed();
  clearTimer();
  releaseWake();
  render();
  const seg = R.seg;
  R.seg = null;
  if (seg) {
    const res = await flushSeg(seg, performance.now());
    if (R.gen !== gen) return;
    if (res.speech) {
      R.nextN = seg.n + 1;
      enqueueSegment(id, seg, res);
    } else R.nextN = seg.n;
  }
  stopTracks();
  closeAudio();
  persistActive(id, Math.max(1, R.nextN - 1), Date.now());
  render();
}

export async function resumePaused() {
  if (R.state.s !== 'paused') return;
  const id = R.noteId || R.state.id;
  R.state = next(R.state, { type: 'resume' });
  R.state.id = id;
  render();
  return askAndStart(id, R.nextN);
}

/** Close the running segment (and one a cut may have started meanwhile) into the queue. */
async function flushRunning(id, gen) {
  const seg = R.seg;
  R.seg = null;
  if (seg) {
    const res = await flushSeg(seg, performance.now());
    if (R.gen === gen) {
      if (res.speech) {
        R.nextN = seg.n + 1;
        await enqueueSegment(id, seg, res);
      } else R.nextN = seg.n;
    }
  }
  try {
    await R.cutP;
  } catch {
    /* gone */
  }
  if (R.seg) {
    const s2 = R.seg;
    R.seg = null;
    const res = await flushSeg(s2, performance.now());
    if (R.gen === gen && res.speech) await enqueueSegment(id, s2, res);
  }
}

export async function stop() {
  if (R.state.s === 'idle' && R.interrupted) {
    await finishInterrupted();
    return;
  }
  if (R.state.s !== 'recording' && R.state.s !== 'paused') return;
  const gen = R.gen,
    id = R.noteId || R.state.id;
  R.state = next(R.state, { type: 'stop' });
  clearTimer();
  render();
  await flushRunning(id, gen);
  if (R.gen !== gen) return;
  await enqueueFinish(id);
  await clearActive();
  letGo();
  R.gen++;
  stopTracks();
  closeAudio();
  releaseWake();
  R.state = next(R.state, { type: 'flushed' });
  R.noteId = '';
  R.startedAt = 0;
  R.pausedElapsed = null;
  R.lastDb = -Infinity;
  R.interrupted = null;
  render();
}
R.stop = stop;

/** Whether the offered note is still one that nobody records and nobody ended. */
async function stillInterrupted(a) {
  const free = await nobodyRecords(a.id, a.t0, R.segSeconds);
  const now = free ? await readActive() : null;
  if (R.interrupted !== a) return false;
  if (free && now && now.id === a.id) return true;
  R.interrupted = null;
  render();
  if (!free) toast('This note is being recorded in another tab', { kind: 'bad' });
  return false;
}

export async function resumeInterrupted() {
  const a = R.interrupted;
  if (!a || !(await stillInterrupted(a))) return;
  if (R.state.s !== 'idle' || R.noteId) return;
  const id = a.id,
    startN = (Number(a.n) || 1) + 1;
  R.interrupted = null;
  R.noteId = id;
  R.startedAt = performance.now();
  R.nextN = startN;
  R.pausedElapsed = null;
  R.state = { s: 'asking', id, n: startN, t0: R.startedAt, segT0: 0 };
  render();
  return askAndStart(id, startN);
}

export async function finishInterrupted() {
  const a = R.interrupted;
  if (!a || !(await stillInterrupted(a))) return;
  const id = a.id;
  R.interrupted = null;
  enqueueFinish(id);
  clearActive();
  R.noteId = '';
  R.startedAt = 0;
  R.pausedElapsed = null;
  render();
}

function onVisibility() {
  if (document.hidden) return;
  wakeWait();
  pumpSoon();
  if (R.state.s !== 'recording') return;
  if (R.needRecover) {
    R.needRecover = false;
    recoverSystemInterruption();
    return;
  }
  if (R.cutting || R.recovering) return;
  const ended = R.stream && R.stream.getTracks().some((tr) => tr.readyState === 'ended');
  const inactive = R.seg && R.seg.rec && R.seg.rec.state === 'inactive';
  if (!R.stream || ended || inactive) {
    recoverSystemInterruption();
    return;
  }
  releaseWake();
  requestWake();
}

/** A note this browser was recording when a page died: offered, unless another tab records it
 * still; then only if that tab goes away without ending it. */
async function offerInterrupted() {
  const a = R.activeStored;
  const idle = () => R.state.s === 'idle' && !R.noteId && !R.interrupted;
  if (!a || !idle()) return;
  if (await nobodyRecords(a.id, a.t0, R.segSeconds)) {
    if (idle()) R.interrupted = a;
    return;
  }
  whenFree(a.id, async () => {
    const now = await readActive();
    if (now && now.id === a.id && idle()) {
      R.interrupted = now;
      render();
    }
  });
}

export function init() {
  if (R.inited) return;
  R.inited = true;
  R.ready = initStore().then(async () => {
    await offerInterrupted();
    render();
    pumpSoon();
  });
  document.addEventListener('visibilitychange', onVisibility);
  addEventListener('online', () => {
    wakeWait();
    pumpSoon();
  });
}
