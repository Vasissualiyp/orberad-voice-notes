// One note, opened in place as a sheet (?id= in the address): title, topic, kind and hold, the
// transcript, and what can be done with it.

import { h, clear, toast, confirmSheet, getSdk } from '../host.js';
import { MAX_EDIT, canEdit, clockLong, titleOf } from '../logic/noteslogic.js';
import { forgetNote } from '../services/queue-db.js';
import { R, active } from '../services/state.js';
import { D, PAGE, api, cs, noteUrl, rowChipClass, rowChipText } from './data.js';
import { button, fields } from './form.js';
import { segmentButtons, stopPlaying } from './player.js';

function setAddress(id) {
  try {
    if (!location.pathname.startsWith(PAGE)) return;
    history.replaceState(history.state, '', id ? `${PAGE}?id=${cs(id)}` : PAGE);
  } catch {
    /* sandboxed */
  }
}

export function closeDetail() {
  D.detailSheet?.close();
}

function forget() {
  D.detail = D.detailBody = D.detailSheet = null;
  D.editId = null;
  D.editErr = '';
  stopPlaying();
}

export function openDetail(id, row) {
  if (!id) return;
  if (D.detail && D.detail.id === id && D.detailSheet) {
    loadDetail(id, true);
    return;
  }
  closeDetail();
  D.editId = null;
  D.editText = '';
  D.editErr = '';
  D.detail = { id, row: row || D.notes.find((n) => n.id === id) || null, data: null, err: null };
  const box = h(
    'div',
    { class: 'ndetail', 'data-testid': 'notes-detail' },
    h('div', { class: 'muted', text: 'Loading…' }),
  );
  D.detailBody = box;
  const title = D.detail.row ? titleOf(D.detail.row) : 'Note';
  D.detailSheet = getSdk().ui.sheet(title, box, {
    wide: true,
    className: 'nsheet',
    onClose: () => {
      if (D.detail && D.detail.id === id) forget();
      setAddress('');
    },
  });
  setAddress(id);
  paintDetail();
  loadDetail(id, false);
}

export async function loadDetail(id, quiet) {
  try {
    const d = await api().get(noteUrl(id));
    if (!D.detail || D.detail.id !== id) return;
    D.detail.data = d;
    D.detail.row = d.note;
    D.detail.err = null;
    const i = D.notes.findIndex((n) => n.id === id);
    if (i >= 0) {
      D.notes[i] = d.note;
      D.paintList();
    }
    const head = D.detailSheet?.el.querySelector('.sheet-title');
    if (head) head.textContent = titleOf(d.note);
    // a repaint would take away what is being typed
    if (quiet && typing()) return;
    paintDetail();
  } catch (e) {
    if (!D.detail || D.detail.id !== id) return;
    if (!quiet || !D.detail.data || e.status === 404) {
      D.detail.err =
        e.status === 404 ? 'This note no longer exists.' : 'Cannot load the note: ' + e.message;
      if (e.status === 404) D.detail.data = D.detail.row = null;
      paintDetail();
    }
  }
}

function typing() {
  const at = document.activeElement;
  return !!(at && D.detailBody?.contains(at) && at.matches('input[type=text], textarea'));
}

function updateRow(row) {
  const i = D.notes.findIndex((n) => n.id === row.id);
  if (i >= 0) D.notes[i] = { ...D.notes[i], ...row };
  if (D.detail && D.detail.id === row.id) {
    D.detail.row = row;
    if (D.detail.data) D.detail.data.note = row;
  }
  D.paintList();
}

async function saveMeta(row, patch) {
  try {
    const d = await api().post(noteUrl(row.id, 'meta'), patch);
    updateRow(d.note);
    if (!typing()) paintDetail();
  } catch (e) {
    toast(e.status === 409 ? e.message : 'Not saved: ' + e.message, { kind: 'bad' });
    loadDetail(row.id, true);
  }
}

async function saveEdit(row) {
  const text = D.editText;
  try {
    const d = await api().post(noteUrl(row.id, 'edit'), { text, expect_rev: D.editRev });
    D.editId = null;
    D.editErr = '';
    if (D.detail && D.detail.id === row.id && D.detail.data) D.detail.data.transcript = text;
    updateRow(d.note);
    paintDetail();
  } catch (e) {
    D.editErr = e.status === 409 ? 'Changed meanwhile: reload' : 'Not saved: ' + e.message;
    paintDetail();
    toast(D.editErr, { kind: 'bad' });
  }
}

async function copyText(text) {
  const done = await getSdk().ui.copy(text);
  toast(done ? 'Copied' : 'Could not copy', { kind: done ? '' : 'bad' });
}

async function actDetail(id, path, body, what, opts) {
  try {
    const d = await api().post(noteUrl(id, path), body, opts);
    if (d && d.note) updateRow(d.note);
    if (D.detail && D.detail.id === id) loadDetail(id, true);
    if (what) toast(what);
    return d;
  } catch (e) {
    toast(e.message || 'Failed', { kind: 'bad' });
    loadDetail(id, true);
    return null;
  }
}

function editor(row) {
  return h(
    'div',
    { class: 'neditwrap' },
    h('textarea', {
      class: 'nedit',
      rows: '12',
      'data-testid': 'notes-textarea',
      'aria-label': 'Transcript',
      value: D.editText,
      oninput: (e) => {
        D.editText = e.target.value;
      },
    }),
    D.editErr
      ? h('div', { class: 'nbanner bad', 'data-testid': 'notes-edit-error', text: D.editErr })
      : null,
    h(
      'div',
      { class: 'nactrow' },
      button('save', 'Save', () => saveEdit(row), 'primary'),
      button('cancel', 'Cancel', () => {
        D.editId = null;
        D.editErr = '';
        loadDetail(row.id, false);
        paintDetail();
      }),
    ),
  );
}

function shownText(row, transcript) {
  const empty =
    row.state === 'recording'
      ? 'Still recording…'
      : row.state === 'transcribing'
        ? 'Transcribing…'
        : '(empty)';
  return h('pre', {
    class: 'ntranscript',
    'data-testid': 'notes-transcript',
    tabindex: '0',
    text: transcript || empty,
  });
}

function errorLines(row) {
  const lines = [];
  const bad = (tid, text, cls = 'bad') =>
    lines.push(h('div', { class: 'nbanner ' + cls, 'data-testid': tid, text }));
  if (row.error) bad('notes-note-error', row.error);
  if (row.handoff_error && row.handoff_error.message)
    bad('notes-handoff-error', 'Not handed over: ' + row.handoff_error.message, 'warn');
  if (row.remote && row.remote.error) bad('notes-remote-error', row.remote.error, 'warn');
  if (D.detail.err) bad('notes-detail-error', D.detail.err);
  return lines;
}

async function retranscribe(id) {
  const ok = await confirmSheet(
    'Retranscribe this note?',
    'The kept audio is transcribed again; the handoff is undone and the current transcript is replaced.',
    { ok: 'Retranscribe' },
  );
  if (ok)
    await actDetail(id, 'retranscribe', { confirm: true }, 'Retranscribing', { via: 'click' });
}

async function remove(id) {
  const ok = await confirmSheet(
    'Delete this note?',
    'The transcript and its audio are removed for good.',
    { ok: 'Delete', danger: true },
  );
  if (!ok) return;
  try {
    await api().post(noteUrl(id, 'delete'), { confirm: true }, { via: 'click' });
    await forgetNote(id); // parts not yet uploaded would make the note again
    D.notes = D.notes.filter((n) => n.id !== id);
    closeDetail();
    D.paintList();
    D.lastAt = 0;
    D.refresh();
    toast('Deleted');
  } catch (e) {
    toast('Not deleted: ' + e.message, { kind: 'bad' });
  }
}

function handOver(id, now) {
  const what = now ? 'Handed over, to be organised now' : 'Handed over';
  return actDetail(id, 'handoff', { now }, what, { via: 'click' });
}

function actions(row, transcript) {
  const id = row.id;
  const out = [];
  const editing = D.editId === id;
  if (!editing && canEdit(row))
    out.push(
      button('edit', 'Edit', () => {
        D.editId = id;
        D.editRev = row.rev;
        D.editText = transcript;
        D.editErr = '';
        paintDetail();
        D.detailBody.querySelector('textarea')?.focus();
        const save = D.detailBody.querySelector('[data-testid=notes-save]');
        save?.scrollIntoView({ block: 'nearest' });
      }),
    );
  if (!editing && !canEdit(row) && row.chars > MAX_EDIT)
    out.push(
      h('div', { class: 'muted', 'data-testid': 'notes-too-long', text: 'Too long to edit here' }),
    );
  if (transcript) out.push(button('copy', 'Copy', () => copyText(transcript)));
  if (row.finished)
    out.push(
      h('a', {
        class: 'btn',
        'data-testid': 'notes-export',
        href: noteUrl(id, 'export'),
        download: `${id}.md`,
        text: 'Export Markdown',
      }),
    );
  if (!editing && row.audio && row.finished)
    out.push(button('retranscribe', 'Retranscribe', () => retranscribe(id)));
  const failed = Number(row.failed) || 0;
  if (failed > 0)
    out.push(
      button('skip-failed', `Skip ${failed} failed segment${failed > 1 ? 's' : ''}`, () =>
        actDetail(id, 'skip-failed', {}, 'Failed segments skipped'),
      ),
    );
  if (D.status.get()?.handoff === 'on' && row.state === 'transcribed') {
    out.push(button('handoff', 'Hand over', () => handOver(id, false)));
    out.push(button('handoff-now', 'Hand over now', () => handOver(id, true)));
  }
  // the note this tab is recording is ended with Stop, not deleted under the recorder
  if (!(active() && R.noteId === id))
    out.push(button('delete', 'Delete', () => remove(id), 'danger'));
  return out;
}

export function paintDetail() {
  if (!D.detail || !D.detailBody) return;
  const box = D.detailBody;
  const row = (D.detail.data && D.detail.data.note) || D.detail.row;
  if (!row) {
    clear(box, h('div', { class: 'muted', text: D.detail.err || 'Loading…' }));
    return;
  }
  const data = D.detail.data;
  const transcript = data ? String(data.transcript || '') : '';
  const segments = (data && row.audio && data.segments) || [];
  const waiting = row.state === 'transcribing' && row.segments;
  clear(
    box,
    h(
      'div',
      { class: 'nhead' },
      h('span', {
        class: 'nchip ' + rowChipClass(row),
        'data-testid': 'notes-detail-chip',
        text: rowChipText(row),
      }),
      h('span', { class: 'muted', text: clockLong(row.ms) }),
      row.handoff && row.handoff.version
        ? h('span', { class: 'muted', text: 'handoff v' + row.handoff.version })
        : null,
    ),
    fields(row, saveMeta),
    errorLines(row),
    h('div', { class: 'nsechead' }, h('h3', { text: 'Transcript' })),
    D.editId === row.id ? editor(row) : shownText(row, transcript),
    waiting
      ? h('div', {
          class: 'muted nseg',
          'data-testid': 'notes-progress',
          text: `${row.ok + row.skipped} of ${row.segments} segments transcribed`,
        })
      : null,
    h('div', { class: 'nactrow' }, actions(row, transcript)),
    segments.length
      ? h(
          'div',
          { class: 'nactrow', role: 'group', 'aria-label': 'Recorded segments' },
          segmentButtons(row.id, segments),
        )
      : null,
  );
}
