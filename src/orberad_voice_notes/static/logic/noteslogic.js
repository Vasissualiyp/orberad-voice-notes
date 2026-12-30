// Pure rules of voice notes and lecture recording: ids, segment cutting, speech detection, the recorder
// state machine, the upload queue order/classification/backoff, the note row page helpers and clocks. No DOM, no imports.

export const SEG_S = 60,
  LOOKBACK_S = 10,
  SILENCE_MS = 600,
  LEVEL_DB = -45,
  SPEECH_MS = 300,
  TICK_MS = 100,
  MAX_NOTE_S = 14400;
export const MAX_EDIT = 200000;

/** Client note id: local YYYYMMDD + '-' + 6 lowercase hex characters. */
export function newId(date, rand6) {
  const d = date instanceof Date ? date : new Date(date == null ? 0 : date);
  const ok = !isNaN(d.getTime());
  const p = (n) => String(Math.abs(Math.trunc(n))).padStart(2, '0');
  const day = ok ? `${d.getFullYear()}${p(d.getMonth() + 1)}${p(d.getDate())}` : '00000000';
  const hex = String(rand6 ?? '')
    .toLowerCase()
    .replace(/[^0-9a-f]/g, '')
    .slice(0, 6)
    .padEnd(6, '0');
  return `${day}-${hex}`;
}

const SILENCE_TICKS = Math.max(1, Math.round(SILENCE_MS / TICK_MS));

/** 'cut' at the hard limit, or early in a pause inside the last LOOKBACK_S seconds of the segment; else 'keep'. */
export function cutDecision(elapsedMs, levels, segS = SEG_S) {
  const e = Number(elapsedMs) || 0,
    limit = (Number(segS) || SEG_S) * 1000;
  if (e >= limit) return 'cut';
  if (e < Math.max(0, (Number(segS) || SEG_S) - LOOKBACK_S) * 1000) return 'keep';
  const lv = Array.isArray(levels) ? levels : [];
  if (lv.length < SILENCE_TICKS) return 'keep';
  const tail = lv.slice(-SILENCE_TICKS);
  return tail.every((x) => Number(x) < LEVEL_DB) ? 'cut' : 'keep';
}

/** True when ticks above LEVEL_DB add up to at least SPEECH_MS (the rule of the voice plugin's dictation). */
export function speechIn(levels) {
  if (!Array.isArray(levels) || !levels.length) return false;
  let ms = 0;
  for (const l of levels) if (typeof l === 'number' && l > LEVEL_DB) ms += TICK_MS;
  return ms >= SPEECH_MS;
}

const evType = (ev) =>
  typeof ev === 'string'
    ? ev
    : ev && typeof ev === 'object'
      ? ev.type || ev.kind || ev.event || ''
      : '';
const evNow = (ev) =>
  ev && typeof ev === 'object' ? (ev.now ?? ev.at ?? ev.time ?? ev.t ?? 0) : 0;
const st = (s, id, n, t0, segT0) => ({ s, id, n, t0, segT0 });
const IDLE = () => st('idle', '', 1, 0, 0);

/**
 * Recorder state machine: states {s: idle|asking|recording|paused|stopping|error, id, n, t0, segT0}; unknown events
 * return the same object (identity).
 */
export function next(state, ev) {
  const b = state && typeof state === 'object' ? state : IDLE();
  const s = b.s,
    k = evType(ev),
    o = ev && typeof ev === 'object' ? ev : {};
  const id = b.id || '';
  const n = Number(b.n) || 1,
    t0 = Number(b.t0) || 0,
    segT0 = Number(b.segT0) || 0;
  const now = evNow(o);
  const freshId = () =>
    typeof o.id === 'string' && o.id ? o.id : newId(new Date(now || 0), o.rand6 || '000000');
  if (s === 'idle' && k === 'click') return st('asking', freshId(), 1, now, now);
  if (s === 'asking' && k === 'granted') return st('recording', id, n, t0 || now, now || segT0);
  if (s === 'asking' && k === 'denied') return st('error', id, n, t0, segT0);
  if (s === 'recording' && k === 'cut') return st('recording', id, n + 1, t0, now);
  if (s === 'recording' && k === 'pause') return st('paused', id, n, t0, segT0);
  if (s === 'paused' && k === 'resume') return st('asking', id, n, t0, segT0);
  if ((s === 'recording' || s === 'paused') && k === 'stop')
    return st('stopping', id, n, t0, segT0);
  if (s === 'stopping' && k === 'flushed') return IDLE();
  if (s === 'error' && k === 'click') return st('asking', freshId(), 1, now, now);
  if (s === 'recording' && k === 'failed') return st('error', id, n, t0, segT0);
  return state;
}

export const BASE = '/api/x/voice-notes';

/** The POST URL of one segment: BASE + '/notes/ID/segment?n=..&mime=..&ms=..' (mime URL-encoded). */
export function segPath(id, n, mime, ms) {
  const num = (v) => Math.max(0, Math.round(Number(v) || 0));
  return `${BASE}/notes/${encodeURIComponent(String(id ?? ''))}/segment?n=${num(n)}&mime=${encodeURIComponent(String(mime ?? ''))}&ms=${num(ms)}`;
}

function itemMeta(it) {
  const key = String((it && it.key) || '');
  const parts = key.split('/');
  const k = parts[0] || '';
  const kind =
    (it && it.kind) ||
    (k === 'c' ? 'create' : k === 's' ? 'seg' : k === 'f' ? 'finish' : k === 'd' ? 'delete' : k);
  const id = (it && it.id) || parts[1] || '';
  const n = Number(it && it.n != null ? it.n : parts[2] || 0) || 0;
  const at = Number(it && it.at) || 0;
  return { kind, id, n, at };
}

/** Queue order: create, then segments by n, then finish, per note; notes by their first `at`. */
export function order(items) {
  const list = Array.isArray(items) ? items.slice() : [];
  const groups = new Map();
  for (const it of list) {
    const m = itemMeta(it);
    if (!groups.has(m.id)) groups.set(m.id, { id: m.id, arr: [] });
    groups.get(m.id).arr.push({ it, ...m });
  }
  const gs = [...groups.values()].map((g) => {
    const create = g.arr.find((x) => x.kind === 'create');
    const firstAt = create && create.at ? create.at : Math.min(...g.arr.map((x) => x.at || 0));
    return { ...g, firstAt };
  });
  gs.sort((a, b) => a.firstAt - b.firstAt || (a.id < b.id ? -1 : a.id > b.id ? 1 : 0));
  const rank = (k) => (k === 'create' ? 0 : k === 'seg' ? 1 : k === 'finish' ? 2 : 3);
  const out = [];
  for (const g of gs) {
    g.arr.sort((a, b) => rank(a.kind) - rank(b.kind) || a.n - b.n || a.at - b.at);
    for (const x of g.arr) out.push(x.it);
  }
  return out;
}

/**
 * The item to send now: the first in order, but a note the server has no room for yet (`waiting`,
 * ids) stands back for the others, whose finish makes that room.
 */
export function nextItem(items, waiting) {
  const list = order(items);
  return list.find((it) => !waiting.has(itemMeta(it).id)) ?? list[0];
}

/** Map an upload answer (status, the server's error code and message) to the queue's action. */
export function classify(status, code, message = '') {
  const s = Number(status) || 0;
  if (s >= 200 && s < 300) return 'ok';
  if (s === 401 || s === 403) return 'auth';
  if (s === 404) return 'gone';
  if (s === 507) return 'full';
  if (s === 409 && code === 'finished') return 'drop';
  if (s === 409 && code === 'nothing_recorded') return 'empty';
  // too many notes: the recording stays on this device until the owner makes room
  if (s === 409 && code === 'too_many_notes') return 'full';
  if (s === 409 && code === 'too_many_open') return 'retry'; // passes when another one is finished
  // core's answer when the network broke off in the middle of an upload (tests/test_contract.py)
  if (s === 400 && code === 'bad_request' && message === 'the client went away') return 'retry';
  if (s === 400 || s === 413 || s === 415) return 'drop';
  if (s === 0 || s === 408 || s === 429 || s >= 500) return 'retry';
  if (s >= 400 && s < 500) return 'drop';
  return 'retry';
}

/** Upload retry wait: 2 s, 4 s, 8 s ... capped at 60 s. */
export function retryDelay(tries) {
  const t = Math.max(0, Number(tries) || 0);
  return Math.min(60000, 2000 * Math.pow(2, t));
}

/** Long clock: '4:05', '1:02:03'. */
export function clockLong(ms) {
  const total = Math.max(0, Math.floor((Number(ms) || 0) / 1000));
  const h = Math.floor(total / 3600),
    m = Math.floor((total % 3600) / 60),
    s = total % 60;
  const p = (n) => String(n).padStart(2, '0');
  return h > 0 ? `${h}:${p(m)}:${p(s)}` : `${m}:${p(s)}`;
}

// ---- Notes page row helpers ------------------------------------------------------------------------------------------------

/** When the note was made, in ms; `created` is ISO text or seconds. */
export function createdMs(row) {
  const c = (row || {}).created;
  if (typeof c === 'string') return Date.parse(c) || 0;
  const n = Number(c) || 0;
  return n > 1e12 ? n : n * 1000;
}

/** The row title, else `Dictation 15 Dec 10:02` (local date/time of `created`). */
export function titleOf(row, locale = 'en-GB') {
  const r = row || {};
  const t = String(r.title || '').trim();
  if (t) return t;
  const label = r.kind === 'lecture' ? 'Lecture' : 'Dictation';
  const c = createdMs(r) / 1000;
  if (!Number.isFinite(c) || !c) return label;
  const d = new Date(c > 1e12 ? c : c * 1000);
  if (isNaN(d.getTime())) return label;
  try {
    const day = new Intl.DateTimeFormat(locale || 'en-GB', {
      day: 'numeric',
      month: 'short',
    }).format(d);
    const time = new Intl.DateTimeFormat(locale || 'en-GB', {
      hour: '2-digit',
      minute: '2-digit',
      hour12: false,
    }).format(d);
    return `${label} ${day} ${time}`;
  } catch {
    return `${label} ${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
  }
}

/** The state chip of a note row. */
export function chipOf(row) {
  const r = row || {},
    s = r.state;
  if (s === 'recording') return 'recording';
  if (s === 'transcribing')
    return `transcribing ${(Number(r.ok) || 0) + (Number(r.skipped) || 0)} of ${Number(r.segments) || 0}`;
  if (s === 'transcribed') return r.hold ? 'held' : 'ready';
  if (s === 'handed-off') return 'handed over';
  if (s === 'organized') return 'organized';
  if (s === 'failed') return `failed ${Number(r.failed) || 0}`;
  return s ? String(s) : '';
}

/** Filter the list by the chip: all | ready | handed over | failed. */
export function filterRows(rows, f) {
  const list = Array.isArray(rows) ? rows : [];
  const k = String(f || 'all')
    .trim()
    .toLowerCase()
    .replace(/[_-]+/g, ' ');
  if (!k || k === 'all') return list.slice();
  if (k === 'ready') return list.filter((r) => r && r.state === 'transcribed');
  if (k === 'handed over' || k === 'handed')
    return list.filter((r) => r && (r.state === 'handed-off' || r.state === 'organized'));
  if (k === 'failed') return list.filter((r) => r && r.state === 'failed');
  return list.slice();
}

/** Whether the transcript can be edited in the page: no segment is waiting and it is short enough.
 * A handed over note can be edited too: it is then handed over again. */
const EDITABLE = ['transcribed', 'failed', 'handed-off', 'organized'];

export function canEdit(row) {
  const r = row || {};
  return EDITABLE.includes(r.state) && (Number(r.chars) || 0) <= MAX_EDIT;
}

const size = (bytes) => {
  const b = Math.max(0, Number(bytes) || 0);
  if (b >= 1e9) return `${Math.round(b / 1e8) / 10} GB`;
  return `${Math.round(b / 1e5) / 10} MB`;
};

/** '1.2 GB of 5 GB used \u00b7 audio kept on this server for 30 days after a note is done' */
export function usageText(usage, keepDays) {
  const u = usage || {};
  const parts = [];
  if (u.max_bytes) parts.push(`${size(u.bytes)} of ${size(u.max_bytes)} used`);
  const days = Number(keepDays);
  if (days === 0) parts.push('audio kept on this server until you delete it');
  else if (days > 0)
    parts.push(
      `audio kept on this server for ${days} day${days === 1 ? '' : 's'} after a note is done`,
    );
  return parts.join(' \u00b7 ');
}
