export function pickNew(list, last) {
  const items = Array.isArray(list) ? list : [];
  const top = items.reduce((max, n) => Math.max(max, Number(n?.notification_id) || 0), 0);
  if (last === null || last === undefined) {
    return { last: top, fresh: [] };
  }
  const fresh = items.filter((n) => Number(n?.notification_id) > last);
  return { last: Math.max(last, top), fresh };
}
