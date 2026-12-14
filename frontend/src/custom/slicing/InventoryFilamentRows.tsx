/**
 * Filamentos do diálogo Fatiar no estilo do app da Bambu: só os slots que a placa usa, cada um
 * casado automaticamente com um carretel do inventário (mesmo material, cor mais próxima).
 * Tocar numa linha abre a lista dos meus carretéis. "Avançado" mostra as linhas originais
 * (presets do upstream), passadas como `children`.
 *
 * Slots que a placa não usa continuam com o pré-preenchimento do upstream e são enviados ao
 * fatiador como antes; aqui só não aparecem.
 */
import { useEffect, useMemo, useRef, useState, type Dispatch, type MutableRefObject, type ReactNode, type SetStateAction } from 'react';
import { useQuery } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { AlertTriangle, Check, ChevronRight, X } from 'lucide-react';
import { api, type InventorySpool, type PresetRef, type UnifiedPresetsResponse } from '../../api/client';
import { FilamentSwatch } from '../../components/FilamentSwatch';
import type { PlateFilament } from '../../types/plates';
import { presetDisplayName, type FilamentNameIndex } from '../../utils/sliceLoadedSpools';
import { findPreset } from '../../utils/slicePresetPicker';
import type { PrinterCompatibilityIndex } from '../../utils/slicerPrinterMatch';
import { isInventorySliceEnabled } from '../flags';
import { bestSpool, normalizeHex, rankSpools, remainingGrams, sameRef, spoolPreset } from './inventoryMatch';

type Setter<T> = Dispatch<SetStateAction<T[]>>;

export interface InventoryFilamentRowsProps {
  slots: PlateFilament[];
  presets: (PresetRef | null)[];
  setPresets: Setter<PresetRef | null>;
  setColours: Setter<string | null>;
  explicitSlots: MutableRefObject<Set<number>>;
  data: UnifiedPresetsResponse | undefined;
  index: FilamentNameIndex;
  selectedPrinterName: string | null;
  compatIndex: PrinterCompatibilityIndex;
  /** Falso enquanto o bico (A1) não foi escolhido: o preset depende dele. */
  ready: boolean;
  disabled: boolean;
  /** As linhas originais do upstream (modo avançado / interruptor desligado). */
  children: ReactNode;
}

export function InventoryFilamentRows(props: InventoryFilamentRowsProps) {
  if (!isInventorySliceEnabled()) return <>{props.children}</>;
  return <InventoryRows {...props} />;
}

function useInventorySpools() {
  const settings = useQuery({ queryKey: ['spoolman-settings'], queryFn: api.getSpoolmanSettings, staleTime: 5 * 60 * 1000 });
  const spoolman = settings.data?.spoolman_enabled === 'true' && !!settings.data?.spoolman_url;
  return useQuery({
    queryKey: ['custom-slice-inventory', spoolman],
    queryFn: () => (spoolman ? api.getSpoolmanInventorySpools(false) : api.getSpools(false)),
    enabled: settings.data !== undefined || settings.isError,
    staleTime: 30_000,
  });
}

function slotsSignature(slots: PlateFilament[]): string {
  return slots.map((s) => `${s.slot_id}:${s.type}:${s.color}:${s.used_in_plate !== false}`).join('|');
}

function InventoryRows({
  slots, presets, setPresets, setColours, explicitSlots, data, index,
  selectedPrinterName, compatIndex, ready, disabled, children,
}: InventoryFilamentRowsProps) {
  const { t } = useTranslation();
  const spoolsQuery = useInventorySpools();
  const spools = useMemo(() => (spoolsQuery.data ?? []).filter((s) => !s.archived_at), [spoolsQuery.data]);
  const [advanced, setAdvanced] = useState(false);
  const [pickerRow, setPickerRow] = useState<number | null>(null);
  const signature = slotsSignature(slots);
  // Escolhas feitas à mão nesta tela, por índice de slot; valem só para a lista de slots atual.
  const [userPicks, setUserPicks] = useState<{ sig: string; picks: Record<number, number> }>({ sig: signature, picks: {} });
  const picks = userPicks.sig === signature ? userPicks.picks : {};

  const used = useMemo(
    () => slots.map((slot, idx) => ({ slot, idx })).filter(({ slot }) => slot.used_in_plate !== false),
    [slots],
  );
  const autoPicks = useMemo(() => {
    const out: Record<number, InventorySpool | null> = {};
    for (const { slot, idx } of used) out[idx] = bestSpool(slot, spools);
    return out;
  }, [used, spools]);
  const assigned = (idx: number): InventorySpool | null => {
    const id = picks[idx];
    if (id != null) return spools.find((s) => s.id === id) ?? null;
    return autoPicks[idx] ?? null;
  };

  const presetOf = (spool: InventorySpool) =>
    (data ? spoolPreset(spool, data, index, selectedPrinterName, compatIndex) : null);

  const apply = (idx: number, spool: InventorySpool): boolean => {
    const match = presetOf(spool);
    if (!match) return false;
    explicitSlots.current.add(idx);
    setPresets((current) => {
      const next = current.length === slots.length ? [...current] : slots.map((_, i) => current[i] ?? null);
      next[idx] = match.ref;
      return next;
    });
    const hex = normalizeHex(spool.rgba);
    if (hex) {
      setColours((current) => {
        const next = current.length === slots.length ? [...current] : slots.map((_, i) => current[i] ?? null);
        next[idx] = hex;
        return next;
      });
    }
    return true;
  };

  // Escolha inicial: roda quando muda a placa, o inventário ou o bico (preset). Marca os slots como
  // escolhidos (explicitSlots) para o pré-preenchimento do upstream não trocar o preset depois.
  const appliedKey = useRef<string | null>(null);
  const applyKey = `${signature}#${selectedPrinterName}#${spools.map((s) => s.id).join(',')}#${Boolean(data)}`;
  useEffect(() => {
    if (!ready || !data || !spoolsQuery.isSuccess || appliedKey.current === applyKey) return;
    appliedKey.current = applyKey;
    for (const { idx } of used) {
      const spool = assigned(idx);
      if (spool) apply(idx, spool);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [applyKey, ready, data, spoolsQuery.isSuccess]);

  if (advanced || spoolsQuery.isError) {
    return (
      <>
        {children}
        {!spoolsQuery.isError && (
          <button type="button" className="text-xs text-bambu-green underline py-2" onClick={() => setAdvanced(false)}>
            {t('customInventorySlice.simple')}
          </button>
        )}
      </>
    );
  }

  const hidden = slots.length - used.length;
  const pickerSlot = pickerRow !== null ? slots[pickerRow] : null;

  return (
    <div className="space-y-2" data-testid="inventory-filament-rows">
      <div className="text-sm text-white font-medium">{t('customInventorySlice.title')}</div>
      {spoolsQuery.isLoading && <p className="text-xs text-bambu-gray">{t('customInventorySlice.loading')}</p>}
      {used.map(({ slot, idx }) => {
        const spool = assigned(idx);
        const match = spool ? presetOf(spool) : null;
        const inUse = spool && match && (!ready || sameRef(presets[idx], match.ref));
        const currentPreset = data && presets[idx] ? findPreset(data, presets[idx], 'filament') : null;
        const expected = normalizeHex(slot.color);
        const missing = !spool || !match;
        return (
          <button
            key={idx}
            type="button"
            disabled={disabled}
            onClick={() => setPickerRow(idx)}
            data-testid={`inventory-row-${idx}`}
            className={`w-full min-h-[56px] flex items-center gap-3 rounded-lg border px-3 py-2 text-left transition-colors disabled:opacity-60 ${
              missing ? 'border-amber-500/70 bg-amber-500/10' : 'border-bambu-dark-tertiary bg-bambu-dark hover:border-bambu-green/60'
            }`}
          >
            <span className="flex flex-col items-center gap-0.5 shrink-0" title={t('customInventorySlice.expected')}>
              <span
                className="w-6 h-6 rounded-full border border-white/30"
                style={{ background: expected ?? '#808080' }}
                aria-label={`${t('customInventorySlice.expected')}: ${slot.type} ${expected ?? ''}`}
              />
              <span className="text-[10px] text-bambu-gray leading-none">{slot.slot_id}</span>
            </span>
            <ChevronRight className="w-4 h-4 text-bambu-gray shrink-0" aria-hidden />
            {missing ? (
              <span className="flex-1 min-w-0 flex items-center gap-2 text-amber-300">
                <AlertTriangle className="w-5 h-5 shrink-0" aria-hidden />
                <span className="text-sm leading-tight">
                  <span className="block font-medium">{t('customInventorySlice.missing', { type: slot.type || '?' })}</span>
                  <span className="block text-xs text-amber-200/80">{t('customInventorySlice.tapToSwap')}</span>
                </span>
              </span>
            ) : (
              <span className="flex-1 min-w-0 flex items-center gap-2">
                <FilamentSwatch
                  rgba={spool.rgba}
                  extraColors={spool.extra_colors}
                  effectType={spool.effect_type}
                  subtype={spool.subtype}
                  effectSize="table"
                  className="w-7 h-7 shrink-0"
                />
                <span className="min-w-0">
                  <span className="block text-sm text-white truncate">{spool.color_name || spool.material}</span>
                  <span className="block text-xs text-bambu-gray truncate">
                    {inUse
                      ? spoolDetail(spool)
                      : t('customInventorySlice.otherPreset', { name: currentPreset ? presetDisplayName(currentPreset.name) : '—' })}
                  </span>
                </span>
              </span>
            )}
            {!missing && (
              <span className="text-xs text-bambu-gray shrink-0">{t('customInventorySlice.grams', { g: remainingGrams(spool) })}</span>
            )}
          </button>
        );
      })}
      {hidden > 0 && (
        <p className="text-xs text-bambu-gray">{t('customInventorySlice.hidden', { count: hidden })}</p>
      )}
      <button
        type="button"
        className="text-xs text-bambu-gray underline py-2"
        onClick={() => setAdvanced(true)}
        disabled={disabled}
      >
        {t('customInventorySlice.advanced')}
      </button>

      {pickerRow !== null && pickerSlot && (
        <SpoolPickerSheet
          slot={pickerSlot}
          spools={spools}
          currentId={assigned(pickerRow)?.id ?? null}
          resolvable={(s) => presetOf(s) !== null}
          onClose={() => setPickerRow(null)}
          onPick={(spool) => {
            const idx = pickerRow;
            if (apply(idx, spool)) {
              setUserPicks({ sig: signature, picks: { ...picks, [idx]: spool.id } });
            }
            setPickerRow(null);
          }}
        />
      )}
    </div>
  );
}

function spoolDetail(spool: InventorySpool): string {
  const kind = [spool.material, spool.subtype].filter(Boolean).join(' ');
  return [kind, spool.brand].filter(Boolean).join(' · ');
}

function SpoolPickerSheet({ slot, spools, currentId, resolvable, onPick, onClose }: {
  slot: PlateFilament;
  spools: InventorySpool[];
  currentId: number | null;
  resolvable: (s: InventorySpool) => boolean;
  onPick: (s: InventorySpool) => void;
  onClose: () => void;
}) {
  const { t } = useTranslation();
  const ranked = useMemo(() => rankSpools(slot, spools), [slot, spools]);
  const expected = normalizeHex(slot.color);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') onClose(); };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [onClose]);

  return (
    <div
      className="fixed inset-0 z-[60] flex items-end sm:items-center justify-center bg-black/60"
      onClick={(e) => { e.stopPropagation(); onClose(); }}
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby="custom-inventory-picker-title"
        className="w-full sm:max-w-md max-h-[80vh] flex flex-col rounded-t-2xl sm:rounded-lg bg-bambu-dark-secondary border border-bambu-dark-tertiary/60 pb-[env(safe-area-inset-bottom)]"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-center gap-3 px-4 pt-4 pb-3 border-b border-bambu-dark-tertiary/40">
          <span className="w-6 h-6 rounded-full border border-white/30 shrink-0" style={{ background: expected ?? '#808080' }} />
          <div className="flex-1 min-w-0">
            <h3 id="custom-inventory-picker-title" className="text-white font-medium">{t('customInventorySlice.pickTitle')}</h3>
            <p className="text-xs text-bambu-gray truncate">
              {t('customInventorySlice.pickSubtitle', { slot: slot.slot_id, type: slot.type || '?' })}
            </p>
          </div>
          <button type="button" onClick={onClose} className="p-2 -m-2 text-bambu-gray hover:text-white" aria-label={t('common.close')}>
            <X className="w-5 h-5" />
          </button>
        </div>
        <div className="flex-1 overflow-y-auto p-2">
          {ranked.length === 0 && <p className="p-3 text-sm text-bambu-gray">{t('customInventorySlice.empty')}</p>}
          {ranked.map(({ spool, good, sameMaterial }) => {
            const ok = resolvable(spool);
            return (
              <button
                key={spool.id}
                type="button"
                disabled={!ok}
                onClick={() => onPick(spool)}
                className={`w-full min-h-[56px] flex items-center gap-3 rounded-lg px-3 py-2 text-left disabled:opacity-40 ${
                  spool.id === currentId ? 'bg-bambu-green/15' : 'hover:bg-bambu-dark-tertiary/50'
                }`}
              >
                <FilamentSwatch
                  rgba={spool.rgba}
                  extraColors={spool.extra_colors}
                  effectType={spool.effect_type}
                  subtype={spool.subtype}
                  effectSize="table"
                  className="w-8 h-8 shrink-0"
                />
                <span className="flex-1 min-w-0">
                  <span className="block text-sm text-white truncate">{spool.color_name || spool.material}</span>
                  <span className={`block text-xs truncate ${sameMaterial ? 'text-bambu-gray' : 'text-amber-300'}`}>
                    {spoolDetail(spool)}
                    {!ok && ` · ${t('customInventorySlice.noProfile')}`}
                  </span>
                </span>
                <span className="flex flex-col items-end shrink-0 gap-0.5">
                  <span className="text-xs text-bambu-gray">{t('customInventorySlice.grams', { g: remainingGrams(spool) })}</span>
                  {good && <span className="text-[10px] text-bambu-green">{t('customInventorySlice.goodMatch')}</span>}
                </span>
                {spool.id === currentId && <Check className="w-4 h-4 text-bambu-green shrink-0" aria-hidden />}
              </button>
            );
          })}
        </div>
      </div>
    </div>
  );
}
