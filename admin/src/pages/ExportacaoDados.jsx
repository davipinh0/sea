import { useEffect, useMemo, useState } from 'react';
import { api } from '../api.js';
import { useWarehouse } from '../warehouse.jsx';
import PageHeader from '../components/PageHeader.jsx';
import { releaseOnPhone } from '../utils/phoneRelease.js';
import { isAreaWarehouse, readError } from '../utils/sea.js';
import { fileNameFrom } from '../utils/exportacao.js';

const STEP_UP = 'exportacao';

function isoDay(d) {
  const pad = (n) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
}

function download(blob, name) {
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = url;
  link.download = name;
  document.body.appendChild(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

const idOf = (w) => w.warehouse_id || w.id;
const nameOf = (w) => w.warehouse_name || w.name;

export default function ExportacaoDados() {
  const { warehouses, warehouseId } = useWarehouse();
  const [reports, setReports] = useState(null);
  const [error, setError] = useState(null);
  const [selected, setSelected] = useState('');
  const [location, setLocation] = useState('');
  const [de, setDe] = useState(() => { const d = new Date(); d.setDate(1); return isoDay(d); });
  const [ate, setAte] = useState(() => isoDay(new Date()));
  const [busy, setBusy] = useState(false);
  const [waiting, setWaiting] = useState(null);
  const [message, setMessage] = useState(null);

  useEffect(() => {
    let cancelled = false;
    api.get('/sea/exportacao').then(async (res) => {
      if (cancelled) return;
      if (!res?.ok) { setError(await readError(res, 'Não foi possível carregar os relatórios.')); return; }
      const json = await res.json();
      if (!cancelled) setReports(Array.isArray(json?.relatorios) ? json.relatorios : []);
    });
    return () => { cancelled = true; };
  }, []);

  const report = reports?.find((r) => r.key === selected) || null;
  const groups = useMemo(() => {
    const out = [];
    for (const r of reports || []) {
      let g = out.find((x) => x.key === r.group);
      if (!g) { g = { key: r.group, label: r.group_label, items: [] }; out.push(g); }
      g.items.push(r);
    }
    return out;
  }, [reports]);
  const locations = useMemo(() => {
    if (!report || report.scope === 'geral') return [];
    const wantArea = report.scope === 'area';
    return (warehouses || []).filter((w) => isAreaWarehouse(w) === wantArea);
  }, [report, warehouses]);

  function choose(key) {
    setSelected(key);
    setMessage(null);
    const next = reports.find((r) => r.key === key);
    if (!next || next.scope === 'geral') { setLocation(''); return; }
    const wantArea = next.scope === 'area';
    const options = (warehouses || []).filter((w) => isAreaWarehouse(w) === wantArea);
    const current = options.find((w) => idOf(w) === warehouseId);
    setLocation(String(idOf(current || options[0] || {}) || ''));
  }

  async function exportNow() {
    setMessage(null);
    if (!report) return;
    if (report.scope !== 'geral' && !location) { setMessage({ error: true, text: 'Escolha o local.' }); return; }
    if (report.period && de && ate && de > ate) { setMessage({ error: true, text: 'A data inicial é depois da final.' }); return; }
    const body = { relatorio: report.key };
    if (report.scope !== 'geral') body.warehouse_id = Number(location);
    if (report.period) { body.de = de || null; body.ate = ate || null; }
    setBusy(true);
    try {
      let res = await api.post('/sea/exportacao', body);
      if (res?.status === 403) {
        const info = await res.clone().json().catch(() => ({}));
        if (info.step_up_required) {
          await releaseOnPhone(STEP_UP, { onWaiting: (left) => setWaiting(left ?? 0) });
          setWaiting(null);
          res = await api.post('/sea/exportacao', body);
        }
      }
      if (!res) return;
      if (!res.ok) { setMessage({ error: true, text: await readError(res, 'Não foi possível exportar.') }); return; }
      const name = fileNameFrom(res.headers?.get?.('Content-Disposition'), `SEA-${report.key}.xlsx`);
      download(await res.blob(), name);
      const lines = Number(res.headers?.get?.('X-SEA-Linhas') ?? NaN);
      setMessage({ text: `Planilha ${name} baixada${Number.isFinite(lines) ? ` com ${lines} linha(s)` : ''}.` });
    } catch (err) {
      setMessage({ error: true, text: err.message });
    } finally {
      setBusy(false);
      setWaiting(null);
    }
  }

  return (
    <div>
      <PageHeader title="Exportação de dados" />
      <p className="settings-note">Baixe uma planilha do Excel com todas as linhas do relatório. Cada exportação é liberada no app SEA do seu celular e fica registrada no log de auditoria.</p>
      {error && <div className="form-error" role="alert">{error}</div>}
      {!reports && !error && <p className="settings-note">Carregando…</p>}
      {reports && reports.length === 0 && <p className="settings-note">Nenhum relatório disponível para as suas permissões.</p>}
      {reports && reports.length > 0 && (
        <div className="export-layout">
          <div className="card">
            {groups.map((g) => (
              <fieldset key={g.key} className="export-group">
                <legend className="detail-label">{g.label}</legend>
                {g.items.map((r) => (
                  <label key={r.key} className="export-option">
                    <input type="radio" name="relatorio" value={r.key} checked={selected === r.key} onChange={() => choose(r.key)} />
                    {r.label}
                  </label>
                ))}
              </fieldset>
            ))}
          </div>
          <div className="card">
            {!report ? <p className="settings-note">Escolha um relatório.</p> : (
              <>
                <div className="card-title">{report.label}</div>
                {report.scope !== 'geral' && (
                  <div className="form-group">
                    <label htmlFor="exp-local">Local</label>
                    <select id="exp-local" className="form-select" value={location} onChange={(e) => setLocation(e.target.value)}>
                      {locations.length === 0 && <option value="">Nenhum local disponível</option>}
                      {locations.map((w) => <option key={idOf(w)} value={idOf(w)}>{nameOf(w)}</option>)}
                    </select>
                  </div>
                )}
                {report.period && (
                  <div className="form-row">
                    <div className="form-group">
                      <label htmlFor="exp-de">De</label>
                      <input id="exp-de" type="date" className="form-input" value={de} onChange={(e) => setDe(e.target.value)} />
                    </div>
                    <div className="form-group">
                      <label htmlFor="exp-ate">Até</label>
                      <input id="exp-ate" type="date" className="form-input" value={ate} onChange={(e) => setAte(e.target.value)} />
                    </div>
                  </div>
                )}
                {!report.period && <p className="settings-note">Situação de agora, sem período.</p>}
                <button type="button" className="btn btn-primary" disabled={busy} onClick={exportNow}>
                  {waiting != null ? 'Aguardando o celular…' : busy ? 'Gerando…' : 'Exportar planilha (.xlsx)'}
                </button>
              </>
            )}
            {message && <div className={message.error ? 'form-error' : 'tag tag-success'} role={message.error ? 'alert' : 'status'} style={{ display: 'block', padding: 10, marginTop: 12 }}>{message.text}</div>}
          </div>
        </div>
      )}
    </div>
  );
}
