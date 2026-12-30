// The microphone while a note runs: the stream and its level, the screen wake lock and closing one
// segment's MediaRecorder into a Blob.

import { rmsDb } from '../logic/media.js';
import { speechIn } from '../logic/noteslogic.js';
import { R } from './state.js';

export function stopStream(stream) {
  if (!stream) return;
  try {
    for (const tr of stream.getTracks()) tr.stop();
  } catch {
    /* gone */
  }
}
export function stopTracks() {
  const s = R.stream;
  R.stream = null;
  stopStream(s);
}
export function closeAudio() {
  try {
    R.srcNode && R.srcNode.disconnect();
  } catch {
    /* gone */
  }
  try {
    R.analyser && R.analyser.disconnect();
  } catch {
    /* gone */
  }
  R.srcNode = R.analyser = R.buf = null;
  const ac = R.audio;
  R.audio = null;
  if (ac) {
    try {
      const p = ac.close();
      if (p && p.catch) p.catch(() => {});
    } catch {
      /* closed */
    }
  }
}
export function clearTimer() {
  if (R.timer) {
    clearInterval(R.timer);
    R.timer = null;
  }
}
export function setupAudio(stream) {
  const AC = globalThis.AudioContext || globalThis.webkitAudioContext;
  if (!AC) return;
  try {
    const ctx = new AC();
    const src = ctx.createMediaStreamSource(stream);
    const an = ctx.createAnalyser();
    an.fftSize = 1024;
    src.connect(an);
    R.audio = ctx;
    R.srcNode = src;
    R.analyser = an;
    R.buf = new Float32Array(an.fftSize);
    if (ctx.state === 'suspended' && ctx.resume) {
      const p = ctx.resume();
      if (p && p.catch) p.catch(() => {});
    }
  } catch {
    /* recording still works without a level meter */
  }
}
export function sampleDb() {
  if (!R.analyser || !R.buf) return -Infinity;
  try {
    R.analyser.getFloatTimeDomainData(R.buf);
    return rmsDb(R.buf);
  } catch {
    return -Infinity;
  }
}
export function requestWake() {
  if (!navigator.wakeLock || !navigator.wakeLock.request || R.wake || R.wakeP)
    return Promise.resolve();
  try {
    const p = navigator.wakeLock.request('screen');
    R.wakeP = p;
    return Promise.resolve(p)
      .then((sentinel) => {
        if (R.wakeP !== p) {
          try {
            sentinel && sentinel.release && sentinel.release();
          } catch {
            /* gone */
          }
          return;
        }
        R.wakeP = null;
        R.wake = sentinel || null;
        if (sentinel && sentinel.addEventListener)
          sentinel.addEventListener('release', () => {
            if (R.wake === sentinel) R.wake = null;
          });
      })
      .catch(() => {
        R.wakeP = null;
      });
  } catch {
    R.wakeP = null;
    return Promise.resolve();
  }
}
export function releaseWake() {
  const s = R.wake;
  R.wake = null;
  R.wakeP = null;
  if (s) {
    try {
      const p = s.release && s.release();
      if (p && p.catch) p.catch(() => {});
    } catch {
      /* gone */
    }
  }
}
function stopRecorder(rec) {
  return new Promise((resolve) => {
    if (!rec || rec.state === 'inactive') return resolve();
    let done = false;
    const fin = () => {
      if (done) return;
      done = true;
      try {
        rec.removeEventListener('stop', fin);
      } catch {
        /* gone */
      }
      resolve();
    };
    try {
      rec.addEventListener('stop', fin, { once: true });
    } catch {
      /* gone */
    }
    const to = setTimeout(fin, 1500);
    const clear = () => clearTimeout(to);
    try {
      rec.addEventListener('stop', clear, { once: true });
    } catch {
      /* gone */
    }
    try {
      rec.stop();
    } catch {
      clear();
      fin();
    }
  });
}
export async function flushSeg(seg, endNow) {
  await stopRecorder(seg.rec);
  const ms = Math.max(0, Math.round((endNow || performance.now()) - seg.t0));
  let blob;
  try {
    blob = new Blob(seg.chunks, { type: seg.mime });
  } catch {
    blob = new Blob([]);
  }
  return { speech: speechIn(seg.levels) && blob.size > 0, blob, ms, mime: seg.mime, n: seg.n };
}
