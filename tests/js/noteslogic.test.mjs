import { test } from 'node:test';
import assert from 'node:assert/strict';
import * as L from '../../src/orberad_voice_notes/static/logic/noteslogic.js';

test('new id has the date and 6 hex', () => {
  assert.equal(L.newId(new Date(2026, 11, 15, 10, 2), 'a1b2c3'), '20261215-a1b2c3');
  assert.equal(L.newId(new Date(2026, 0, 3, 0, 0), '0F9E8D'), '20260103-0f9e8d');
  assert.match(L.newId(Date.now(), 'abc123'), /^\d{8}-[0-9a-f]{6}$/);
});

test('cut at the hard limit', () => {
  assert.equal(L.cutDecision(59999, [], 60), 'keep');
  assert.equal(L.cutDecision(60000, [0, 0, 0, 0, 0, 0], 60), 'cut');
  assert.equal(L.cutDecision(60001, [-20, -20, -20], 60), 'cut');
});

test('cut early only in a pause inside the lookback window', () => {
  const silent = Array(60).fill(-50);
  assert.equal(L.cutDecision(49999, silent, 60), 'keep');
  assert.equal(L.cutDecision(50000, silent, 60), 'cut');
  assert.equal(L.cutDecision(55000, [...Array(30).fill(-50), -20], 60), 'keep');
  assert.equal(L.cutDecision(59000, [...Array(20).fill(-20), ...Array(6).fill(-50)], 60), 'cut');
  assert.equal(L.cutDecision(55000, [-45, -45, -45, -45, -45, -45], 60), 'keep');
  assert.equal(L.cutDecision(55000, [-46, -46, -46, -46, -46, -46], 60), 'cut');
});

test('no cut before the window even in silence', () => {
  assert.equal(L.cutDecision(49000, Array(100).fill(-60), 60), 'keep');
  assert.equal(L.cutDecision(0, Array(100).fill(-60), 60), 'keep');
});

test('speech needs 300 ms above the gate', () => {
  assert.equal(L.speechIn([]), false);
  assert.equal(L.speechIn([-45, -45, -45, -45, -45, -45]), false);
  assert.equal(L.speechIn([-20, -20]), false);
  assert.equal(L.speechIn([-20, -20, -20]), true);
  assert.equal(L.speechIn([-20, -60, -20, -60, -20]), true);
});

test('state machine follows the table', () => {
  const S = (s, id = 'n1', n = 1, t0 = 0, segT0 = 0) => ({ s, id, n, t0, segT0 });
  assert.deepEqual(
    L.next(S('idle'), { type: 'click', id: 'n1', now: 10 }),
    S('asking', 'n1', 1, 10, 10),
  );
  assert.deepEqual(
    L.next(S('asking'), { type: 'granted', now: 500 }),
    S('recording', 'n1', 1, 500, 500),
  );
  assert.deepEqual(L.next(S('asking'), { type: 'denied' }), S('error'));
  assert.deepEqual(
    L.next(S('recording', 'n1', 2, 10, 10), { type: 'cut', now: 30 }),
    S('recording', 'n1', 3, 10, 30),
  );
  assert.deepEqual(L.next(S('recording'), { type: 'pause' }), S('paused'));
  assert.deepEqual(L.next(S('paused', 'same'), { type: 'resume' }), S('asking', 'same'));
  assert.deepEqual(L.next(S('recording'), { type: 'stop' }), S('stopping'));
  assert.deepEqual(L.next(S('paused'), { type: 'stop' }), S('stopping'));
  assert.deepEqual(L.next(S('stopping'), { type: 'flushed' }), S('idle', '', 1, 0, 0));
  assert.deepEqual(
    L.next(S('error'), { type: 'click', id: 'n2', now: 20 }),
    S('asking', 'n2', 1, 20, 20),
  );
  assert.deepEqual(L.next(S('recording'), { type: 'failed' }), S('error'));
});

test('unknown events keep the same object', () => {
  const idle = { s: 'idle', id: '', n: 1, t0: 0, segT0: 0 };
  assert.equal(L.next(idle, { type: 'stop' }), idle);
  assert.equal(L.next(idle, 'nonsense'), idle);
  const rec = { s: 'recording', id: 'x', n: 1, t0: 0, segT0: 0 };
  assert.equal(L.next(rec, { type: 'granted' }), rec);
  assert.equal(L.next(rec, { type: 'resume' }), rec);
  const paused = { s: 'paused', id: 'x', n: 1, t0: 0, segT0: 0 };
  assert.equal(L.next(paused, { type: 'cut' }), paused);
  assert.equal(L.next(paused, { type: 'pause' }), paused);
});

test('segment url encodes the mime', () => {
  assert.equal(
    L.segPath('20261215-a1b2c3', 2, 'audio/webm;codecs=opus', 5003),
    '/api/x/voice-notes/notes/20261215-a1b2c3/segment?n=2&mime=audio%2Fwebm%3Bcodecs%3Dopus&ms=5003',
  );
  assert.equal(
    L.segPath('id', 1, 'audio/mp4', 0),
    '/api/x/voice-notes/notes/id/segment?n=1&mime=audio%2Fmp4&ms=0',
  );
});

test('order puts create first and finish last per note', () => {
  const items = [
    { key: 'f/b', kind: 'finish', id: 'b', at: 10 },
    { key: 's/b/0002', kind: 'seg', id: 'b', n: 2, at: 9 },
    { key: 'c/a', kind: 'create', id: 'a', at: 5 },
    { key: 's/b/0001', kind: 'seg', id: 'b', n: 1, at: 8 },
    { key: 'c/b', kind: 'create', id: 'b', at: 7 },
    { key: 'f/a', kind: 'finish', id: 'a', at: 6 },
    { key: 's/a/0002', kind: 'seg', id: 'a', n: 2 },
    { key: 's/a/0001', kind: 'seg', id: 'a', n: 1 },
  ];
  const got = L.order(items).map((x) => x.key);
  assert.deepEqual(got, [
    'c/a',
    's/a/0001',
    's/a/0002',
    'f/a',
    'c/b',
    's/b/0001',
    's/b/0002',
    'f/b',
  ]);
  const noKind = [
    { key: 'f/n', at: 2 },
    { key: 's/n/0002', at: 1 },
    { key: 'c/n', at: 0 },
    { key: 's/n/0001', at: 1 },
  ];
  assert.deepEqual(
    L.order(noKind).map((x) => x.key),
    ['c/n', 's/n/0001', 's/n/0002', 'f/n'],
  );
});

test('classify maps every status', () => {
  assert.equal(L.classify(200), 'ok');
  for (const s of [400, 413, 415]) assert.equal(L.classify(s, 'bad'), 'drop');
  assert.equal(L.classify(409, 'finished'), 'drop');
  assert.equal(L.classify(409, 'nothing_recorded'), 'empty');
  assert.equal(L.classify(409, 'too_many_open'), 'retry');
  assert.equal(L.classify(400, 'bad_request', 'the client went away'), 'retry');
  assert.equal(L.classify(400, 'bad_request', 'bad ms'), 'drop');
  assert.equal(L.classify(409, 'too_many_notes'), 'full');
  assert.equal(L.classify(404, 'no such note'), 'gone');
  for (const s of [401, 403]) assert.equal(L.classify(s, 'x'), 'auth');
  assert.equal(L.classify(507, 'notes storage full'), 'full');
  for (const s of [0, 408, 429, 500, 502, 503, 504]) assert.equal(L.classify(s, 'x'), 'retry');
});

test('retry delay doubles and caps', () => {
  assert.equal(L.retryDelay(0), 2000);
  assert.equal(L.retryDelay(1), 4000);
  assert.equal(L.retryDelay(2), 8000);
  assert.equal(L.retryDelay(5), 60000);
  assert.equal(L.retryDelay(20), 60000);
});

test('long clock', () => {
  assert.equal(L.clockLong(0), '0:00');
  assert.equal(L.clockLong(245000), '4:05');
  assert.equal(L.clockLong(3723000), '1:02:03');
  assert.equal(L.clockLong(3600000), '1:00:00');
  assert.equal(L.clockLong(-5), '0:00');
});

test('title falls back to kind and date', () => {
  const created = new Date(2026, 11, 15, 10, 2).getTime() / 1000;
  assert.equal(
    L.titleOf({ title: 'The quick test lecture', kind: 'lecture', created }),
    'The quick test lecture',
  );
  assert.equal(
    L.titleOf({ title: '  ', kind: 'dictation', created }, 'en-GB'),
    'Dictation 15 Dec 10:02',
  );
  assert.equal(L.titleOf({ title: '', kind: 'lecture', created }, 'en-GB'), 'Lecture 15 Dec 10:02');
  assert.equal(L.titleOf({ title: '', kind: 'dictation' }), 'Dictation');
});

test('chip for each state', () => {
  assert.equal(L.chipOf({ state: 'recording' }), 'recording');
  assert.equal(
    L.chipOf({ state: 'transcribing', ok: 12, skipped: 0, segments: 59 }),
    'transcribing 12 of 59',
  );
  assert.equal(L.chipOf({ state: 'transcribed', hold: false }), 'ready');
  assert.equal(L.chipOf({ state: 'transcribed', hold: true }), 'held');
  assert.equal(L.chipOf({ state: 'handed-off' }), 'handed over');
  assert.equal(L.chipOf({ state: 'organized' }), 'organized');
  assert.equal(L.chipOf({ state: 'failed', failed: 2 }), 'failed 2');
});

test('filter chips', () => {
  const rows = [
    { id: 'r', state: 'transcribed' },
    { id: 'a', state: 'handed-off' },
    { id: 'o', state: 'organized' },
    { id: 'f', state: 'failed' },
    { id: 't', state: 'transcribing' },
  ];
  assert.deepEqual(
    L.filterRows(rows, 'all').map((r) => r.id),
    ['r', 'a', 'o', 'f', 't'],
  );
  assert.deepEqual(
    L.filterRows(rows, 'ready').map((r) => r.id),
    ['r'],
  );
  assert.deepEqual(
    L.filterRows(rows, 'handed over').map((r) => r.id),
    ['a', 'o'],
  );
  assert.deepEqual(
    L.filterRows(rows, 'failed').map((r) => r.id),
    ['f'],
  );
  assert.deepEqual(
    L.filterRows(rows, '').map((r) => r.id),
    ['r', 'a', 'o', 'f', 't'],
  );
});

test('edit only when ready and short', () => {
  assert.equal(L.canEdit({ state: 'transcribed', chars: 10 }), true);
  assert.equal(L.canEdit({ state: 'failed', chars: 10 }), true);
  assert.equal(L.canEdit({ state: 'transcribing', chars: 10 }), false);
  assert.equal(L.canEdit({ state: 'handed-off', chars: 10 }), true);
  assert.equal(L.canEdit({ state: 'transcribed', chars: 200000 }), true);
  assert.equal(L.canEdit({ state: 'transcribed', chars: 200001 }), false);
});

test('title and date of an ISO time', () => {
  const created = new Date(2026, 11, 15, 10, 2).toISOString();
  assert.equal(L.titleOf({ kind: 'lecture', created }, 'en-GB'), 'Lecture 15 Dec 10:02');
});

test('storage line', () => {
  const usage = { bytes: 1.2e9, max_bytes: 5e9 };
  assert.equal(
    L.usageText(usage, 30),
    '1.2 GB of 5 GB used \u00b7 audio kept on this server for 30 days after a note is done',
  );
  assert.equal(
    L.usageText({ bytes: 2500000, max_bytes: 5e9 }, 0),
    '2.5 MB of 5 GB used \u00b7 audio kept on this server until you delete it',
  );
  assert.equal(L.usageText(null, 1), 'audio kept on this server for 1 day after a note is done');
});
