import { isTwinEnabled, isTwinModel } from './twinFlags';
export { createManualMotion, twinMotionStatus } from './engine/motion';

type Position = { x: number; y: number; z: number };

type Jog = (delta: Position) => (() => void) | undefined;
type Listener = { jog: Jog; reset: () => void; anchor: (position: Position) => void };

const listeners = new Map<number, Set<Listener>>();

export function listenToTwinMotion(printerId: number, listener: Listener) {
  const group = listeners.get(printerId) ?? new Set<Listener>();
  group.add(listener);
  listeners.set(printerId, group);
  return () => {
    group.delete(listener);
    if (!group.size) listeners.delete(printerId);
  };
}

export async function previewTwinJog<T>(printerId: number, delta: Position, send: () => Promise<T>) {
  const undo = Array.from(listeners.get(printerId) ?? [], (listener) => listener.jog(delta));
  try {
    return await send();
  } catch (error) {
    undo.forEach((rollback) => rollback?.());
    throw error;
  }
}

export function resetTwinMotion(printerId: number) {
  listeners.get(printerId)?.forEach((listener) => listener.reset());
}

export function anchorTwinMotion(printerId: number, position: Position) {
  listeners.get(printerId)?.forEach((listener) => listener.anchor(position));
}

export function hasTwinMovementControls(model: string | null | undefined) {
  return isTwinEnabled() && isTwinModel(model);
}
