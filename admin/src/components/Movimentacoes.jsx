import { useState } from 'react';
import { usePref } from '../prefs/usePref.js';
import { Link } from 'react-router-dom';
import { api } from '../api.js';
import { actionLabel, formatDateTime, readError } from '../utils/sea.js';

function describe(entry) {
  const d = entry.details || {};
  const parts = [];
  const order = d.ot || d.po_number || d.lot_number;
  if (order) parts.push(/^OT/i.test(order) ? order : `OT ${order}`);
  if (d.sku) parts.push(d.sku);
  if (d.quantity) parts.push(`${d.quantity} un.`);
  if (d.to_bin_code) parts.push(`→ ${d.to_bin_code}`);
  if (d.employee_name) parts.push(`para ${d.employee_name}`);
  if (d.reason) parts.push(`motivo: ${d.reason}`);
  return parts.join(' · ');
}

export default function Movimentacoes({ recent, clearedAt, onChanged, historyLink }) {
  const [hidden, setHidden] = usePref('painel.movimentacoes_ocultas', false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  function toggleHidden() {
    setHidden(!hidden);
  }

  async function changeList(action) {
    setBusy(true);
    const res = await api.post(`/sea/painel/movimentacoes/${action}`, {});
    setBusy(false);
    if (res?.ok) { setError(''); onChanged(); } else setError(await readError(res, 'Não foi possível alterar a lista.'));
  }

  return (
    <>
      <div className="section-title sea-section-actions">
        <span>Últimas movimentações</span>
        <span>
          <button type="button" className="btn btn-sm" onClick={toggleHidden}>{hidden ? 'Mostrar' : 'Ocultar'}</button>
          {!hidden && (
            <button type="button" className="btn btn-sm" disabled={busy || recent.length === 0} onClick={() => changeList('limpar')}>Limpar</button>
          )}
        </span>
      </div>
      {error && <div className="form-error">{error}</div>}
      {!hidden && clearedAt && (
        <p className="settings-note">
          Lista limpa em {formatDateTime(clearedAt)} (só para você; o histórico continua completo).{' '}
          <button type="button" className="btn-link" disabled={busy} onClick={() => changeList('restaurar')}>Mostrar tudo de novo</button>
        </p>
      )}
      {hidden ? null : recent.length === 0 ? <p className="settings-note">Nenhuma movimentação registrada.</p> : (
        <table className="lines-table">
          <thead><tr><th>Data/hora</th><th>Operação</th><th>Detalhe</th><th>Responsável</th></tr></thead>
          <tbody>
            {recent.map((r) => (
              <tr key={r.log_id}>
                <td>{formatDateTime(r.created_at)}</td>
                <td>{actionLabel(r.action_type)}</td>
                <td>{describe(r)}</td>
                <td>{r.user}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {historyLink && <p style={{ marginTop: 8 }}><Link to={historyLink}>Ver histórico completo →</Link></p>}
    </>
  );
}
