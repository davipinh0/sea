import { createContext, useContext, useState, useEffect } from 'react';
import { api } from './api.js';
import { friendlyError } from './utils/friendlyError.js';
import {
  ANOTHER_TAB_MESSAGE, DUPLICATE_MESSAGE, IDLE_MESSAGE, RELOAD_MESSAGE, TAKEOVER_MESSAGE, announceLogout,
  announceTakeover, askOtherTabs, clearTabSession, hasPageSession, hasTabSession,
  isDuplicateTab, isReload, listenOtherTabs, markTabSession, setLoginFlash, watchIdle,
} from './utils/sessionGuard.js';
import { isTerminalAccount } from './utils/permissions.js';

const AuthContext = createContext(null);

export function AuthProvider({ children }) {
  const [user, setUser] = useState(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {

    let cancelled = false;
    (async () => {
      try {
        const res = await api.get('/auth/me');
        if (cancelled || !res || !res.ok) return;

        if (hasPageSession()) {
          const data = await res.json();
          if (!cancelled) setUser(data);
          return;
        }
        if (!isReload() && hasTabSession() && await isDuplicateTab()) {
          clearTabSession();
          setLoginFlash(DUPLICATE_MESSAGE);
          return;
        }
        if (!isReload() && !hasTabSession() && await askOtherTabs()) {
          setLoginFlash(ANOTHER_TAB_MESSAGE);
          return;
        }

        const reloaded = hasTabSession() || isReload();
        clearTabSession();
        if (reloaded) setLoginFlash(RELOAD_MESSAGE);
        await api.post('/auth/logout', {});
      } catch {

      } finally {
        if (!cancelled) setLoading(false);
      }
    })();
    return () => { cancelled = true; };
  }, []);

  useEffect(() => {
    const onShow = (event) => { if (event.persisted) window.location.reload(); };
    window.addEventListener('pageshow', onShow);
    return () => window.removeEventListener('pageshow', onShow);
  }, []);

  useEffect(() => {
    if (!user) return undefined;
    const stopTabs = listenOtherTabs({
      onLogout: () => { clearTabSession(); setUser(null); },
      onTakeover: () => { clearTabSession(); setLoginFlash(TAKEOVER_MESSAGE); setUser(null); },
    });

    const stopIdle = isTerminalAccount(user) ? () => {} : watchIdle({
      onIdle: async () => {
        setLoginFlash(IDLE_MESSAGE);
        await endSession();
        window.location.replace('/login');
      },
      onKeepAlive: () => { api.get('/auth/me').catch(() => {}); },
    });
    return () => { stopTabs(); stopIdle(); };
  }, [user]);

  async function refreshUser() {
    const res = await api.get('/auth/me');
    if (res && res.ok) {
      const data = await res.json();
      setUser(data);
      return data;
    }
    return null;
  }

  async function login(username, password, method = 'local') {
    const res = await api.post('/auth/login', method === 'ad' ? { username, password, method } : { username, password });
    if (res && res.status === 202) {
      return { approval: await res.json() };
    }
    if (!res || !res.ok) {
      const data = res ? await res.json().catch(() => ({})) : {};

      const failure = new Error(data.user_facing && data.error ? data.error : friendlyError(data, 'Falha no login. Tente novamente.'));
      failure.userFacing = Boolean(data.user_facing && data.error);
      throw failure;
    }
    return finishLogin(await res.json());
  }

  async function finishLogin(data) {

    const me = await api.get('/auth/me');
    const full = me && me.ok ? await me.json() : data.user;
    markTabSession();
    announceTakeover();
    setUser(full);
    return full;
  }

  async function endSession() {
    clearTabSession();
    announceLogout();
    try {
      await api.post('/auth/logout', {});
    } catch {

    }
  }

  async function logout() {
    try {
      await endSession();
    } finally {
      setUser(null);
    }
  }

  return (
    <AuthContext.Provider value={{ user, loading, login, finishLogin, logout, refreshUser }}>
      {children}
    </AuthContext.Provider>
  );
}

export function useAuth() {
  return useContext(AuthContext);
}
