export const TOGGLE_WIDTH = 48;

const MARGINS = new Set([
  'margin', 'marginTop', 'marginBottom', 'marginVertical', 'marginHorizontal',
  'marginLeft', 'marginRight', 'marginStart', 'marginEnd',
]);

export function splitMargins(style) {
  const outer = {};
  const inner = {};
  for (const [key, value] of Object.entries(style || {})) {
    (MARGINS.has(key) ? outer : inner)[key] = value;
  }
  return [outer, inner];
}

export function toggleLabel(visible) {
  return visible ? 'Ocultar senha' : 'Mostrar senha';
}
