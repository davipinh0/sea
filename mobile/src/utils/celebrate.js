export const CELEBRATIONS = {
  receber: { icon: '📥', title: 'Recebido!', accent: 'accentRed', from: { x: 0, y: -60 } },
  armazenar: { icon: '📦', title: 'Armazenado!', accent: 'copper', from: { x: -70, y: 0 } },
  aprovada: { icon: '👍', title: 'Retirada aprovada!', accent: 'success', from: { x: 0, y: 40 } },
  aceita: { icon: '🧰', title: 'Retirada aceita!', accent: 'copper', from: { x: 0, y: 40 } },
  pronta: { icon: '🤝', title: 'Pronta para retirar!', accent: 'success', from: { x: 0, y: 40 } },
};

export function withdrawalCelebration(action, body) {
  if (action === 'avaliar') return body?.approve === true ? 'aprovada' : null;
  if (action === 'separar') return 'aceita';
  if (action === 'pronta') return 'pronta';
  return null;
}

let sequence = 0;

export function celebration(kind, detail) {
  const spec = CELEBRATIONS[kind];
  if (!spec) return null;
  sequence += 1;
  return { ...spec, kind, detail: detail || '', id: sequence };
}

export const TIMING = { enter: 420, check: 300, hold: 1100, exit: 260 };

export function totalDuration(reduceMotion) {
  return reduceMotion ? TIMING.hold + 400 : TIMING.enter + TIMING.check + TIMING.hold + TIMING.exit;
}
