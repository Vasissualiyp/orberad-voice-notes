// The controls of an open note: its title, topic, kind and hold, and its buttons.

import { h } from '../host.js';
import { titleOf } from '../logic/noteslogic.js';

function field(label, control) {
  return h('label', { class: 'nfield' }, h('span', { class: 'muted', text: label }), control);
}

function textInput(row, saveMeta, key, label, placeholder) {
  return h('input', {
    type: 'text',
    value: row[key] || '',
    placeholder,
    maxlength: '200',
    'aria-label': label,
    'data-testid': 'notes-' + key,
    disabled: row.state === 'organized',
    onkeydown: (e) => {
      if (e.key === 'Enter') e.target.blur();
    },
    onblur: (e) => {
      const v = e.target.value.trim();
      if (e.target.isConnected && v !== (row[key] || '')) saveMeta(row, { [key]: v });
    },
  });
}

export function fields(row, saveMeta) {
  const locked = row.state === 'organized';
  const kind = h(
    'select',
    {
      'aria-label': 'Kind',
      'data-testid': 'notes-kind',
      disabled: locked,
      onchange: (e) => saveMeta(row, { kind: e.target.value }),
    },
    h('option', { value: 'dictation', text: 'Dictation' }),
    h('option', { value: 'lecture', text: 'Lecture' }),
  );
  kind.value = row.kind;
  const hold = h('input', {
    type: 'checkbox',
    checked: !!row.hold,
    disabled: locked,
    'data-testid': 'notes-hold',
    onchange: (e) => saveMeta(row, { hold: !!e.target.checked }),
  });
  return h(
    'div',
    { class: 'ngrid' },
    field('Title', textInput(row, saveMeta, 'title', 'Title', titleOf({ ...row, title: '' }))),
    field('Topic', textInput(row, saveMeta, 'topic', 'Topic', 'Topic')),
    field('Kind', kind),
    h(
      'label',
      { class: 'nholdrow' },
      hold,
      h('span', { text: 'Hold (never handed over automatically)' }),
    ),
  );
}

export function button(tid, text, onclick, cls = '') {
  return h('button', {
    class: 'btn ' + cls,
    type: 'button',
    'data-testid': 'notes-' + tid,
    text,
    onclick,
  });
}
