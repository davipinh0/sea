import { useState, useRef, useEffect } from 'react';
import { useNavigate } from 'react-router-dom';
import { useAuth } from '../auth.jsx';
import { useWarehouse } from '../warehouse.jsx';
import SeaLogo from './SeaLogo.jsx';
import Notificacoes from './Notificacoes.jsx';
import { currentTheme, setTheme } from '../utils/theme.js';
import { usePref } from '../prefs/usePref.js';
import { photoUrl } from '../utils/userPhoto.js';
import { isTerminalAccount } from '../utils/permissions.js';

export default function TopBar({ forced = false }) {
  const { user, logout } = useAuth();
  const { warehouses, warehouseId, warehouse, setWarehouseId } = useWarehouse();
  const navigate = useNavigate();
  const [showMenu, setShowMenu] = useState(false);

  const [savedTheme, saveTheme] = usePref('tema', null);
  const theme = savedTheme || currentTheme();
  const [showWhPicker, setShowWhPicker] = useState(false);
  const menuRef = useRef(null);
  const whRef = useRef(null);

  const initials = user?.full_name
    ? user.full_name.split(' ').map(n => n[0]).join('').toUpperCase()
    : user?.username?.[0]?.toUpperCase() || '?';

  useEffect(() => {
    function handleClickOutside(e) {
      if (menuRef.current && !menuRef.current.contains(e.target)) {
        setShowMenu(false);
      }
      if (whRef.current && !whRef.current.contains(e.target)) {
        setShowWhPicker(false);
      }
    }
    if (showMenu || showWhPicker) {
      document.addEventListener('mousedown', handleClickOutside);
    }
    return () => document.removeEventListener('mousedown', handleClickOutside);
  }, [showMenu, showWhPicker]);

  function selectWarehouse(id) {
    setWarehouseId(id);
    setShowWhPicker(false);
  }

  const whCode = warehouse?.warehouse_code || warehouse?.code || '...';
  const whName = warehouse?.warehouse_name || warehouse?.name || '';

  return (
    <div className="topbar">
      <div className="topbar-logo">
        <SeaLogo size={28} />
        SEA
      </div>
      {!forced && <div className="topbar-breadcrumb" ref={whRef} style={{ position: 'relative' }}>
        <span
          className="topbar-wh-picker"
          onClick={() => setShowWhPicker(!showWhPicker)}
        >
          <span>/</span> {whName ? `${whCode} - ${whName}` : whCode}
          <svg width="10" height="10" viewBox="0 0 10 10" style={{ marginLeft: 4, opacity: 0.5 }}>
            <path d="M2 4 L5 7 L8 4" stroke="currentColor" strokeWidth="1.2" fill="none" strokeLinecap="round"/>
          </svg>
        </span>
        {showWhPicker && warehouses.length > 0 && (
          <div className="topbar-wh-dropdown">
            {warehouses.map((w) => {
              const wId = w.warehouse_id || w.id;
              const isActive = wId === warehouseId;
              return (
                <div
                  key={wId}
                  className={`topbar-wh-option${isActive ? ' active' : ''}`}
                  onClick={() => selectWarehouse(wId)}
                >
                  <span className="topbar-wh-code">{w.warehouse_code || w.code}</span>
                  <span className="topbar-wh-name">{w.warehouse_name || w.name}</span>
                </div>
              );
            })}
          </div>
        )}
      </div>}
      <div className="topbar-spacer" />
      {!forced && <Notificacoes />}
      <div className="topbar-user" ref={menuRef} style={{ position: 'relative' }}>
        <button
          type="button" className="topbar-avatar" onClick={() => setShowMenu(!showMenu)}
          title={user?.full_name || user?.username} aria-label="Menu do usuário" aria-expanded={showMenu}
        >
          {user?.photo_version
            ? <img className="topbar-avatar-img" src={photoUrl(user.user_id, user.photo_version)} alt="" />
            : initials}
        </button>
        {showMenu && (
          <div className="topbar-dropdown">
            <div className="topbar-dropdown-header">
              <div style={{ fontWeight: 600, fontSize: 13, color: '#fdf4e3' }}>{user?.full_name || user?.username}</div>
              <div style={{ fontSize: 11, color: 'rgba(255,255,255,0.5)' }}>{user?.role}</div>
            </div>
            <div className="topbar-dropdown-divider" />
            {!forced && !isTerminalAccount(user) && (
              <button className="topbar-dropdown-item" onClick={() => { setShowMenu(false); navigate('/acessos'); }}>
                Gerenciar Acessos
              </button>
            )}
            {!forced && !isTerminalAccount(user) && (
              <button type="button" className="topbar-dropdown-item" onClick={() => { setShowMenu(false); navigate('/', { state: { personalizar: Date.now() } }); }}>
                Personalizar painel
              </button>
            )}
            <button
              type="button" className="topbar-dropdown-item"
              onClick={() => saveTheme(setTheme(theme === 'dark' ? 'light' : 'dark'))}
            >
              {theme === 'dark' ? 'Usar tema claro' : 'Usar tema escuro'}
            </button>
            <button className="topbar-dropdown-item" onClick={logout}>
              Sair
            </button>
          </div>
        )}
      </div>
    </div>
  );
}
