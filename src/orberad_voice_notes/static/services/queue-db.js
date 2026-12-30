// The durable upload queue: IndexedDB (database orberad.x.voice-notes), or memory when the browser
// refuses it. Every segment is written here before it is uploaded.

import { toast } from '../host.js';
import { Q, R, paint } from './state.js';

const DB_NAME = 'orberad.x.voice-notes',
  DB_VERSION = 1;
let DB = null,
  MEM_ONLY = false;

export const memoryOnly = () => MEM_ONLY;

function reqP(req) {
  return new Promise((res, rej) => {
    req.onsuccess = () => res(req.result);
    req.onerror = () => rej(req.error || new Error('idb'));
  });
}
function openDb() {
  return new Promise((res, rej) => {
    let req;
    try {
      if (!globalThis.indexedDB) return rej(new Error('no idb'));
      req = indexedDB.open(DB_NAME, DB_VERSION);
    } catch (e) {
      return rej(e);
    }
    req.onupgradeneeded = () => {
      const db = req.result;
      if (!db.objectStoreNames.contains('queue')) db.createObjectStore('queue', { keyPath: 'key' });
      if (!db.objectStoreNames.contains('meta')) db.createObjectStore('meta', { keyPath: 'key' });
    };
    req.onsuccess = () => res(req.result);
    req.onerror = () => rej(req.error || new Error('idb error'));
    req.onblocked = () => rej(new Error('idb blocked'));
  });
}
async function dbGetAll(store) {
  const tx = DB.transaction(store, 'readonly');
  return reqP(tx.objectStore(store).getAll());
}
async function dbGet(store, key) {
  const tx = DB.transaction(store, 'readonly');
  return reqP(tx.objectStore(store).get(key));
}
function dbPut(store, item) {
  return new Promise((res, rej) => {
    const tx = DB.transaction(store, 'readwrite');
    tx.objectStore(store).put(item);
    tx.oncomplete = () => res();
    tx.onerror = () => rej(tx.error || new Error('idb write'));
    tx.onabort = () => rej(tx.error || new Error('idb abort'));
  });
}
function dbDel(store, key) {
  return new Promise((res, rej) => {
    const tx = DB.transaction(store, 'readwrite');
    tx.objectStore(store).delete(key);
    tx.oncomplete = () => res();
    tx.onerror = () => rej(tx.error || new Error('idb delete'));
    tx.onabort = () => rej(tx.error || new Error('idb abort'));
  });
}
function memToast() {
  if (R.memToast) return;
  R.memToast = true;
  toast('Recording kept in memory only: do not close this tab', { kind: 'error' });
}
function lostDb() {
  MEM_ONLY = true;
  memToast();
}

export async function initStore() {
  try {
    DB = await openDb();
    const items = await dbGetAll('queue');
    for (const it of items || []) if (it && it.key) Q.set(it.key, it);
    const activeNote = await dbGet('meta', 'active');
    if (activeNote && activeNote.id)
      R.activeStored = { id: activeNote.id, n: Number(activeNote.n) || 1, t0: activeNote.t0 };
  } catch {
    MEM_ONLY = true;
    DB = null;
  }
}
function persist(fn) {
  const p = R.writeChain.then(fn).catch(() => {});
  R.writeChain = p;
  return p;
}
function writeItem(item) {
  Q.set(item.key, item);
  paint();
  return persist(async () => {
    await (R.ready || Promise.resolve());
    if (MEM_ONLY || !DB) return memToast();
    try {
      await dbPut('queue', item);
    } catch {
      lostDb();
    }
  });
}
function enqueue(item) {
  const p = writeItem(item);
  p.then(() => R.pumpSoon());
  return p;
}
export function enqueueCreate(id) {
  const key = 'c/' + id;
  if (Q.has(key)) return Promise.resolve();
  return enqueue({ key, kind: 'create', id, at: Date.now(), tries: 0 });
}
export function enqueueSegment(id, seg, res) {
  const key = `s/${id}/${String(seg.n).padStart(4, '0')}`;
  if (Q.has(key)) return Promise.resolve();
  const { mime, ms, blob } = res;
  return enqueue({ key, kind: 'seg', id, n: seg.n, mime, ms, blob, at: Date.now(), tries: 0 });
}
export function enqueueFinish(id) {
  const key = 'f/' + id;
  if (Q.has(key)) return Promise.resolve();
  return enqueue({ key, kind: 'finish', id, at: Date.now(), tries: 0 });
}
export function enqueueDelete(id) {
  const key = 'd/' + id;
  if (Q.has(key)) return Promise.resolve();
  return enqueue({ key, kind: 'delete', id, at: Date.now(), tries: 0 });
}
export const updateItem = (item) => writeItem(item);
export async function dropItem(key) {
  Q.delete(key);
  paint();
  await persist(async () => {
    await (R.ready || Promise.resolve());
    if (MEM_ONLY || !DB) return;
    try {
      await dbDel('queue', key);
    } catch {
      /* keeps falling back to memory */
    }
  });
}
function queueMeta(activeNote) {
  const p = R.metaChain
    .then(async () => {
      await (R.ready || Promise.resolve());
      if (MEM_ONLY || !DB) return;
      try {
        if (activeNote) await dbPut('meta', { key: 'active', ...activeNote });
        else await dbDel('meta', 'active');
      } catch {
        /* memory queue still works */
      }
    })
    .catch(() => {});
  R.metaChain = p;
  return p;
}
export function persistActive(id, n, t0) {
  R.activeStored = { id, n, t0 };
  return queueMeta({ id, n, t0 });
}
export function clearActive() {
  R.activeStored = null;
  return queueMeta(null);
}
/** The note this browser last recorded and did not end, as the database has it now. */
export async function readActive() {
  if (MEM_ONLY || !DB) return R.activeStored || null;
  try {
    const found = await dbGet('meta', 'active');
    return found && found.id ? { id: found.id, n: Number(found.n) || 1, t0: found.t0 } : null;
  } catch {
    return R.activeStored || null;
  }
}
/** Forget what this browser still had to upload for a note the person deleted. */
export async function forgetNote(id) {
  const keys = [...Q.values()].filter((it) => it.id === id).map((it) => it.key);
  for (const key of keys) await dropItem(key);
}
export function toastOnce(key, msg, opts) {
  if (R.seen.has(key)) return;
  R.seen.add(key);
  toast(msg, opts);
}
