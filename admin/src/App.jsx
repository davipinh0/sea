import { Routes, Route, Navigate, useLocation } from 'react-router-dom';
import { useAuth } from './auth.jsx';
import ErrorBoundary from './components/ErrorBoundary.jsx';
import Layout from './components/Layout.jsx';
import SectionTabs from './components/SectionTabs.jsx';
import { canSee, isTerminalAccount, TERMINAL_PAGE } from './utils/permissions.js';
import { useWarehouse } from './warehouse.jsx';
import { RECEBIMENTO_CODE, isAreaWarehouse } from './utils/sea.js';
import Login from './pages/Login.jsx';
import ChangePassword from './pages/ChangePassword.jsx';
import MeusAcessos from './pages/MeusAcessos.jsx';
import Painel from './pages/Painel.jsx';
import EstoqueSP12 from './pages/EstoqueSP12.jsx';
import EstoqueArea from './pages/EstoqueArea.jsx';
import RegistrarSaida from './pages/RegistrarSaida.jsx';
import Emprestimo from './pages/Emprestimo.jsx';
import HistoricoArea from './pages/HistoricoArea.jsx';
import Items from './pages/Items.jsx';
import Bins from './pages/Bins.jsx';
import AuditLog from './pages/AuditLog.jsx';
import RecebimentoOT from './pages/RecebimentoOT.jsx';
import BaseSap from './pages/BaseSap.jsx';
import ArmazenagemSP12 from './pages/ArmazenagemSP12.jsx';
import PurchaseOrders from './pages/PurchaseOrders.jsx';
import Retirada from './pages/Retirada.jsx';
import ProcessGate from './components/ProcessGate.jsx';
import ChangeConfirmDialog from './components/ChangeConfirmDialog.jsx';
import TerminalRetirada from './pages/TerminalRetirada.jsx';
import TerminalInicio from './pages/TerminalInicio.jsx';
import Users from './pages/Users.jsx';
import Settings from './pages/Settings.jsx';
import Imports from './pages/Imports.jsx';
import ExportacaoDados from './pages/ExportacaoDados.jsx';
import IntegracaoSap from './pages/IntegracaoSap.jsx';
import CadastroMateriais from './pages/CadastroMateriais.jsx';

const ESTOQUE_TABS = [
  { to: 'sp12', label: 'Visão Geral', pageKey: 'inventory' },
  { to: 'materiais', label: 'Materiais', pageKey: 'items' },
  { to: 'enderecos', label: 'Endereços', pageKey: 'bins' },
];

const AREA_ESTOQUE_TABS = [
  { to: 'area', label: 'Estoque', pageKeys: ['area-acesso', 'area-saida'] },
  { to: 'enderecos', label: 'Endereços', pageKey: 'bins' },
];

function EstoqueSection() {
  const { warehouse } = useWarehouse();
  return <SectionTabs basePath="/estoque" tabs={isAreaWarehouse(warehouse) ? AREA_ESTOQUE_TABS : ESTOQUE_TABS} />;
}

function OnlyOrderLocation({ children }) {
  const { warehouse } = useWarehouse();
  return isAreaWarehouse(warehouse) ? <Navigate to="/estoque" replace /> : children;
}

function OnlyArea({ children, fallback = '/estoque' }) {
  const { warehouse } = useWarehouse();
  if (warehouse && !isAreaWarehouse(warehouse)) return <Navigate to={fallback} replace />;
  return children;
}

const RECEBIMENTO_TABS = [
  { to: 'ordem', label: 'Recebimento de Ordem', pageKey: 'receiving' },
  { to: 'armazenagem', label: 'Armazenagem', pageKey: 'putaway' },
  { to: 'ots', label: 'OTs', pageKey: 'purchase-orders' },
  { to: 'base-sap', label: 'SAP', pageKey: 'receiving' },
];

function ProtectedRoute({ children }) {
  const { user, loading } = useAuth();
  const location = useLocation();
  if (loading) return null;
  if (!user) return <Navigate to="/login" replace />;

  if (user.must_change_password && location.pathname !== '/change-password') {
    return <Navigate to="/change-password" replace />;
  }
  if (isTerminalAccount(user) && !TERMINAL_PATHS.has(location.pathname)) {
    return <Navigate to="/retirada" replace />;
  }
  return children;
}

const TERMINAL_PATHS = new Set(['/retirada', '/retirada/terminal', '/change-password']);

function RetiradaPage() {
  const { user } = useAuth();
  const { warehouse } = useWarehouse();
  if (isTerminalAccount(user)) return <TerminalInicio />;

  if (isAreaWarehouse(warehouse)) return <Navigate to="/" replace />;
  return (
    <RequirePage pageKeys={WITHDRAWAL_PAGES}>
      <ProcessGate purpose="retirada" label="Retirada"><Retirada /></ProcessGate>
    </RequirePage>
  );
}

function OnlyAtRecebimento({ children }) {
  const { warehouse } = useWarehouse();
  if (warehouse && warehouse.warehouse_code !== RECEBIMENTO_CODE) return <Navigate to="/" replace />;
  return children;
}

function RequirePage({ pageKey, pageKeys, children }) {
  const { user } = useAuth();
  const keys = pageKeys || [pageKey];
  return keys.some((key) => canSee(user, key)) ? children : <Navigate to="/" replace />;
}

const WITHDRAWAL_PAGES = ['retirada', 'retirada-avaliar', 'retirada-fazer'];

function page(element, fallbackMessage) {
  return <ErrorBoundary fallbackMessage={fallbackMessage}>{element}</ErrorBoundary>;
}

export default function App() {
  return (
    <>
    <Routes>
      <Route path="/login" element={<Login />} />

      <Route
        path="/retirada/terminal"
        element={page(
          <ProtectedRoute><RequirePage pageKey={TERMINAL_PAGE}><TerminalRetirada /></RequirePage></ProtectedRoute>,
          'Não foi possível carregar o terminal de retirada.',
        )}
      />
      <Route element={<ProtectedRoute><Layout /></ProtectedRoute>}>
        <Route path="/change-password" element={page(<ChangePassword />, 'Não foi possível carregar a troca de senha.')} />
        <Route path="/acessos" element={page(<MeusAcessos />, 'Não foi possível carregar os seus acessos.')} />
        <Route path="/" element={page(<Painel />, 'Não foi possível carregar o painel.')} />

        <Route path="/estoque" element={page(<EstoqueSection />, 'Não foi possível carregar o estoque.')}>
          <Route path="sp12" element={<OnlyOrderLocation><EstoqueSP12 /></OnlyOrderLocation>} />
          <Route path="materiais" element={<OnlyOrderLocation><Items /></OnlyOrderLocation>} />
          <Route path="area" element={<OnlyArea><EstoqueArea /></OnlyArea>} />
          <Route path="enderecos" element={<Bins />} />
          <Route path="historico" element={<Navigate to="/auditoria" replace />} />
        </Route>

        <Route path="/recebimento" element={page(<OnlyAtRecebimento><SectionTabs basePath="/recebimento" tabs={RECEBIMENTO_TABS} /></OnlyAtRecebimento>, 'Não foi possível carregar o recebimento.')}>
          <Route path="ordem" element={<ProcessGate purpose="recebimento" label="Recebimento"><RecebimentoOT /></ProcessGate>} />
          <Route path="armazenagem" element={<ProcessGate purpose="armazenagem" label="Armazenagem"><ArmazenagemSP12 /></ProcessGate>} />
          <Route path="ots" element={<PurchaseOrders />} />
          <Route path="base-sap" element={<BaseSap />} />
        </Route>

        <Route path="/retirada" element={page(<RetiradaPage />, 'Não foi possível carregar a retirada.')} />

        <Route path="/area/saida" element={page(<OnlyArea fallback="/"><RequirePage pageKey="area-saida"><RegistrarSaida /></RequirePage></OnlyArea>, 'Não foi possível carregar a saída.')} />
        <Route path="/area/emprestimo" element={page(<OnlyArea fallback="/"><RequirePage pageKeys={['area-acesso', 'area-saida']}><Emprestimo /></RequirePage></OnlyArea>, 'Não foi possível carregar o empréstimo.')} />
        <Route path="/area/historico" element={page(<OnlyArea fallback="/"><RequirePage pageKeys={['area-acesso', 'area-saida']}><HistoricoArea /></RequirePage></OnlyArea>, 'Não foi possível carregar o histórico.')} />

        <Route path="/users" element={page(<RequirePage pageKey="users"><Users /></RequirePage>, 'Não foi possível carregar os usuários.')} />
        <Route path="/settings" element={page(<RequirePage pageKey="settings"><Settings /></RequirePage>, 'Não foi possível carregar as configurações.')} />
        <Route path="/cadastro-materiais" element={page(<RequirePage pageKey="material-catalog"><CadastroMateriais /></RequirePage>, 'Não foi possível carregar o cadastro de materiais.')} />
        <Route path="/imports" element={page(<RequirePage pageKey="imports"><Imports /></RequirePage>, 'Não foi possível carregar a importação.')} />

        <Route path="/inventory" element={<Navigate to="/estoque/sp12" replace />} />
        <Route path="/items" element={<Navigate to="/estoque/materiais" replace />} />
        <Route path="/bins" element={<Navigate to="/estoque/enderecos" replace />} />
        <Route path="/integracao-sap" element={page(<RequirePage pageKey="integracao-sap"><IntegracaoSap /></RequirePage>, 'Não foi possível carregar a integração SAP.')} />
        <Route path="/exportacao" element={page(<RequirePage pageKey="exportacao"><ExportacaoDados /></RequirePage>, 'Não foi possível carregar a exportação.')} />
        <Route path="/audit-log" element={<Navigate to="/auditoria" replace />} />

        <Route path="/auditoria" element={page(<RequirePage pageKey="audit-log"><ProcessGate purpose="historico" label="Log de auditoria"><AuditLog /></ProcessGate></RequirePage>, 'Não foi possível carregar o log de auditoria.')} />
        <Route path="/receiving" element={<Navigate to="/recebimento/ordem" replace />} />

        <Route path="/expedicao" element={<Navigate to="/recebimento" replace />} />
        <Route path="/expedicao/recebimento" element={<Navigate to="/recebimento/ordem" replace />} />
        <Route path="/expedicao/armazenagem" element={<Navigate to="/recebimento/armazenagem" replace />} />
        <Route path="/expedicao/ots" element={<Navigate to="/recebimento/ots" replace />} />
        <Route path="/expedicao/base-sap" element={<Navigate to="/recebimento/base-sap" replace />} />
        <Route path="/putaway" element={<Navigate to="/recebimento/armazenagem" replace />} />
        <Route path="/purchase-orders" element={<Navigate to="/recebimento/ots" replace />} />
        <Route path="*" element={<Navigate to="/" replace />} />
      </Route>
    </Routes>

    <ChangeConfirmDialog />
    </>
  );
}
