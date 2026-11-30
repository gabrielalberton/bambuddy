import { Tracker } from './sync.js';
import { VisionMotion } from './vision.js';

const REST = { x: 40, y: 170, z: 90 };
const ACTIVE = new Set(['RUNNING', 'PAUSE', 'PREPARE', 'SLICING']);
const IDLE = new Set(['IDLE', 'FINISH', 'FAILED']);

// Limites da cena da A1, em mm.
function constrainPose({ x, y, z }) {
  return {
    x: Math.min(270, Math.max(-50, x)),
    y: Math.min(264, Math.max(-2, y)),
    z: Math.min(260, Math.max(0, z)),
  };
}

export function twinMotionStatus(msg, elapsed) {
  const fresh = msg?.conn?.mqtt === true && typeof msg.age === 'number' && msg.age + elapsed <= 15;
  const axes = typeof msg?.s?.home_flag === 'number' ? msg.s.home_flag & 7 : null;
  const state = msg?.s?.gcode_state;
  return {
    idle: fresh && IDLE.has(state),
    homed: fresh && axes === 7 && msg.s.stg_cur !== 13,
    trackingPrint: fresh && ACTIVE.has(state),
  };
}

export function createManualMotion() {
  let estimate = null;
  let reference = null;
  function reset() {
    estimate = null;
    reference = null;
  }
  return {
    get target() { return estimate?.target ?? reference; },
    get referenced() { return reference !== null; },
    reset,
    anchor(position) {
      estimate = null;
      reference = { ...position };
    },
    observe(status) {
      if (!status.idle || !status.homed) reset();
    },
    jog(delta) {
      if (!reference) return;
      const current = estimate ?? { target: { ...reference }, moves: 0 };
      estimate = current;
      current.moves++;
      for (const axis of ['x', 'y', 'z']) current.target[axis] += delta[axis];
      return () => {
        // Uma falha depois de uma nova referência pertence à estimativa anterior.
        if (estimate !== current) return;
        for (const axis of ['x', 'y', 'z']) current.target[axis] -= delta[axis];
        if (--current.moves === 0) estimate = null;
      };
    },
  };
}

// A tela e o gravador do servidor usam as mesmas regras de pose e de cor.
export class TwinMotion {
  constructor(lead = 0) {
    this.lead = lead;
    this.pose = { ...REST };
    this.manual = createManualMotion();
    this.vision = new VisionMotion();
    this.msg = null;
    this.lastMessageAt = -Infinity;
    this.connected = false;
    this.position = {};
    this.calibrationOrigin = null;
    this.clearProgram();
  }

  clearProgram() {
    this.job = null;
    this.tracker = null;
    this.program = null;
  }

  setProgram(id, program, now, options) {
    this.job = id;
    this.program = program;
    this.tracker = new Tracker(program, options);
    if (!this.msg?.s?.gcode_state) return;
    const { s, age, since_pr } = this.msg;
    this.tracker.feed(s, now, age || 0, {
      sincePR: since_pr == null ? null : since_pr + now - this.lastMessageAt,
    });
  }

  status(now) {
    const status = twinMotionStatus(this.connected ? this.msg : null, now - this.lastMessageAt);
    this.manual.observe(status);
    return status;
  }

  observe(msg, now) {
    const state = msg.s || {};
    const started = IDLE.has(this.msg?.s?.gcode_state) && ACTIVE.has(state.gcode_state);
    if (started && this.tracker) {
      this.tracker.reset();
      this.vision.reset();
    }
    const move = msg.calibration?.move;
    if (msg.calibration && !ACTIVE.has(state.gcode_state)) {
      this.manual.reset();
    }
    if (move && move.at !== this.msg?.calibration?.move?.at) {
      this.calibrationOrigin = { ...this.pose, ...move.start };
    }
    this.msg = msg;
    this.lastMessageAt = now;
    this.connected = true;
    this.status(now);
    const jobStatus = msg.job?.status ?? 'none';
    if (jobStatus === 'none' || (started && jobStatus !== 'ready')) this.clearProgram();
    this.tracker?.feed(state, now, msg.age || 0, { sincePR: msg.since_pr });
    this.vision.observe(msg, now, this.tracker);
  }

  disconnect() {
    this.connected = false;
    this.vision.reset();
    this.manual.reset();
  }

  step(now, dt) {
    const { homed, trackingPrint } = this.status(now);
    const state = this.msg?.s || {};
    const paused = state.gcode_state === 'PAUSE';
    const stale = now - this.lastMessageAt > 15;
    const calibration = this.connected && !stale && !ACTIVE.has(state.gcode_state) && this.msg?.calibration;
    const program = this.program, tracker = this.tracker, pos = this.position;
    let target = REST, time = tracker?.T ?? 0, programTime = null, kind = 0;
    if (calibration) {
      const move = calibration.move;
      target = this.pose;
      if (move?.legs.length && this.calibrationOrigin) {
        target = { ...this.calibrationOrigin };
        let elapsed = this.msg.ts - move.at + now - this.lastMessageAt;
        for (const { axis, to, seconds } of move.legs) {
          const progress = seconds > 0 ? Math.max(0, Math.min(1, elapsed / seconds)) : 1;
          target[axis] += (to - target[axis]) * progress;
          elapsed -= seconds;
        }
        target = constrainPose(target);
      }
    } else if (tracker && !stale) {
      time = tracker.update(now);
      if (tracker.locked) {
        programTime = Math.min(program.total, Math.max(0, time + this.lead * tracker.scale));
        program.posAt(programTime, pos);
        target = constrainPose(pos);
        kind = pos.kind;
      }
    } else if (tracker) {
      target = this.pose;
    }
    const manualTarget = this.manual.target;
    if (manualTarget) target = constrainPose(manualTarget);
    // A A1 pode estacionar fora da trajetória do job durante uma pausa.
    if (paused) target = this.pose;
    const seen = this.vision.current(now);
    const useCamera = seen && (paused || !trackingPrint || !tracker?.locked || tracker.waiting || !this.vision.locked(now));
    if (useCamera) target = constrainPose({ ...target, ...seen });
    const gain = 1 - Math.exp(-dt / (useCamera || manualTarget || calibration || tracker?.locked ? 0.035 : 0.6));
    for (const axis of ['x', 'y', 'z']) this.pose[axis] += (target[axis] - this.pose[axis]) * gain;

    const cameraKnown = seen && ['x', 'y', 'z'].every(axis => Number.isFinite(seen[axis]));
    const known = Boolean(cameraKnown || this.manual.referenced || (!paused && trackingPrint && homed && tracker?.locked && !stale));
    const cameraAxes = useCamera ? (Number.isFinite(seen.x) ? 1 : 0)
      | (Number.isFinite(seen.y) ? 2 : 0) | (Number.isFinite(seen.z) ? 4 : 0) : 0;
    const printing = programTime !== null && state.gcode_state === 'RUNNING'
      && time >= (program.layerStart[0]?.t ?? 0) - 1 && time < program.total - 2;
    const showObj = !calibration && (programTime !== null || Boolean(tracker && stale))
      && !(this.msg?.plate_wait === false && !['RUNNING', 'PREPARE', 'PAUSE'].includes(state.gcode_state));
    return {
      time, kind, printing, showObj,
      status: cameraKnown ? 'camera' : this.manual.referenced ? 'estimated' : known ? 'print' : 'unknown',
      sample: {
        ...this.pose,
        known,
        camera_axes: cameraAxes,
        state: calibration ? 'CALIBRATION' : state.gcode_state || null,
        stage: Number.isInteger(state.stg_cur) ? state.stg_cur : null,
        job: calibration ? null : this.job,
        line: programTime == null ? null : program.line[pos.rec] ?? null,
        program_time: programTime,
      },
    };
  }
}
