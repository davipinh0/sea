import { useAuth } from '../auth.jsx';
import { canExportCsv } from '../utils/permissions.js';

function sanitizeCsvValue(val) {
  if (typeof val !== 'string') return val ?? '';
  const escaped = `"${val.replace(/"/g, '""')}"`;
  if (/^[=+\-@\t\r]/.test(val)) return `"'${val.replace(/"/g, '""')}"`;
  return escaped;
}

function computeCellValue(col, row) {
  if (col.csvValue) return col.csvValue(row);
  if (col.render) {
    const rendered = col.render(row);
    if (rendered === null || rendered === undefined) return row[col.key];
    if (typeof rendered !== 'object') return rendered;
  }
  return row[col.key];
}

function hasTextSelection() {
  if (typeof window === 'undefined' || !window.getSelection) return false;
  const sel = window.getSelection();
  return !!sel && !sel.isCollapsed && String(sel).trim().length > 0;
}

function resolveRowKey(rowKey, row) {
  if (typeof rowKey === 'function') return rowKey(row);
  if (typeof rowKey === 'string') {
    const value = row?.[rowKey];
    if (value !== undefined && value !== null) return value;
  }
  return undefined;
}

function warnOnBadKeys(resolved, rowKey, columns) {
  if (!import.meta.env?.DEV) return;
  const where = columns?.map((c) => c.label).filter(Boolean).join(', ');
  if (rowKey === undefined) {
    console.warn(`DataTable: no rowKey given, falling back to array index. Columns: ${where}`);
    return;
  }
  if (resolved.some((k) => k === undefined)) {
    const named = typeof rowKey === 'string' ? `"${rowKey}"` : 'function';
    console.warn(`DataTable: rowKey ${named} did not resolve on every row. Columns: ${where}`);
  }
  const present = resolved.filter((k) => k !== undefined);
  if (new Set(present).size !== present.length) {
    console.warn(`DataTable: rowKey produced duplicate keys. Columns: ${where}`);
  }
}

export default function DataTable({
  columns,
  data,
  rowKey,
  pagination,
  onPageChange,
  onRowClick,
  clickColumn,
  emptyMessage = 'Nenhum registro encontrado',
  sortKey,
  sortDir,
  onSort,
}) {
  const canExport = canExportCsv(useAuth()?.user);

  function exportCSV() {
    if (!data || data.length === 0) return;
    const headers = columns.map((c) => c.label);
    const rows = data.map((row) =>
      columns.map((c) => sanitizeCsvValue(computeCellValue(c, row)))
    );
    const csv = [headers.join(','), ...rows.map((r) => r.join(','))].join('\n');
    const blob = new Blob([csv], { type: 'text/csv' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `${new Date().toISOString().slice(0, 10)}InvExport.csv`;
    a.click();
    URL.revokeObjectURL(url);
  }

  const resolvedKeys = (data || []).map((row) => resolveRowKey(rowKey, row));
  if (data && data.length > 0) warnOnBadKeys(resolvedKeys, rowKey, columns);

  return (
    <div className="data-table-wrapper">
      <table className="data-table">
        <thead>
          <tr>
            {columns.map((col) => {
              const isSortable = col.sortable && onSort;
              const isActive = sortKey === col.key;
              return (
                <th
                  key={col.key || col.label}
                  style={isSortable ? { cursor: 'pointer', userSelect: 'none' } : undefined}
                  onClick={isSortable ? () => onSort(col.key) : undefined}
                >
                  {col.label}
                  {isActive && (
                    <span style={{ marginLeft: 4, fontSize: 10 }}>
                      {sortDir === 'asc' ? '\u25B2' : '\u25BC'}
                    </span>
                  )}
                </th>
              );
            })}
          </tr>
        </thead>
        <tbody>
          {(!data || data.length === 0) ? (
            <tr>
              <td colSpan={columns.length} className="table-empty">
                {emptyMessage}
              </td>
            </tr>
          ) : (
            data.map((row, i) => {

              const cellIsTarget = (col) =>
                clickColumn && (col.key || col.label) === clickColumn;
              const activate = () => {
                if (hasTextSelection()) return;
                onRowClick?.(row);
              };
              return (
                <tr
                  key={resolvedKeys[i] ?? i}
                  className={onRowClick && !clickColumn ? 'clickable' : ''}
                  onClick={onRowClick && !clickColumn ? activate : undefined}
                >
                  {columns.map((col) => (
                    <td
                      key={col.key || col.label}
                      className={[
                        col.mono ? 'mono' : '',
                        onRowClick && cellIsTarget(col) ? 'cell-clickable' : '',
                      ].filter(Boolean).join(' ')}
                      onClick={onRowClick && cellIsTarget(col) ? activate : undefined}
                    >
                      {col.render ? col.render(row) : row[col.key]}
                    </td>
                  ))}
                </tr>
              );
            })
          )}
        </tbody>
      </table>
      {pagination && (
        <div className="pagination">
          <span>
            Página {pagination.page} de {pagination.pages} ({pagination.total} no total)
          </span>
          <div className="pagination-buttons">
            {canExport && (
              <button className="btn-sm btn" onClick={exportCSV} style={{ marginRight: 8 }}>
                Exportar CSV
              </button>
            )}
            <button
              className="pagination-btn"
              disabled={pagination.page <= 1}
              onClick={() => onPageChange(pagination.page - 1)}
            >
              Anterior
            </button>
            <button
              className="pagination-btn"
              disabled={pagination.page >= pagination.pages}
              onClick={() => onPageChange(pagination.page + 1)}
            >
              Próxima
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
