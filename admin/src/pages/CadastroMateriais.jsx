import { useEffect, useState } from 'react';
import { api } from '../api.js';
import { useAuth } from '../auth.jsx';
import { useWarehouse } from '../warehouse.jsx';
import PageHeader from '../components/PageHeader.jsx';
import Modal from '../components/Modal.jsx';
import MaterialPhotoField from '../components/MaterialPhotoField.jsx';
import {
  DESTINO_LABELS, LOAN_TYPE, TIPO_LABELS, TIPOS_POR_DESTINO, formatMoney, isAreaWarehouse, readError,
} from '../utils/sea.js';
import { useLiveRefresh } from '../utils/useLiveRefresh.js';

const ORDER_UNITS = ['PC', 'KG', 'PAR'];
const AREA_UNITS = ['PC', 'PAR', 'UN', 'CX', 'JG', 'KG', 'M', 'L'];
const EMPTY_ORDER = { material_code: '', description: '', uom: '', pack_weight_kg: '' };
const EMPTY_AREA = {
  material_code: '', description: '', uom: '', tipo_material: '', criticidade: '',
  estoque_minimo: '', ponto_reposicao: '', mrp: '', status_material: '', valor_unitario: '',
  contrato: '', item_contrato: '',
};

const show = (value) => (value === null || value === undefined || value === '' ? '-' : value);
const text = (value) => (value === null || value === undefined ? '' : String(value));

function parseMoney(value) {
  const clean = text(value).trim().replace(/\s|R\$/g, '');
  if (!clean) return null;
  const normalized = clean.includes(',') ? clean.replace(/\./g, '').replace(',', '.') : clean;
  return /^\d+(\.\d{1,2})?$/.test(normalized) ? Number(normalized) : NaN;
}

function parseCount(value) {
  const clean = text(value).trim();
  if (!clean) return null;
  return /^\d+$/.test(clean) ? Number(clean) : NaN;
}

export default function CadastroMateriais() {
  const { warehouse } = useWarehouse();
  const area = isAreaWarehouse(warehouse) ? warehouse.destino : null;

  return <Cadastro key={area || 'ORDEM'} area={area} />;
}

function Cadastro({ area }) {
  const { user } = useAuth();
  const isAdmin = user?.role === 'ADMIN';
  const destino = area || 'ORDEM';
  const [q, setQ] = useState('');
  const [search, setSearch] = useState('');
  const [page, setPage] = useState(1);
  const [data, setData] = useState(null);
  const [message, setMessage] = useState(null);
  const [form, setForm] = useState(null);
  const [formError, setFormError] = useState('');
  const [removing, setRemoving] = useState(null);
  const [busy, setBusy] = useState(false);
  const [tick, setTick] = useState(0);
  useLiveRefresh(() => setTick((n) => n + 1));

  useEffect(() => {
    let cancelled = false;
    api.get(`/sea/catalogo?destino=${destino}&q=${encodeURIComponent(search)}&page=${page}`).then(async (res) => {
      if (cancelled || !res) return;
      if (!res.ok) { setMessage({ type: 'error', text: await readError(res, 'Não foi possível carregar o cadastro.') }); return; }
      setData(await res.json());
    });
    return () => { cancelled = true; };
  }, [destino, search, page, tick]);

  function orderBody() {
    const isKg = form.uom === 'KG';
    const pack = isKg && text(form.pack_weight_kg).trim() !== '' ? Number(form.pack_weight_kg) : null;
    if (pack !== null && (!Number.isInteger(pack) || pack <= 0)) return { error: 'O peso por caixa precisa ser um número inteiro maior que zero.' };
    return { body: { description: form.description.trim(), uom: form.uom || null, pack_weight_kg: pack, destino: 'ORDEM', tipo_material: null } };
  }

  function areaBody() {
    if (!form.tipo_material) return { error: `Informe o tipo do material: ${(TIPOS_POR_DESTINO[area] || []).map((t) => TIPO_LABELS[t] || t).join(', ')}.` };
    const minimo = parseCount(form.estoque_minimo);
    const reposicao = parseCount(form.ponto_reposicao);
    const valor = parseMoney(form.valor_unitario);
    if (Number.isNaN(minimo)) return { error: 'O estoque mínimo precisa ser um número inteiro (0 ou mais).' };
    if (Number.isNaN(reposicao)) return { error: 'O ponto de reposição precisa ser um número inteiro (0 ou mais).' };
    if (minimo !== null && reposicao !== null && reposicao < minimo) return { error: 'O ponto de reposição não pode ser menor que o estoque mínimo.' };
    if (Number.isNaN(valor)) return { error: 'Informe o VLR Unit em reais, com até 2 casas (ex.: 12,50).' };
    return {
      body: {
        description: form.description.trim(), uom: form.uom || null, pack_weight_kg: null,
        destino: area, tipo_material: form.tipo_material,
        criticidade: text(form.criticidade).trim().toUpperCase() || null,
        estoque_minimo: minimo, ponto_reposicao: reposicao, mrp: text(form.mrp).trim() || null,
        status_material: text(form.status_material).trim().toUpperCase() || null,
        valor_unitario: valor, contrato: text(form.contrato).trim() || null,
        item_contrato: text(form.item_contrato).trim() || null,
      },
    };
  }

  async function save() {
    setFormError('');
    const code = form.material_code.trim();
    if (!code) { setFormError('Informe o código do material.'); return; }
    if (!form.description.trim()) { setFormError('Informe a descrição.'); return; }
    const { body, error } = area ? areaBody() : orderBody();
    if (error) { setFormError(error); return; }
    setBusy(true);
    const res = form.editing
      ? await api.put(`/sea/catalogo/${encodeURIComponent(form.editing)}`, body)
      : await api.post('/sea/catalogo', { material_code: code, ...body });
    setBusy(false);
    if (!res) return;
    if (!res.ok) { setFormError(await readError(res, 'Não foi possível salvar o material.')); return; }
    setMessage({ type: 'ok', text: form.editing ? `Material ${code} atualizado.` : `Material ${code} cadastrado.` });
    setForm(null);
  }

  async function remove() {
    const code = removing.material_code;
    setRemoving(null);
    const res = await api.delete(`/sea/catalogo/${encodeURIComponent(code)}`);
    if (!res) return;
    if (!res.ok) { setMessage({ type: 'error', text: await readError(res, 'Não foi possível excluir o material.') }); return; }
    setMessage({ type: 'ok', text: `Material ${code} excluído do cadastro.` });
  }

  function openNew() {
    setFormError('');
    setForm({ ...(area ? EMPTY_AREA : EMPTY_ORDER), editing: null });
  }

  function openEdit(m) {
    setFormError('');
    if (area) {
      setForm({
        ...EMPTY_AREA, ...Object.fromEntries(Object.keys(EMPTY_AREA).map((k) => [k, text(m[k])])),
        valor_unitario: m.valor_unitario == null ? '' : String(m.valor_unitario).replace('.', ','),
        editing: m.material_code, photo_version: m.photo_version ?? null,
      });
    } else {
      setForm({ ...m, uom: m.uom || '', pack_weight_kg: m.pack_weight_kg ?? '', editing: m.material_code, photo_version: m.photo_version ?? null });
    }
  }

  const rows = data?.materials || [];
  const units = area ? AREA_UNITS : ORDER_UNITS;
  const title = area ? `Cadastro de materiais · ${DESTINO_LABELS[area]}` : 'Cadastro de materiais';
  const set = (key) => (e) => setForm({ ...form, [key]: e.target.value });

  return (
    <div>
      <PageHeader title={title}>

        {isAdmin && <button type="button" className="btn btn-primary" onClick={openNew}>Novo material</button>}
      </PageHeader>
      <p className="settings-note">
        {area
          ? `Materiais da ${DESTINO_LABELS[area]}, separados dos materiais de ordem. Os campos daqui aparecem no estoque da área, junto com a quantidade, o status e o valor bruto.`
          : 'Materiais de ordem (PM11/PM12) consultados ao montar uma OT: ao informar o código, o SEA traz a descrição, a unidade e o peso por caixa daqui. Os materiais da Sala de EPI e da Ferramentaria têm cadastro próprio: escolha o local na barra superior.'}
      </p>

      {message && (
        <div className={message.type === 'error' ? 'form-error' : 'tag tag-success'} role={message.type === 'error' ? 'alert' : 'status'} style={{ display: 'block', padding: 10, marginBottom: 12 }}>
          {message.text}
        </div>
      )}

      <form onSubmit={(e) => { e.preventDefault(); setPage(1); setSearch(q.trim()); }} style={{ display: 'flex', gap: 8, marginBottom: 12 }}>
        <input className="form-input" aria-label="Buscar no cadastro" placeholder="Buscar por código ou descrição" value={q} onChange={(e) => setQ(e.target.value)} />
        <button type="submit" className="btn">Buscar</button>
      </form>

      {data && rows.length === 0 && <p className="settings-note">{search ? 'Nenhum material encontrado para esta busca.' : 'O cadastro está vazio.'}</p>}
      {rows.length > 0 && (
        <div className="data-table-wrapper">
          <table className="lines-table">
            <thead>
              {area ? (
                <tr><th>Material</th><th>Descrição</th><th>Tipo</th><th>UM</th><th>Criticidade</th><th>Estoque mínimo</th><th>Ponto de reposição</th><th>MRP</th><th>Status</th><th>VLR Unit</th><th>Contrato</th><th>Item</th><th /></tr>
              ) : (
                <tr><th>Código</th><th>Descrição</th><th>Unidade</th><th>Peso por caixa</th><th /></tr>
              )}
            </thead>
            <tbody>
              {rows.map((m) => (
                <tr key={m.material_code}>
                  <td className="mono">{m.material_code}</td>
                  <td>{m.description}</td>
                  {area ? (
                    <>
                      <td>{TIPO_LABELS[m.tipo_material] || '-'}</td>
                      <td>{m.uom || '-'}</td>
                      <td>{show(m.criticidade)}</td>
                      <td>{show(m.estoque_minimo)}</td>
                      <td>{show(m.ponto_reposicao)}</td>
                      <td>{show(m.mrp)}</td>
                      <td>{show(m.status_material)}</td>
                      <td>{formatMoney(m.valor_unitario)}</td>
                      <td className="mono">{show(m.contrato)}</td>
                      <td className="mono">{show(m.item_contrato)}</td>
                    </>
                  ) : (
                    <>
                      <td>{m.uom || '-'}</td>
                      <td>{m.pack_weight_kg ? `${m.pack_weight_kg} kg` : '-'}</td>
                    </>
                  )}
                  <td>
                    <button type="button" className="btn btn-sm" aria-label={`Alterar ${m.material_code}`} onClick={() => openEdit(m)}>Alterar</button>
                    <button type="button" className="btn btn-sm btn-danger" style={{ marginLeft: 6 }} aria-label={`Excluir ${m.material_code}`} onClick={() => setRemoving(m)}>Excluir</button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {data && data.pages > 1 && (
        <div className="pagination">
          <span>Página {data.page} de {data.pages} ({data.total} no total)</span>
          <div className="pagination-buttons">
            <button type="button" className="pagination-btn" disabled={data.page <= 1} onClick={() => setPage(data.page - 1)}>Anterior</button>
            <button type="button" className="pagination-btn" disabled={data.page >= data.pages} onClick={() => setPage(data.page + 1)}>Próxima</button>
          </div>
        </div>
      )}

      {form && (
        <Modal
          title={form.editing ? `Alterar material ${form.editing}` : `Novo material${area ? ` · ${DESTINO_LABELS[area]}` : ''}`} onClose={() => setForm(null)}
          size={area ? 'wide' : undefined}
          footer={<>
            <button type="button" className="btn" onClick={() => setForm(null)}>Cancelar</button>
            <button type="button" className="btn btn-primary" disabled={busy} onClick={save}>Salvar</button>
          </>}
        >
          <div className="form-group">
            <label htmlFor="cat-code">Código *</label>
            <input id="cat-code" className="form-input mono" disabled={!!form.editing} value={form.material_code} onChange={set('material_code')} />
          </div>
          <div className="form-group">
            <label htmlFor="cat-desc">Descrição *</label>
            <input id="cat-desc" className="form-input" value={form.description} onChange={set('description')} />
          </div>
          {form.editing ? (
            <MaterialPhotoField
              code={form.editing} version={form.photo_version}
              onChanged={(version) => { setForm((f) => ({ ...f, photo_version: version })); setTick((n) => n + 1); }}
            />
          ) : <p className="settings-note">A foto do material é colocada depois de salvar: abra o material de novo.</p>}
          {area && (
            <div className="form-group">
              <label htmlFor="cat-tipo">Tipo *</label>
              <select id="cat-tipo" className="form-select" value={form.tipo_material} onChange={set('tipo_material')}>
                <option value="">Escolha…</option>
                {(TIPOS_POR_DESTINO[area] || []).map((t) => (
                  <option key={t} value={t}>{t === LOAN_TYPE ? `${TIPO_LABELS[t]} (sai emprestada e volta)` : TIPO_LABELS[t] || t}</option>
                ))}
              </select>
            </div>
          )}
          <div className="form-group">
            <label htmlFor="cat-uom">Unidade</label>
            <select id="cat-uom" className="form-select" value={form.uom} onChange={set('uom')}>
              <option value="">Não definida</option>
              {units.map((u) => <option key={u} value={u}>{u}</option>)}
              {form.uom && !units.includes(form.uom) && <option value={form.uom}>{form.uom}</option>}
            </select>
          </div>
          {!area && form.uom === 'KG' && (
            <div className="form-group">
              <label htmlFor="cat-pack">Peso por caixa (kg)</label>
              <input id="cat-pack" className="form-input" type="number" min="1" step="1" placeholder="ex.: 18" value={form.pack_weight_kg} onChange={set('pack_weight_kg')} />
              <div className="settings-note">O estoque fica em quilos e a retirada é feita por caixa. Em branco: a retirada é por quilo.</div>
            </div>
          )}
          {area && (
            <>
              <div className="form-row">
                <div className="form-group">
                  <label htmlFor="cat-crit">Criticidade</label>
                  <input id="cat-crit" className="form-input mono" maxLength={20} placeholder="ex.: NC" value={form.criticidade} onChange={set('criticidade')} />
                </div>
                <div className="form-group">
                  <label htmlFor="cat-mrp">MRP</label>
                  <input id="cat-mrp" className="form-input mono" maxLength={20} placeholder="ex.: V1" value={form.mrp} onChange={set('mrp')} />
                </div>
                <div className="form-group">
                  <label htmlFor="cat-status">Status</label>
                  <input id="cat-status" className="form-input mono" maxLength={10} placeholder="ex.: VI" value={form.status_material} onChange={set('status_material')} />
                </div>
              </div>
              <div className="form-row">
                <div className="form-group">
                  <label htmlFor="cat-min">Estoque mínimo</label>
                  <input id="cat-min" className="form-input" inputMode="numeric" value={form.estoque_minimo} onChange={set('estoque_minimo')} />
                </div>
                <div className="form-group">
                  <label htmlFor="cat-rep">Ponto de reposição</label>
                  <input id="cat-rep" className="form-input" inputMode="numeric" value={form.ponto_reposicao} onChange={set('ponto_reposicao')} />
                </div>
              </div>
              <div className="form-row">
                <div className="form-group">
                  <label htmlFor="cat-valor">VLR Unit (R$)</label>
                  <input id="cat-valor" className="form-input" inputMode="decimal" placeholder="ex.: 12,50" value={form.valor_unitario} onChange={set('valor_unitario')} />
                </div>
                <div className="form-group">
                  <label htmlFor="cat-contrato">Contrato</label>
                  <input id="cat-contrato" className="form-input mono" maxLength={40} value={form.contrato} onChange={set('contrato')} />
                </div>
                <div className="form-group">
                  <label htmlFor="cat-item">Item</label>
                  <input id="cat-item" className="form-input mono" maxLength={20} value={form.item_contrato} onChange={set('item_contrato')} />
                </div>
              </div>
              <div className="settings-note">Crítico: estoque no mínimo ou abaixo. Repor: estoque no ponto de reposição ou abaixo.</div>
            </>
          )}
          {formError && <div className="form-error" role="alert">{formError}</div>}
        </Modal>
      )}

      {removing && (
        <Modal
          title={`Excluir material ${removing.material_code}`} onClose={() => setRemoving(null)}
          footer={<>
            <button type="button" className="btn" onClick={() => setRemoving(null)}>Cancelar</button>
            <button type="button" className="btn btn-danger" onClick={remove}>Excluir</button>
          </>}
        >
          <p>{removing.description} sai do cadastro. O estoque e as ordens já registradas não são alterados.</p>
        </Modal>
      )}
    </div>
  );
}
