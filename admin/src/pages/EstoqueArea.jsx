import { useEffect, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import { api } from '../api.js';
import { useWarehouse } from '../warehouse.jsx';
import PageHeader from '../components/PageHeader.jsx';
import DataTable from '../components/DataTable.jsx';
import Modal from '../components/Modal.jsx';
import TransferirEstoque from '../components/TransferirEstoque.jsx';
import { STOCK_STATUS, TIPO_LABELS, formatMoney, readError } from '../utils/sea.js';
import { useLiveRefresh } from '../utils/useLiveRefresh.js';
import { materialPhotoUrl } from '../utils/materialPhoto.js';

const STATUS_FILTERS = ['ZERADO', 'CRITICO', 'REPOR', 'NORMAL'];

export function StockStatusTag({ status }) {
  const s = STOCK_STATUS[status];
  if (!s) return '-';
  return <span className={`tag ${s.className}`}>{s.label}</span>;
}

const show = (value) => (value === null || value === undefined || value === '' ? '-' : value);

export function QuantityCell({ row }) {
  const s = STOCK_STATUS[row.status];
  return <span className={`tag ${s?.className || ''}`} title={s?.label}>{row.quantity}</span>;
}

const COLUMNS = [
  { key: 'code', label: 'Material', mono: true },
  { key: 'tipo_material', label: 'Tipo', render: (r) => TIPO_LABELS[r.tipo_material] || '-', csvValue: (r) => TIPO_LABELS[r.tipo_material] || '' },
  { key: 'description', label: 'Descrição' },
  { key: 'criticidade', label: 'Criticidade', render: (r) => show(r.criticidade) },
  { key: 'quantity', label: 'Quantidade Real', render: (r) => <QuantityCell row={r} />, csvValue: (r) => r.quantity },
  { key: 'estoque_minimo', label: 'Estoque Mínimo', render: (r) => show(r.estoque_minimo) },
  { key: 'ponto_reposicao', label: 'Ponto de Reposição', render: (r) => show(r.ponto_reposicao) },
  { key: 'uom', label: 'UM', render: (r) => show(r.uom) },
  { key: 'mrp', label: 'MRP', render: (r) => show(r.mrp) },
  { key: 'status_material', label: 'Status', render: (r) => (r.status_material === 'AN'
    ? <span className="tag tag-danger">AN</span> : show(r.status_material)), csvValue: (r) => r.status_material || '' },
  { key: 'valor_unitario', label: 'VLR Unit', render: (r) => formatMoney(r.valor_unitario), csvValue: (r) => r.valor_unitario ?? '' },
  { key: 'valor_bruto', label: 'VLR BRT', render: (r) => formatMoney(r.valor_bruto), csvValue: (r) => r.valor_bruto ?? '' },
  { key: 'contrato', label: 'Contrato', mono: true, render: (r) => show(r.contrato) },
  { key: 'item_contrato', label: 'Item', mono: true, render: (r) => show(r.item_contrato) },
];

export default function EstoqueArea() {
  const { warehouseId, warehouse } = useWarehouse();
  const [params] = useSearchParams();
  const [search, setSearch] = useState('');
  const [status, setStatus] = useState(() => (STATUS_FILTERS.includes(params.get('status')) ? params.get('status') : ''));
  const [tipo, setTipo] = useState('');
  const [data, setData] = useState(null);
  const [error, setError] = useState('');
  const [detail, setDetail] = useState(null);
  const [tick, setTick] = useState(0);
  useLiveRefresh(() => setTick((n) => n + 1));

  useEffect(() => {
    if (!warehouseId) return undefined;
    let cancelled = false;
    const query = new URLSearchParams({ warehouse_id: warehouseId });
    if (search.trim()) query.set('q', search.trim());
    if (status) query.set('status', status);
    if (tipo) query.set('tipo', tipo);
    api.get(`/sea/area/estoque?${query}`).then(async (res) => {
      if (cancelled || !res) return;
      if (!res.ok) {
        const msg = await readError(res, 'Não foi possível carregar o estoque.');
        if (!cancelled) setError(msg);
        return;
      }
      const json = await res.json();
      if (!cancelled) { setError(''); setData(json); }
    });
    return () => { cancelled = true; };
  }, [warehouseId, search, status, tipo, tick]);

  if (!warehouseId) return <p style={{ padding: 24 }}>Selecione um local na barra superior.</p>;

  const rows = data?.materials || [];
  const totals = data?.totals;
  const tipos = data?.area?.tipos || [];

  return (
    <div>
      <PageHeader title={`Estoque · ${warehouse?.warehouse_name || data?.area?.label || ''}`} />
      <p className="settings-note">
        Só os materiais cadastrados para a {data?.area?.label || 'área'}. A Quantidade Real é o que está guardado neste local e muda sozinha a cada entrada e saída;
        a cor dela mostra a situação: <strong>vermelho</strong> zerado ou no estoque mínimo, <strong>amarelo</strong> no ponto de reposição, <strong>verde</strong> normal.
        VLR BRT = (Ponto de Reposição − Quantidade Real) × VLR Unit, como na planilha: o valor para voltar ao ponto de reposição (zero quando a quantidade já passa dele).
      </p>
      {error && <div className="form-error" role="alert">{error}</div>}

      {totals && (
        <div className="sea-area-totals" role="status">
          <span><strong>{totals.materials}</strong> materiais</span>
          <span><strong>{totals.units}</strong> unidades</span>
          <span>Valor em estoque <strong>{formatMoney(totals.stock_value)}</strong></span>
          <span>VLR BRT total <strong>{formatMoney(totals.vlr_brt_total)}</strong></span>
          {totals.unpriced > 0 && <span className="settings-note">{totals.unpriced} material(is) com estoque e sem VLR Unit</span>}
        </div>
      )}

      <div className="filter-bar">
        <input className="form-input" aria-label="Buscar no estoque" placeholder="Buscar por código ou descrição..." value={search} onChange={(e) => setSearch(e.target.value)} />
        <select className="form-select" aria-label="Situação" value={status} onChange={(e) => setStatus(e.target.value)} style={{ width: 'auto', minWidth: 140 }}>
          <option value="">Todas as situações</option>
          {STATUS_FILTERS.map((s) => (
            <option key={s} value={s}>{STOCK_STATUS[s].label}{totals ? ` (${totals.by_status[s]})` : ''}</option>
          ))}
        </select>
        <select className="form-select" aria-label="Tipo" value={tipo} onChange={(e) => setTipo(e.target.value)} style={{ width: 'auto', minWidth: 140 }}>
          <option value="">Todos os tipos</option>
          {tipos.map((t) => <option key={t} value={t}>{TIPO_LABELS[t]}</option>)}
        </select>
      </div>

      <DataTable
        rowKey="code" columns={COLUMNS} data={rows}
        pagination={{ page: 1, pages: 1, total: rows.length }} onPageChange={() => {}}
        onRowClick={setDetail} clickColumn="code"
        emptyMessage={data && totals?.materials === 0
          ? 'Nenhum material cadastrado para esta área. Cadastre em Sistema > Cadastro de materiais.'
          : 'Nenhum material encontrado com estes filtros.'}
      />

      {detail && (
        <Modal title={`${detail.code} · ${detail.description}`} onClose={() => setDetail(null)} size="wide"
          footer={<button type="button" className="btn" onClick={() => setDetail(null)}>Fechar</button>}
        >
          <div className="material-detail-head">
            {detail.photo_version
              ? <img className="material-photo" src={materialPhotoUrl(detail.code, detail.photo_version)} alt={`Foto de ${detail.description}`} />
              : <div className="material-photo-empty">Sem foto. Coloque em Sistema &gt; Cadastro de materiais.</div>}
          <div className="detail-grid" style={{ marginBottom: 12 }}>
            <div><span className="detail-label">Tipo</span> {TIPO_LABELS[detail.tipo_material] || '-'}</div>
            <div><span className="detail-label">Criticidade</span> {show(detail.criticidade)}</div>
            <div><span className="detail-label">Em estoque</span> {detail.quantity} {detail.uom || ''}</div>
            <div><span className="detail-label">Situação</span> <StockStatusTag status={detail.status} /></div>
            <div><span className="detail-label">Status</span> {show(detail.status_material)}</div>
            <div><span className="detail-label">Estoque mínimo</span> {show(detail.estoque_minimo)}</div>
            <div><span className="detail-label">Ponto de reposição</span> {show(detail.ponto_reposicao)}</div>
            <div><span className="detail-label">MRP</span> {show(detail.mrp)}</div>
            <div><span className="detail-label">Contrato / item</span> {show(detail.contrato)} / {show(detail.item_contrato)}</div>
          </div>
          </div>
          {detail.item_id
            ? <TransferirEstoque itemId={detail.item_id} onMoved={() => setTick((n) => n + 1)} />
            : <p className="settings-note">Este material ainda não teve entrada no estoque.</p>}
        </Modal>
      )}
    </div>
  );
}
