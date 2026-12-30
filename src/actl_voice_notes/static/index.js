// Voice notes: the Notes page, the record button and pill on every page and three palette commands.
// The recorder lives in this module's scope, not in a view: a note goes on while pages change.

import { iconUrl, setHost } from './host.js';
import { R } from './services/state.js';
import { init, pause, startNew, stop } from './services/controls.js';
import { createStatus } from './services/status.js';
import { PAGE } from './ui/data.js';
import { mountPill } from './ui/pill.js';
import { createPage } from './ui/page.js';

function commands(sdk) {
  const running = () => R.state.s === 'recording' || R.state.s === 'paused';
  const add = (id, label, palette, when, run) =>
    sdk.points.contribute('core.commands', {
      id,
      label,
      scope: 'global',
      palette,
      group: 'Notes',
      when,
      run,
    });
  add(
    'voice-notes.record',
    'Record a note',
    'record note',
    () => R.state.s === 'idle' || R.state.s === 'error',
    () => startNew(),
  );
  add('voice-notes.stop', 'Stop recording', 'stop recording', running, () => stop());
  add(
    'voice-notes.pause',
    'Pause recording',
    'pause recording',
    () => R.state.s === 'recording',
    () => pause(),
  );
}

export function register(sdk) {
  setHost(sdk);
  const status = createStatus(sdk);
  sdk.points.contribute('core.pages', {
    id: 'voice-notes',
    title: 'Notes',
    icon: iconUrl('mic'),
    key: 'g r',
    route: PAGE,
    section: 'tools',
    load: async () => createPage(status),
  });
  sdk.points.contribute('core.shell_slots', {
    id: 'voice-notes.status',
    place: 'status',
    order: 50,
    mount: (el, ctx) =>
      mountPill(el, {
        phone: ctx.phone,
        onNotesPage: () => sdk.state.get().ui.route === PAGE,
      }),
  });
  commands(sdk);
  if (sdk.state.get().session?.role === 'viewer') return;
  status.load();
  init();
}
