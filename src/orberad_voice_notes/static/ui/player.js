// Plays one recorded segment through Web Audio, so that the page needs no <audio> element. One
// plays at a time.

import { h, icon, toast } from '../host.js';
import { api, noteUrl } from './data.js';
import { clockLong } from '../logic/noteslogic.js';

let ctx = null;
let now = null; // {key, source}
const buttons = new Map(); // key -> paint

function paint() {
  for (const show of buttons.values()) show();
}

export function stopPlaying() {
  const was = now;
  now = null;
  try {
    was?.source?.stop();
  } catch {
    /* ended */
  }
  paint();
}

async function play(id, n) {
  const key = `${id}/${n}`;
  if (now?.key === key) return stopPlaying();
  stopPlaying();
  const mine = (now = { key, source: null });
  paint();
  try {
    const AC = globalThis.AudioContext || globalThis.webkitAudioContext;
    ctx ??= new AC();
    await ctx.resume?.();
    const answer = await api().raw('GET', noteUrl(id, `audio/${n}`));
    const heard = await ctx.decodeAudioData(await answer.arrayBuffer());
    if (now !== mine) return;
    const source = ctx.createBufferSource();
    source.buffer = heard;
    source.connect(ctx.destination);
    source.onended = () => {
      if (now === mine) stopPlaying();
    };
    mine.source = source;
    source.start();
  } catch (e) {
    if (now !== mine) return;
    stopPlaying();
    toast(`Cannot play: ${e.message || e}`, { kind: 'bad' });
  }
}

export function segmentButtons(id, segments) {
  buttons.clear();
  return segments.map((seg) => {
    const key = `${id}/${seg.n}`;
    const el = h('button', {
      class: 'btn nplay',
      type: 'button',
      'data-testid': 'notes-play',
      onclick: () => play(id, seg.n),
    });
    const show = () => {
      const on = now?.key === key;
      el.replaceChildren(icon(on ? 'stop' : 'play'), `${seg.n} · ${clockLong(seg.ms)}`);
      el.setAttribute('aria-label', `${on ? 'Stop' : 'Play'} segment ${seg.n}`);
      el.setAttribute('aria-pressed', String(on));
    };
    buttons.set(key, show);
    show();
    return el;
  });
}
