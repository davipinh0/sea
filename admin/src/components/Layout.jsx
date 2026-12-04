import { useEffect, useRef, useState } from 'react';
import { Outlet, useLocation, useNavigate } from 'react-router-dom';
import TopBar from './TopBar.jsx';
import Sidebar from './Sidebar.jsx';
import Modal from './Modal.jsx';
import { useAuth } from '../auth.jsx';
import { reloadIfNewVersion } from '../utils/newVersion.js';

const PERM_POPUP_COOLDOWN_MS = 5000;

const SECTIONS = ['/estoque', '/recebimento'];

const PAGE_LABELS = {
  inventory: 'Estoque > Visão Geral', items: 'Estoque > Materiais', bins: 'Estoque > Endereços',
  zones: 'Estoque > Endereços', 'audit-log': 'Sistema > Log de auditoria',
  receiving: 'Recebimento > Recebimento de Ordem', putaway: 'Recebimento > Armazenagem',
  'purchase-orders': 'Recebimento > Ordens', retirada: 'Retirada', 'retirada-avaliar': 'Retirada',
  'retirada-fazer': 'Retirada', users: 'Sistema > Usuários',
  settings: 'Sistema > Configurações', imports: 'Sistema > Importação de dados',
  exportacao: 'Sistema > Exportação de dados', 'integracao-sap': 'Sistema > Integração SAP',
  'material-catalog': 'Sistema > Cadastro de materiais',
  'area-acesso': 'Sala de EPI e Ferramentaria (acesso)',
  'area-saida': 'Registrar Saída (Sala de EPI e Ferramentaria)',
  warehouses: 'Sistema > Configurações',
};

export default function Layout() {
  const { user } = useAuth();

  const { pathname } = useLocation();
  const navigate = useNavigate();
  useEffect(() => { reloadIfNewVersion(); }, [pathname]);

  const [permError, setPermError] = useState(null);
  const dismissedAt = useRef(0);

  useEffect(() => {
    function onPermDenied(evt) {
      const now = Date.now();
      if (now - dismissedAt.current < PERM_POPUP_COOLDOWN_MS) return;

      setPermError((current) => current || (evt.detail || { page_key: null }));
    }
    window.addEventListener('sea:permission-denied', onPermDenied);
    return () => window.removeEventListener('sea:permission-denied', onPermDenied);
  }, []);

  function dismissPermError() {
    dismissedAt.current = Date.now();
    setPermError(null);
    const section = SECTIONS.find((s) => pathname === s || pathname.startsWith(`${s}/`));
    navigate(section || '/', { replace: true });
  }

  const forced = !!user?.must_change_password;
  return (
    <div className={`app-layout${forced ? ' forced-change' : ''}`}>
      <TopBar forced={forced} />
      {!forced && <Sidebar />}
      <main className="content">

        <div key={pathname} className="page-enter">
          <Outlet />
        </div>
      </main>
      {permError && (
        <Modal
          title="Erro de permissão"
          onClose={dismissPermError}
          footer={
            <button className="btn btn-primary" onClick={dismissPermError}>
              OK
            </button>
          }
        >
          <p style={{ fontSize: 14, marginBottom: 12 }}>
            Você não tem permissão para acessar este recurso.
          </p>
          {permError.page_key && (
            <p style={{ fontSize: 12, color: 'var(--text-secondary)', marginBottom: 12 }}>
              Página: {PAGE_LABELS[permError.page_key] || permError.page_key}
            </p>
          )}
          <p style={{ fontSize: 13 }}>
            Contate um administrador se precisar de acesso.
          </p>
        </Modal>
      )}
    </div>
  );
}
