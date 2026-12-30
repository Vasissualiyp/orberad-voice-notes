// The only place that touches the page's SDK: elements, icons, toasts and dialogs, in the shapes the
// recorder and the Notes page use.

let sdk = null;

export function setHost(value) {
  sdk = value;
}

export const getSdk = () => sdk;

export function h(tag, props, ...kids) {
  const el = document.createElement(tag);
  if (props)
    for (const [k, v] of Object.entries(props)) {
      if (v == null || v === false) continue;
      if (k === 'class') el.className = v;
      else if (k === 'text') el.textContent = v;
      else if (k === 'style') Object.assign(el.style, v);
      else if (k.startsWith('on') && typeof v === 'function') el.addEventListener(k.slice(2), v);
      else if (['value', 'checked', 'disabled', 'selected', 'hidden'].includes(k)) el[k] = v;
      else if (k === 'href') {
        if (/^\//.test(String(v))) el.setAttribute('href', v);
      } else if (!/^(on|srcdoc|formaction)/i.test(k)) el.setAttribute(k, v === true ? '' : v);
    }
  add(el, kids);
  return el;
}

function add(el, kids) {
  for (const k of kids) {
    if (k == null || k === false) continue;
    if (Array.isArray(k)) add(el, k);
    else el.append(k instanceof Node ? k : document.createTextNode(String(k)));
  }
}

export function clear(el, ...kids) {
  el.replaceChildren();
  add(el, kids);
  return el;
}

const OWN = { mic: 'mic.svg', rec: 'rec.svg' };

/** A symbol of core's sprite, or one of the two pictures of this plugin. */
export function icon(name) {
  const own = OWN[name];
  return sdk.ui.icon(own ? { url: new URL(own, import.meta.url).href } : name);
}

export const iconUrl = (name) => ({ url: new URL(OWN[name], import.meta.url).href });

export const isTouchOnly = () =>
  matchMedia('(hover: none)').matches || matchMedia('(pointer: coarse)').matches;

export const isViewer = () => sdk.state.get().session?.role === 'viewer';

/** `kind` 'bad' is a warning; 'error' stays until it is dismissed. */
export function toast(message, { kind } = {}) {
  const tone = kind === 'error' ? 'error' : kind === 'bad' ? 'warn' : 'info';
  try {
    sdk.ui.toast(message, { tone });
  } catch {
    console.warn(message);
  }
}

export function confirmSheet(title, body, { ok, danger } = {}) {
  return sdk.ui.confirm({ title, body, confirmLabel: ok, danger });
}
