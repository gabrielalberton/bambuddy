import type { TwinCalibration } from '../../api/client';

const FRESH_RESULT_S = 900;

export function formatElapsed(seconds: number | null | undefined): string {
  const s = Math.max(0, Math.round(seconds ?? 0));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`;
}

/** Resultado recente que o usuário ainda não fechou (o serviço guarda o último até a próxima corrida). */
export function freshResult(c: TwinCalibration | undefined, dismissed: string | null, nowS: number): boolean {
  return !!c && c.state !== 'idle' && c.state !== 'running' && c.run !== dismissed
    && c.finished_at != null && nowS - c.finished_at < FRESH_RESULT_S;
}

/** O botão só aparece quando a câmera foi detectada como mexida — ou enquanto há calibração, confirmação ou resultado recente a mostrar. */
export function showCalibrateUi(c: TwinCalibration | undefined, asking: boolean, resultFresh: boolean): boolean {
  if (!c) return false;
  return asking || resultFresh || c.state === 'running' || c.alignment?.state === 'moved';
}
