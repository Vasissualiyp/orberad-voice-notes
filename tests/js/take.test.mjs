// One take: the segmented recorder over a pretend microphone. The tests run in order: the first one
// is the page load that finds an interrupted note.

import { test } from 'node:test';
import assert from 'node:assert/strict';
import { fakeBrowser, fakeIndexedDb, fakeSdk, mic, until, wakes } from './fakes.mjs';
import { Q, R } from '../../src/orberad_voice_notes/static/services/state.js';
import {
  init,
  pause,
  resumeInterrupted,
  resumePaused,
  stop,
  toggle,
} from '../../src/orberad_voice_notes/static/services/controls.js';

fakeBrowser();
const OLD = '20301214-000001';
const data = fakeIndexedDb();
data.meta.set('active', { key: 'active', id: OLD, n: 2, t0: 1 });
let held = null; // while set, segment uploads wait
const { calls } = fakeSdk(async (call) => {
  if (call.method === 'POST' && call.path.includes('segment') && held) await held;
});
const uploaded = (id) =>
  calls.filter((c) => c.path.includes(`${id}/segment`)).map((c) => +/n=(\d+)/.exec(c.path)[1]);
const finished = (id) => calls.some((c) => c.path.endsWith(`${id}/finish`));
const wait = (ms) => new Promise((done) => setTimeout(done, ms));
R.segSeconds = 0.8; // longer than the 300 ms of sound a segment needs
const quiet = async (ms, level) => {
  mic.level = level;
  await wait(ms);
};

test('a reload finds the interrupted note and resumes it with the next number', async () => {
  init();
  await R.ready;
  assert.equal(R.interrupted.id, OLD);
  await resumeInterrupted();
  assert.equal(R.state.s, 'recording');
  await quiet(550, 0.2);
  await stop();
  await until(() => finished(OLD));
  assert.deepEqual(uploaded(OLD), [3]);
  assert.equal(data.meta.has('active'), false);
});

test('segments are cut, and written to the queue before they are uploaded', async () => {
  let release;
  held = new Promise((done) => (release = done));
  await toggle();
  const id = R.noteId;
  assert.match(id, /^\d{8}-[0-9a-f]{6}$/);
  assert.equal(wakes.at(-1).released, false);
  await quiet(2100, 0.2);
  assert.ok([...data.queue.keys()].includes(`s/${id}/0002`), 'the second segment is stored');
  assert.deepEqual(uploaded(id), [1]);
  await stop();
  assert.equal(wakes.at(-1).released, true);
  held = null;
  release();
  await until(() => finished(id) && !Q.size);
  const numbers = uploaded(id);
  assert.ok(numbers.length >= 2);
  assert.deepEqual(
    numbers,
    [...numbers.keys()].map((i) => i + 1),
  );
});

test('a silent segment is dropped and uses no number', async () => {
  mic.level = 0;
  await toggle();
  const id = R.noteId;
  await quiet(1200, 0);
  await quiet(1200, 0.2);
  await stop();
  await until(() => finished(id) && !Q.size);
  const numbers = uploaded(id);
  assert.equal(numbers[0], 1);
  assert.deepEqual(
    numbers,
    [...numbers.keys()].map((i) => i + 1),
  );
});

test('pause and resume keep the note', async () => {
  mic.level = 0.2;
  await toggle();
  const id = R.noteId;
  await wait(550);
  await pause();
  assert.equal(R.state.s, 'paused');
  assert.equal(mic.streams.at(-1).getTracks()[0].readyState, 'ended');
  await resumePaused();
  assert.equal(R.state.s, 'recording');
  assert.equal(R.noteId, id);
  await wait(550);
  await stop();
  await until(() => finished(id) && !Q.size);
  assert.deepEqual(uploaded(id), [1, 2]);
  assert.equal(R.state.s, 'idle');
});

test('a note at its last part number stops instead of sending parts the server refuses', async () => {
  const FULL = '20301214-000003';
  const offered = { id: FULL, n: 400, t0: 1 };
  data.meta.set('active', { key: 'active', ...offered });
  R.interrupted = offered;
  await resumeInterrupted();
  await until(() => finished(FULL) && R.state.s === 'idle');
  assert.deepEqual(uploaded(FULL), []);
});
