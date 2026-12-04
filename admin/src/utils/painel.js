export const BLOCKS = [
  { id: 'numeros', label: 'Números do dia' },
  { id: 'graficos', label: 'Gráficos por dia' },
  { id: 'estoque', label: 'Estoque por situação' },
  { id: 'pendencias', label: 'Pendências e movimentações' },
];
export const DEFAULT_BLOCKS = BLOCKS.map((b) => b.id);

export function normalizeBlocks(saved) {
  if (!Array.isArray(saved)) return DEFAULT_BLOCKS;
  const known = new Set(DEFAULT_BLOCKS);
  return saved.filter((id, i) => known.has(id) && saved.indexOf(id) === i);
}

export function moveBlock(list, id, step) {
  const i = list.indexOf(id);
  const j = i + step;
  if (i < 0 || j < 0 || j >= list.length) return list;
  const next = [...list];
  [next[i], next[j]] = [next[j], next[i]];
  return next;
}

export function shortDay(iso) {
  const [, m, d] = String(iso).split('-');
  return d && m ? `${d}/${m}` : String(iso);
}
