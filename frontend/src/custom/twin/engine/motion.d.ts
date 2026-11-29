type Position = { x: number; y: number; z: number };
type MotionMessage = {
  conn?: { mqtt?: boolean };
  age?: number | null;
  s?: { home_flag?: number; gcode_state?: string; stg_cur?: number };
};
type Status = { idle: boolean; homed: boolean; trackingPrint: boolean };

export function twinMotionStatus(msg: MotionMessage | null, elapsed: number): Status;
export function createManualMotion(): {
  readonly target: Position | null;
  readonly referenced: boolean;
  reset(): void;
  anchor(position: Position): void;
  observe(status: Status): void;
  jog(delta: Position): (() => void) | undefined;
};
