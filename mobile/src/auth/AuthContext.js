import React, { createContext, useContext, useState, useEffect, useCallback, useRef } from 'react';
import { AppState, Platform } from 'react-native';
import * as LocalAuthentication from 'expo-local-authentication';
import * as SecureStore from 'expo-secure-store';
import client, { setLogoutHandler, initApiUrl } from '../api/client';
import { BIOMETRIC_USER_KEY, authenticate, sameUser, shouldLock, withoutLock } from './appLock';
import { clearSavedLogin, forgetOtherUser, loadSavedLogin, saveLogin } from './savedLogin';
import { clearIdentityConfirmed } from './identityProof';
import { getDeviceToken } from '../notifications';
import { LOGIN_METHOD_KEY, loginBody } from '../utils/loginMethod';
import {
  clearAllAuth,
  getAuthItem,
  runAuthStorageMigration,
  setAuthItem,
} from './secureStorage';

const AuthContext = createContext(null);

const SESSION_TIMEOUT_MS = 8 * 60 * 60 * 1000;

const LOCK_SUPPORTED = Platform.OS !== 'web';

export function AuthProvider({ children }) {
  const [user, setUser] = useState(null);
  const [warehouseId, setWarehouseId] = useState(null);
  const [isLoading, setIsLoading] = useState(true);
  const appState = useRef(AppState.currentState);
  const [locked, setLocked] = useState(false);

  const lockedRef = useRef(false);
  useEffect(() => { lockedRef.current = locked; }, [locked]);
  const [needsEnrollment, setNeedsEnrollment] = useState(false);
  const lockEnabled = useRef(false);

  const pendingPassword = useRef(null);

  const startLock = useCallback(async (username, { lockNow }) => {
    if (!LOCK_SUPPORTED) return false;
    const registered = sameUser(await getAuthItem(BIOMETRIC_USER_KEY), username);
    lockEnabled.current = registered;
    setNeedsEnrollment(!registered);
    setLocked(registered && lockNow);
    return registered;
  }, []);

  const savePendingPassword = useCallback(async (username) => {
    const password = pendingPassword.current;
    pendingPassword.current = null;
    if (LOCK_SUPPORTED && password) await saveLogin(SecureStore, username, password);
  }, []);

  const logout = useCallback(async () => {

    await client.post('/api/auth/logout', {}, { keepSession: true, timeout: 4000 }).catch(() => {});

    await clearAllAuth();
    clearIdentityConfirmed();
    pendingPassword.current = null;
    lockEnabled.current = false;
    setLocked(false);
    setNeedsEnrollment(false);
    setUser(null);
    setWarehouseId(null);
  }, []);

  useEffect(() => {
    setLogoutHandler(logout);
  }, [logout]);

  const checkSession = useCallback(async () => {
    const timestamp = await getAuthItem('login_timestamp');
    if (timestamp && Date.now() - parseInt(timestamp, 10) > SESSION_TIMEOUT_MS) {
      await logout();
      return false;
    }
    return true;
  }, [logout]);

  useEffect(() => {
    (async () => {
      try {

        await initApiUrl();

        await runAuthStorageMigration();
        const valid = await checkSession();
        if (!valid) {
          setIsLoading(false);
          return;
        }
        const token = await getAuthItem('jwt_token');
        const userData = await getAuthItem('user_data');
        const wId = await getAuthItem('warehouse_id');
        if (token && userData) {
          const saved = JSON.parse(userData);
          await startLock(saved.username, { lockNow: true });
          setUser(saved);
          setWarehouseId(wId ? parseInt(wId, 10) : null);
        }
      } catch {
        await logout();
      } finally {
        setIsLoading(false);
      }
    })();
  }, []);

  useEffect(() => {
    const sub = AppState.addEventListener('change', (nextState) => {
      if (appState.current.match(/inactive|background/) && nextState === 'active') {
        checkSession();
      }
      if (shouldLock(nextState, { enabled: lockEnabled.current })) setLocked(true);
      appState.current = nextState;
    });
    return () => sub.remove();
  }, [checkSession]);

  const login = async (username, password, method) => {
    pendingPassword.current = LOCK_SUPPORTED ? password : null;
    const chosen = method || (await getAuthItem(LOGIN_METHOD_KEY)) || 'local';
    const deviceToken = await getDeviceToken();
    const resp = await client.post('/api/auth/login', loginBody(username, password, chosen, deviceToken));
    await setAuthItem(LOGIN_METHOD_KEY, chosen);
    if (resp.status === 202) return { approval: resp.data };
    await completeLogin(resp.data);
    return {};
  };

  const completeLogin = async ({ token, user: userData }) => {
    await setAuthItem('jwt_token', token);

    await setAuthItem('user_data', JSON.stringify(userData));
    await setAuthItem('login_timestamp', String(Date.now()));

    const registered = await startLock(userData.username, { lockNow: false });
    if (LOCK_SUPPORTED) {

      await forgetOtherUser(SecureStore, userData.username);

      if (registered) await savePendingPassword(userData.username);
    }
    setUser(userData);

  };

  const savedLoginUser = useCallback(async () => {
    if (!LOCK_SUPPORTED) return null;
    const saved = await loadSavedLogin(SecureStore, await getAuthItem(BIOMETRIC_USER_KEY));
    return saved?.username ?? null;
  }, []);

  const loginWithSavedPassword = async () => {
    const result = await withoutLock(() => authenticate(LocalAuthentication, {
      promptMessage: 'Entrar no SEA',
      cancelLabel: 'Digitar a senha',
      disableDeviceFallback: false,
    }));
    if (!result.success) return { biometric: result };
    const saved = await loadSavedLogin(SecureStore, await getAuthItem(BIOMETRIC_USER_KEY));
    if (!saved) return { missing: true };
    try {
      return await login(saved.username, saved.password);
    } catch (err) {
      if (err.response?.status === 401) await clearSavedLogin(SecureStore);
      throw err;
    }
  };

  const enrollFingerprint = useCallback(async () => {
    const result = await withoutLock(() => authenticate(LocalAuthentication, {
      promptMessage: 'Ativar o bloqueio do SEA',
      cancelLabel: 'Cancelar',
      disableDeviceFallback: false,
    }));
    if (!result.success) return result;
    await setAuthItem(BIOMETRIC_USER_KEY, user?.username || '');
    lockEnabled.current = true;
    setNeedsEnrollment(false);
    if (user?.username) await savePendingPassword(user.username);
    return { success: true };
  }, [user, savePendingPassword]);

  const unlockWithFingerprint = useCallback(async () => {
    if (!lockedRef.current) return { success: true };
    const result = await withoutLock(() => authenticate(LocalAuthentication, {
      promptMessage: 'Desbloquear o SEA',
      cancelLabel: 'Usar senha do SEA',

      disableDeviceFallback: false,
    }));
    if (result.success) setLocked(false);
    return result;
  }, []);

  const unlockWithPassword = useCallback(async (password) => {
    const deviceToken = await getDeviceToken();
    const method = user?.auth_source === 'AD' ? 'ad' : 'local';
    const resp = await client.post(
      '/api/auth/login',
      loginBody(user?.username, password, method, deviceToken),
      { keepSession: true },
    );
    if (resp.status === 202 || !resp.data?.token) {
      throw Object.assign(new Error('not trusted'), {
        userMessage: 'Este celular não está cadastrado para confirmar logins. Desbloqueie com a digital ou o PIN do celular.',
      });
    }
    await setAuthItem('jwt_token', resp.data.token);
    await setAuthItem('login_timestamp', String(Date.now()));

    if (LOCK_SUPPORTED && lockEnabled.current && user?.username) {
      await saveLogin(SecureStore, user.username, password);
    }
    setLocked(false);
  }, [user]);

  const switchWarehouse = async (newWarehouseId) => {
    setWarehouseId(newWarehouseId);
    await setAuthItem('warehouse_id', String(newWarehouseId));
  };

  const completePasswordChange = useCallback(async (newPassword) => {

    if (LOCK_SUPPORTED && newPassword) {
      if (lockEnabled.current && user?.username) await saveLogin(SecureStore, user.username, newPassword);
      else pendingPassword.current = newPassword;
    }
    setUser((prev) => {
      if (!prev) return prev;
      const next = { ...prev, must_change_password: false };

      setAuthItem('user_data', JSON.stringify(next)).catch(() => {});
      return next;
    });
  }, [user]);

  return (
    <AuthContext.Provider
      value={{
        user,
        warehouseId,
        isLoading,
        login,
        logout,
        switchWarehouse,
        completePasswordChange,
        completeLogin,
        savedLoginUser,
        loginWithSavedPassword,
        locked,
        needsEnrollment,
        enrollFingerprint,
        unlockWithFingerprint,
        unlockWithPassword,
      }}
    >
      {children}
    </AuthContext.Provider>
  );
}

export const useAuth = () => useContext(AuthContext);
