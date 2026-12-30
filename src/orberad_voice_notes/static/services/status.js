// What the server says (GET state), read again when a note changes, at most once a second.

import { BASE } from '../logic/noteslogic.js';
import { R } from './state.js';

export function createStatus(sdk) {
  let found = null;
  let error = null;
  let timer = null;
  const subs = new Set();
  const tell = () => {
    for (const fn of subs) fn(found);
  };
  async function load() {
    try {
      found = await sdk.api.get(`${BASE}/state`);
      error = null;
      R.segSeconds = Math.max(5, Math.min(120, Number(found.seg_seconds) || R.segSeconds));
    } catch (e) {
      error = e;
    }
    tell();
    return found;
  }
  sdk.events.on('x.voice-notes.changed', () => {
    R.pumpSoon(); // room may have been made for what was refused
    timer ??= setTimeout(() => {
      timer = null;
      load();
    }, 1000);
  });
  return {
    load,
    get: () => found,
    error: () => error,
    subscribe(fn) {
      subs.add(fn);
      return () => subs.delete(fn);
    },
  };
}
