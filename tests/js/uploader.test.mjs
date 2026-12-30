import { beforeEach, test } from 'node:test';
import assert from 'node:assert/strict';
import { emit, fakeBrowser, fakeSdk, refusal, until } from './fakes.mjs';
import { Q, R } from '../../src/orberad_voice_notes/static/services/state.js';
import * as db from '../../src/orberad_voice_notes/static/services/queue-db.js';
import { pump } from '../../src/orberad_voice_notes/static/services/upload.js';

fakeBrowser();
const BASE = '/api/x/voice-notes';
const ID = '20301215-a1b2c3';
const segment = (n) => [{ n }, { mime: 'audio/webm', ms: 1000, blob: new Blob(['x']) }];

beforeEach(() => {
  Q.clear();
  R.seen.clear();
});

async function fill(...numbers) {
  const writes = [
    db.enqueueFinish(ID),
    ...numbers.map((n) => db.enqueueSegment(ID, ...segment(n))),
  ];
  writes.push(db.enqueueCreate(ID));
  await Promise.all(writes);
}
const paths = (calls) => calls.map((c) => c.path.replace(`${BASE}/notes`, '').split('?')[0]);

test('create, segments by number, finish', async () => {
  const { calls } = fakeSdk();
  await fill(2, 1);
  await until(() => !Q.size);
  assert.deepEqual(paths(calls), ['', `/${ID}/segment`, `/${ID}/segment`, `/${ID}/finish`]);
  assert.match(calls[1].path, /\?n=1&mime=audio%2Fwebm&ms=1000$/);
  assert.equal(calls[1].headers['content-type'], 'application/octet-stream');
});

test('a passing fault waits and tries again, and "online" wakes it', async () => {
  let fail = 2;
  const { calls } = fakeSdk((call) => {
    if (call.method === 'POST' && call.path.includes('segment') && fail-- > 0)
      throw refusal(503, 'down');
  });
  await fill(1);
  await until(() => R.wakeWait);
  emit('online');
  await until(() => fail === 0 && R.wakeWait);
  emit('online');
  await until(() => !Q.size);
  assert.equal(paths(calls).filter((p) => p.endsWith('segment')).length, 3);
});

for (const [status, code, said] of [
  [401, 'not_signed_in', /Sign in again/],
  [507, 'storage_full', /Notes storage full/],
  [409, 'too_many_notes', /Not uploaded/],
]) {
  test(`${status} ${code} stops the queue and keeps the recording`, async () => {
    const { calls, toasts } = fakeSdk(() => {
      throw refusal(status, code, 'there are too many notes');
    });
    await fill(1);
    await until(() => toasts.length && !R.pumping);
    assert.equal(Q.size, 3);
    assert.equal(calls.length, 1);
    assert.match(toasts.at(-1).message, said);
  });
}

for (const [what, path, status, code, message] of [
  ['too many open recordings', '/notes', 409, 'too_many_open', 'too many unfinished recordings'],
  ['a body cut off on its way', '/segment', 400, 'bad_request', 'the client went away'],
]) {
  test(`${what}: tried again, and nothing is lost`, async () => {
    let fail = true;
    const { calls, toasts } = fakeSdk((call) => {
      if (fail && call.path.split('?')[0].endsWith(path)) throw refusal(status, code, message);
    });
    await fill(1);
    await until(() => R.wakeWait);
    assert.ok(R.pumping && [...Q.values()].some((item) => item.kind === 'seg'));
    assert.equal(
      toasts.some((t) => t.message.startsWith('Kept here')),
      code === 'too_many_open',
    );
    fail = false;
    emit('online');
    await until(() => !Q.size);
    assert.deepEqual(paths(calls).slice(-2), [`/${ID}/segment`, `/${ID}/finish`]);
    assert.equal(calls.length, 4);
  });
}

test('a new note the server has no room for lets the finish of another one go first', async () => {
  const old = '20301214-0000bb';
  let open = 1; // of at most 1
  const { calls } = fakeSdk((call) => {
    if (call.path.endsWith('/notes') && open) throw refusal(409, 'too_many_open', 'too many');
    if (call.path.includes(old) && call.path.endsWith('/finish')) open--;
  });
  await db.enqueueCreate(ID);
  await until(() => R.wakeWait);
  await db.enqueueSegment(ID, ...segment(1));
  await db.enqueueFinish(old); // comes after the new note in the queue
  emit('online');
  await until(() => !Q.size);
  assert.deepEqual(paths(calls).slice(-3), [`/${old}/finish`, '', `/${ID}/segment`]);
  assert.equal(open, 0);
});

test('a note without any sound is deleted by the person who stopped it', async () => {
  const { calls, toasts } = fakeSdk((call) => {
    if (call.path.endsWith('/finish')) throw refusal(409, 'nothing_recorded');
  });
  await db.enqueueCreate(ID);
  await db.enqueueFinish(ID);
  await pump();
  await until(() => !Q.size);
  assert.deepEqual(paths(calls), ['', `/${ID}/finish`, `/${ID}/delete`]);
  assert.deepEqual([calls[2].body, calls[2].via], [{ confirm: true }, 'click']);
  assert.ok(toasts.some((t) => t.message === 'No speech heard'));
});

test('a refused segment is dropped and the rest goes on', async () => {
  const { calls } = fakeSdk((call) => {
    if (call.path.includes('n=1')) throw refusal(415, 'not_audio');
  });
  await fill(1, 2);
  await until(() => !Q.size);
  assert.equal(calls.length, 4);
});

test('a note that is gone from the server is made again once, and its parts still arrive', async () => {
  const other = '20301215-0000aa';
  let gone = true;
  const { calls } = fakeSdk((call) => {
    if (call.path.includes('segment') && gone) {
      gone = false;
      throw refusal(404, 'not_found');
    }
  });
  await db.enqueueSegment(other, { n: 3 }, { mime: 'audio/webm', ms: 1000, blob: new Blob(['x']) });
  await db.enqueueFinish(other);
  await until(() => !Q.size);
  const seen = calls.map((c) => c.path.replace(`${BASE}/notes`, '').split('?')[0]);
  assert.deepEqual(seen, [`/${other}/segment`, '', `/${other}/segment`, `/${other}/finish`]);
  assert.equal(calls[1].body.id, other);
});
