// Two tabs of one browser: the page that loads while another tab records a note must not offer to
// resume or finish it; a finish would refuse the recording tab's later parts.

import { test } from 'node:test';
import assert from 'node:assert/strict';
import { fakeBrowser, fakeIndexedDb, fakeLocks, fakeSdk, mic, until } from './fakes.mjs';
import { R } from '../../src/orberad_voice_notes/static/services/state.js';
import {
  finishInterrupted,
  init,
  stop,
  toggle,
} from '../../src/orberad_voice_notes/static/services/controls.js';

fakeBrowser();
const locks = fakeLocks();
const ID = '20301214-000002';
const lock = (id) => `orberad.x.voice-notes.take.${id}`;
const data = fakeIndexedDb();
data.meta.set('active', { key: 'active', id: ID, n: 2, t0: Date.now() });
const { calls, toasts } = fakeSdk();
const finished = (id) => calls.some((c) => c.path.endsWith(`${id}/finish`));
R.segSeconds = 0.8;

/** Another tab that records note `id` until the returned function is called. */
async function otherTab(id) {
  let end;
  const done = locks.request(lock(id), () => new Promise((resolve) => (end = resolve)));
  await until(() => end);
  return async () => {
    end();
    await done;
  };
}

test('a note another tab records is not offered, until that tab goes away', async () => {
  const closeTab = await otherTab(ID);
  init();
  await R.ready;
  assert.equal(R.interrupted, null);
  await closeTab(); // the other tab died without ending its note
  await until(() => R.interrupted);
  assert.equal(R.interrupted.id, ID);
});

test('an offer is withdrawn when another tab has taken the note up meanwhile', async () => {
  const closeTab = await otherTab(ID);
  await finishInterrupted();
  assert.equal(R.interrupted, null);
  assert.equal(finished(ID), false);
  assert.match(toasts.at(-1).message, /another tab/);
  await closeTab();
});

test('the recording tab holds its note until it stops', async () => {
  mic.level = 0.2;
  await toggle();
  const id = R.noteId;
  const names = async () => (await locks.query()).held.map((l) => l.name);
  assert.ok((await names()).includes(lock(id)));
  await new Promise((done) => setTimeout(done, 450));
  await stop();
  assert.equal((await names()).includes(lock(id)), false);
  await until(() => finished(id));
});
