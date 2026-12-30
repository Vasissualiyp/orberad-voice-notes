// The Notes page: the big record button over the list of voice notes and lectures, and the open
// note as a sheet.

import { h, clear, isViewer } from '../host.js';
import { BASE } from '../logic/noteslogic.js';
import { D, PAGE, api, mounted } from './data.js';
import { closeDetail, loadDetail, openDetail } from './detail.js';
import { paintList } from './list.js';
import { recordHero } from './recbutton.js';

async function loadList(quiet) {
  const seq = ++D.seq;
  try {
    const d = await api().get(`${BASE}/notes`);
    if (seq !== D.seq || !mounted()) return;
    D.notes = Array.isArray(d.notes) ? d.notes : [];
    D.usage = d.usage || null;
    D.err = null;
    D.loaded = true;
  } catch (e) {
    if (seq !== D.seq || !mounted()) return;
    D.err = e.status === 403 ? "Notes are the owner's." : 'Cannot load notes: ' + e.message;
    if (quiet && D.notes.length) return;
  }
  paintList();
}

function refreshNow() {
  if (!mounted()) return;
  D.lastAt = Date.now();
  loadList(true);
  if (D.detail) loadDetail(D.detail.id, true);
}

function scheduleRefresh() {
  if (!mounted()) return;
  const wait = Math.max(0, 1000 - (Date.now() - D.lastAt));
  if (wait <= 0) {
    refreshNow();
    return;
  }
  if (D.timer) return;
  D.timer = setTimeout(() => {
    D.timer = null;
    refreshNow();
  }, wait);
}

export function createPage(status) {
  return (el, initial, view) => {
    const sdk = view.sdk;
    Object.assign(D, { root: el, status, refresh: scheduleRefresh, f: 'all' });
    const root = h('div', { class: 'notes-page' });
    el.append(root);
    if (isViewer()) {
      root.append(h('div', { class: 'nempty', text: "Notes are the owner's." }));
      return { update() {}, focus() {}, destroy: () => root.remove() };
    }
    D.body = h(
      'div',
      { class: 'nbody', 'data-testid': 'notes-page' },
      h('div', { class: 'muted', text: 'Loading…' }),
    );
    const hero = recordHero();
    clear(root, hero.el, D.body);
    const onVis = () => {
      if (!document.hidden) scheduleRefresh();
    };
    document.addEventListener('visibilitychange', onVis);
    const offs = [
      status.subscribe(() => {
        paintList();
      }),
      sdk.events.on('x.voice-notes.changed', scheduleRefresh),
      sdk.nav.onChange((route) => {
        if (route.path !== PAGE) closeDetail();
      }),
    ];
    let lastId = '';
    const show = (route) => {
      const id = String(route?.query?.id || '');
      if (id && id !== lastId) openDetail(id, D.notes.find((n) => n.id === id) || null);
      lastId = id;
    };
    status.load();
    loadList(false);
    show(initial.route);
    return {
      update(next) {
        show(next.route);
        scheduleRefresh();
      },
      focus() {},
      destroy() {
        clearTimeout(D.timer);
        D.timer = null;
        document.removeEventListener('visibilitychange', onVis);
        for (const off of offs) off();
        hero.destroy();
        closeDetail();
        root.remove();
        D.root = D.body = null;
      },
    };
  };
}
