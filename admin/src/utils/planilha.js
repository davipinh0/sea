export function decodeFile(buffer) {
  try {
    return new TextDecoder('utf-8', { fatal: true }).decode(buffer);
  } catch {
    return new TextDecoder('windows-1252').decode(buffer);
  }
}

function firstLine(text) {
  const end = text.search(/\r?\n/);
  return end === -1 ? text : text.slice(0, end);
}

const BLANKS = new Set(['', '-']);
const informed = (cell) => !BLANKS.has(String(cell).trim());

export function parseCsv(input) {
  const text = input.replace(/^\uFEFF/, '');
  const head = firstLine(text);
  const delimiter = (head.match(/;/g) || []).length > (head.match(/,/g) || []).length ? ';' : ',';
  const rows = [];
  let row = [];
  let field = '';
  let quoted = false;
  let line = 0;
  const keep = (cells) => {
    line += 1;
    if (cells.some(informed)) {
      cells.line = line;
      rows.push(cells);
    }
  };
  for (let i = 0; i < text.length; i += 1) {
    const ch = text[i];
    if (quoted) {
      if (ch === '"') {
        if (text[i + 1] === '"') { field += '"'; i += 1; } else { quoted = false; }
      } else {
        field += ch;
      }
    } else if (ch === '"') {
      quoted = true;
    } else if (ch === delimiter) {
      row.push(field);
      field = '';
    } else if (ch === '\n' || ch === '\r') {
      if (ch === '\r' && text[i + 1] === '\n') i += 1;
      row.push(field);
      keep(row);
      row = [];
      field = '';
    } else {
      field += ch;
    }
  }
  if (field !== '' || row.length > 0) {
    row.push(field);
    keep(row);
  }
  return rows;
}

const filled = (cells) => cells.filter(informed).length;

export function toRecords(rows) {
  const headerAt = rows.findIndex((r) => filled(r) >= 2);
  if (headerAt === -1) return [];
  const headers = rows[headerAt].map((h) => String(h).trim());
  return rows.slice(headerAt + 1)
    .filter((r) => filled(r) > 0)
    .map((r) => ({
      ...Object.fromEntries(headers.map((h, i) => [h, String(r[i] ?? '').trim()]).filter(([h]) => h !== '')),
      ...(r.line && { _linha: r.line }),
    }));
}

export function columnKey(name) {
  return String(name).normalize('NFKD').replace(/[\u0300-\u036f]/g, '').toLowerCase()
    .replace(/[^a-z0-9]+/g, ' ').trim();
}

export function withOccurrence(records, keyColumns = null) {
  const seen = new Map();
  return records.map((r) => {
    const byKey = Object.fromEntries(Object.entries(r).filter(([k]) => !k.startsWith('_'))
      .map(([k, v]) => [columnKey(k), String(v).trim()]));
    const values = keyColumns
      ? keyColumns.map((names) => byKey[names.find((n) => n in byKey)] ?? '')
      : Object.keys(byKey).sort().map((k) => [k, byKey[k]]);
    const key = JSON.stringify(values);
    const n = (seen.get(key) || 0) + 1;
    seen.set(key, n);
    return { ...r, _ocorrencia: n };
  });
}

export function chunks(list, size) {
  const out = [];
  for (let i = 0; i < list.length; i += size) out.push(list.slice(i, i + size));
  return out;
}

export async function readSheet(file) {
  const text = decodeFile(await file.arrayBuffer());
  if (/\.json$/i.test(file.name)) return JSON.parse(text);
  return toRecords(parseCsv(text));
}
