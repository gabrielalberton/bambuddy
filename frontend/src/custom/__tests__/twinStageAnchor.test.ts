import { describe, expect, it } from 'vitest';
import { Tracker } from '../twin/engine/sync.js';

// Programa mínimo: só o que o Tracker lê para a rotina de início (claims por estágio, sem M73/camadas/esperas).
const program = (claims: Array<[number, number]>) => ({
  m73: [], layers: [], holds: [], swaps: [], total: 500,
  claims: claims.map(([n, t]) => ({ line: 0, t, n })),
  holdAt: () => null, lineToT: () => 0, posAt: () => undefined,
});

const feed = (tr: Tracker, stg: number, now: number) =>
  tr.feed({ gcode_state: 'RUNNING', stg_cur: stg, spd_mag: 100 }, now, 0);

describe('Twin: reancoragem por estágio da A1', () => {
  it('ao mudar stg_cur, puxa o relógio para o claim do estágio (simulado e real têm durações diferentes)', () => {
    const tr = new Tracker(program([[2, 0.5], [13, 4], [24, 60], [4, 61], [8, 165], [3, 250]]) as never);
    tr.locked = true; tr.mode = 'running'; tr.scale = 1; tr.T = 20; tr.tLast = 0;
    feed(tr, 13, 1);                       // primeira leitura só registra o estágio
    feed(tr, 24, 40);                      // homing real acabou antes do simulado (T≈20 contra claim 60)
    expect(tr.T + tr.corr).toBeGreaterThan(55);
    expect(tr.diag.stage).toBe(1);
    feed(tr, 8, 120);                      // etapa 8 ainda mais adiante
    expect(tr.diag.stage).toBe(2);
    expect(tr.T + tr.corr).toBeGreaterThan(160);
  });

  it('não ancora no mesmo estágio nem em estágio desconhecido', () => {
    const tr = new Tracker(program([[13, 4], [24, 60]]) as never);
    tr.locked = true; tr.mode = 'running'; tr.scale = 1; tr.T = 10; tr.tLast = 0;
    feed(tr, 13, 1); feed(tr, 13, 2); feed(tr, 77, 3);
    expect(tr.diag.stage ?? 0).toBe(0);
  });

  it('prioriza a camada sobre o progresso estimado e congela durante a pausa', () => {
    const p = {
      ...program([]),
      layers: [{ n: 1, t: 100 }, { n: 2, t: 130 }, { n: 3, t: 160 }],
      m73: [{ p: 1, r: 10, t: 100 }, { p: 2, r: 9, t: 118 }],
    };
    const tr = new Tracker(p as never, { lat: 0 });
    const state = { gcode_state: 'RUNNING', stg_cur: 0, layer_num: 1, mc_percent: 1, mc_remaining_time: 10 };
    tr.feed(state, 0);
    tr.feed({ ...state, layer_num: 2, mc_percent: 2, mc_remaining_time: 9 }, 30);
    expect(tr.T + tr.corr).toBeCloseTo(130);
    expect(tr.diag.layers).toBe(1);
    tr.feed({ ...state, gcode_state: 'PAUSE', layer_num: 2 }, 31);
    const paused = tr.T;
    expect(tr.update(33)).toBe(paused);
    expect(tr.corr).toBe(0);
  });

  it('aguarda o reaquecimento após pausa entre o homing de X e o de Z', () => {
    const p = {
      ...program([[13, 10]]),
      meta: { initial_xyz: { z: 130 } },
      homes: [{ stage: 13, t0: 10, t1: 12, mask: 1 }, { stage: 13, t0: 20, t1: 45, mask: 4 }],
    };
    const tr = new Tracker(p as never, { lat: 0 });
    const state = { gcode_state: 'RUNNING', stg_cur: 13, layer_num: 0, home_flag: 0, mc_print_sub_stage: 1 };
    tr.feed(state, 0);
    expect(tr.diag.homingStart).toBe(1);
    tr.feed({ ...state, gcode_state: 'PAUSE', mc_print_sub_stage: 0, home_flag: 3 }, 3);
    expect(tr.T).toBe(12);
    tr.feed({ ...state, mc_print_sub_stage: 2, home_flag: 3 }, 30);
    for (let now = 30.1; now < 43; now += 0.1) tr.update(now);
    expect(tr.T).toBe(12);
    tr.feed({ ...state, home_flag: 3 }, 44);
    expect(tr.T + tr.corr).toBeCloseTo(20);
    expect(tr.diag.homingStart).toBe(2);
    tr.feed({ ...state, mc_print_sub_stage: 0, home_flag: 7 }, 69);
    expect(tr.T + tr.corr).toBeCloseTo(45);
  });

  it('aguarda a referência de Z antes de percorrer a grade de nivelamento', () => {
    const p = { ...program([[14, 0], [1, 10]]), levelings: [{ line: 5, t0: 10, reference: 20 }] };
    const tr = new Tracker(p as never, { lat: 0, calib0: 0.8 });
    const state = { gcode_state: 'RUNNING', stg_cur: 14, layer_num: 0, home_flag: 7, mc_print_sub_stage: 0 };
    tr.feed(state, 0);
    for (let now = 0.1; now < 20; now += 0.1) tr.update(now);
    expect(tr.T).toBe(10);

    const preparing = { ...state, stg_cur: 1, home_flag: 3, mc_print_sub_stage: 1 };
    tr.feed(preparing, 20);
    for (let now = 20.1; now < 45; now += 0.1) tr.update(now);
    expect(tr.T).toBe(20);
    expect(tr.waiting).toBe(true);

    tr.feed({ ...preparing, home_flag: 7 }, 45, 0.4);
    expect(tr.T + tr.corr).toBeCloseTo(20.4);
    tr.feed({ ...preparing, home_flag: 7 }, 45.2);
    expect(tr.diag.leveling).toBe(1);
    expect(tr.vel()).toBeCloseTo(1);
    expect(tr.update(45.3)).toBeGreaterThan(20);
    tr.feed({ ...preparing, home_flag: 7, mc_print_sub_stage: 2 }, 46);
    expect(tr.vel()).toBeCloseTo(0.8);
  });

  it('permite abrir o twin quando o Z já foi referenciado', () => {
    const p = { ...program([[1, 10]]), levelings: [{ line: 5, t0: 10, reference: 20 }] };
    const tr = new Tracker(p as never, { lat: 0 });
    const state = { gcode_state: 'RUNNING', stg_cur: 1, layer_num: 0, home_flag: 7, mc_print_sub_stage: 1 };
    tr.feed(state, 0);
    for (let now = 0.1; now < 25; now += 0.1) tr.update(now);
    expect(tr.T).toBeGreaterThan(20);
    expect(tr.waiting).toBe(false);
    expect(tr.diag.leveling ?? 0).toBe(0);
  });

  it('mantém o cabeçote na posição de retirada do filamento até o desligamento do bico', () => {
    const p = {
      ...program([[255, 10]]),
      swaps: [{ c: 'M621', n: 255, t: 16 }],
    };
    const tr = new Tracker(p as never, { lat: 0 });
    const unloading = { gcode_state: 'RUNNING', stg_cur: 255, mc_print_sub_stage: 4, nozzle_target_temper: 220 };
    tr.feed(unloading, 0);
    for (let now = 0.1; now < 15; now += 0.1) tr.update(now);
    expect(tr.T).toBe(16);
    expect(tr.waiting).toBe(true);

    tr.feed({ ...unloading, mc_print_sub_stage: 0, nozzle_target_temper: 0 }, 15, 0.7);
    expect(tr.T + tr.corr).toBeCloseTo(16.7);
    expect(tr.update(15.1)).toBeGreaterThan(16);
    expect(tr.waiting).toBe(false);
  });
});
