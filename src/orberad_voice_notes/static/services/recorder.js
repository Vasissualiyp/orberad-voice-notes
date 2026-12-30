// The segmented recorder: a new MediaRecorder per segment on one kept stream, cut at a pause near
// the limit, and recovery when the system stops the microphone.

import { toast } from '../host.js';
import { errorText, pickMime } from '../logic/media.js';
import { MAX_NOTE_S, TICK_MS, cutDecision, next } from '../logic/noteslogic.js';
import { R, noteElapsed, paint, render } from './state.js';
import {
  clearActive,
  enqueueCreate,
  enqueueFinish,
  enqueueSegment,
  persistActive,
} from './queue-db.js';
import { holdNote, letGo } from './livelock.js';
import {
  clearTimer,
  closeAudio,
  flushSeg,
  releaseWake,
  requestWake,
  sampleDb,
  setupAudio,
  stopStream,
  stopTracks,
} from './capture.js';

function tick(gen) {
  if (R.gen !== gen || R.state.s !== 'recording') return;
  const now = performance.now();
  if (R.startedAt && now - R.startedAt >= MAX_NOTE_S * 1000) {
    R.stop();
    return;
  }
  const db = sampleDb();
  R.lastDb = db;
  const seg = R.seg;
  if (seg) seg.levels.push(db);
  paint();
  if (seg && !R.cutting && cutDecision(now - seg.t0, seg.levels, R.segSeconds) === 'cut')
    cutNow(gen, now);
}
function newRecorder() {
  const picked = pickMime((m) => {
    try {
      return MediaRecorder.isTypeSupported(m);
    } catch {
      return false;
    }
  });
  try {
    const rec = new MediaRecorder(R.stream, { mimeType: picked, audioBitsPerSecond: 32000 });
    return { rec, picked };
  } catch {
    return { rec: new MediaRecorder(R.stream), picked };
  }
}
/** The server takes parts 1 to 400 of a note; a later one would be refused and lost. */
const MAX_SEGMENTS = 400;

function startSegment(n, gen) {
  if (R.gen !== gen || R.state.s !== 'recording' || !R.stream) return;
  if (n > MAX_SEGMENTS) {
    toast('This note has reached its last part and was stopped. Record a new note to go on.', {
      kind: 'bad',
    });
    R.stop();
    return;
  }
  let made;
  try {
    made = newRecorder();
  } catch (err) {
    failRecording(err);
    return;
  }
  const { rec, picked } = made;
  const mime = rec.mimeType || picked || 'audio/webm';
  const seg = { rec, chunks: [], n, mime, t0: performance.now(), levels: [] };
  rec.ondataavailable = (e) => {
    if (e.data && e.data.size) seg.chunks.push(e.data);
  };
  rec.onerror = (e) => {
    if (R.gen === gen) failRecording((e && e.error) || new Error('recorder failed'));
  };
  R.seg = seg;
  R.nextN = n;
  try {
    rec.start(1000);
  } catch (err) {
    failRecording(err);
    return;
  }
  if (!R.timer) R.timer = setInterval(() => tick(gen), TICK_MS);
  persistActive(R.noteId, n, Date.now());
  R.lastDb = -Infinity;
  render();
}
function cutNow(gen, now) {
  if (R.cutting || !R.seg) return;
  R.cutting = true;
  const seg = R.seg;
  R.seg = null;
  const p = (async () => {
    try {
      const res = await flushSeg(seg, now);
      if (R.gen !== gen) return;
      if (res.speech) {
        R.nextN = seg.n + 1;
        enqueueSegment(R.noteId, seg, res);
      } else R.nextN = seg.n;
      if (R.state.s === 'recording' && R.stream) startSegment(R.nextN, gen);
    } catch {
      /* a cut that failed leaves the next one to start */
    } finally {
      R.cutting = false;
    }
  })();
  R.cutP = p;
}
function watchTracks(stream, gen) {
  for (const tr of stream.getTracks()) {
    try {
      tr.onended = () => {
        if (R.gen !== gen || R.state.s !== 'recording') return;
        if (document.hidden) {
          R.needRecover = true;
          return;
        }
        recoverSystemInterruption();
      };
    } catch {
      /* no track events */
    }
  }
}
function quiet() {
  clearTimer();
  stopTracks();
  closeAudio();
  releaseWake();
}
/** The microphone was not given: an interrupted note stays paused, a new one is given up. */
function refused(err, id, startN, interrupted) {
  if (interrupted) {
    R.pausedElapsed = R.pausedElapsed != null ? R.pausedElapsed : noteElapsed();
    R.state = { s: 'paused', id, n: startN, t0: R.state.t0 || 0, segT0: 0 };
    quiet();
    render();
    toast('Recording was interrupted by the system', { kind: 'bad' });
  } else {
    R.state = next(R.state, { type: 'denied' });
    quiet();
    letGo();
    R.interrupted = null;
    render();
    toast(errorText(err), { kind: 'bad' });
  }
}
export async function askAndStart(id, startN, { fresh = false, interrupted = false } = {}) {
  const gen = ++R.gen;
  holdNote(id);
  R.state.id = id;
  if (R.state.s !== 'asking')
    R.state = { s: 'asking', id, n: startN, t0: R.state.t0 || performance.now(), segT0: 0 };
  render();
  let stream;
  try {
    stream = await navigator.mediaDevices.getUserMedia({
      audio: { echoCancellation: true, noiseSuppression: true, channelCount: 1 },
    });
    if (R.gen !== gen || R.state.s !== 'asking') {
      stopStream(stream);
      return false;
    }
    R.stream = stream;
    const now = performance.now();
    R.state = next(R.state, { type: 'granted', now });
    R.state.id = id;
    R.state.s = 'recording';
    R.noteId = id;
    R.nextN = startN;
    if (fresh || !R.startedAt) R.startedAt = now;
    R.pausedElapsed = null;
    R.needRecover = false;
    setupAudio(stream);
    watchTracks(stream, gen);
    requestWake();
    if (fresh) enqueueCreate(id);
    startSegment(startN, gen);
    render();
    return true;
  } catch (err) {
    if (R.gen === gen) refused(err, id, startN, interrupted);
    return false;
  }
}

function failRecording(err) {
  if (R.state.s !== 'recording') return;
  const id = R.noteId || R.state.id;
  R.gen++;
  R.state = next(R.state, { type: 'failed' });
  clearTimer();
  const rec = R.seg && R.seg.rec;
  R.seg = null;
  if (rec) {
    try {
      if (rec.state !== 'inactive') rec.stop();
    } catch {
      /* gone */
    }
  }
  quiet();
  // the parts already kept make a note; without a finish it would wait a day for the sweep
  if (id) enqueueFinish(id);
  clearActive().then(letGo);
  R.noteId = '';
  render();
  toast(errorText(err), { kind: 'bad' });
}

export async function recoverSystemInterruption() {
  if (R.recovering || R.state.s !== 'recording') return;
  R.recovering = true;
  const gen = R.gen,
    id = R.noteId || R.state.id;
  try {
    if (R.cutP) {
      try {
        await R.cutP;
      } catch {
        /* gone */
      }
    }
    if (R.gen !== gen || R.state.s !== 'recording') return;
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
    R.pausedElapsed = noteElapsed();
    quiet();
    R.state = next(R.state, { type: 'pause' });
    R.state = next(R.state, { type: 'resume' });
    R.state.id = id;
    render();
    await askAndStart(id, R.nextN, { interrupted: true });
  } catch {
    /* next visible check may retry */
  } finally {
    R.recovering = false;
  }
}
