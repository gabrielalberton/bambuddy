/**
 * Casamento "filamento que o 3MF pede" × "carretel do meu inventário", para a tela simplificada
 * de filamentos do SliceModal (ver custom/CUSTOMIZATIONS.md, seção "Filamentos do inventário").
 *
 * Regra (igual ao app da Bambu, simples): mesmo material primeiro, depois a cor mais próxima
 * (ΔE CIE76 em Lab). Acima de MAX_COLOUR_DISTANCE, ou sem o material, não há casamento e a
 * linha pede para o usuário trocar.
 *
 * O preset de cada carretel é resolvido pelo mesmo `matchSlotPreset` do upstream (o que liga um
 * carretel carregado no AMS ao preset), tratando o carretel do inventário como uma bandeja.
 * Sem preset pelo nome do filamento, cai para "Generic <material>" e depois "Bambu <material> Basic".
 */
import type { InventorySpool, LoadedSpoolTray, PresetRef, UnifiedPresetsResponse } from '../../api/client';
import type { PlateFilament } from '../../types/plates';
import { matchSlotPreset, type FilamentNameIndex, type SlotMatch } from '../../utils/sliceLoadedSpools';
import type { PrinterCompatibilityIndex } from '../../utils/slicerPrinterMatch';

/** ΔE76 máximo para considerar "a mesma cor" (laranja FF9016×FF671F = 23; vermelho C12E1F×FF671F = 28 fica de fora). */
export const MAX_COLOUR_DISTANCE = 25;

export function normalizeHex(value: string | null | undefined): string | null {
  const raw = (value ?? '').trim().replace(/^#/, '');
  return /^[0-9a-fA-F]{6}([0-9a-fA-F]{2})?$/.test(raw) ? `#${raw.slice(0, 6).toUpperCase()}` : null;
}

function toLab(hex: string): [number, number, number] {
  const n = parseInt(hex.slice(1), 16);
  const lin = (c: number) => {
    const v = c / 255;
    return v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4;
  };
  const r = lin((n >> 16) & 255);
  const g = lin((n >> 8) & 255);
  const b = lin(n & 255);
  const x = (r * 0.4124 + g * 0.3576 + b * 0.1805) / 0.95047;
  const y = r * 0.2126 + g * 0.7152 + b * 0.0722;
  const z = (r * 0.0193 + g * 0.1192 + b * 0.9505) / 1.08883;
  const f = (t: number) => (t > 0.008856 ? Math.cbrt(t) : 7.787 * t + 16 / 116);
  return [116 * f(y) - 16, 500 * (f(x) - f(y)), 200 * (f(y) - f(z))];
}

/** ΔE CIE76 entre duas cores hex; Infinity quando alguma não é cor. */
export function colourDistance(a: string | null | undefined, b: string | null | undefined): number {
  const ha = normalizeHex(a);
  const hb = normalizeHex(b);
  if (!ha || !hb) return Infinity;
  const [l1, a1, b1] = toLab(ha);
  const [l2, a2, b2] = toLab(hb);
  return Math.hypot(l1 - l2, a1 - a2, b1 - b2);
}

export function normalizeMaterial(value: string | null | undefined): string {
  return (value ?? '').trim().toUpperCase();
}

export function remainingGrams(spool: Pick<InventorySpool, 'label_weight' | 'weight_used'>): number {
  return Math.max(0, Math.round((spool.label_weight ?? 0) - (spool.weight_used ?? 0)));
}

export type InventorySpoolLite = Pick<
  InventorySpool,
  'id' | 'material' | 'subtype' | 'color_name' | 'rgba' | 'brand' | 'slicer_filament' | 'slicer_filament_name'
  | 'label_weight' | 'weight_used' | 'archived_at'
> & Partial<Pick<InventorySpool, 'extra_colors' | 'effect_type'>>;

export interface RankedSpool<S extends InventorySpoolLite = InventorySpoolLite> {
  spool: S;
  sameMaterial: boolean;
  distance: number;
  /** Mesmo material, cor dentro do limite e com filamento sobrando. */
  good: boolean;
}

/** Carretéis do inventário em ordem de adequação ao slot (melhores primeiro). */
export function rankSpools<S extends InventorySpoolLite>(
  slot: Pick<PlateFilament, 'type' | 'color'>,
  spools: S[],
): RankedSpool<S>[] {
  const type = normalizeMaterial(slot.type);
  return spools
    .filter((s) => !s.archived_at)
    .map((spool) => {
      const sameMaterial = !type || normalizeMaterial(spool.material) === type;
      const distance = colourDistance(slot.color, spool.rgba);
      const hasColour = normalizeHex(slot.color) !== null;
      const good = sameMaterial
        && remainingGrams(spool) > 0
        && (!hasColour || distance <= MAX_COLOUR_DISTANCE);
      return { spool, sameMaterial, distance, good };
    })
    .sort((a, b) =>
      Number(b.sameMaterial) - Number(a.sameMaterial)
      || a.distance - b.distance
      || remainingGrams(b.spool) - remainingGrams(a.spool)
      || a.spool.id - b.spool.id);
}

/** O carretel que casa com o slot, ou null quando o usuário não tem esse filamento. */
export function bestSpool<S extends InventorySpoolLite>(
  slot: Pick<PlateFilament, 'type' | 'color'>,
  spools: S[],
): S | null {
  const first = rankSpools(slot, spools)[0];
  return first?.good ? first.spool : null;
}

function asTray(spool: InventorySpoolLite, subBrand: string): LoadedSpoolTray {
  return {
    ams_id: -1,
    tray_id: spool.id,
    tray_type: spool.material || null,
    tray_sub_brands: subBrand,
    tray_color: spool.rgba,
    tray_info_idx: spool.slicer_filament,
    exists: true,
    state: null,
    saved_preset: null,
  };
}

/** Preset de filamento do carretel na impressora escolhida (com fallback genérico), ou null. */
export function spoolPreset(
  spool: InventorySpoolLite,
  data: UnifiedPresetsResponse,
  index: FilamentNameIndex,
  selectedPrinterName: string | null,
  compatIndex: PrinterCompatibilityIndex,
): SlotMatch | null {
  const material = (spool.material ?? '').trim();
  const subtype = (spool.subtype ?? '').trim();
  const brandIsBambu = /^bambu/i.test(spool.brand ?? '');
  const candidates = [
    spool.slicer_filament_name ?? '',
    brandIsBambu && subtype ? `${material} ${subtype}` : '',
    '', // vazio → matchSlotPreset tenta "Generic <material>"
    material ? `Bambu ${material} Basic` : '',
  ];
  const seen = new Set<string>();
  for (const name of candidates) {
    const key = name.toLowerCase();
    if (seen.has(key)) continue;
    seen.add(key);
    if (!name && !material) continue;
    const match = matchSlotPreset(asTray(spool, name), data, index, selectedPrinterName, compatIndex);
    if (match) return match;
  }
  return null;
}

export function sameRef(a: PresetRef | null | undefined, b: PresetRef | null | undefined): boolean {
  return Boolean(a && b && a.source === b.source && a.id === b.id);
}
