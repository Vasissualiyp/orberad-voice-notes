// Which notes a tab of this browser is recording: a Web Lock per note, held while its take runs
// (paused too) and let go when it ends or the tab goes away. Another tab offers to resume or
// finish a note only when nobody holds its lock, so it never finishes a note that is still being
// recorded, which would refuse that tab's later parts.

const name = (id) => `orberad.x.voice-notes.take.${id}`;
const locks = () => globalThis.navigator?.locks;
let held = null; // {id, release}

/** Hold the lock of note `id` (and let go of any other). */
export function holdNote(id) {
  if (held?.id === id) return;
  letGo();
  const api = locks();
  if (!api?.request) return;
  const mine = { id, release: null };
  held = mine;
  api
    .request(
      name(id),
      () =>
        new Promise((resolve) => {
          mine.release = resolve;
          if (held !== mine) resolve();
        }),
    )
    .catch(() => {});
}

export function letGo() {
  const was = held;
  held = null;
  was?.release?.();
}

/**
 * Whether no tab of this browser records note `id` now. Without Web Locks: when its last part
 * began longer ago than a part can last (`beatAt`, ms since the epoch, `segS` seconds a part).
 */
export async function nobodyRecords(id, beatAt, segS) {
  const api = locks();
  if (api?.query) {
    try {
      const found = await api.query();
      return !(found.held || []).some((lock) => lock.name === name(id));
    } catch {
      /* the timing below */
    }
  }
  return Date.now() - (Number(beatAt) || 0) > ((Number(segS) || 60) + 30) * 1000;
}

/** Call `fn` once nobody records note `id` any more (at once when nobody does). */
export function whenFree(id, fn) {
  const api = locks();
  if (!api?.request) return;
  api.request(name(id), async () => fn()).catch(() => {});
}
