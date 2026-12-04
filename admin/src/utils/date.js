export function formatDateOnly(value) {
  if (!value) return '';
  const datePart = String(value).slice(0, 10);
  const [y, m, d] = datePart.split('-').map(Number);
  if (!y || !m || !d) return '';
  return `${String(m).padStart(2, '0')}/${String(d).padStart(2, '0')}/${y}`;
}
