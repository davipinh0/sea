import { useEffect, useState } from 'react';
import { api } from '../api.js';
import { useWarehouse } from '../warehouse.jsx';
import PageHeader from '../components/PageHeader.jsx';
import DataTable from '../components/DataTable.jsx';
import { formatDate, formatDateTime, formatMoney, readError } from '../utils/sea.js';
import { useLiveRefresh } from '../utils/useLiveRefresh.js';

const show = (value) => (value === null || value === undefined || value === '' ? '-' : value);

const SAIDA_COLUMNS = [
  { key: 'material_code', label: 'Código', mono: true },
  { key: 'descricao', label: 'Descrição do material' },
  { key: 'quantidade', label: 'Qtd' },
  { key: 'matricula', label: 'Matrícula', mono: true },
  { key: 'funcionario', label: 'Funcionário' },
  { key: 'data', label: 'Data', render: (r) => formatDate(r.data), csvValue: (r) => formatDate(r.data) },
  { key: 'coordenacao', label: 'Coordenação', render: (r) => show(r.coordenacao) },
  { key: 'centro_custo', label: 'CC', mono: true, render: (r) => show(r.centro_custo) },
  { key: 'custo_unitario', label: 'Custo unitário', render: (r) => formatMoney(r.custo_unitario), csvValue: (r) => r.custo_unitario ?? '' },
  { key: 'custo_bruto', label: 'Custo bruto', render: (r) => formatMoney(r.custo_bruto), csvValue: (r) => r.custo_bruto ?? '' },
  { key: 'obs', label: 'Obs', render: (r) => show(r.obs) },
  { key: 'responsavel', label: 'Responsável', render: (r) => (
    <>{r.responsavel}{r.origem === 'PLANILHA' && <span className="settings-note"> (planilha)</span>}</>
  ), csvValue: (r) => r.responsavel },
];

const ENTRADA_COLUMNS = [
  { key: 'data', label: 'Data', render: (r) => formatDateTime(r.armazenado_em), csvValue: (r) => formatDateTime(r.armazenado_em) },
  { key: 'material_code', label: 'Código', mono: true },
  { key: 'descricao', label: 'Descrição' },
  { key: 'quantidade', label: 'Quantidade' },
  { key: 'ot', label: 'OT', mono: true, render: (r) => show(r.ot) },
  { key: 'reserva', label: 'Reserva', mono: true, render: (r) => show(r.reserva) },
  { key: 'solicitante', label: 'Solicitante', render: (r) => show(r.solicitante) },
  { key: 'recebedor', label: 'Recebido por', render: (r) => show(r.recebedor) },
  { key: 'armazenado_por', label: 'Guardado por' },
  { key: 'endereco', label: 'Endereço', mono: true, render: (r) => `${r.endereco}${r.tipo === 'TRANSFERENCIA' ? ` (de ${r.origem})` : ''}` },
];

const TABS = [
  { key: 'saidas', label: 'Saídas e entregas', path: '/sea/area/saidas', columns: SAIDA_COLUMNS, rowKey: 'linha_id' },
  { key: 'entradas', label: 'Entradas', path: '/sea/area/entradas', columns: ENTRADA_COLUMNS, rowKey: 'transfer_id' },
];

export default function HistoricoArea() {
  const { warehouseId, warehouse } = useWarehouse();
  const [tab, setTab] = useState(TABS[0]);
  const [search, setSearch] = useState('');
  const [de, setDe] = useState('');
  const [ate, setAte] = useState('');
  const [data, setData] = useState(null);
  const [error, setError] = useState('');
  const [tick, setTick] = useState(0);
  useLiveRefresh(() => setTick((n) => n + 1));

  useEffect(() => {
    if (!warehouseId) return undefined;
    let cancelled = false;
    const query = new URLSearchParams({ warehouse_id: warehouseId });
    if (search.trim()) query.set('q', search.trim());
    if (de) query.set('de', de);
    if (ate) query.set('ate', ate);
    api.get(`${tab.path}?${query}`).then(async (res) => {
      if (cancelled || !res) return;
      if (!res.ok) {
        const msg = await readError(res, 'Não foi possível carregar o histórico.');
        if (!cancelled) setError(msg);
        return;
      }
      const json = await res.json();
      if (!cancelled) { setError(''); setData(json); }
    });
    return () => { cancelled = true; };
  }, [warehouseId, tab, search, de, ate, tick]);

  if (!warehouseId) return <p style={{ padding: 24 }}>Selecione um local na barra superior.</p>;
  const rows = data?.linhas || [];

  return (
    <div>
      <PageHeader title={`Histórico · ${warehouse?.warehouse_name || ''}`} />
      <div className="data-tabs" role="tablist">
        {TABS.map((t) => (
          <button key={t.key} type="button" role="tab" aria-selected={tab.key === t.key}
            className={`data-tab${tab.key === t.key ? ' active' : ''}`}
            onClick={() => { setData(null); setTab(t); }}>
            {t.label}
          </button>
        ))}
      </div>
      {error && <div className="form-error" role="alert">{error}</div>}
      <div className="filter-bar">
        <input className="form-input" aria-label="Buscar no histórico" placeholder={tab.key === 'saidas' ? 'Código, material, matrícula, funcionário, CC…' : 'Código, material, OT, reserva, solicitante…'} value={search} onChange={(e) => setSearch(e.target.value)} />
        <label className="settings-note" htmlFor="hist-de">De</label>
        <input id="hist-de" type="date" className="form-input" style={{ width: 'auto' }} value={de} onChange={(e) => setDe(e.target.value)} />
        <label className="settings-note" htmlFor="hist-ate">Até</label>
        <input id="hist-ate" type="date" className="form-input" style={{ width: 'auto' }} value={ate} onChange={(e) => setAte(e.target.value)} />
      </div>
      {data && (
        <div className="sea-area-totals" role="status">
          <span><strong>{rows.length}</strong> linha(s)</span>
          <span><strong>{data.total_quantidade}</strong> unidade(s)</span>
          {tab.key === 'saidas' && <span>Custo <strong>{formatMoney(data.total_custo)}</strong></span>}
          {data.truncated && <span className="settings-note">Mostrando as mais recentes; use o período para ver o resto.</span>}
        </div>
      )}
      <DataTable
        rowKey={tab.rowKey} columns={tab.columns} data={rows}
        pagination={{ page: 1, pages: 1, total: rows.length }} onPageChange={() => {}}
        emptyMessage={tab.key === 'saidas' ? 'Nenhuma saída neste período.' : 'Nenhuma entrada neste período.'}
      />
    </div>
  );
}
