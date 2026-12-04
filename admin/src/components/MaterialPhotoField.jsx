import { useRef, useState } from 'react';
import { api } from '../api.js';
import { ACCEPTED, fitJpeg, materialPhotoUrl } from '../utils/materialPhoto.js';
import { readError } from '../utils/sea.js';

export default function MaterialPhotoField({ code, version, onChanged }) {
  const input = useRef(null);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState(null);
  const url = materialPhotoUrl(code, version);

  async function choose(event) {
    const file = event.target.files?.[0];
    event.target.value = '';
    if (!file) return;
    if (!ACCEPTED.includes(file.type)) {
      setMessage({ error: true, text: 'Formato não aceito. Use uma foto JPG, PNG ou WEBP.' });
      return;
    }
    setBusy(true);
    setMessage(null);
    try {
      const image = await fitJpeg(file);
      const res = await api.put(`/sea/catalogo/${encodeURIComponent(code)}/foto`, { image });
      if (res?.ok) {
        onChanged((await res.json()).photo_version);
        setMessage({ text: 'Foto salva.' });
      } else {
        setMessage({ error: true, text: await readError(res, 'Não foi possível salvar a foto.') });
      }
    } catch {
      setMessage({ error: true, text: 'Não foi possível abrir essa imagem. Escolha outra foto.' });
    } finally {
      setBusy(false);
    }
  }

  async function remove() {
    setBusy(true);
    setMessage(null);
    const res = await api.delete(`/sea/catalogo/${encodeURIComponent(code)}/foto`);
    setBusy(false);
    if (res?.ok) {
      onChanged(null);
      setMessage({ text: 'Foto removida.' });
    } else {
      setMessage({ error: true, text: await readError(res, 'Não foi possível remover a foto.') });
    }
  }

  return (
    <div className="form-group">
      <label>Foto do material</label>
      <div className="material-photo-row">
        {url
          ? <img className="material-photo material-photo-small" src={url} alt={`Foto do material ${code}`} />
          : <div className="material-photo-empty material-photo-small">Sem foto</div>}
        <div className="user-photo-actions">
          <input ref={input} type="file" accept={ACCEPTED.join(',')} onChange={choose} hidden aria-label="Arquivo da foto do material" />
          <button type="button" className="btn btn-sm" disabled={busy} onClick={() => input.current?.click()}>
            {busy ? 'Salvando…' : version ? 'Trocar foto' : 'Colocar foto'}
          </button>
          {version && <button type="button" className="btn btn-sm" disabled={busy} onClick={remove}>Remover foto</button>}
        </div>
      </div>
      {message && <div className={message.error ? 'form-error' : 'settings-note'} role={message.error ? 'alert' : 'status'}>{message.text}</div>}
      <div className="settings-note">A foto é salva na hora e aparece no Estoque quando o material é aberto pelo código.</div>
    </div>
  );
}
