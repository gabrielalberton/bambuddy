import { afterEach, describe, expect, it, vi } from 'vitest';
import { createTwinTrace } from '../twin/engine/trace';

vi.mock('../../api/client', () => ({ getAuthToken: () => 'test-token' }));

const sample = {
  at: 1795962000.125,
  x: 112.1234,
  y: 95.5,
  z: 20.7,
  known: true,
  camera_axes: 5,
  state: 'RUNNING',
  stage: 13,
  job: 'abc012def3456789',
  line: 310,
  program_time: 41.0014,
};

afterEach(() => vi.unstubAllGlobals());

describe('gravação da pose desenhada no twin', () => {
  it('amostra a pose e registra imediatamente a perda de confiança', async () => {
    const send = vi.fn().mockResolvedValue(new Response(null, { status: 204 }));
    vi.stubGlobal('fetch', send);
    const trace = createTwinTrace('/twin/1/trace');
    trace.capture(1, sample);
    trace.capture(1.02, { ...sample, at: sample.at + 0.02 });
    trace.capture(1.05, { ...sample, at: sample.at + 0.05, known: false });
    await trace.flush();

    const [url, options] = send.mock.calls[0];
    expect(url).toBe('/twin/1/trace');
    expect(options).toMatchObject({ method: 'POST', keepalive: true, headers: { Authorization: 'Bearer test-token' } });
    const { view, samples } = JSON.parse(options.body);
    expect(view).toMatch(/^[a-f0-9]{16}$/);
    expect(samples).toEqual([
      { ...sample, x: 112.123, program_time: 41.001, seq: 0 },
      { ...sample, at: sample.at + 0.05, x: 112.123, program_time: 41.001, known: false, seq: 1 },
    ]);
  });

  it('preserva a numeração e a sessão ao tentar de novo após falha de rede', async () => {
    const send = vi.fn().mockRejectedValueOnce(new TypeError('offline'))
      .mockResolvedValue(new Response(null, { status: 204 }));
    vi.stubGlobal('fetch', send);
    const trace = createTwinTrace('/twin/1/trace');
    trace.capture(1, sample);
    await trace.flush();
    await trace.flush();
    expect(send.mock.calls[1][1].body).toEqual(send.mock.calls[0][1].body);
  });
});
