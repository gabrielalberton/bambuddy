import { describe, expect, it, vi, beforeEach } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { PurgeRotationChip, type PurgeSlot, type PurgeState } from '../printer/PurgeRotationChip';

const fetchMock = vi.fn();

function ok(body: unknown) {
  return Promise.resolve(new Response(JSON.stringify(body), { status: 200, headers: { 'Content-Type': 'application/json' } }));
}

function state(used: number[], extra: Partial<PurgeState> = {}): PurgeState {
  const xs = [22, 76, 130, 184];
  const slots: PurgeSlot[] = [
    { number: 1, x: 108, y: -0.5, row: 0 },
    { number: 2, x: 35, y: -0.5, row: 0 },
    ...[5.5, 11.5, 25.5, 31.5].flatMap((y, row) => xs.map((x, i) => ({ number: 3 + row * 4 + i, x, y, row: row + 1 }))),
  ].map((slot) => ({
    ...slot,
    length: 50,
    used: used.includes(slot.number),
    at: used.includes(slot.number) ? '2026-11-29T15:00:00+00:00' : null,
    source: used.includes(slot.number) ? 'dispatch' : null,
    name: used.includes(slot.number) ? 'raspador.gcode.3mf' : null,
    confirmed: used.includes(slot.number) ? true : null,
    overlap: false,
  }));
  const free = slots.filter((slot) => !slot.used).map((slot) => slot.number);
  return {
    available: true,
    supported: true,
    enabled: true,
    inner_rows: 4,
    max_inner_rows: 4,
    band_depth: 35,
    slots,
    total: slots.length,
    used_count: slots.length - free.length,
    free_count: free.length,
    next: free[0] ?? null,
    hidden_used: [],
    cleaned_at: null,
    ...extra,
  };
}

function renderChip(onToast = vi.fn()) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={qc}>
      <PurgeRotationChip printerId={1} canControl onToast={onToast} />
    </QueryClientProvider>,
  );
  return onToast;
}

const calls = (method: string) => fetchMock.mock.calls.filter(([, init]) => (init?.method ?? 'GET') === method).map(([url]) => String(url));

describe('PurgeRotationChip', () => {
  let current: PurgeState;

  beforeEach(() => {
    current = state([1, 2, 3]);
    fetchMock.mockReset();
    vi.stubGlobal('fetch', fetchMock);
    fetchMock.mockImplementation((url: string, init?: RequestInit) => {
      if (init?.method === 'POST' && url.endsWith('/reset')) {
        const cleared = current.used_count;
        current = state([]);
        return ok({ ...current, cleared });
      }
      if (init?.method === 'PUT' && url.includes('/slots/')) {
        const slot = Number(url.split('/').pop());
        const used = JSON.parse(String(init.body)).used as boolean;
        const now = current.slots.filter((s) => s.used).map((s) => s.number).filter((n) => n !== slot);
        current = state(used ? [...now, slot] : now);
        return ok(current);
      }
      if (init?.method === 'PUT') {
        current = { ...current, ...JSON.parse(String(init.body)) };
        return ok(current);
      }
      return ok(current);
    });
  });

  it('mostra usados/total e abre o painel com o mapa dos locais', async () => {
    renderChip();
    const chip = await screen.findByTestId('custom-purge-chip');
    expect(chip.textContent).toContain('3/18');
    fireEvent.click(chip);
    expect(screen.getByTestId('custom-purge-slot-3').getAttribute('data-state')).toBe('used');
    expect(screen.getByTestId('custom-purge-slot-4').getAttribute('data-state')).toBe('next');
    expect(screen.getByTestId('custom-purge-slot-18').getAttribute('data-state')).toBe('free');
  });

  it('"Limpei as linhas" só zera no segundo toque', async () => {
    const onToast = renderChip();
    fireEvent.click(await screen.findByTestId('custom-purge-chip'));
    const button = screen.getByTestId('custom-purge-reset');
    fireEvent.click(button);
    expect(calls('POST')).toEqual([]);
    fireEvent.click(button);
    await waitFor(() => expect(calls('POST')).toEqual(['/api/v1/custom/purge-rotation/1/reset']));
    await waitFor(() => expect(screen.getByTestId('custom-purge-chip').textContent).toContain('0/18'));
    expect(onToast).toHaveBeenCalledWith(expect.any(String), 'success');
    expect((screen.getByTestId('custom-purge-reset') as HTMLButtonElement).disabled).toBe(true);
  });

  it('deixa corrigir um local à mão depois de selecioná-lo', async () => {
    renderChip();
    fireEvent.click(await screen.findByTestId('custom-purge-chip'));
    fireEvent.click(screen.getByTestId('custom-purge-slot-3'));
    expect(screen.getByTestId('custom-purge-detail').textContent).toContain('raspador.gcode.3mf');
    fireEvent.click(screen.getByTestId('custom-purge-mark'));
    await waitFor(() => expect(calls('PUT')).toEqual(['/api/v1/custom/purge-rotation/1/slots/3']));
    await waitFor(() => expect(screen.getByTestId('custom-purge-slot-3').getAttribute('data-state')).toBe('next'));
  });

  it('liga e desliga o rodízio e muda as fileiras', async () => {
    renderChip();
    fireEvent.click(await screen.findByTestId('custom-purge-chip'));
    fireEvent.click(screen.getByTestId('custom-purge-toggle'));
    await waitFor(() => expect(screen.getByTestId('custom-purge-toggle').getAttribute('aria-checked')).toBe('false'));
    expect(JSON.parse(String(fetchMock.mock.calls.find(([, init]) => init?.method === 'PUT')?.[1]?.body))).toEqual({ enabled: false });
    expect(screen.getByTestId('custom-purge-chip').textContent).not.toContain('3/18');
  });

  it('some quando a impressora não tem rodízio ou o servidor não conhece a rota', async () => {
    current = state([], { supported: false });
    renderChip();
    await waitFor(() => expect(fetchMock).toHaveBeenCalled());
    expect(screen.queryByTestId('custom-purge-chip')).toBeNull();
  });

  it('fica vermelho sem local livre e não deixa selecionar "próximo"', async () => {
    current = state(Array.from({ length: 18 }, (_, i) => i + 1));
    renderChip();
    const chip = await screen.findByTestId('custom-purge-chip');
    expect(chip.textContent).toContain('18/18');
    expect(chip.className).toContain('red');
    fireEvent.click(chip);
    expect(document.querySelector('[data-state="next"]')).toBeNull();
  });
});
