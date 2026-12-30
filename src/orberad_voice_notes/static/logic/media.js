// What the recorder needs to know about the browser's audio: the container it can record, whether it
// can record at all, the level of a sample and the sentence for a microphone that refuses. No DOM.

export const MIMES = [
  'audio/webm;codecs=opus',
  'audio/webm',
  'audio/ogg;codecs=opus',
  'audio/mp4;codecs=mp4a.40.2',
  'audio/mp4',
];

export const INSECURE =
  'The browser allows the microphone only on HTTPS or on localhost. Open this page over HTTPS ' +
  '(see the deployment recipes: Tailscale serve or a reverse proxy) or through an SSH tunnel to ' +
  'localhost.';

/** First MediaRecorder mime type the browser supports, else '' (let the browser choose). */
export function pickMime(isSupported) {
  for (const m of MIMES) if (typeof isSupported === 'function' && isSupported(m)) return m;
  return '';
}

/** {ok, why}: recording needs a secure context and both getUserMedia and MediaRecorder. */
export function supported(env) {
  const e = env || {};
  if (!e.secure) return { ok: false, why: INSECURE };
  if (!e.getUserMedia || !e.MediaRecorder)
    return { ok: false, why: 'This browser cannot record audio.' };
  return { ok: true, why: '' };
}

/** RMS level of samples in [-1, 1] as dBFS, rounded to 0.1; -Infinity for silence. */
export function rmsDb(samples) {
  if (!samples || !samples.length) return -Infinity;
  let sum = 0;
  for (let i = 0; i < samples.length; i++) {
    const v = Number(samples[i]) || 0;
    sum += v * v;
  }
  const rms = Math.sqrt(sum / samples.length);
  if (!(rms > 0)) return -Infinity;
  return Math.round(20 * Math.log10(rms) * 10) / 10;
}

export function errorText(err) {
  const name = typeof err === 'string' ? err : err && err.name;
  if (name === 'NotAllowedError' || name === 'SecurityError')
    return "Microphone blocked: allow it in the browser's site settings";
  if (name === 'NotFoundError') return 'No microphone found';
  if (name === 'NotReadableError') return 'The microphone is in use by another app';
  return 'Recording failed';
}
