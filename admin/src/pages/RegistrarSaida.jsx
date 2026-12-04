import { useEffect, useRef, useState } from 'react';
import { api } from '../api.js';
import { useWarehouse } from '../warehouse.jsx';
import PageHeader from '../components/PageHeader.jsx';
import { releaseOnPhone } from '../utils/phoneRelease.js';
import { formatDate, formatMoney, readError } from '../utils/sea.js';

const EMPTY_PERSON = { nome: '', coordenacao: '', centro_custo: '' };

export default function RegistrarSaida() {
  const { warehouseId, warehouse } = useWarehouse();
  const [stock, setStock] = useState([]);
  const [tools, setTools] = useState(new Set());
  const [matricula, setMatricula] = useState('');
  const [person, setPerson] = useState(null);
  const [newPerson, setNewPerson] = useState(null);
  const [code, setCode] = useState('');
  const [quantity, setQuantity] = useState('1');
  const [items, setItems] = useState([]);
  const [obs, setObs] = useState('');
  const [error, setError] = useState('');
  const [done, setDone] = useState(null);
  const [busy, setBusy] = useState(false);
  const [waiting, setWaiting] = useState(null);
  const [tick, setTick] = useState(0);
  const matriculaRef = useRef(null);
  const codeRef = useRef(null);

  const lookedUp = useRef('');

  useEffect(() => {
    if (!warehouseId) return undefined;
    let cancelled = false;
    api.get(`/sea/area/estoque?warehouse_id=${warehouseId}`).then(async (res) => {
      if (cancelled || !res?.ok) return;
      const json = await res.json();
      if (cancelled) return;
      const materials = json.materials || [];
      setStock(materials.filter((m) => m.tipo_material !== 'FERRAMENTA'));
      setTools(new Set(materials.filter((m) => m.tipo_material === 'FERRAMENTA').map((m) => m.code)));
    });
    return () => { cancelled = true; };
  }, [warehouseId, tick]);

  const byCode = new Map(stock.map((m) => [m.code, m]));
  const free = (m) => Math.max(0, (m?.quantity || 0) - (m?.allocated || 0));
  const total = items.reduce((acc, i) => acc + (i.valor_unitario == null ? 0 : i.valor_unitario * i.quantity), 0);

  async function findPerson() {
    const clean = matricula.trim();
    lookedUp.current = clean;
    setError(''); setDone(null); setNewPerson(null);
    if (!clean) { setPerson(null); return; }
    const res = await api.get(`/sea/funcionarios/${encodeURIComponent(clean)}?warehouse_id=${warehouseId}`, { silentPermissionDenied: true });
    if (!res) return;
    if (res.ok) {
      setPerson(await res.json());
      codeRef.current?.focus();
    } else if (res.status === 404) {
      setPerson(null);
      setNewPerson({ ...EMPTY_PERSON });
    } else {
      setError(await readError(res, 'Não foi possível consultar a matrícula.'));
    }
  }

  async function savePerson() {
    if (!newPerson.nome.trim()) { setError('Informe o nome do funcionário.'); return; }
    const res = await api.post('/sea/funcionarios', {
      matricula: matricula.trim(), nome: newPerson.nome.trim(),
      coordenacao: newPerson.coordenacao.trim() || null, centro_custo: newPerson.centro_custo.trim() || null,
    });
    if (!res) return;
    if (!res.ok) { setError(await readError(res, 'Não foi possível cadastrar o funcionário.')); return; }
    setError('');
    setNewPerson(null);
    setPerson({ ...(await res.json()), ultimas_entregas: [] });
    codeRef.current?.focus();
  }

  function withTyped(list) {
    const clean = code.split(' — ')[0].trim();
    if (!clean) return { list };
    const material = byCode.get(clean);
    const qty = Number(quantity);
    if (!material && tools.has(clean)) {
      return { problem: `${clean} é uma ferramenta: ela sai por empréstimo (com devolução), não pelo Registrar Saída.` };
    }
    if (!material) return { problem: `Material ${clean} não encontrado no estoque da ${warehouse?.warehouse_name || 'área'}.` };
    if (!Number.isInteger(qty) || qty <= 0) return { problem: 'Informe a quantidade (número inteiro maior que zero).' };
    const already = list.find((i) => i.material_code === clean)?.quantity || 0;
    if (already + qty > free(material)) {
      return { problem: `Saldo de ${clean}: ${free(material)} ${material.uom || ''}${already ? ` (${already} já na lista)` : ''}.` };
    }
    return {
      list: already
        ? list.map((i) => (i.material_code === clean ? { ...i, quantity: i.quantity + qty } : i))
        : [...list, { material_code: clean, description: material.description, uom: material.uom, valor_unitario: material.valor_unitario, quantity: qty }],
    };
  }

  function addItem() {
    setError('');
    if (!code.trim()) { setError('Informe o material.'); return; }
    const { list, problem } = withTyped(items);
    if (problem) { setError(problem); return; }
    setItems(list);
    setCode('');
    setQuantity('1');
    codeRef.current?.focus();
  }

  function reset() {
    lookedUp.current = '';
    setMatricula(''); setPerson(null); setNewPerson(null); setItems([]); setObs(''); setCode(''); setQuantity('1');
    matriculaRef.current?.focus();
  }

  function post(list) {
    return api.post('/sea/area/saidas', {
      warehouse_id: warehouseId, matricula: person.matricula, obs: obs.trim() || null,
      itens: list.map((i) => ({ material_code: i.material_code, quantity: i.quantity })),
    });
  }

  async function submit() {
    setError(''); setDone(null);
    if (!person) { setError('Informe a matrícula do funcionário.'); return; }

    const { list, problem } = withTyped(items);
    if (problem) { setError(problem); return; }
    if (list.length === 0) { setError('Informe o material e a quantidade.'); return; }
    setItems(list);
    setCode('');
    setQuantity('1');
    setBusy(true);
    let res = await post(list);

    if (res?.status === 403) {
      const body = await res.clone().json().catch(() => ({}));
      if (body.step_up_required) {
        try {
          await releaseOnPhone('saida-area', { onWaiting: (left) => setWaiting(left ?? 0) });
        } catch (err) {
          setWaiting(null); setBusy(false); setError(err.message); return;
        }
        setWaiting(null);
        res = await post(list);
      }
    }
    setBusy(false);
    if (!res) return;
    if (!res.ok) { setError(await readError(res, 'Não foi possível registrar a saída.')); setTick((n) => n + 1); return; }
    setDone(await res.json());
    setTick((n) => n + 1);
    reset();
  }

  if (!warehouseId) return <p style={{ padding: 24 }}>Selecione um local na barra superior.</p>;

  return (
    <div>
      <PageHeader title={`Registrar Saída · ${warehouse?.warehouse_name || ''}`} />
      <p className="settings-note">
        A matrícula traz o funcionário, a coordenação e o CC; o código traz o material e o custo. A baixa sai do estoque desta área e cada entrega pede a confirmação no app SEA do seu celular.
      </p>

      {done && (
        <div className="tag tag-success" role="status" style={{ display: 'block', padding: 12, marginBottom: 12 }}>
          Saída nº {done.saida_id} registrada: {done.itens.map((i) => `${i.quantidade} ${i.uom || ''} ${i.material_code}`).join(', ')} para {done.funcionario}
          {done.custo_total ? ` · ${formatMoney(done.custo_total)}` : ''}.
        </div>
      )}
      {error && <div className="form-error" role="alert" style={{ marginBottom: 12 }}>{error}</div>}
      {waiting !== null && (
        <div className="tag tag-warning" role="status" style={{ display: 'block', padding: 12, marginBottom: 12 }}>
          Confirme a entrega no app SEA do seu celular{waiting ? ` (${waiting} s)` : ''}…
        </div>
      )}

      <div className="card" style={{ marginBottom: 16 }}>
        <div className="card-title">Funcionário</div>
        <div className="form-row">
          <div className="form-group">
            <label htmlFor="saida-matricula">Matrícula</label>
            <input
              id="saida-matricula" ref={matriculaRef} className="form-input mono" autoFocus inputMode="numeric"
              value={matricula} onChange={(e) => { setMatricula(e.target.value); setPerson(null); }}
              onBlur={() => { if (matricula.trim() && matricula.trim() !== lookedUp.current) findPerson(); }}
              onKeyDown={(e) => { if (e.key === 'Enter') { e.preventDefault(); findPerson(); } }}
            />
          </div>
          {person && (
            <>
              <div className="form-group"><span className="detail-label">Funcionário</span><div><strong>{person.nome}</strong></div></div>
              <div className="form-group"><span className="detail-label">Coordenação</span><div>{person.coordenacao || '-'}</div></div>
              <div className="form-group"><span className="detail-label">CC</span><div className="mono">{person.centro_custo || '-'}</div></div>
            </>
          )}
        </div>
        {person?.ultimas_entregas?.length > 0 && (
          <p className="settings-note" style={{ marginTop: 4 }}>
            Últimas entregas: {person.ultimas_entregas.map((u) => `${formatDate(u.data)} ${u.quantidade} × ${u.descricao}`).join(' · ')}
          </p>
        )}
        {newPerson && (
          <div role="group" aria-label="Cadastrar funcionário">
            <p className="settings-note">Matrícula {matricula.trim()} não cadastrada. Cadastre agora:</p>
            <div className="form-row">
              <div className="form-group">
                <label htmlFor="novo-nome">Nome *</label>
                <input id="novo-nome" className="form-input" value={newPerson.nome} onChange={(e) => setNewPerson({ ...newPerson, nome: e.target.value })} />
              </div>
              <div className="form-group">
                <label htmlFor="novo-coord">Coordenação</label>
                <input id="novo-coord" className="form-input" value={newPerson.coordenacao} onChange={(e) => setNewPerson({ ...newPerson, coordenacao: e.target.value })} />
              </div>
              <div className="form-group">
                <label htmlFor="novo-cc">CC</label>
                <input id="novo-cc" className="form-input mono" value={newPerson.centro_custo} onChange={(e) => setNewPerson({ ...newPerson, centro_custo: e.target.value })} />
              </div>
            </div>
            <button type="button" className="btn" onClick={savePerson}>Cadastrar funcionário</button>
          </div>
        )}
      </div>

      <div className="card" style={{ marginBottom: 16 }}>
        <div className="card-title">Materiais</div>
        <div className="form-row" style={{ alignItems: 'flex-end' }}>
          <div className="form-group" style={{ flex: 3 }}>
            <label htmlFor="saida-material">Material (código ou descrição)</label>
            <input
              id="saida-material" ref={codeRef} className="form-input" list="saida-materiais" value={code}
              onChange={(e) => setCode(e.target.value)}
              onKeyDown={(e) => { if (e.key === 'Enter') { e.preventDefault(); addItem(); } }}
            />
            <datalist id="saida-materiais">
              {stock.filter((m) => free(m) > 0).map((m) => (
                <option key={m.code} value={`${m.code} — ${m.description}`}>{`Saldo ${free(m)} ${m.uom || ''}`}</option>
              ))}
            </datalist>
          </div>
          <div className="form-group" style={{ flex: 1 }}>
            <label htmlFor="saida-qtd">Qtd</label>
            <input
              id="saida-qtd" className="form-input" inputMode="numeric" value={quantity}
              onChange={(e) => setQuantity(e.target.value)}
              onKeyDown={(e) => { if (e.key === 'Enter') { e.preventDefault(); addItem(); } }}
            />
          </div>
          <div className="form-group">
            <button type="button" className="btn" onClick={addItem}>Adicionar</button>
          </div>
        </div>

        {items.length > 0 && (
          <table className="lines-table">
            <thead><tr><th>Código</th><th>Descrição do material</th><th>Qtd</th><th>Custo unitário</th><th>Custo bruto</th><th /></tr></thead>
            <tbody>
              {items.map((i) => (
                <tr key={i.material_code}>
                  <td className="mono">{i.material_code}</td>
                  <td>{i.description}</td>
                  <td>{i.quantity} {i.uom || ''}</td>
                  <td>{formatMoney(i.valor_unitario)}</td>
                  <td>{i.valor_unitario == null ? '-' : formatMoney(i.valor_unitario * i.quantity)}</td>
                  <td><button type="button" className="btn btn-sm" aria-label={`Tirar ${i.material_code}`} onClick={() => setItems((l) => l.filter((x) => x.material_code !== i.material_code))}>&times;</button></td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
        <div className="form-group" style={{ marginTop: 12 }}>
          <label htmlFor="saida-obs">Obs.</label>
          <input id="saida-obs" className="form-input" maxLength={500} value={obs} onChange={(e) => setObs(e.target.value)} />
        </div>
        <div style={{ display: 'flex', alignItems: 'center', gap: 12, marginTop: 12 }}>
          <button type="button" className="btn btn-primary" disabled={busy} onClick={submit}>
            {busy ? 'Registrando…' : 'Registrar saída'}
          </button>
          {items.length > 0 && <span>Custo total <strong>{formatMoney(total)}</strong></span>}
          <button type="button" className="btn btn-sm" style={{ marginLeft: 'auto' }} onClick={() => { reset(); setError(''); setDone(null); }}>Limpar</button>
        </div>
      </div>
    </div>
  );
}
