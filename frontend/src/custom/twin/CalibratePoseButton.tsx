import { useId, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { ScanSearch } from 'lucide-react';
import { api } from '../../api/client';
import { useAuth } from '../../contexts/AuthContext';
import { useToast } from '../../contexts/ToastContext';
import { useTwinStrings } from './i18n';
import { formatElapsed, freshResult, showCalibrateUi } from './calibratePose';

/**
 * Botão "Calibrar câmera pose": o serviço do host refaz a pose da câmera (A1 faz homing e 12 paradas + varredura de Y,
 * ~10 min) e instala para o a1-vision e para o perfil do prato do Plotter. Exige confirmar que a placa está limpa.
 * Some quando o serviço/impressora não oferece a função (consulta de estado falha).
 */
export function CalibratePoseButton({ printerId, idle }: { printerId: number; idle: boolean }) {
  const s = useTwinStrings();
  const { hasPermission } = useAuth();
  const { showToast } = useToast();
  const queryClient = useQueryClient();
  const hintId = useId();
  const canControl = hasPermission('printers:control');
  const [asking, setAsking] = useState(false);
  const [clear, setClear] = useState(false);
  const [dismissed, setDismissed] = useState<string | null>(null);
  const queryKey = ['twinCalibration', printerId];
  const { data } = useQuery({
    queryKey,
    queryFn: () => api.getTwinCalibration(printerId),
    enabled: canControl,
    retry: false,
    refetchInterval: (q) => (q.state.data?.state === 'running' ? 2000 : 20_000),
  });
  const refresh = () => queryClient.invalidateQueries({ queryKey });
  const start = useMutation({
    mutationFn: () => api.startTwinCalibration(printerId),
    onSuccess: () => { setAsking(false); setClear(false); refresh(); },
    onError: (error: Error) => showToast(error.message || s.calibrateFail, 'error'),
  });
  const cancel = useMutation({
    mutationFn: () => api.cancelTwinCalibration(printerId),
    onSuccess: refresh,
    onError: (error: Error) => showToast(error.message, 'error'),
  });
  if (!canControl || !data) return null;

  const running = data.state === 'running';
  const showResult = freshResult(data, dismissed, Date.now() / 1000);
  if (!showCalibrateUi(data, asking, showResult)) return null;
  const tone = data.state === 'done' ? 'text-emerald-600 dark:text-emerald-400' : data.state === 'error' ? 'text-red-600 dark:text-red-400' : 'text-bambu-gray';
  return (
    <div className="mx-3 mb-2.5 space-y-2">
      {!running && !asking && data.alignment?.state === 'moved' && (
        <p className="text-xs text-amber-700 dark:text-amber-300">{s.calibrateMoved}</p>
      )}
      {!running && !asking && (
        <button
          type="button"
          onClick={() => { setDismissed(data.run); setAsking(true); }}
          disabled={!idle || start.isPending}
          aria-describedby={hintId}
          className="flex min-h-[44px] w-full items-center justify-center gap-2 whitespace-nowrap rounded-lg bg-indigo-100 px-3 text-sm font-semibold text-indigo-700 hover:bg-indigo-200 disabled:opacity-50 dark:bg-indigo-500/15 dark:text-indigo-300 dark:hover:bg-indigo-500/30"
        >
          <ScanSearch className="h-4 w-4" aria-hidden="true" />
          {s.calibrate}
        </button>
      )}
      {asking && !running && (
        <div role="alertdialog" aria-label={s.calibrate} className="space-y-2 rounded-lg border border-amber-500/40 bg-amber-500/10 p-3 text-xs text-bambu-gray">
          <p className="text-sm text-amber-700 dark:text-amber-300">{s.calibrateWarn}</p>
          <label className="flex min-h-[44px] items-center gap-2 text-sm font-medium text-white">
            <input type="checkbox" checked={clear} onChange={(e) => setClear(e.target.checked)} className="h-5 w-5" />
            {s.calibrateClear}
          </label>
          <div className="flex gap-2">
            <button
              type="button"
              onClick={() => start.mutate()}
              disabled={!clear || start.isPending || !idle}
              className="min-h-[44px] flex-1 rounded-lg bg-indigo-600 px-3 text-sm font-semibold text-white hover:bg-indigo-500 disabled:opacity-50"
            >
              {s.calibrateStart}
            </button>
            <button
              type="button"
              onClick={() => { setAsking(false); setClear(false); }}
              className="min-h-[44px] flex-1 rounded-lg bg-bambu-dark px-3 text-sm font-medium text-bambu-gray hover:text-white"
            >
              {s.calibrateCancel}
            </button>
          </div>
        </div>
      )}
      {running && (
        <div className="space-y-1.5 rounded-lg bg-bambu-dark p-3 text-xs text-bambu-gray">
          <div className="flex items-center justify-between gap-2">
            <span className="font-semibold text-indigo-600 dark:text-indigo-300">{s.calibrating} {data.step_label ?? ''}</span>
            <span>{formatElapsed(data.elapsed_s)} {s.calibrateElapsed}</span>
          </div>
          <div
            role="progressbar"
            aria-label={s.calibrate}
            aria-valuemin={0}
            aria-valuemax={100}
            aria-valuenow={data.pct}
            className="h-2 overflow-hidden rounded-full bg-bambu-dark-tertiary"
          >
            <div className="h-full bg-indigo-500 transition-[width]" style={{ width: `${data.pct}%` }} />
          </div>
          <button
            type="button"
            onClick={() => cancel.mutate()}
            disabled={cancel.isPending}
            className="min-h-[44px] w-full rounded-lg bg-bambu-dark-tertiary px-3 text-sm font-medium text-bambu-gray hover:text-white disabled:opacity-50"
          >
            {s.calibrateStop}
          </button>
        </div>
      )}
      {showResult && !running && !asking && (
        <div role="status" className={`flex items-start justify-between gap-2 rounded-lg bg-bambu-dark p-2 text-xs ${tone}`}>
          <span>{data.error ? `${data.message} ${data.error}` : data.message}</span>
          <button type="button" onClick={() => setDismissed(data.run)} className="min-h-[32px] shrink-0 px-2 text-bambu-gray hover:text-white">{s.calibrateDismiss}</button>
        </div>
      )}
      <span id={hintId} className="block text-xs text-bambu-gray">{s.calibrateHint}</span>
    </div>
  );
}
