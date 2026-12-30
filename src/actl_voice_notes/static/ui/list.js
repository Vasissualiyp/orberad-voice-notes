// The list of notes: the banners and storage line above it, the filters and the rows.

import { h, clear, icon, toast } from '../host.js';
import { BASE, clockLong, createdMs, filterRows, titleOf, usageText } from '../logic/noteslogic.js';
import { D, api, mounted, rowChipClass, rowChipText } from './data.js';
import { openDetail } from './detail.js';

const FILTERS = [
  ['all', 'All'],
  ['ready', 'Ready'],
  ['handed over', 'Handed over'],
  ['failed', 'Failed'],
];

async function tryNow() {
  try {
    await api().post(`${BASE}/retry`, {});
    D.refresh();
  } catch (e) {
    toast(e.message, { kind: 'bad' });
  }
}

function banners(state) {
  if (!state) return [];
  const out = [];
  const w = state.worker || {};
  if (!state.stt)
    out.push(
      h('div', {
        class: 'nbanner warn',
        'data-testid': 'notes-stt-off',
        text: 'Transcription is off: set [plugins.voice] stt_url',
      }),
    );
  else if (w.paused)
    out.push(
      h(
        'div',
        { class: 'nbanner warn', role: 'status', 'data-testid': 'notes-paused' },
        h('span', { text: `Transcription is paused: ${w.paused}. Recordings are kept.` }),
        h('button', {
          class: 'btn',
          type: 'button',
          'data-testid': 'notes-try-now',
          text: 'Try now',
          onclick: tryNow,
        }),
      ),
    );
  return out;
}

function workerLine(state) {
  const w = (state && state.worker) || {};
  const parts = [];
  if (w.queued) parts.push(`${w.queued} segment${w.queued > 1 ? 's' : ''} waiting`);
  if (w.error && !w.paused) parts.push(w.error);
  return parts.join(' · ');
}

function storageLine(state) {
  const usage = D.usage || (state && state.usage);
  const text = usageText(usage, state ? state.keep_audio_days : null);
  const where = state && state.destination;
  const said = where ? `Recordings go to ${where} to be transcribed.` : '';
  return h(
    'div',
    { class: 'nstatus muted', 'data-testid': 'notes-storage' },
    h('div', { text }),
    said ? h('div', { 'data-testid': 'notes-where', text: said }) : null,
  );
}

function footer(state) {
  if (!state) return null;
  let words = null;
  if (state.handoff === 'unconfigured')
    words = [
      'Connect an assistant to hand notes over: set [plugins.command-bridge] command in the config file',
    ];
  else if (state.handoff === 'on' && !state.auto_handoff)
    words = [
      'Notes are handed over only when you press Hand over. Automatic handoff: ',
      h('code', { text: 'auto_handoff' }),
      ' under [plugins.voice-notes] in config.toml',
    ];
  return words ? h('p', { class: 'nfooter muted', 'data-testid': 'notes-footer' }, words) : null;
}

export function paintList() {
  if (!mounted() || !D.body) return;
  const keep = D.body.scrollTop;
  if (!D.loaded && D.err) {
    clear(D.body, h('div', { class: 'empty', 'data-testid': 'notes-error', text: D.err }));
    return;
  }
  if (!D.loaded) return;
  const state = D.status.get();
  const line = workerLine(state);
  const filters = FILTERS.map(([k, label]) =>
    h('button', {
      class: 'btn nfbtn' + (D.f === k ? ' on' : ''),
      type: 'button',
      'data-testid': 'notes-filter-' + k.replace(' ', '-'),
      'aria-pressed': String(D.f === k),
      text: label,
      onclick: () => {
        D.f = k;
        paintList();
      },
    }),
  );
  const refresh = h(
    'button',
    {
      class: 'btn icon-btn nrefresh',
      type: 'button',
      'data-testid': 'notes-refresh',
      title: 'Refresh the notes',
      'aria-label': 'Refresh notes',
      onclick: () => {
        D.status.load();
        D.lastAt = 0;
        D.refresh();
      },
    },
    icon('refresh'),
  );
  const chipBar = h(
    'div',
    { class: 'nfilters', role: 'group', 'aria-label': 'Filter notes' },
    filters,
    refresh,
  );
  const sorted = D.notes
    .slice()
    .sort((a, b) => createdMs(b) - createdMs(a) || String(b.id).localeCompare(String(a.id)));
  const rows = filterRows(sorted, D.f);
  const list = rows.length
    ? h(
        'div',
        { class: 'nlist', 'data-testid': 'notes-list' },
        rows.map((row) => noteRow(row)),
      )
    : h('div', {
        class: 'nempty muted',
        'data-testid': 'notes-empty',
        text: D.notes.length ? 'No notes match this filter.' : 'No notes yet.',
      });
  clear(
    D.body,
    D.err ? h('div', { class: 'nbanner bad', 'data-testid': 'notes-error', text: D.err }) : null,
    banners(state),
    line ? h('div', { class: 'nstatus muted', 'data-testid': 'notes-status', text: line }) : null,
    chipBar,
    list,
    storageLine(state),
    footer(state),
  );
  D.body.scrollTop = keep;
}
D.paintList = paintList;

function noteRow(row) {
  return h(
    'div',
    {
      class: 'nrow',
      role: 'button',
      tabindex: '0',
      'data-testid': 'notes-row',
      'data-id': row.id,
      onclick: () => openDetail(row.id, row),
      onkeydown: (e) => {
        if (e.key === 'Enter' || e.key === ' ') {
          e.preventDefault();
          openDetail(row.id, row);
        }
      },
    },
    h(
      'span',
      { class: 'nkico', 'aria-hidden': 'true' },
      icon(row.kind === 'lecture' ? 'rec' : 'mic'),
    ),
    h(
      'div',
      { class: 'nmain' },
      h(
        'div',
        { class: 'nline1' },
        h('span', { class: 'ntitle', text: titleOf(row) }),
        row.topic ? h('span', { class: 'ntopic muted', text: row.topic }) : null,
      ),
      h(
        'div',
        { class: 'nline2 muted' },
        h('span', { class: 'ndur', text: clockLong(row.ms) }),
        h('span', {
          class: 'nchip ' + rowChipClass(row),
          'data-testid': 'notes-chip',
          text: rowChipText(row),
        }),
      ),
      row.error ? h('div', { class: 'nerror', text: row.error }) : null,
    ),
  );
}
