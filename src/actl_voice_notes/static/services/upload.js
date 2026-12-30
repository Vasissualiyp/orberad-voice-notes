// The upload loop: one item at a time, per note create, segments by n, finish. Offline and passing
// faults wait and try again; a refused sign-in or full storage stops the loop and keeps the items.

import { getSdk } from '../host.js';
import { BASE, classify, nextItem, retryDelay, segPath } from '../logic/noteslogic.js';
import { Q, R } from './state.js';
import { dropItem, enqueueCreate, enqueueDelete, toastOnce, updateItem } from './queue-db.js';

const remade = new Set(); // notes this tab has made again on the server, once each
const waiting = new Set(); // new notes the server has too many unfinished recordings for

export function wakeWait() {
  const f = R.wakeWait;
  if (f) f();
}
export function pumpSoon() {
  if (R.pumpTimer) return;
  R.pumpTimer = setTimeout(() => {
    R.pumpTimer = null;
    pump();
  }, 0);
}
R.pumpSoon = pumpSoon;

function waitRetry(ms) {
  return new Promise((resolve) => {
    let done = false;
    const fin = () => {
      if (done) return;
      done = true;
      clearTimeout(t);
      removeEventListener('online', fin);
      document.removeEventListener('visibilitychange', onVis);
      if (R.wakeWait === fin) R.wakeWait = null;
      resolve();
    };
    const onVis = () => {
      if (!document.hidden) fin();
    };
    const t = setTimeout(fin, Math.max(0, ms));
    addEventListener('online', fin);
    document.addEventListener('visibilitychange', onVis);
    R.wakeWait = fin;
  });
}
function post(api, it) {
  const note = `${BASE}/notes/${encodeURIComponent(it.id)}`;
  if (it.kind === 'create') return api.post(`${BASE}/notes`, { id: it.id });
  if (it.kind === 'seg') {
    const headers = { 'content-type': 'application/octet-stream' };
    return api.raw('POST', segPath(it.id, it.n, it.mime, it.ms), it.blob, { headers });
  }
  if (it.kind === 'finish') return api.post(`${note}/finish`, {});
  // only ever a note without any sound, which the person's own stop made
  return api.post(`${note}/delete`, { confirm: true }, { via: 'click' });
}
async function sendItem(it) {
  try {
    await post(getSdk().api, it);
    return { status: 200 };
  } catch (e) {
    return { status: e.status || 0, code: e.code, error: e.message, after: e.retryAfter };
  }
}
/** What an answer does to the queue: true to go on, false to stop for now. */
async function settle(it, res) {
  const kind = classify(res.status, res.code, res.error);
  if (kind === 'ok') {
    if (it.kind !== 'seg') waiting.clear(); // a finish or a delete makes room
    await dropItem(it.key);
  } else if (kind === 'empty') {
    await dropItem(it.key);
    await enqueueDelete(it.id);
    toastOnce('nospeech:' + it.id, 'No speech heard', { kind: 'bad' });
  } else if (
    kind === 'gone' &&
    it.kind !== 'create' &&
    it.kind !== 'delete' &&
    !remade.has(it.id)
  ) {
    // The note is gone while this browser still holds parts of it: removed on another device, or
    // by the server's sweep after a day without upload. Make it again rather than lose the audio.
    remade.add(it.id);
    await enqueueCreate(it.id);
  } else if (kind === 'drop' || kind === 'gone') {
    await dropItem(it.key);
    const why =
      kind === 'gone'
        ? 'The recording is missing on the server'
        : 'A recording could not be uploaded';
    toastOnce('drop:' + it.id, why, { kind: 'bad' });
  } else if (kind === 'auth') {
    toastOnce('auth', 'Sign in again to upload your recording', { kind: 'error' });
    return false;
  } else if (kind === 'full') {
    const why = res.status === 507 ? 'Notes storage full' : `Not uploaded: ${res.error}`;
    toastOnce('full', why, { kind: 'error' });
    return false;
  } else {
    if (res.code === 'too_many_open') {
      toastOnce('open:' + it.id, `Kept here and sent later: ${res.error}`, { kind: 'error' });
      waiting.add(it.id);
      if (nextItem([...Q.values()], waiting) !== it) return true; // others go first
    }
    const tries = Number(it.tries) || 0;
    it.tries = tries + 1;
    await updateItem(it);
    await waitRetry(Math.max(retryDelay(tries), (Number(res.after) || 0) * 1000));
  }
  return true;
}
export async function pump() {
  if (R.pumping) return;
  R.pumping = true;
  try {
    await (R.ready || Promise.resolve());
    while (true) {
      let chain;
      do {
        chain = R.writeChain;
        await chain.catch(() => {});
      } while (chain !== R.writeChain);
      if (!Q.size) break;
      const it = nextItem([...Q.values()], waiting);
      if (typeof navigator !== 'undefined' && navigator.onLine === false) {
        await waitRetry(2000);
        continue;
      }
      if (!(await settle(it, await sendItem(it)))) break;
    }
  } finally {
    R.pumping = false;
  }
}
