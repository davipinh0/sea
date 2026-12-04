import { useEffect, useState } from 'react';
import { api } from '../api.js';
import { useAuth } from '../auth.jsx';
import { useWarehouse } from '../warehouse.jsx';
import PageHeader from '../components/PageHeader.jsx';
import { releaseOnPhone } from '../utils/phoneRelease.js';
import { formatDate, formatDateTime, readError } from '../utils/sea.js';
import { useLiveRefresh } from '../utils/useLiveRefresh.js';
import { formatUse } from '../utils/emprestimo.js';

function inDays(days) {
  const d = new Date();
  d.setDate(d.getDate() + days);
  return d.toISOString().slice(0, 10);
}

function Situacao({ loan }) {
  if (!loan.aberto) return <span className="tag tag-gray">Devolvida</span>;
  if (loan.atrasado) return <span className="tag tag-danger">Atrasada {loan.dias_atraso} d</span>;
  return <span className="tag tag-success">No prazo</span>;
}

export default function Emprestimo() {
  const { user } = useAuth();
  const { warehouseId } = useWarehouse();
  const canLend = user?.role === 'ADMIN' || (user?.allowed_pages || []).includes('area-saida');
  const [tools, setTools] = useState([]);
  const [loans, setLoans] = useState(null);
  const [status, setStatus] = useState('abertos');
  const [matricula, setMatricula] = useState('');
  const [person, setPerson] = useState(null);
  const [code, setCode] = useState('');
  const [quantity, setQuantity] = useState('1');
  const [prazo, setPrazo] = useState(inDays(7));
  const [obs, setObs] = useState('');
  const [message, setMessage] = useState(null);
  const [busy, setBusy] = useState(false);
  const [tick, setTick] = useState(0);
  useLiveRefresh(() => setTick((n) => n + 1));

  useEffect(() => {
    if (!warehouseId) return undefined;
    let cancelled = false;
    api.get(`/sea/area/estoque?warehouse_id=${warehouseId}`).then(async (res) => {
      if (cancelled || !res?.ok) return;
      const json = await res.json();
      if (!cancelled) setTools((json.materials || []).filter((m) => m.tipo_material === 'FERRAMENTA'));
    });
    api.get(`/sea/area/emprestimos?warehouse_id=${warehouseId}&status=${status}`).then(async (res) => {
      if (cancelled || !res?.ok) return;
      const json = await res.json();
      if (!cancelled) setLoans(json);
    });
    return () => { cancelled = true; };
  }, [warehouseId, status, tick]);

  async function findPerson() {
    const clean = matricula.trim();
    setPerson(null);
    if (!clean) return;
    const res = await api.get(`/sea/funcionarios/${encodeURIComponent(clean)}?warehouse_id=${warehouseId}`, { silentPermissionDenied: true });
    if (res?.ok) setPerson(await res.json());
    else setMessage({ error: true, text: res?.status === 404 ? `Matrícula ${clean} não cadastrada.` : await readError(res, 'Não foi possível consultar a matrícula.') });
  }

  function post() {
    return api.post('/sea/area/emprestimos', {
      warehouse_id: warehouseId, matricula: matricula.trim(), prazo, obs: obs.trim() || null,
      itens: [{ material_code: code.split(' — ')[0].trim(), quantity: Number(quantity) }],
    });
  }

  async function lend() {
    setMessage(null);
    if (!person) { setMessage({ error: true, text: 'Informe a matrícula do funcionário.' }); return; }
    if (!code.trim()) { setMessage({ error: true, text: 'Escolha a ferramenta.' }); return; }
    if (!Number.isInteger(Number(quantity)) || Number(quantity) <= 0) { setMessage({ error: true, text: 'Informe a quantidade.' }); return; }
    setBusy(true);
    let res = await post();
    if (res?.status === 403) {
      const body = await res.clone().json().catch(() => ({}));
      if (body.step_up_required) {
        try {
          await releaseOnPhone('saida-area', {});
        } catch (err) {
          setBusy(false); setMessage({ error: true, text: err.message }); return;
        }
        res = await post();
      }
    }
    setBusy(false);
    if (!res) return;
    if (!res.ok) { setMessage({ error: true, text: await readError(res, 'Não foi possível registrar o empréstimo.') }); return; }
    const data = await res.json();
    setMessage({ text: `Emprestado a ${data.funcionario}: ${data.itens.map((i) => `${i.quantidade} ${i.material_code}`).join(', ')}, devolver até ${formatDate(data.prazo)}.` });
    setCode(''); setQuantity('1'); setObs(''); setMatricula(''); setPerson(null); setPrazo(inDays(7));
    setTick((n) => n + 1);
  }

  async function giveBack(loan) {
    setMessage(null);
    const res = await api.post(`/sea/area/emprestimos/${loan.emprestimo_id}/devolver`, { warehouse_id: warehouseId });
    if (!res?.ok) { setMessage({ error: true, text: await readError(res, 'Não foi possível registrar a devolução.') }); return; }
    setMessage({ text: `Devolução de ${loan.quantidade} ${loan.material_code} registrada.` });
    setTick((n) => n + 1);
  }

  const free = (m) => Math.max(0, (m.quantity || 0) - (m.allocated || 0));
  const rows = loans?.emprestimos || [];

  return (
    <div>
      <PageHeader title="Empréstimo de ferramentas" />
      <p className="settings-note">A ferramenta sai do estoque com um prazo e volta para o mesmo endereço na devolução. Insumo e consumível saem pelo Registrar Saída.</p>
      {message && <div className={message.error ? 'form-error' : 'tag tag-success'} role={message.error ? 'alert' : 'status'} style={{ display: 'block', padding: 10, marginBottom: 12 }}>{message.text}</div>}

      {canLend && (
        <div className="card" style={{ marginBottom: 16 }}>
          <div className="card-title">Emprestar</div>
          <div className="form-row" style={{ alignItems: 'flex-end' }}>
            <div className="form-group">
              <label htmlFor="emp-matricula">Matrícula</label>
              <input id="emp-matricula" className="form-input mono" inputMode="numeric" value={matricula}
                onChange={(e) => { setMatricula(e.target.value); setPerson(null); }} onBlur={findPerson}
                onKeyDown={(e) => { if (e.key === 'Enter') { e.preventDefault(); findPerson(); } }} />
            </div>
            <div className="form-group"><span className="detail-label">Funcionário</span><div><strong>{person?.nome || '-'}</strong>{person?.coordenacao ? ` · ${person.coordenacao}` : ''}</div></div>
          </div>
          <div className="form-row" style={{ alignItems: 'flex-end' }}>
            <div className="form-group" style={{ flex: 3 }}>
              <label htmlFor="emp-ferramenta">Ferramenta (código ou descrição)</label>
              <input id="emp-ferramenta" className="form-input" list="emp-ferramentas" value={code} onChange={(e) => setCode(e.target.value)} />
              <datalist id="emp-ferramentas">
                {tools.filter((m) => free(m) > 0).map((m) => (
                  <option key={m.code} value={`${m.code} — ${m.description}`}>{`Disponível ${free(m)} ${m.uom || ''}`}</option>
                ))}
              </datalist>
            </div>
            <div className="form-group" style={{ flex: 1 }}>
              <label htmlFor="emp-qtd">Qtd</label>
              <input id="emp-qtd" className="form-input" inputMode="numeric" value={quantity} onChange={(e) => setQuantity(e.target.value)} />
            </div>
            <div className="form-group" style={{ flex: 1 }}>
              <label htmlFor="emp-prazo">Devolver até</label>
              <input id="emp-prazo" type="date" className="form-input" value={prazo} min={inDays(0)} onChange={(e) => setPrazo(e.target.value)} />
            </div>
          </div>
          <div className="form-group">
            <label htmlFor="emp-obs">Obs.</label>
            <input id="emp-obs" className="form-input" maxLength={500} value={obs} onChange={(e) => setObs(e.target.value)} />
          </div>
          <button type="button" className="btn btn-primary" disabled={busy} onClick={lend}>{busy ? 'Registrando…' : 'Emprestar'}</button>
        </div>
      )}

      <div className="card">
        <div style={{ display: 'flex', alignItems: 'center', gap: 12, marginBottom: 8 }}>
          <div className="card-title" style={{ margin: 0 }}>Empréstimos</div>
          <select className="form-input" style={{ width: 'auto' }} value={status} onChange={(e) => setStatus(e.target.value)} aria-label="Quais empréstimos">
            <option value="abertos">Abertos</option>
            <option value="todos">Todos</option>
          </select>
          {loans && <span className="settings-note">{loans.abertos} aberto(s) · {loans.atrasados} atrasado(s)</span>}
        </div>
        {rows.length === 0 ? <p className="settings-note">Nenhum empréstimo.</p> : (
          <table className="lines-table">
            <thead><tr><th>Ferramenta</th><th>Qtd</th><th>Funcionário</th><th>Emprestada em</th><th>Prazo</th><th>Tempo de uso</th><th>Situação</th><th /></tr></thead>
            <tbody>
              {rows.map((l) => (
                <tr key={l.emprestimo_id}>
                  <td><span className="mono">{l.material_code}</span> {l.descricao}</td>
                  <td>{l.quantidade}</td>
                  <td>{l.funcionario} <span className="mono">({l.matricula})</span></td>
                  <td>{formatDateTime(l.emprestado_em)}</td>
                  <td>{formatDate(l.prazo)}</td>
                  <td>{formatUse(l.tempo_uso_horas)}</td>
                  <td><Situacao loan={l} /></td>
                  <td>{l.aberto && canLend && <button type="button" className="btn btn-sm" onClick={() => giveBack(l)} aria-label={`Devolver ${l.material_code} de ${l.funcionario}`}>Devolver</button>}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
    </div>
  );
}
