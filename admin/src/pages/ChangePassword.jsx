import { useState } from 'react';
import PasswordInput from '../components/PasswordInput.jsx';
import { useNavigate } from 'react-router-dom';
import { api } from '../api.js';
import { useAuth } from '../auth.jsx';
import { friendlyError } from '../utils/friendlyError.js';

export default function ChangePassword() {
  const { user, logout } = useAuth();
  const navigate = useNavigate();
  const [currentPassword, setCurrentPassword] = useState('');
  const [newPassword, setNewPassword] = useState('');
  const [confirmPassword, setConfirmPassword] = useState('');
  const [error, setError] = useState('');
  const [submitting, setSubmitting] = useState(false);

  const forced = !!user?.must_change_password;

  async function handleSubmit(e) {
    e.preventDefault();
    setError('');

    if (newPassword !== confirmPassword) {
      setError('As novas senhas não coincidem.');
      return;
    }

    setSubmitting(true);
    const res = await api.post('/auth/change-password', {
      current_password: currentPassword,
      new_password: newPassword,
    });

    if (!res || !res.ok) {
      const data = res ? await res.json().catch(() => ({})) : {};
      setError(friendlyError(data, 'Não foi possível alterar a senha. Tente novamente.'));
      setSubmitting(false);
      return;
    }

    try {
      sessionStorage.setItem(
        'login_flash_message',
        'Password changed. Please sign in with your new password.',
      );
    } catch {

    }
    await logout();
    navigate('/login', { replace: true });
  }

  return (
    <div style={{ padding: 24, maxWidth: 480 }}>
      {forced && (
        <div
          role="alert"
          className="forced-change-banner"
          style={{
            background: '#8e2716',
            color: '#fdf4e3',
            padding: '14px 18px',
            borderRadius: 6,
            marginBottom: 20,
            fontSize: 14,
            lineHeight: 1.4,
          }}
        >
          <strong>Primeiro acesso:</strong> escolha uma nova senha de administrador antes de continuar.
        </div>
      )}

      <h2 style={{ marginTop: 0, marginBottom: 20 }}>Alterar senha</h2>

      {error && <div className="login-error" style={{ marginBottom: 16 }}>{error}</div>}

      <form onSubmit={handleSubmit}>
        <div className="form-group">
          <label htmlFor="senha-atual">Senha atual</label>
          <PasswordInput
            id="senha-atual"
            className="form-input"
            autoComplete="current-password"
            value={currentPassword}
            onChange={(e) => setCurrentPassword(e.target.value)}
            required
            autoFocus
          />
        </div>

        <div className="form-group">
          <label htmlFor="senha-nova">Nova senha</label>
          <PasswordInput
            id="senha-nova"
            className="form-input"
            autoComplete="new-password"
            value={newPassword}
            onChange={(e) => setNewPassword(e.target.value)}
            required
          />
          <div style={{ fontSize: 12, color: 'rgba(0,0,0,0.55)', marginTop: 6 }}>
            Mínimo de 8 caracteres, com uma letra e um dígito. Não pode ser "admin".
          </div>
        </div>

        <div className="form-group">
          <label htmlFor="senha-confirmar">Confirmar nova senha</label>
          <PasswordInput
            id="senha-confirmar"
            className="form-input"
            autoComplete="new-password"
            value={confirmPassword}
            onChange={(e) => setConfirmPassword(e.target.value)}
            required
          />
        </div>

        <div style={{ display: 'flex', gap: 10, marginTop: 20 }}>
          <button type="submit" className="btn btn-primary" disabled={submitting}>
            {submitting ? 'Salvando...' : 'Alterar senha'}
          </button>
          {!forced && (
            <button
              type="button"
              className="btn"
              onClick={() => navigate(-1)}
              disabled={submitting}
            >
              Cancelar
            </button>
          )}
        </div>
      </form>
    </div>
  );
}
