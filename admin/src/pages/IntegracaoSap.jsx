import { useEffect, useState } from 'react';
import { api } from '../api.js';
import PageHeader from '../components/PageHeader.jsx';
import { formatDate, readError } from '../utils/sea.js';

const SAP_QUERIES = [
  { key: 'ordem', label: 'Ordem de manutenção', placeholder: 'Ex.: 4000123' },
  { key: 'nota', label: 'Nota de manutenção', placeholder: 'Ex.: 10000777' },
  { key: 'plano', label: 'Plano de manutenção', placeholder: 'Ex.: 5000' },
  { key: 'confirmacoes', label: 'Confirmações da ordem', placeholder: 'Número da ordem' },
  { key: 'centro', label: 'Centro de trabalho', placeholder: 'Ex.: MEC-01' },
  { key: 'equipamento', label: 'Equipamento', placeholder: 'Ex.: 10000042' },
  { key: 'local', label: 'Local de instalação', placeholder: 'Ex.: BR01-LAM-01' },
];

const LABELS = {
  ordem: 'Ordem', tipo: 'Tipo', descricao: 'Descrição', centro_planejamento: 'Centro de planejamento',
  centro_manutencao: 'Centro de manutenção', centro_trabalho: 'Centro de trabalho', equipamento: 'Equipamento',
  equipamento_nome: 'Nome do equipamento', local_instalacao: 'Local de instalação', prioridade: 'Prioridade',
  nota: 'Nota', inicio: 'Início', fim: 'Fim', fase: 'Fase', texto: 'Texto', objeto_tecnico: 'Objeto técnico',
  objeto_descricao: 'Descrição do objeto', reportado_por: 'Reportado por', criada_em: 'Criada em', parado: 'Equipamento parado',
  plano: 'Plano', estrategia: 'Estratégia', categoria: 'Categoria', itens: 'Itens', status: 'Status', nome: 'Nome',
  fabricante: 'Fabricante', modelo: 'Modelo', serie: 'Nº de série', material: 'Material', superior: 'Local superior',
  tem_equipamento: 'Tem equipamento', centro: 'Centro', responsavel: 'Responsável', local: 'Localização',
};

function show(value, key) {
  if (value === true) return 'Sim';
  if (value === false) return 'Não';
  if (value == null || value === '') return '-';
  if (['inicio', 'fim', 'criada_em', 'data_necessidade'].includes(key)) return formatDate(value);
  return String(value);
}

function Fields({ data }) {
  const entries = Object.entries(data).filter(([, v]) => !Array.isArray(v));
  return (
    <div className="detail-grid" style={{ marginBottom: 12 }}>
      {entries.map(([k, v]) => (
        <span key={k} style={{ display: 'contents' }}>
          <span className="detail-label">{LABELS[k] || k}</span><span>{show(v, k)}</span>
        </span>
      ))}
    </div>
  );
}

function Table({ rows, columns }) {
  if (!rows?.length) return <p className="settings-note">Nada encontrado.</p>;
  return (
    <table className="lines-table">
      <thead><tr>{columns.map(([, label]) => <th key={label}>{label}</th>)}</tr></thead>
      <tbody>{rows.map((r, i) => <tr key={i}>{columns.map(([k]) => <td key={k}>{show(r[k], k)}</td>)}</tr>)}</tbody>
    </table>
  );
}

const COMPONENT_COLUMNS = [['operacao', 'Operação'], ['reserva', 'Reserva'], ['item_reserva', 'Item'], ['material', 'Material'],
  ['descricao', 'Descrição'], ['quantidade', 'Qtd'], ['unidade', 'Un.'], ['centro', 'Centro'], ['deposito', 'Depósito'],
  ['data_necessidade', 'Necessidade'], ['baixa_final', 'Baixa final']];
const CONFIRMATION_COLUMNS = [['confirmacao', 'Confirmação'], ['operacao', 'Operação'], ['trabalho_real', 'Trabalho'],
  ['unidade', 'Un.'], ['inicio', 'Início'], ['fim', 'Fim'], ['final', 'Final'], ['texto', 'Texto']];
const WORK_CENTER_COLUMNS = [['centro_trabalho', 'Centro de trabalho'], ['descricao', 'Descrição'], ['centro', 'Centro'],
  ['categoria', 'Categoria'], ['responsavel', 'Responsável'], ['local', 'Localização']];

export default function IntegracaoSap() {
  const [status, setStatus] = useState(null);
  const [testing, setTesting] = useState(false);
  const [kind, setKind] = useState('ordem');
  const [code, setCode] = useState('');
  const [result, setResult] = useState(null);
  const [message, setMessage] = useState(null);
  const [busy, setBusy] = useState(false);

  async function loadStatus() {
    setTesting(true);
    const res = await api.get('/sea/sap/status');
    setTesting(false);
    if (res?.ok) setStatus(await res.json());
    else setStatus({ configurado: false, erro: await readError(res, 'Não foi possível consultar a integração.'), servicos: [] });
  }
  useEffect(() => {
    let cancelled = false;
    api.get('/sea/sap/status').then(async (res) => {
      if (cancelled) return;
      if (res?.ok) { const json = await res.json(); if (!cancelled) setStatus(json); }
      else setStatus({ configurado: false, erro: await readError(res, 'Não foi possível consultar a integração.'), servicos: [] });
    });
    return () => { cancelled = true; };
  }, []);

  async function consult(e) {
    e?.preventDefault();
    setMessage(null); setResult(null);
    const clean = code.trim();
    if (!clean) { setMessage({ error: true, text: 'Informe o código.' }); return; }
    setBusy(true);
    const res = await api.get(`/sea/sap/${kind}/${encodeURIComponent(clean)}`);
    setBusy(false);
    if (!res?.ok) { setMessage({ error: true, text: await readError(res, 'Não foi possível consultar o SAP.') }); return; }
    setResult(await res.json());
  }

  async function bringOrder() {
    setMessage(null); setBusy(true);
    const res = await api.post(`/sea/sap/ordem/${encodeURIComponent(result.dados.ordem)}/sincronizar`, {});
    setBusy(false);
    if (!res?.ok) { setMessage({ error: true, text: await readError(res, 'Não foi possível trazer a ordem.') }); return; }
    const data = await res.json();
    setMessage({ text: `Ordem ${data.ordem} na Base do SAP: ${data.componentes} componente(s), ${data.materiais_novos} material(is) novo(s) no cadastro.` });
  }

  const query = SAP_QUERIES.find((q) => q.key === kind);
  const dados = result?.dados;

  return (
    <div>
      <PageHeader title="Integração SAP" />
      <p className="settings-note">Leitura das APIs de manutenção do SAP S/4HANA. O SEA não grava no SAP. O endereço e a chave ficam no servidor (deploy/azure/configure-sap.sh).</p>

      <div className="card" style={{ marginBottom: 16 }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 12, marginBottom: 8 }}>
          <div className="card-title" style={{ margin: 0 }}>Conexão</div>
          <button type="button" className="btn btn-sm" disabled={testing} onClick={loadStatus}>{testing ? 'Testando…' : 'Testar de novo'}</button>
        </div>
        {!status && <p className="settings-note">Testando…</p>}
        {status && !status.configurado && (
          <p className={status.erro ? 'form-error' : 'settings-note'} role={status.erro ? 'alert' : undefined}>
            {status.erro || 'Integração desligada: falta configurar o endereço e a chave da API no servidor.'}
          </p>
        )}
        {status?.configurado && (
          <>
            <p className="settings-note">{status.config.base_url} · autenticação {status.config.auth}{status.config.sap_client ? ` · mandante ${status.config.sap_client}` : ''}</p>
            <table className="lines-table">
              <thead><tr><th>API</th><th>Situação</th><th>Tempo</th><th>Detalhe</th></tr></thead>
              <tbody>
                {status.servicos.map((s) => (
                  <tr key={s.servico}>
                    <td className="mono">{s.servico}</td>
                    <td><span className={`tag ${s.ok ? 'tag-success' : 'tag-danger'}`}>{s.ok ? 'OK' : 'Erro'}</span></td>
                    <td>{s.ms} ms</td>
                    <td>{s.erro || '-'}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </>
        )}
      </div>

      <div className="card">
        <div className="card-title">Consultar no SAP</div>
        <form className="form-row" style={{ alignItems: 'flex-end' }} onSubmit={consult}>
          <div className="form-group">
            <label htmlFor="sap-tipo">Consulta</label>
            <select id="sap-tipo" className="form-select" value={kind} onChange={(e) => { setKind(e.target.value); setResult(null); }}>
              {SAP_QUERIES.map((q) => <option key={q.key} value={q.key}>{q.label}</option>)}
            </select>
          </div>
          <div className="form-group" style={{ flex: 2 }}>
            <label htmlFor="sap-codigo">Código</label>
            <input id="sap-codigo" className="form-input mono" maxLength={40} placeholder={query?.placeholder} value={code} onChange={(e) => setCode(e.target.value)} />
          </div>
          <div className="form-group">
            <button type="submit" className="btn btn-primary" disabled={busy}>{busy ? 'Consultando…' : 'Consultar'}</button>
          </div>
        </form>
        {message && <div className={message.error ? 'form-error' : 'tag tag-success'} role={message.error ? 'alert' : 'status'} style={{ display: 'block', padding: 10, margin: '8px 0' }}>{message.text}</div>}
        {result && result.tipo === 'confirmacoes' && <Table rows={dados} columns={CONFIRMATION_COLUMNS} />}
        {result && result.tipo === 'centro' && <Table rows={dados} columns={WORK_CENTER_COLUMNS} />}
        {result && !['confirmacoes', 'centro'].includes(result.tipo) && (
          <>
            <Fields data={dados} />
            {result.tipo === 'ordem' && (
              <>
                <div className="section-title">Componentes (reservas)</div>
                <Table rows={dados.componentes} columns={COMPONENT_COLUMNS} />
                <button type="button" className="btn" style={{ marginTop: 12 }} disabled={busy} onClick={bringOrder}>Trazer para a Base do SAP</button>
              </>
            )}
          </>
        )}
      </div>
    </div>
  );
}
