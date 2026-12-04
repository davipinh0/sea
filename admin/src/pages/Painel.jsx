import { useEffect, useState } from 'react';
import { Link, useLocation } from 'react-router-dom';
import { api } from '../api.js';
import { useWarehouse } from '../warehouse.jsx';
import PageHeader from '../components/PageHeader.jsx';
import Movimentacoes from '../components/Movimentacoes.jsx';
import Modal from '../components/Modal.jsx';
import { usePref } from '../prefs/usePref.js';
import { BLOCKS, moveBlock, normalizeBlocks, shortDay } from '../utils/painel.js';
import { StockStatusTag } from './EstoqueArea.jsx';
import { areaHasLoans, formatMoney, isAreaWarehouse, readError } from '../utils/sea.js';
import { useLiveRefresh } from '../utils/useLiveRefresh.js';

const REFRESH_MS = 30000;

function Kpi({ to, value, label, alert }) {
  const content = (
    <>
      <div className="sea-kpi-value">{value}</div>
      <div className="sea-kpi-label">{label}</div>
    </>
  );
  const className = `sea-kpi${alert ? ' is-alert' : ''}`;
  return to ? <Link to={to} className={className}>{content}</Link> : <div className={className}>{content}</div>;
}

function usePainelData(path, warehouseId) {
  const [data, setData] = useState(null);
  const [error, setError] = useState('');
  const [tick, setTick] = useState(0);

  useEffect(() => {
    if (!warehouseId) return undefined;
    let cancelled = false;
    api.get(`${path}?warehouse_id=${warehouseId}`, { silentPermissionDenied: true }).then(async (res) => {
      if (cancelled || !res) return;
      if (!res.ok) {
        const msg = await readError(res, 'Não foi possível carregar o painel.');
        if (!cancelled) setError(msg);
        return;
      }
      const json = await res.json();
      if (!cancelled) { setError(''); setData(json); }
    });
    return () => { cancelled = true; };
  }, [path, warehouseId, tick]);

  useLiveRefresh(() => setTick((n) => n + 1), REFRESH_MS);
  return { data, error, reload: () => setTick((n) => n + 1) };
}

function useSerie(warehouseId, days, tick) {
  const [serie, setSerie] = useState(null);
  useEffect(() => {
    if (!warehouseId) return undefined;
    let cancelled = false;
    api.get(`/sea/painel/serie?warehouse_id=${warehouseId}&dias=${days}`, { silentPermissionDenied: true }).then(async (res) => {
      if (!cancelled && res?.ok) setSerie(await res.json());
    });
    return () => { cancelled = true; };
  }, [warehouseId, days, tick]);
  return serie;
}

const SERIE_LABELS = {
  recebimentos: 'Recebimentos', armazenagens: 'Armazenagens', retiradas: 'Retiradas entregues',
  entregas: 'Entregas da área', emprestimos: 'Empréstimos',
};

function BarChart({ label, values, days }) {
  const max = Math.max(1, ...values);
  const total = values.reduce((a, b) => a + b, 0);
  return (
    <div className="sea-chart" role="img" aria-label={`${label}: ${total} em ${values.length} dias`}>
      <div className="sea-chart-title">{label} <span className="settings-note">· {total} no período</span></div>
      <div className="sea-chart-bars">
        {values.map((v, i) => (
          <div key={days[i]} className="sea-chart-col" title={`${shortDay(days[i])}: ${v}`}>
            <div className="sea-chart-bar" style={{ height: `${(v / max) * 100}%` }} />
          </div>
        ))}
      </div>
      <div className="sea-chart-axis"><span>{shortDay(days[0])}</span><span>{shortDay(days[days.length - 1])}</span></div>
    </div>
  );
}

function Graficos({ serie, keys }) {
  if (!serie?.series || !Array.isArray(serie.dias) || serie.dias.length === 0) {
    return <p className="settings-note">Sem dados por dia.</p>;
  }
  return (
    <div className="sea-charts">
      {keys.map((k) => <BarChart key={k} label={SERIE_LABELS[k]} values={serie.series[k] || serie.dias.map(() => 0)} days={serie.dias} />)}
    </div>
  );
}

function Personalizar({ blocks, days, onSave, onClose }) {
  const [list, setList] = useState(blocks);
  const [period, setPeriod] = useState(days);
  const order = [...list, ...BLOCKS.map((b) => b.id).filter((id) => !list.includes(id))];
  const toggle = (id) => setList((l) => (l.includes(id) ? l.filter((x) => x !== id) : [...l, id]));
  return (
    <Modal
      title="Personalizar painel" onClose={onClose}
      footer={<>
        <button type="button" className="btn" onClick={onClose}>Cancelar</button>
        <button type="button" className="btn btn-primary" onClick={() => onSave(list, period)}>Salvar</button>
      </>}
    >
      <p className="settings-note">Escolha os blocos do Painel e a ordem deles. Vale para você, em qualquer computador.</p>
      <ul className="painel-blocos">
        {order.map((id) => {
          const block = BLOCKS.find((b) => b.id === id);
          const on = list.includes(id);
          return (
            <li key={id}>
              <label><input type="checkbox" checked={on} onChange={() => toggle(id)} /> {block.label}</label>
              {on && (
                <span>
                  <button type="button" className="btn btn-sm" aria-label={`Subir ${block.label}`} onClick={() => setList((l) => moveBlock(l, id, -1))}>↑</button>
                  <button type="button" className="btn btn-sm" aria-label={`Descer ${block.label}`} onClick={() => setList((l) => moveBlock(l, id, 1))}>↓</button>
                </span>
              )}
            </li>
          );
        })}
      </ul>
      <div className="form-group">
        <label htmlFor="painel-dias">Período dos gráficos</label>
        <select id="painel-dias" className="form-input" value={period} onChange={(e) => setPeriod(Number(e.target.value))}>
          <option value={7}>Últimos 7 dias</option>
          <option value={30}>Últimos 30 dias</option>
        </select>
      </div>
    </Modal>
  );
}

function usePainelLayout() {
  const location = useLocation();
  const [saved, saveBlocks] = usePref('painel.blocos', null);
  const [days, saveDays] = usePref('painel.dias', 7);
  const [editing, setEditing] = useState(Boolean(location.state?.personalizar));

  const token = location.state?.personalizar;
  const [handled, setHandled] = useState(token);
  if (token && token !== handled) { setHandled(token); setEditing(true); }
  const blocks = normalizeBlocks(saved);
  const dialog = editing && (
    <Personalizar
      blocks={blocks} days={days === 30 ? 30 : 7} onClose={() => setEditing(false)}
      onSave={(list, period) => { saveBlocks(list); saveDays(period); setEditing(false); }}
    />
  );
  return { blocks, days: days === 30 ? 30 : 7, open: () => setEditing(true), dialog };
}

function HeaderButtons({ reload, open }) {
  return (
    <>
      <button type="button" className="btn btn-sm" onClick={open}>Personalizar</button>
      <button type="button" className="btn btn-sm" onClick={reload}>Atualizar</button>
    </>
  );
}

function OrdemPainel() {
  const { warehouseId, warehouse } = useWarehouse();
  const { data, error, reload } = usePainelData('/sea/painel', warehouseId);
  const layout = usePainelLayout();
  const serie = useSerie(warehouseId, layout.days, data);

  const ots = data?.ots || {};

  const openOts = Object.values(ots).reduce((acc, byStatus) => acc + (byStatus.OPEN || 0) + (byStatus.PARTIAL || 0), 0);
  const w = data?.withdrawals || {};
  const hoje = serie?.hoje && typeof serie.hoje === 'object' ? serie.hoje : {};

  const sections = data && {
    numeros: (
      <>
        <div className="section-title">Números do dia</div>
        <div className="sea-kpis">
          <Kpi value={hoje.recebimentos ?? '-'} label="Recebimentos hoje" />
          <Kpi value={hoje.armazenagens ?? '-'} label="Armazenagens hoje" />
          <Kpi to="/retirada" value={w.DELIVERED || 0} label="Entregas do terminal hoje" />
        </div>
      </>
    ),
    graficos: (
      <>
        <div className="section-title">Por dia ({layout.days} dias)</div>
        <Graficos serie={serie} keys={['recebimentos', 'armazenagens', 'retiradas']} />
      </>
    ),
    estoque: (
      <>
        <div className="section-title">Recebimento e armazenagem</div>
        <div className="sea-kpis">
          <Kpi to="/recebimento/ordem" value={openOts} label="Ordens a receber" />
          <Kpi to="/recebimento/armazenagem" value={data.staging_units} label={`Unidades aguardando armazenagem (${data.staging_ots} ordem(ns))`} alert={data.staging_units > 0} />
          <Kpi to="/estoque/sp12" value={data.stored_units} label="Unidades armazenadas" />
          <Kpi to="/estoque/sp12" value={`${data.occupied_bins}/${data.storage_bins}`} label="Endereços ocupados" />
        </div>
      </>
    ),
    pendencias: (
      <>
        <div className="section-title">Retirada</div>
        <div className="sea-kpis">
          <Kpi to="/retirada" value={w.REQUESTED || 0} label="Aguardando avaliação" alert={(w.REQUESTED || 0) > 0} />
          <Kpi to="/retirada" value={w.APPROVED || 0} label="Aprovadas, aguardando quem faça" alert={(w.APPROVED || 0) > 0} />
          <Kpi to="/retirada" value={w.PICKING || 0} label="Em separação" />
          <Kpi to="/retirada" value={w.READY || 0} label="Prontas, aguardando a confirmação no terminal" />
          <Kpi to="/retirada" value={w.DELIVERED || 0} label="Entregues hoje" />
        </div>
        {data.recent && (
          <Movimentacoes recent={data.recent} clearedAt={data.recent_cleared_at} onChanged={reload} historyLink="/auditoria" />
        )}
      </>
    ),
  };

  return (
    <div>
      <PageHeader title={warehouse ? `Painel · ${warehouse.warehouse_code} - ${warehouse.warehouse_name}` : 'Painel'}>
        <HeaderButtons reload={reload} open={layout.open} />
      </PageHeader>
      {error && <div className="form-error">{error}</div>}
      {sections && layout.blocks.map((id) => <div key={id} className="painel-bloco">{sections[id]}</div>)}
      {sections && layout.blocks.length === 0 && <p className="settings-note">Nenhum bloco escolhido. Use Personalizar.</p>}
      {layout.dialog}
    </div>
  );
}

function AreaPainel() {
  const { warehouseId, warehouse } = useWarehouse();
  const { data, error, reload } = usePainelData('/sea/area/painel', warehouseId);
  const layout = usePainelLayout();
  const serie = useSerie(warehouseId, layout.days, data);
  const totals = data?.totals;
  const status = totals?.by_status || {};
  const tools = areaHasLoans(warehouse?.destino);
  const hoje = serie?.hoje && typeof serie.hoje === 'object' ? serie.hoje : {};

  const sections = data && {
    numeros: (
      <>
        <div className="section-title">Números do dia</div>
        <div className="sea-kpis">
          <Kpi to="/area/historico" value={data.saidas_hoje?.entregas ?? 0} label="Entregas registradas hoje" />
          <Kpi to="/area/historico" value={data.saidas_hoje?.itens ?? 0} label="Unidades entregues hoje" />
          <Kpi to="/area/historico" value={formatMoney(data.saidas_hoje?.custo ?? 0)} label="Custo das entregas de hoje" />
          {tools && <Kpi to="/area/emprestimo" value={hoje.emprestimos ?? '-'} label="Empréstimos de hoje" />}
          <Kpi to="/area/saida" value="+" label="Registrar saída" />
        </div>
      </>
    ),
    graficos: (
      <>
        <div className="section-title">Por dia ({layout.days} dias)</div>
        <Graficos serie={serie} keys={tools ? ['entregas', 'emprestimos', 'armazenagens'] : ['entregas', 'armazenagens']} />
      </>
    ),
    estoque: (
      <>
        <div className="section-title">Estoque da {data.area.label}</div>
        <div className="sea-kpis">
          <Kpi to="/estoque/area" value={totals.materials} label="Materiais cadastrados" />
          <Kpi to="/estoque/area?status=ZERADO" value={status.ZERADO || 0} label="Zerados" alert={(status.ZERADO || 0) > 0} />
          <Kpi to="/estoque/area?status=CRITICO" value={status.CRITICO || 0} label="Críticos (no estoque mínimo ou abaixo)" alert={(status.CRITICO || 0) > 0} />
          <Kpi to="/estoque/area?status=REPOR" value={status.REPOR || 0} label="Para repor (no ponto de reposição ou abaixo)" alert={(status.REPOR || 0) > 0} />
          <Kpi to="/estoque/area" value={totals.units} label="Unidades em estoque" />
          <Kpi to="/estoque/area" value={formatMoney(totals.stock_value)} label="Valor em estoque" />
        </div>
        {data.to_replenish && (
          <>
            <div className="section-title">Materiais para repor</div>
            {data.to_replenish.length === 0 ? <p className="settings-note">Nenhum material zerado, crítico ou no ponto de reposição.</p> : (
              <table className="lines-table">
                <thead><tr><th>Código</th><th>Descrição</th><th>Em estoque</th><th>Estoque mínimo</th><th>Ponto de reposição</th><th>Status</th></tr></thead>
                <tbody>
                  {data.to_replenish.map((r) => (
                    <tr key={r.code}>
                      <td className="mono">{r.code}</td><td>{r.description}</td>
                      <td>{r.quantity} {r.uom || ''}</td>
                      <td>{r.estoque_minimo ?? '-'}</td><td>{r.ponto_reposicao ?? '-'}</td>
                      <td><StockStatusTag status={r.status} /></td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
            <p style={{ marginTop: 8 }}><Link to="/estoque/area">Ver o estoque completo →</Link></p>
          </>
        )}
      </>
    ),
    pendencias: (
      <>
        <div className="section-title">Pendências</div>
        <div className="sea-kpis">
          <Kpi value={data.awaiting_storage.units} label={`Unidades que chegaram e aguardam armazenagem (${data.awaiting_storage.ots} OT(s))`} alert={data.awaiting_storage.units > 0} />
        </div>
        {data.recent && <Movimentacoes recent={data.recent} clearedAt={data.recent_cleared_at} onChanged={reload} />}
      </>
    ),
  };

  return (
    <div>
      <PageHeader title={warehouse ? `Painel · ${warehouse.warehouse_code} - ${warehouse.warehouse_name}` : 'Painel'}>
        <HeaderButtons reload={reload} open={layout.open} />
      </PageHeader>
      {error && <div className="form-error">{error}</div>}
      {sections && layout.blocks.map((id) => <div key={id} className="painel-bloco">{sections[id]}</div>)}
      {sections && layout.blocks.length === 0 && <p className="settings-note">Nenhum bloco escolhido. Use Personalizar.</p>}
      {layout.dialog}
    </div>
  );
}

export default function Painel() {
  const { warehouseId, warehouse } = useWarehouse();
  if (!warehouseId) return <p style={{ padding: 24 }}>Selecione um local na barra superior.</p>;
  if (!warehouse) return <p style={{ padding: 24 }}>Carregando…</p>;
  return isAreaWarehouse(warehouse) ? <AreaPainel /> : <OrdemPainel />;
}
