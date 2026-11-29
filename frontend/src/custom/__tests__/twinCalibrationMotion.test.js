import { expect, it } from 'vitest';
import { TwinMotion } from '../twin/engine/motion.js';

it('acompanha a calibração sem reaproveitar a pose final ou a peça da última impressão', () => {
  const motion = new TwinMotion();
  const program = {
    total: 8, m73: [], layers: [], swaps: [], layerStart: [], line: [90],
    holdAt: () => null,
    posAt(_time, target) {
      Object.assign(target, { x: -48, y: 180, z: 198, rec: 0, kind: 0 });
    },
  };
  const base = { ts: 100, age: 0, conn: { mqtt: true }, s: { gcode_state: 'FINISH' }, job: { status: 'ready' } };
  motion.observe(base, 10);
  motion.setProgram('last-print', program, 10);
  expect(motion.step(10, 0.3).showObj).toBe(true);

  const calibration = {
    run: 'current-run', step: 'collect',
    move: {
      at: 100, start: { x: 128, z: 20 },
      legs: [{ axis: 'x', to: 256, seconds: 0.5 }, { axis: 'z', to: 110, seconds: 1 }],
    },
  };
  motion.observe({ ...base, ts: 100.25, calibration }, 10.25);
  let frame = motion.step(10.25, 1);
  expect(frame.showObj).toBe(false);
  expect(frame.sample).toMatchObject({ state: 'CALIBRATION', known: false, line: null, job: null });
  expect(frame.sample.x).toBeCloseTo(192);
  expect(frame.sample.z).toBeCloseTo(20);
  frame = motion.step(11, 1);
  expect(frame.sample.x).toBeCloseTo(256);
  expect(frame.sample.z).toBeCloseTo(65);

  const vision = { at: 101, x: 252, z: 71 };
  motion.observe({ ...base, ts: 101, vision, calibration }, 11);
  frame = motion.step(11, 1);
  expect(frame.sample.camera_axes).toBe(5);
  expect(frame.sample.x).toBeCloseTo(252);
  expect(frame.sample.z).toBeCloseTo(71);
});
