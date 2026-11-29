import { getAuthToken } from '../../../api/client';

type RenderSample = {
  at: number;
  x: number;
  y: number;
  z: number;
  known: boolean;
  camera_axes: number;
  state: string | null;
  stage: number | null;
  job: string | null;
  line: number | null;
  program_time: number | null;
};

const BATCH = 20;
const MAX_PENDING = 100;

export function createTwinTrace(url: string) {
  let view = '';
  let seq = 0;
  let lastAt = -Infinity;
  let lastKnown: boolean | undefined;
  let nextUpload = 0;
  let uploading = false;
  let flushRequested = false;
  let pending: Array<RenderSample & { seq: number }> = [];

  async function flush(): Promise<void> {
    if (!pending.length) return;
    if (uploading) {
      flushRequested = true;
      return;
    }
    uploading = true;
    nextUpload = performance.now() / 1000 + 1;
    const samples = pending.splice(0, BATCH);
    const token = getAuthToken();
    const headers: Record<string, string> = { 'Content-Type': 'application/json' };
    if (token) headers.Authorization = `Bearer ${token}`;
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 5000);
    let retry = false;
    try {
      const response = await fetch(url, {
        method: 'POST',
        headers,
        body: JSON.stringify({ view, samples }),
        keepalive: true,
        signal: controller.signal,
      });
      retry = response.status >= 500 || response.status === 429;
    } catch {
      retry = true;
    } finally {
      clearTimeout(timeout);
      uploading = false;
      if (retry) pending = [...samples, ...pending].slice(-MAX_PENDING);
      if (flushRequested) {
        flushRequested = false;
        if (!retry) void flush();
      }
    }
  }

  return {
    capture(now: number, sample: RenderSample) {
      // Guarda a troca de cor mesmo quando ela ocorre entre duas amostras de 100 ms.
      if (now - lastAt < 0.1 && sample.known === lastKnown) return;
      lastAt = now;
      lastKnown = sample.known;
      if (!view) {
        const bytes = crypto.getRandomValues(new Uint8Array(8));
        view = Array.from(bytes, (byte) => byte.toString(16).padStart(2, '0')).join('');
        nextUpload = now + 1;
      }
      const rounded = (value: number) => Math.round(value * 1000) / 1000;
      pending.push({
        ...sample,
        at: rounded(sample.at),
        x: rounded(sample.x),
        y: rounded(sample.y),
        z: rounded(sample.z),
        program_time: sample.program_time == null ? null : rounded(sample.program_time),
        seq: seq++,
      });
      if (pending.length > MAX_PENDING) pending.shift();
      if (!uploading && now >= nextUpload) void flush();
    },
    flush,
  };
}
