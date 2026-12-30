// What the Notes page shows, shared by the list and the open note.

import { getSdk } from '../host.js';
import { BASE, chipOf } from '../logic/noteslogic.js';

export const PAGE = '/app/x/voice-notes';

export const D = {
  root: null,
  body: null,
  status: null,
  notes: [],
  usage: null,
  f: 'all',
  err: null,
  loaded: false,
  seq: 0,
  detail: null,
  detailBody: null,
  detailSheet: null,
  editId: null,
  editRev: 0,
  editText: '',
  editErr: '',
  lastAt: 0,
  timer: null,
  refresh: () => {}, // set by the page
  paintList: () => {}, // set by the list
};

export const mounted = () => !!(D.root && D.root.isConnected);
export const cs = (id) => encodeURIComponent(String(id));
export const noteUrl = (id, rest = '') => `${BASE}/notes/${cs(id)}${rest ? `/${rest}` : ''}`;
export const api = () => getSdk().api;

export const rowChipClass = (row) => {
  const s = row.state;
  if (s === 'handed-off' || s === 'organized') return 'nae';
  if (s === 'failed') return 'nbad';
  if (s === 'transcribed') return row.hold ? 'nhold' : 'nok';
  if (s === 'recording') return 'nlive';
  return 'nwork';
};

function localTake(id) {
  try {
    return document.body.dataset.recNote === id;
  } catch {
    return false;
  }
}

export const rowChipText = (row) => {
  if (row.state === 'recording' && localTake(row.id)) return 'recording now';
  return chipOf(row);
};
