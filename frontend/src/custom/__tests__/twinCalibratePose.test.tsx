import { describe, expect, it } from 'vitest';
import { fireEvent, screen, waitFor } from '@testing-library/react';
import { http, HttpResponse } from 'msw';
import { render } from '../../__tests__/utils';
import { server } from '../../__tests__/mocks/server';
import type { TwinCalibration } from '../../api/client';
import { CalibratePoseButton } from '../twin/CalibratePoseButton';
import { formatElapsed, freshResult, showCalibrateUi } from '../twin/calibratePose';

const URL = '/api/v1/custom/twin/1/calibrate-pose';
const STEPS = [{ id: 'home', label: 'Homing da A1' }];
function snap(over: Partial<TwinCalibration> = {}): TwinCalibration {
  return {
    state: 'idle', step: null, step_label: null, run: null, finished_at: null, pct: 0, elapsed_s: null,
    message: '', error: null, steps: STEPS, log: [], report: null, alignment: { state: 'moved', since: 1, age_s: 3 }, ...over,
  };
}

describe('CalibratePoseButton', () => {
  it('only starts after the plate-clear confirmation', async () => {
    let started = 0;
    server.use(
      http.get(URL, () => HttpResponse.json(snap())),
      http.post(URL, async ({ request }) => {
        expect(await request.json()).toEqual({ confirm_clear: true });
        started += 1;
        return HttpResponse.json({ ok: true, run: 'x' });
      }),
    );
    render(<CalibratePoseButton printerId={1} idle />);
    fireEvent.click(await screen.findByRole('button', { name: /Calibrar câmera pose|Calibrate camera pose/ }));
    const go = screen.getByRole('button', { name: /Iniciar|Start/ });
    expect((go as HTMLButtonElement).disabled).toBe(true);
    fireEvent.click(screen.getByRole('checkbox'));
    expect((go as HTMLButtonElement).disabled).toBe(false);
    fireEvent.click(go);
    await waitFor(() => expect(started).toBe(1));
  });

  it('stays hidden while the camera is still aligned or its state is unknown, and appears once it moved', async () => {
    server.use(http.get(URL, () => HttpResponse.json(snap({ alignment: { state: 'ok', since: 1, age_s: 3 } }))));
    const ok = render(<CalibratePoseButton printerId={1} idle />);
    await new Promise((r) => setTimeout(r, 80));
    expect(ok.container.textContent).toBe('');
    ok.unmount();
    server.use(http.get(URL, () => HttpResponse.json(snap({ alignment: { state: 'unknown', since: null, age_s: null } }))));
    const unknown = render(<CalibratePoseButton printerId={1} idle />);
    await new Promise((r) => setTimeout(r, 80));
    expect(unknown.container.textContent).toBe('');
    unknown.unmount();
    server.use(http.get(URL, () => HttpResponse.json(snap())));
    render(<CalibratePoseButton printerId={1} idle />);
    expect(await screen.findByRole('button', { name: /Calibrar câmera pose|Calibrate camera pose/ })).not.toBeNull();
    expect(screen.getByText(/parece ter sido movida|seems to have moved/)).not.toBeNull();
  });

  it('is disabled while the printer is busy and hidden when the service is unavailable', async () => {
    server.use(http.get(URL, () => HttpResponse.json(snap())));
    const { unmount } = render(<CalibratePoseButton printerId={1} idle={false} />);
    const button = await screen.findByRole('button', { name: /Calibrar câmera pose|Calibrate camera pose/ });
    expect((button as HTMLButtonElement).disabled).toBe(true);
    unmount();
    server.use(http.get(URL, () => HttpResponse.json({ detail: 'down' }, { status: 503 })));
    const second = render(<CalibratePoseButton printerId={1} idle />);
    await new Promise((r) => setTimeout(r, 50));
    expect(second.container.textContent).toBe('');
  });

  it('shows progress while running and offers to stop', async () => {
    let cancelled = 0;
    server.use(
      http.get(URL, () => HttpResponse.json(snap({ state: 'running', step: 'collect', step_label: 'Parando o cabeçote em 12 pontos', pct: 42, elapsed_s: 125 }))),
      http.post(`${URL}/cancel`, () => { cancelled += 1; return HttpResponse.json({ ok: true }); }),
    );
    render(<CalibratePoseButton printerId={1} idle={false} />);
    const bar = await screen.findByRole('progressbar');
    expect(bar.getAttribute('aria-valuenow')).toBe('42');
    expect(screen.getByText(/Parando o cabeçote em 12 pontos/)).not.toBeNull();
    expect(screen.getByText(/2:05/)).not.toBeNull();
    fireEvent.click(screen.getByRole('button', { name: /Parar|Stop/ }));
    await waitFor(() => expect(cancelled).toBe(1));
  });

  it('reports a recent failure and lets the user dismiss it', async () => {
    const now = Date.now() / 1000;
    server.use(http.get(URL, () => HttpResponse.json(snap({ state: 'error', run: 'r1', finished_at: now - 5, message: 'Falhou; o que valia antes continua valendo.', error: 'resíduo alto' }))));
    render(<CalibratePoseButton printerId={1} idle />);
    expect((await screen.findByRole('status')).textContent).toContain('resíduo alto');
    fireEvent.click(screen.getByRole('button', { name: /Fechar|Close/ }));
    await waitFor(() => expect(screen.queryByRole('status')).toBeNull());
  });
});

describe('calibration helpers', () => {
  it('formats elapsed time and only treats recent results as fresh', () => {
    expect(formatElapsed(65)).toBe('1:05');
    expect(formatElapsed(null)).toBe('0:00');
    expect(freshResult(snap({ state: 'done', run: 'a', finished_at: 1000 }), null, 1100)).toBe(true);
    expect(freshResult(snap({ state: 'done', run: 'a', finished_at: 1000 }), 'a', 1100)).toBe(false);
    expect(freshResult(snap({ state: 'done', run: 'a', finished_at: 1000 }), null, 5000)).toBe(false);
    expect(freshResult(snap({ state: 'running' }), null, 0)).toBe(false);
    expect(showCalibrateUi(undefined, false, false)).toBe(false);
    expect(showCalibrateUi(snap({ alignment: { state: 'ok', since: 1, age_s: 1 } }), false, false)).toBe(false);
    expect(showCalibrateUi(snap({ alignment: { state: 'unknown', since: null, age_s: null } }), false, false)).toBe(false);
    expect(showCalibrateUi(snap({ alignment: { state: 'ok', since: 1, age_s: 1 } }), true, false)).toBe(true);
    expect(showCalibrateUi(snap({ state: 'running', alignment: { state: 'ok', since: 1, age_s: 1 } }), false, false)).toBe(true);
  });
});
