import { NavLink, useLocation } from 'react-router-dom';
import { useState, useEffect } from 'react';
import { api } from '../api.js';
import { useAuth } from '../auth.jsx';
import { useWarehouse } from '../warehouse.jsx';
import { RECEBIMENTO_CODE, areaHasLoans, isAreaWarehouse } from '../utils/sea.js';
import { isTerminalAccount } from '../utils/permissions.js';
import { usePref } from '../prefs/usePref.js';

const NAV = [
  {
    label: 'Operação',
    items: [
      { to: '/', label: 'Painel' },
      { to: '/estoque', label: 'Estoque', pageKeys: ['inventory', 'items', 'bins', 'area-acesso', 'area-saida'] },

      { to: '/area/saida', label: 'Registrar Saída', pageKeys: ['area-saida'], onlyArea: true },
      { to: '/area/emprestimo', label: 'Empréstimo', pageKeys: ['area-acesso', 'area-saida'], onlyArea: true, onlyLoans: true },
      { to: '/area/historico', label: 'Histórico', pageKeys: ['area-acesso', 'area-saida'], onlyArea: true },
      { to: '/recebimento', label: 'Recebimento', pageKeys: ['receiving', 'putaway', 'purchase-orders'], onlyAt: RECEBIMENTO_CODE },
      { to: '/retirada', label: 'Retirada', pageKeys: ['retirada', 'retirada-avaliar', 'retirada-fazer', 'terminal-retirada'], notInArea: true },
    ],
  },
  {
    label: 'Sistema',
    items: [
      { to: '/users', label: 'Usuários', pageKeys: ['users'] },
      { to: '/settings', label: 'Configurações', pageKeys: ['settings'] },
      { to: '/cadastro-materiais', label: 'Cadastro de materiais', pageKeys: ['material-catalog'] },
      { to: '/imports', label: 'Importação de dados', pageKeys: ['imports'] },
      { to: '/exportacao', label: 'Exportação de dados', pageKeys: ['exportacao'] },
      { to: '/integracao-sap', label: 'Integração SAP', pageKeys: ['integracao-sap'] },
      { to: '/auditoria', label: 'Log de auditoria', pageKeys: ['audit-log'] },
    ],
  },
];

function canOpen(user, item) {
  if (isTerminalAccount(user)) return item.to === '/retirada';
  if (!item.pageKeys) return true;
  if (user?.role === 'ADMIN') return true;
  const allowed = user?.allowed_pages;
  return Array.isArray(allowed) && item.pageKeys.some((k) => allowed.includes(k));
}

export default function Sidebar() {
  const location = useLocation();
  const { user } = useAuth();
  const { warehouseId, warehouse } = useWarehouse();
  const [counts, setCounts] = useState({});
  useEffect(() => {
    if (!warehouseId) return;

    api.get(
      `/sea/painel?warehouse_id=${warehouseId}`,
      { silentPermissionDenied: true },
    ).then(async (res) => {
      if (!res || !res.ok) return;
      const data = await res.json();
      setCounts({
        '/recebimento': data.unreceived_ots ?? data.open_ots ?? 0,

        '/retirada': data.pending_withdrawals_all ?? data.pending_withdrawals ?? 0,
      });
    });
  }, [location.pathname, warehouseId]);

  const navGroups = NAV
    .map((group) => ({
      ...group,
      items: group.items.filter((item) => canOpen(user, item)
        && (!item.onlyAt || warehouse?.warehouse_code === item.onlyAt)
        && (!item.notInArea || isTerminalAccount(user) || !isAreaWarehouse(warehouse))
        && (!item.onlyArea || isAreaWarehouse(warehouse))
        && (!item.onlyLoans || areaHasLoans(warehouse?.destino))),
    }))
    .filter((group) => group.items.length > 0);

  const [collapsed, setCollapsed] = usePref('menu.recolhido', {});
  function toggleGroup(label) {
    setCollapsed({ ...(collapsed || {}), [label]: !(collapsed || {})[label] });
  }

  return (
    <nav className="sidebar">
      {navGroups.map((group) => {
        const isCollapsed = !!collapsed[group.label];
        return (
          <div key={group.label} className="sidebar-card">
            <div
              className="sidebar-group-label"
              role="button"
              tabIndex={0}
              aria-expanded={!isCollapsed}
              onClick={() => toggleGroup(group.label)}
              onKeyDown={(e) => {
                if (e.key === 'Enter' || e.key === ' ') {
                  e.preventDefault();
                  toggleGroup(group.label);
                }
              }}
              style={{
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'space-between',
                cursor: 'pointer',
                userSelect: 'none',
              }}
            >
              <span>{group.label}</span>
              <span style={{ fontSize: 10, opacity: 0.7 }} aria-hidden>
                {isCollapsed ? '▸' : '▾'}
              </span>
            </div>
            {!isCollapsed && group.items.map((item) => (
              <NavLink
                key={item.to}
                to={item.to}
                end={item.to === '/'}
                className={({ isActive }) =>
                  `sidebar-link${isActive ? ' active' : ''}`
                }
              >
                <span>{item.label}</span>
                {counts[item.to] > 0 && (
                  <span className="sidebar-badge">{counts[item.to]}</span>
                )}
              </NavLink>
            ))}
          </div>
        );
      })}
    </nav>
  );
}
