// The browser as far as the recorder and the queue touch it: events, a microphone, MediaRecorder,
// an AudioContext whose level a test sets, a small IndexedDB and the SDK.

import { setHost } from '../../src/orberad_voice_notes/static/host.js';

export const mic = { level: 0.2, streams: [], recorders: [] };
export const wakes = [];
const listeners = new Map();

export function emit(name) {
  for (const fn of [...(listeners.get(name) ?? [])]) fn();
}
const listen = (name, fn) => listeners.set(name, (listeners.get(name) ?? new Set()).add(fn));
const unlisten = (name, fn) => listeners.get(name)?.delete(fn);

class Recorder {
  static isTypeSupported(mime) {
    return mime === 'audio/webm;codecs=opus';
  }
  constructor(stream, options = {}) {
    this.mimeType = options.mimeType;
    this.state = 'inactive';
    this.stops = [];
    mic.recorders.push(this);
  }
  addEventListener(name, fn) {
    if (name === 'stop') this.stops.push(fn);
  }
  removeEventListener() {}
  start() {
    this.state = 'recording';
  }
  stop() {
    this.state = 'inactive';
    queueMicrotask(() => {
      this.ondataavailable?.({ data: new Blob(['x'.repeat(2000)]) });
      for (const fn of this.stops) fn();
    });
  }
}

class AudioContext {
  createMediaStreamSource() {
    return { connect() {}, disconnect() {} };
  }
  createAnalyser() {
    return {
      fftSize: 0,
      disconnect() {},
      getFloatTimeDomainData: (buf) => buf.fill(mic.level),
    };
  }
  close() {}
}

function stream() {
  const track = { readyState: 'live', stop: () => (track.readyState = 'ended') };
  const made = { getTracks: () => [track] };
  mic.streams.push(made);
  return made;
}

export function fakeBrowser() {
  const set = (name, value) =>
    Object.defineProperty(globalThis, name, { value, configurable: true, writable: true });
  set('document', {
    hidden: false,
    body: { dataset: {} },
    addEventListener: listen,
    removeEventListener: unlisten,
  });
  set('addEventListener', listen);
  set('removeEventListener', unlisten);
  set('navigator', {
    onLine: true,
    userAgent: 'test',
    mediaDevices: { getUserMedia: async () => stream() },
    wakeLock: {
      request: async () => {
        const sentinel = { released: false, release: () => (sentinel.released = true) };
        wakes.push(sentinel);
        return sentinel;
      },
    },
  });
  set('MediaRecorder', Recorder);
  set('AudioContext', AudioContext);
}

/** An SDK whose `answer(call)` may throw what core's api would throw. */
export function fakeSdk(answer = () => ({})) {
  const calls = [];
  const toasts = [];
  const send = async (call) => {
    calls.push(call);
    return answer(call);
  };
  const sdk = {
    api: {
      get: (path) => send({ method: 'GET', path }),
      post: (path, body, opts) => send({ method: 'POST', path, body, via: opts?.via }),
      raw: (method, path, body, opts) => send({ method, path, body, headers: opts?.headers }),
    },
    ui: { toast: (message, opts) => toasts.push({ message, tone: opts?.tone }) },
  };
  setHost(sdk);
  return { sdk, calls, toasts };
}

export function refusal(status, code, message = code) {
  return Object.assign(new Error(message), { status, code, retryAfter: 0 });
}

/** IndexedDB with the few calls the queue makes; `data` is {store: Map(key -> value)}. */
export function fakeIndexedDb(data = { queue: new Map(), meta: new Map() }) {
  const later = (fn) => queueMicrotask(fn);
  const request = (result) => {
    const req = {};
    later(() => {
      req.result = result;
      req.onsuccess?.();
    });
    return req;
  };
  const db = {
    objectStoreNames: { contains: () => true },
    transaction(name) {
      const tx = {
        objectStore: () => ({
          getAll: () => request([...data[name].values()]),
          get: (key) => request(data[name].get(key)),
          put: (item) => void data[name].set(item.key, item),
          delete: (key) => void data[name].delete(key),
        }),
      };
      setImmediate(() => tx.oncomplete?.());
      return tx;
    },
  };
  Object.defineProperty(globalThis, 'indexedDB', {
    value: { open: () => request(db) },
    configurable: true,
  });
  return data;
}

export async function until(test, ms = 5000) {
  const end = Date.now() + ms;
  while (!test()) {
    if (Date.now() > end) throw new Error('did not happen in time');
    await new Promise((done) => setTimeout(done, 10));
  }
}

/** Web Locks of one browser, shared by every "tab" of the test process. */
export function fakeLocks() {
  const held = new Map(); // name -> promise that settles when it is let go
  const api = {
    async request(name, fn) {
      while (held.has(name)) await held.get(name);
      let release;
      held.set(name, new Promise((done) => (release = done)));
      try {
        return await fn({ name });
      } finally {
        held.delete(name);
        release();
      }
    },
    async query() {
      return { held: [...held.keys()].map((name) => ({ name })) };
    },
  };
  globalThis.navigator.locks = api;
  return api;
}
