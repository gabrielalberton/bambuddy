import '@testing-library/jest-dom/vitest';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { api, type InventorySpool, type PresetRef, type UnifiedPresetsResponse } from '../../api/client';
import { render } from '../../__tests__/utils';
import { SliceModal } from '../../components/SliceModal';
import { SliceJobTrackerProvider } from '../../contexts/SliceJobTrackerContext';
import { buildFilamentNameIndex } from '../../utils/sliceLoadedSpools';
import { buildCompatibilityIndex } from '../../utils/slicerPrinterMatch';
import { setInventorySliceOverride } from '../flags';
import { bestSpool, colourDistance, rankSpools, spoolPreset } from '../slicing/inventoryMatch';
import '../i18n';

const a1 = 'Bambu Lab A1 0.4 nozzle';
const std = (id: string): PresetRef => ({ source: 'standard', id });
const fil = (name: string, type: string) => ({ ...std(name), name, filament_type: type, compatible_printers: [a1] });
const empty = { printer: [], process: [], filament: [] };
const presets: UnifiedPresetsResponse = {
  local: empty, orca_cloud: empty, cloud: empty,
  standard: {
    printer: [],
    process: [{ ...std('0.20mm Standard @BBL A1'), name: '0.20mm Standard @BBL A1', compatible_printers: [a1] }],
    filament: [
      fil('Generic PLA @BBL A1', 'PLA'),
      fil('Bambu PLA Basic @BBL A1', 'PLA'),
      fil('Bambu PLA Lite @BBL A1', 'PLA'),
      fil('Generic PETG @BBL A1', 'PETG'),
    ],
  },
  cloud_status: 'ok', orca_cloud_status: 'ok',
  fixed_printer_presets: { '0.4': std(a1) },
};

let nextId = 1;
function spool(over: Partial<InventorySpool>): InventorySpool {
  return {
    id: nextId++, material: 'PLA', subtype: 'Lite', color_name: null, rgba: 'FFFFFFFF', brand: 'Bambu Lab',
    slicer_filament: 'GFA18', slicer_filament_name: 'Bambu PLA Lite', label_weight: 1000, weight_used: 0,
    archived_at: null, extra_colors: null, effect_type: null,
    ...over,
  } as InventorySpool;
}
const white = spool({ color_name: 'Branco', rgba: 'FFFFFFFF', weight_used: 30 });
const black = spool({ color_name: 'Preto', rgba: '000000FF' });
const orange = spool({ color_name: 'Laranja', rgba: 'FF671FFF' });
const pink = spool({ color_name: 'Rosa', rgba: 'DA1884FF', brand: 'F3D', subtype: 'Premium', slicer_filament: 'GFL99', slicer_filament_name: 'Generic PLA' });
const green = spool({ material: 'PETG', subtype: 'Basic', color_name: 'Verde', rgba: '00A651FF', brand: 'Kilofi', slicer_filament: 'GFG99', slicer_filament_name: 'Generic PETG' });
const archived = spool({ color_name: 'Verde PLA', rgba: '00AE42FF', archived_at: '2026-01-01' });
const odd = spool({ material: 'PLA', subtype: null, color_name: 'Sem perfil', rgba: '808080FF', brand: 'X', slicer_filament: null, slicer_filament_name: 'Marca Desconhecida' });
const inventory = [white, black, orange, pink, green, archived, odd];

const slots = [
  { slot_id: 1, type: 'PLA', color: '#FFFFFF', used_in_plate: true },
  { slot_id: 2, type: 'PLA', color: '#000000', used_in_plate: true },
  { slot_id: 3, type: 'PLA', color: '#00AE42', used_in_plate: true },
  { slot_id: 4, type: 'PLA', color: '#C12E1F', used_in_plate: false },
  { slot_id: 5, type: 'PLA', color: '#FF9016', used_in_plate: true },
  { slot_id: 6, type: 'PLA', color: '#F4EE2A', used_in_plate: false },
].map((s) => ({ ...s, used_grams: 0, used_meters: 0 }));

describe('inventoryMatch', () => {
  it('measures colour distance in Lab', () => {
    expect(colourDistance('#FFFFFF', 'FFFFFFFF')).toBe(0);
    expect(colourDistance('#FF9016', 'FF671F')).toBeLessThan(25);
    expect(colourDistance('#C12E1F', 'FF671F')).toBeGreaterThan(25);
    expect(colourDistance('nope', '#000')).toBe(Infinity);
  });

  it('matches same material first, then nearest colour, within the threshold', () => {
    expect(bestSpool(slots[0], inventory)).toBe(white);
    expect(bestSpool(slots[1], inventory)).toBe(black);
    expect(bestSpool(slots[4], inventory)).toBe(orange);
    // Green PLA only exists archived; the green PETG is the wrong material.
    expect(bestSpool(slots[2], inventory)).toBeNull();
    // Red is too far from orange and pink.
    expect(bestSpool(slots[3], inventory)).toBeNull();
    expect(bestSpool({ type: 'PETG', color: '#00AE42' }, inventory)).toBe(green);
  });

  it('ranks the picker list best first and leaves out archived spools', () => {
    const ranked = rankSpools(slots[2], inventory);
    expect(ranked.map((r) => r.spool)).not.toContain(archived);
    expect(ranked[ranked.length - 1].spool).toBe(green);
    expect(ranked.every((r) => !r.good)).toBe(true);
  });

  it('does not match an empty spool', () => {
    const emptyWhite = spool({ rgba: 'FFFFFFFF', weight_used: 1000 });
    expect(bestSpool(slots[0], [emptyWhite])).toBeNull();
  });

  it('resolves the preset from the slicer filament, falling back to Generic <material>', () => {
    const index = buildFilamentNameIndex(presets);
    const compat = buildCompatibilityIndex({ 'Bambu Lab A1': 'A1' });
    expect(spoolPreset(white, presets, index, a1, compat)?.ref).toEqual(std('Bambu PLA Lite @BBL A1'));
    expect(spoolPreset(pink, presets, index, a1, compat)?.ref).toEqual(std('Generic PLA @BBL A1'));
    expect(spoolPreset(green, presets, index, a1, compat)?.ref).toEqual(std('Generic PETG @BBL A1'));
    expect(spoolPreset(odd, presets, index, a1, compat)?.ref).toEqual(std('Generic PLA @BBL A1'));
    expect(spoolPreset(spool({ material: 'ASA', slicer_filament_name: null }), presets, index, a1, compat)).toBeNull();
  });
});

describe('InventoryFilamentRows in the SliceModal', () => {
  beforeEach(() => setInventorySliceOverride('on'));
  afterEach(() => {
    setInventorySliceOverride(null);
    vi.restoreAllMocks();
  });

  it('shows only the plate slots, matched to inventory spools, and sends every slot', async () => {
    vi.spyOn(api, 'getSlicerPresets').mockResolvedValue(presets);
    vi.spyOn(api, 'getSlicerPrinterModels').mockResolvedValue({ 'Bambu Lab A1': 'A1' });
    vi.spyOn(api, 'getSlicerLoadedSpools').mockResolvedValue({ printers: [] });
    vi.spyOn(api, 'getSlicerPresetValues').mockResolvedValue({ values: {}, reason: 'ok', resolved: true });
    vi.spyOn(api, 'getSpoolmanSettings').mockResolvedValue({ spoolman_enabled: 'false', spoolman_url: '' } as never);
    vi.spyOn(api, 'getSpools').mockResolvedValue(inventory);
    vi.spyOn(api, 'getLibraryFilePlates').mockResolvedValue({
      file_id: 141, filename: 'yoshi.3mf', is_multi_plate: false, plates: [],
      embedded_printer: a1, embedded_process: '0.20mm Standard @BBL A1',
    });
    vi.spyOn(api, 'getLibraryFileFilamentRequirements').mockResolvedValue({
      file_id: 141, filename: 'yoshi.3mf', filaments: slots,
    });
    vi.spyOn(api, 'listSlicerPipelines').mockResolvedValue({ pipelines: [] });
    const slice = vi.spyOn(api, 'sliceLibraryFile').mockRejectedValue(new Error('stop'));

    render(
      <SliceJobTrackerProvider>
        <SliceModal source={{ kind: 'libraryFile', id: 141, filename: 'yoshi.3mf' }} onClose={() => {}} />
      </SliceJobTrackerProvider>,
    );
    fireEvent.click(await screen.findByRole('radio', { name: '0.4 mm' }));
    const rows = await screen.findByTestId('inventory-filament-rows');
    expect(within(rows).getAllByRole('button', { name: /./ }).filter((b) => b.dataset.testid?.startsWith('inventory-row-')))
      .toHaveLength(4);
    expect(screen.queryByTestId('inventory-row-3')).toBeNull();
    expect(screen.queryByTestId('inventory-row-5')).toBeNull();
    await waitFor(() => expect(within(screen.getByTestId('inventory-row-0')).getByText('Branco')).toBeInTheDocument());
    expect(within(screen.getByTestId('inventory-row-1')).getByText('Preto')).toBeInTheDocument();
    expect(within(screen.getByTestId('inventory-row-4')).getByText('Laranja')).toBeInTheDocument();
    expect(within(screen.getByTestId('inventory-row-0')).getByText('970 g')).toBeInTheDocument();
    expect(within(screen.getByTestId('inventory-row-2')).getByText(/Tap to swap/)).toBeInTheDocument();

    // Swap the missing green for the pink spool from the picker.
    fireEvent.click(screen.getByTestId('inventory-row-2'));
    const dialog = await screen.findByRole('dialog', { name: 'My filaments' });
    expect(within(dialog).queryByText('Verde PLA')).toBeNull();
    expect(within(dialog).getByText('Sem perfil').closest('button')).toBeEnabled();
    fireEvent.click(within(dialog).getByText('Rosa'));
    await waitFor(() => expect(within(screen.getByTestId('inventory-row-2')).getByText('Rosa')).toBeInTheDocument());

    const submit = screen.getByRole('button', { name: 'Slice' });
    await waitFor(() => expect(submit).toBeEnabled());
    fireEvent.click(submit);
    await waitFor(() => expect(slice).toHaveBeenCalled());
    const body = slice.mock.calls[0][1] as { filament_presets: PresetRef[]; filament_colours: string[] };
    expect(body.filament_presets).toHaveLength(6);
    expect(body.filament_presets[0]).toEqual(std('Bambu PLA Lite @BBL A1'));
    expect(body.filament_presets[2]).toEqual(std('Generic PLA @BBL A1'));
    expect(body.filament_presets[4]).toEqual(std('Bambu PLA Lite @BBL A1'));
    expect(body.filament_presets.every(Boolean)).toBe(true);
    expect(body.filament_colours).toEqual(['#FFFFFF', '#000000', '#DA1884', '#C12E1F', '#FF671F', '#F4EE2A']);

    // The advanced escape shows the upstream preset rows again.
    fireEvent.click(screen.getByText(/Advanced: choose slicer profiles/));
    expect(screen.queryByTestId('inventory-filament-rows')).toBeNull();
    fireEvent.click(screen.getByText('Back to my filaments'));
    expect(screen.getByTestId('inventory-filament-rows')).toBeInTheDocument();
  });
});
