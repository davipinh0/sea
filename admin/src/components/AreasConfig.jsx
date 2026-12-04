import { useEffect, useState } from 'react';
import { api } from '../api.js';
import { useAuth } from '../auth.jsx';
import { useWarehouse } from '../warehouse.jsx';
import { releaseOnPhone } from '../utils/phoneRelease.js';
import { LOAN_TYPE, applyAreaCatalog, readError } from '../utils/sea.js';

const STEP_UP = 'alteracao';
const EMPTY = { codigo: '', nome: '', endereco: '', tipos: [] };

async function withPhone(send) {
  let res = await send();
  if (res?.status === 403) {
    const body = await res.clone().json().catch(() => ({}));
    if (body.step_up_required) {
      await releaseOnPhone(STEP_UP);
      res = await send();
    }
  }
  return res;
}

export default function AreasConfig() {
  const { user } = useAuth();
  const { reloadWarehouses } = useWarehouse();
  const isAdmin = user?.role === 'ADMIN';
  const [data, setData] = useState(null);
  const [tick, setTick] = useState(0);
  const [form, setForm] = useState(null);
  const [newType, setNewType] = useState('');
  const [message, setMessage] = useState(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let cancelled = false;
    api.get('/sea/areas').then(async (res) => {
      if (cancelled || !res?.ok) return;
      const json = await res.json();
      if (cancelled) return;
      const clean = { areas: Array.isArray(json?.areas) ? json.areas : [], tipos: Array.isArray(json?.tipos) ? json.tipos : [] };
      applyAreaCatalog(clean);
      setData(clean);
    });
    return () => { cancelled = true; };
  }, [tick]);

  const typeName = (code) => data?.tipos.find((t) => t.codigo === code)?.nome || code;

  async function addType() {
    const nome = newType.trim();
    if (nome.length < 2) { setMessage({ error: true, text: 'Informe o nome do tipo de material.' }); return; }
    setMessage(null); setBusy(true);
    try {
      const res = await withPhone(() => api.post('/sea/areas/tipos', { nome }));
      if (!res) return;
      if (!res.ok) { setMessage({ error: true, text: await readError(res, 'Não foi possível criar o tipo.') }); return; }
      const created = await res.json();
      setNewType('');
      setForm((f) => (f ? { ...f, tipos: [...f.tipos, created.codigo] } : f));
      setMessage({ text: `Tipo ${created.nome} criado.` });
      setTick((n) => n + 1);
    } catch (err) {
      setMessage({ error: true, text: err.message });
    } finally {
      setBusy(false);
    }
  }

  async function createArea() {
    const body = { codigo: form.codigo.trim().toUpperCase(), nome: form.nome.trim(), tipos: form.tipos, endereco: form.endereco.trim() || null };
    if (!/^[A-Z][A-Z0-9]{1,9}$/.test(body.codigo)) { setMessage({ error: true, text: 'Código: de 2 a 10 letras e números, começando por letra.' }); return; }
    if (body.nome.length < 2) { setMessage({ error: true, text: 'Informe o nome da área.' }); return; }
    if (body.tipos.length === 0) { setMessage({ error: true, text: 'Escolha pelo menos um tipo de material.' }); return; }
    setMessage(null); setBusy(true);
    try {
      const res = await withPhone(() => api.post('/sea/areas', body));
      if (!res) return;
      if (!res.ok) { setMessage({ error: true, text: await readError(res, 'Não foi possível criar a área.') }); return; }
      const created = await res.json();
      setForm(null);
      setMessage({ text: `Área ${created.nome} criada, com o local ${created.codigo}. Dê acesso a ela em Gerenciar Acessos.` });
      setTick((n) => n + 1);
      reloadWarehouses?.();
    } catch (err) {
      setMessage({ error: true, text: err.message });
    } finally {
      setBusy(false);
    }
  }

  function toggleType(code) {
    setForm((f) => ({ ...f, tipos: f.tipos.includes(code) ? f.tipos.filter((t) => t !== code) : [...f.tipos, code] }));
  }

  return (
    <div className="settings-section">
      <h3>Áreas</h3>
      <p className="settings-note">Áreas separadas dos materiais de ordem, como a Sala de EPI e a Ferramentaria. Cada área tem os seus tipos de material; só Ferramenta sai por empréstimo, os outros saem pelo Registrar Saída.</p>
      {message && <div className={message.error ? 'form-error' : 'tag tag-success'} role={message.error ? 'alert' : 'status'} style={{ display: 'block', padding: 10, marginBottom: 12 }}>{message.text}</div>}
      {!data ? <p className="settings-note">Carregando…</p> : (
        <table className="lines-table" style={{ marginBottom: 12 }}>
          <thead><tr><th>Área</th><th>Local</th><th>Tipos de material</th></tr></thead>
          <tbody>
            {data.areas.map((a) => (
              <tr key={a.codigo}>
                <td>{a.nome}</td>
                <td className="mono">{a.locais.map((l) => l.warehouse_code).join(', ') || '-'}</td>
                <td>{a.tipos.map(typeName).join(', ')}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}

      {isAdmin && data && !form && (
        <button type="button" className="btn btn-sm" onClick={() => { setMessage(null); setForm(EMPTY); }}>Nova área</button>
      )}
      {isAdmin && data && form && (
        <div className="card" style={{ marginTop: 8 }}>
          <div className="card-title">Nova área</div>
          <div className="form-row">
            <div className="form-group" style={{ flex: 2 }}>
              <label htmlFor="area-nome">Nome</label>
              <input id="area-nome" className="form-input" maxLength={60} value={form.nome} onChange={(e) => setForm({ ...form, nome: e.target.value })} />
            </div>
            <div className="form-group" style={{ flex: 1 }}>
              <label htmlFor="area-codigo">Código do local</label>
              <input id="area-codigo" className="form-input mono" maxLength={10} value={form.codigo} onChange={(e) => setForm({ ...form, codigo: e.target.value.toUpperCase() })} />
            </div>
          </div>
          <div className="form-group">
            <label htmlFor="area-endereco">Localização</label>
            <input id="area-endereco" className="form-input" maxLength={200} value={form.endereco} onChange={(e) => setForm({ ...form, endereco: e.target.value })} />
          </div>
          <fieldset className="form-group" style={{ border: 0, padding: 0 }}>
            <legend className="detail-label">Tipos de material</legend>
            <div style={{ display: 'flex', flexWrap: 'wrap', gap: 12 }}>
              {data.tipos.map((t) => (
                <label key={t.codigo} style={{ display: 'inline-flex', gap: 6, alignItems: 'center' }}>
                  <input type="checkbox" checked={form.tipos.includes(t.codigo)} onChange={() => toggleType(t.codigo)} />
                  {t.nome}{t.codigo === LOAN_TYPE ? ' (empréstimo)' : ''}
                </label>
              ))}
            </div>
          </fieldset>
          <div className="form-row" style={{ alignItems: 'flex-end' }}>
            <div className="form-group" style={{ flex: 2 }}>
              <label htmlFor="area-novo-tipo">Novo tipo de material</label>
              <input id="area-novo-tipo" className="form-input" maxLength={40} value={newType} onChange={(e) => setNewType(e.target.value)}
                onKeyDown={(e) => { if (e.key === 'Enter') { e.preventDefault(); addType(); } }} />
            </div>
            <div className="form-group">
              <button type="button" className="btn btn-sm" disabled={busy} onClick={addType}>Criar tipo</button>
            </div>
          </div>
          <div style={{ display: 'flex', gap: 8 }}>
            <button type="button" className="btn" disabled={busy} onClick={() => setForm(null)}>Cancelar</button>
            <button type="button" className="btn btn-primary" disabled={busy} onClick={createArea}>{busy ? 'Enviando…' : 'Criar área'}</button>
          </div>
        </div>
      )}
    </div>
  );
}
