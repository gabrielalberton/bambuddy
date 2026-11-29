import { useEffect, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Minus, Plus, Rows3, X } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { getAuthToken } from '../../api/client';

/**
 * custom(purge-rotation): rodízio do local da linha de purga (custom/docs/rodizio-purga.md).
 * Chip no card com "usados/total"; o painel mostra a frente da placa com os locais, deixa corrigir um local à
 * mão e tem o botão "Limpei as linhas", que zera a memória (dois toques, para não zerar sem querer).
 */

export interface PurgeSlot {
  number: number;
  x: number;
  y: number;
  row: number;
  length: number;
  used: boolean;
  at: string | null;
  source: string | null;
  name: string | null;
  confirmed: boolean | null;
  overlap: boolean;
}

export interface PurgeState {
  available: boolean;
  supported: boolean;
  enabled: boolean;
  inner_rows: number;
  max_inner_rows: number;
  band_depth: number;
  slots: PurgeSlot[];
  total: number;
  used_count: number;
  free_count: number;
  next: number | null;
  hidden_used: number[];
  cleaned_at: string | null;
}

async function call<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers: Record<string, string> = { 'Content-Type': 'application/json' };
  const token = getAuthToken();
  if (token) headers.Authorization = `Bearer ${token}`;
  const response = await fetch(`/api/v1/custom/purge-rotation${path}`, { ...init, headers, cache: 'no-store', credentials: 'include' });
  if (!response.ok) {
    const body = await response.json().catch(() => ({}));
    throw new Error(typeof body.detail === 'string' ? body.detail : `HTTP ${response.status}`);
  }
  return (await response.json()) as T;
}

const purgeRotationApi = {
  get: (id: number) => call<PurgeState>(`/${id}`),
  reset: (id: number) => call<PurgeState & { cleared: number }>(`/${id}/reset`, { method: 'POST' }),
  configure: (id: number, body: { enabled?: boolean; inner_rows?: number }) =>
    call<PurgeState>(`/${id}`, { method: 'PUT', body: JSON.stringify(body) }),
  mark: (id: number, slot: number, used: boolean) =>
    call<PurgeState>(`/${id}/slots/${slot}`, { method: 'PUT', body: JSON.stringify({ used }) }),
};

const chip = 'flex h-8 items-center gap-1 px-2.5 rounded-lg text-xs transition-opacity hover:opacity-80 disabled:opacity-50';

// Mapa: X em mm de verdade (0 a 256); as fileiras ganham altura fixa para caberem no dedo.
const ROW_HEIGHT = 22;
const ROW_GAP = 5;
const PROBE_GAP = 9; // vão da fileira de nivelamento (Y=20), entre a 2ª e a 3ª fileira de dentro

function mapHeightFor(rows: number): number {
  return rows * (ROW_HEIGHT + ROW_GAP) + (rows > 3 ? PROBE_GAP : 0) - ROW_GAP;
}

function rowTop(row: number, rows: number): number {
  // fileira 0 (margem da frente) embaixo, como se vê a impressora de frente
  const fromBottom = row * (ROW_HEIGHT + ROW_GAP) + (row >= 3 ? PROBE_GAP : 0);
  return mapHeightFor(rows) - fromBottom - ROW_HEIGHT;
}

export function PurgeRotationChip({
  printerId,
  canControl,
  onToast,
}: {
  printerId: number;
  canControl: boolean;
  onToast?: (message: string, type?: 'success' | 'error') => void;
}) {
  const { t, i18n } = useTranslation();
  const qc = useQueryClient();
  const [open, setOpen] = useState(false);
  const [selected, setSelected] = useState<number | null>(null);
  const [confirming, setConfirming] = useState(false);
  const key = ['customPurgeRotation', printerId];
  const { data } = useQuery({ queryKey: key, queryFn: () => purgeRotationApi.get(printerId), refetchInterval: 30_000, retry: false });

  useEffect(() => {
    if (!confirming) return;
    const timer = setTimeout(() => setConfirming(false), 5000);
    return () => clearTimeout(timer);
  }, [confirming]);

  const done = (state: PurgeState) => qc.setQueryData(key, state);
  const fail = (e: Error) => onToast?.(e.message, 'error');
  const resetMut = useMutation({
    mutationFn: () => purgeRotationApi.reset(printerId),
    onSuccess: (state) => {
      done(state);
      setConfirming(false);
      setSelected(null);
      onToast?.(t('custom.purge.cleaned', { count: state.cleared }), 'success');
    },
    onError: fail,
  });
  const configMut = useMutation({
    mutationFn: (body: { enabled?: boolean; inner_rows?: number }) => purgeRotationApi.configure(printerId, body),
    onSuccess: done,
    onError: fail,
  });
  const markMut = useMutation({
    mutationFn: ({ slot, used }: { slot: number; used: boolean }) => purgeRotationApi.mark(printerId, slot, used),
    onSuccess: done,
    onError: fail,
  });

  if (!data?.available || !data.supported || !Array.isArray(data.slots)) return null;

  const busy = resetMut.isPending || configMut.isPending || markMut.isPending;
  const rows = Math.max(...data.slots.map((slot) => slot.row)) + 1;
  const mapHeight = mapHeightFor(rows);
  const current = data.slots.find((slot) => slot.number === selected) ?? null;
  const innerUsed = data.slots.some((slot) => slot.used && slot.row > 0) || data.hidden_used.length > 0;
  const tone = !data.enabled
    ? 'bg-bambu-dark text-bambu-gray'
    : data.free_count === 0
      ? 'bg-red-100 dark:bg-red-500/15 text-red-700 dark:text-red-400'
      : data.free_count <= 2
        ? 'bg-orange-100 dark:bg-orange-500/15 text-orange-700 dark:text-orange-400'
        : 'bg-sky-100 dark:bg-sky-500/15 text-sky-700 dark:text-sky-400';
  const when = (at: string | null) =>
    at ? new Date(at).toLocaleString(i18n.language, { day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit' }) : '';
  const origin = (slot: PurgeSlot) =>
    slot.source === 'manual' || slot.source === 'enable'
      ? t('custom.purge.sourceManual')
      : slot.source === 'external'
        ? t('custom.purge.sourceExternal')
        : slot.confirmed === false
          ? t('custom.purge.sourcePending')
          : t('custom.purge.sourceDispatch');
  const label = data.enabled ? `${data.used_count}/${data.total}` : t('custom.purge.off');

  return (
    <div className="relative" data-custom-purge-controls>
      <button
        data-testid="custom-purge-chip"
        className={`${chip} ${tone}`}
        onClick={() => setOpen(true)}
        title={t('custom.purge.title')}
        aria-label={`${t('custom.purge.title')}: ${label}`}
      >
        <Rows3 className="w-[var(--pc-i4,1rem)] h-[var(--pc-i4,1rem)] shrink-0" />
        {label}
      </button>
      {open && (
        <div
          className="fixed inset-0 z-50 flex items-end justify-center bg-black/60 sm:items-center"
          data-testid="custom-purge-sheet"
          onClick={() => setOpen(false)}
        >
          <div
            role="dialog"
            aria-label={t('custom.purge.title')}
            className="w-full max-h-[90dvh] overflow-y-auto rounded-t-2xl border border-bambu-dark-tertiary bg-bambu-dark-secondary p-4 pb-[max(1rem,env(safe-area-inset-bottom))] text-sm text-white sm:max-w-md sm:rounded-2xl"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-center gap-2">
              <h3 className="flex-1 text-base font-semibold">{t('custom.purge.title')}</h3>
              <button
                role="switch"
                aria-checked={data.enabled}
                aria-label={t('custom.purge.enable')}
                data-testid="custom-purge-toggle"
                disabled={!canControl || busy}
                onClick={() => configMut.mutate({ enabled: !data.enabled })}
                className={`relative h-8 w-14 shrink-0 rounded-full transition-colors disabled:opacity-50 ${data.enabled ? 'bg-bambu-green' : 'bg-bambu-dark-tertiary'}`}
              >
                <span className={`absolute top-0.5 h-7 w-7 rounded-full bg-white transition-all ${data.enabled ? 'left-[1.625rem]' : 'left-0.5'}`} />
              </button>
              <button
                aria-label={t('common.close', 'Close')}
                onClick={() => setOpen(false)}
                className="flex h-11 w-11 shrink-0 items-center justify-center rounded-lg text-bambu-gray hover:bg-bambu-dark-tertiary hover:text-white"
              >
                <X className="h-5 w-5" />
              </button>
            </div>
            <p className="mt-1 text-xs text-bambu-gray" data-testid="custom-purge-summary">
              {!data.enabled
                ? t('custom.purge.offHint')
                : data.next === null
                  ? t('custom.purge.full', { total: data.total })
                  : t('custom.purge.summary', { used: data.used_count, total: data.total, next: data.next })}
            </p>

            <div className="mt-3 rounded-lg bg-bambu-dark p-2">
              <p className="mb-1 text-center text-[10px] uppercase tracking-wide text-bambu-gray">{t('custom.purge.back')}</p>
              <svg viewBox={`-2 -2 260 ${mapHeight + 4}`} className="block w-full" role="group" aria-label={t('custom.purge.map')}>
                {rows > 3 && (
                  <line
                    x1={0}
                    x2={256}
                    y1={rowTop(2, rows) - (PROBE_GAP + ROW_GAP) / 2}
                    y2={rowTop(2, rows) - (PROBE_GAP + ROW_GAP) / 2}
                    className="stroke-bambu-gray/40"
                    strokeWidth={0.6}
                    strokeDasharray="2 3"
                  />
                )}
                {data.slots.map((slot) => {
                  const isNext = data.enabled && slot.number === data.next;
                  const isSelected = slot.number === selected;
                  const pending = slot.used && slot.confirmed === false;
                  return (
                    <g
                      key={slot.number}
                      role="button"
                      tabIndex={0}
                      aria-label={t('custom.purge.slotLabel', { n: slot.number })}
                      aria-pressed={isSelected}
                      data-testid={`custom-purge-slot-${slot.number}`}
                      data-state={slot.used ? (pending ? 'pending' : 'used') : isNext ? 'next' : 'free'}
                      className="cursor-pointer outline-none"
                      onClick={() => setSelected(isSelected ? null : slot.number)}
                      onKeyDown={(e) => {
                        if (e.key === 'Enter' || e.key === ' ') setSelected(isSelected ? null : slot.number);
                      }}
                    >
                      <rect
                        x={slot.x}
                        y={rowTop(slot.row, rows)}
                        width={slot.length}
                        height={ROW_HEIGHT}
                        rx={3}
                        className={
                          slot.used
                            ? pending
                              ? 'fill-bambu-gray/40 stroke-bambu-gray'
                              : 'fill-bambu-gray stroke-bambu-gray'
                            : isNext
                              ? 'fill-bambu-green/20 stroke-bambu-green'
                              : 'fill-transparent stroke-bambu-gray/50'
                        }
                        strokeWidth={isSelected ? 2 : 1}
                        strokeDasharray={pending ? '3 2' : undefined}
                      />
                      {isSelected && (
                        <rect
                          x={slot.x - 1.5}
                          y={rowTop(slot.row, rows) - 1.5}
                          width={slot.length + 3}
                          height={ROW_HEIGHT + 3}
                          rx={4}
                          className="fill-none stroke-white"
                          strokeWidth={1}
                        />
                      )}
                      <text
                        x={slot.x + slot.length / 2}
                        y={rowTop(slot.row, rows) + ROW_HEIGHT / 2}
                        textAnchor="middle"
                        dominantBaseline="central"
                        fontSize={10}
                        className={slot.used ? 'fill-bambu-dark font-semibold' : isNext ? 'fill-bambu-green font-semibold' : 'fill-bambu-gray'}
                      >
                        {slot.number}
                      </text>
                    </g>
                  );
                })}
              </svg>
              <p className="mt-1 text-center text-[10px] uppercase tracking-wide text-bambu-gray">{t('custom.purge.front')}</p>
            </div>
            <div className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1 text-[11px] text-bambu-gray">
              <span className="flex items-center gap-1"><span className="inline-block h-2.5 w-4 rounded-sm bg-bambu-gray" />{t('custom.purge.legendUsed')}</span>
              <span className="flex items-center gap-1"><span className="inline-block h-2.5 w-4 rounded-sm border border-bambu-gray/50" />{t('custom.purge.legendFree')}</span>
              <span className="flex items-center gap-1"><span className="inline-block h-2.5 w-4 rounded-sm border border-bambu-green bg-bambu-green/20" />{t('custom.purge.legendNext')}</span>
            </div>

            <div className="mt-2 min-h-[3.25rem] rounded-lg bg-bambu-dark px-3 py-2 text-xs" data-testid="custom-purge-detail">
              {current ? (
                <div className="flex items-center gap-2">
                  <div className="min-w-0 flex-1">
                    <p className="font-medium text-white">
                      {t('custom.purge.slotLabel', { n: current.number })}
                      <span className="font-normal text-bambu-gray"> · X{current.x} Y{current.y}</span>
                    </p>
                    <p className="truncate text-bambu-gray">
                      {current.used
                        ? [when(current.at), origin(current), current.name, current.overlap ? t('custom.purge.overlap') : null].filter(Boolean).join(' · ')
                        : t('custom.purge.slotFree')}
                    </p>
                  </div>
                  <button
                    data-testid="custom-purge-mark"
                    disabled={!canControl || busy}
                    onClick={() => markMut.mutate({ slot: current.number, used: !current.used })}
                    className="h-11 shrink-0 rounded-lg bg-bambu-dark-tertiary px-3 text-xs text-white hover:opacity-80 disabled:opacity-50"
                  >
                    {current.used ? t('custom.purge.free') : t('custom.purge.markUsed')}
                  </button>
                </div>
              ) : (
                <p className="text-bambu-gray">{t('custom.purge.tapHint')}</p>
              )}
            </div>

            <div className="mt-2 flex items-center gap-2 text-xs">
              <span className="flex-1 text-bambu-gray">
                {t('custom.purge.rows', { depth: Math.round(data.band_depth) })}
              </span>
              <button
                aria-label={t('custom.purge.rowsLess')}
                disabled={!canControl || busy || data.inner_rows <= 0}
                onClick={() => configMut.mutate({ inner_rows: data.inner_rows - 1 })}
                className="flex h-11 w-11 items-center justify-center rounded-lg bg-bambu-dark-tertiary text-white disabled:opacity-40"
              >
                <Minus className="h-4 w-4" />
              </button>
              <span className="w-4 text-center font-medium" data-testid="custom-purge-rows">{data.inner_rows}</span>
              <button
                aria-label={t('custom.purge.rowsMore')}
                disabled={!canControl || busy || data.inner_rows >= data.max_inner_rows}
                onClick={() => configMut.mutate({ inner_rows: data.inner_rows + 1 })}
                className="flex h-11 w-11 items-center justify-center rounded-lg bg-bambu-dark-tertiary text-white disabled:opacity-40"
              >
                <Plus className="h-4 w-4" />
              </button>
            </div>

            {data.hidden_used.length > 0 && (
              <p className="mt-2 text-xs text-orange-400">{t('custom.purge.hidden', { slots: data.hidden_used.join(', ') })}</p>
            )}
            {!data.enabled && innerUsed && <p className="mt-2 text-xs text-orange-400">{t('custom.purge.offWithLines')}</p>}

            <button
              data-testid="custom-purge-reset"
              disabled={!canControl || busy || (data.used_count === 0 && data.hidden_used.length === 0)}
              onClick={() => (confirming ? resetMut.mutate() : setConfirming(true))}
              className={`mt-3 h-12 w-full rounded-lg text-sm font-semibold transition-colors disabled:opacity-40 ${
                confirming ? 'bg-orange-500 text-white' : 'bg-bambu-green text-white hover:opacity-90'
              }`}
            >
              {confirming ? t('custom.purge.cleanConfirm') : t('custom.purge.clean')}
            </button>
            <p className="mt-2 text-[11px] leading-snug text-bambu-gray">{t('custom.purge.note')}</p>
          </div>
        </div>
      )}
    </div>
  );
}
