export function formatUse(hours) {
  if (hours == null) return '-';
  const totalMin = Math.round(hours * 60);
  const days = Math.floor(totalMin / 1440);
  const h = Math.floor((totalMin % 1440) / 60);
  const min = totalMin % 60;
  if (days > 0) return `${days} d ${h} h`;
  if (h > 0) return min ? `${h} h ${min} min` : `${h} h`;
  return `${min} min`;
}
