import { useTranslation } from 'react-i18next';

// Textos do twin (pt-BR + en), locais para não tocar nos arquivos de tradução do upstream.
const STRINGS = {
  pt: { homing: 'Homing (XYZ)', referencing: 'Posicionando…', referenceHint: 'Use com a mesa livre.', movedByHand: 'Movi à mão', unknownPosition: 'Posição desconhecida', manualEstimate: 'Posição estimada', camera: 'Câmera', twin: '3D', group: 'Visualização: câmera ou gêmeo 3D', twinLabel: 'Gêmeo digital 3D da impressora', unavailable: '3D indisponível neste navegador (WebGL).', calibrate: 'Calibrar câmera pose', calibrating: 'Calibrando…', calibrateHint: 'Refaz a pose da câmera (use após mexer na câmera). Serve ao twin e à detecção do prato.', calibrateWarn: 'A A1 vai fazer homing (o bico toca a placa) e se mover por cerca de 10 minutos: tire tudo de cima da mesa. Nada é instalado se os números não passarem.', calibrateClear: 'A placa está limpa', calibrateStart: 'Iniciar', calibrateCancel: 'Cancelar', calibrateStop: 'Parar', calibrateDismiss: 'Fechar', calibrateElapsed: 'decorrido', calibrateFail: 'Não foi possível iniciar a calibração.' },
  en: { homing: 'Home all axes', referencing: 'Moving to reference…', referenceHint: 'Use with a clear build plate.', movedByHand: 'Moved by hand', unknownPosition: 'Unknown position', manualEstimate: 'Estimated position', camera: 'Camera', twin: '3D', group: 'View: camera or 3D twin', twinLabel: '3D digital twin of the printer', unavailable: '3D unavailable in this browser (WebGL).', calibrate: 'Calibrate camera pose', calibrating: 'Calibrating…', calibrateHint: 'Redoes the camera pose (use after the camera moved). Serves the twin and the plate detection.', calibrateWarn: 'The A1 will home (the nozzle touches the plate) and move for about 10 minutes: clear everything off the bed. Nothing is installed unless the numbers pass.', calibrateClear: 'The build plate is clear', calibrateStart: 'Start', calibrateCancel: 'Cancel', calibrateStop: 'Stop', calibrateDismiss: 'Close', calibrateElapsed: 'elapsed', calibrateFail: 'Could not start the calibration.' },
} as const;

export function useTwinStrings() {
  const { i18n } = useTranslation();
  return (i18n?.language || 'en').toLowerCase().startsWith('pt') ? STRINGS.pt : STRINGS.en;
}
