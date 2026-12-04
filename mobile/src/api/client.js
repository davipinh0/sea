import AsyncStorage from '@react-native-async-storage/async-storage';
import { getAuthItem } from '../auth/secureStorage';
import { identityHeaders } from '../auth/identityProof';
import { serverUrlAllowed } from '../utils/serverUrl';

const DEFAULT_API_URL = process.env.EXPO_PUBLIC_API_URL || 'http://localhost:5000';
const API_URL_KEY = 'sea_api_url';

const RENAMED_HOSTS = { 'sea-expedicao.eastus.cloudapp.azure.com': 'sea-recebimento.eastus.cloudapp.azure.com' };

export function currentServerUrl(stored) {
  if (!stored) return stored;
  return Object.entries(RENAMED_HOSTS).reduce((url, [old, now]) => url.replace(`//${old}`, `//${now}`), stored);
}

let _cachedApiUrl = null;
let _initPromise = null;

export async function initApiUrl() {
  if (_initPromise) return _initPromise;
  _initPromise = (async () => {
    const saved = await AsyncStorage.getItem(API_URL_KEY).catch(() => null);
    const stored = currentServerUrl(saved);
    if (stored !== saved) await AsyncStorage.setItem(API_URL_KEY, stored).catch(() => {});

    _cachedApiUrl = (stored && serverUrlAllowed(stored)) ? stored : DEFAULT_API_URL;
  })();
  return _initPromise;
}

export async function getApiUrl() {
  if (_cachedApiUrl) return _cachedApiUrl;

  await initApiUrl();
  return _cachedApiUrl;
}

export async function setApiUrl(url) {
  const trimmed = url.replace(/\/+$/, '').trim();
  _cachedApiUrl = trimmed;
  await AsyncStorage.setItem(API_URL_KEY, trimmed).catch(() => {});
}

export async function getStoredApiUrl() {
  return (await AsyncStorage.getItem(API_URL_KEY).catch(() => null)) || DEFAULT_API_URL;
}

export async function hasStoredApiUrl() {
  const stored = await AsyncStorage.getItem(API_URL_KEY).catch(() => null);
  return stored !== null;
}

let logoutHandler = null;
export const setLogoutHandler = (handler) => {
  logoutHandler = handler;
};

const DEFAULT_TIMEOUT_MS = 10000;

async function request(method, path, body, requestOptions = {}) {
  const token = await getAuthItem('jwt_token');
  const headers = { 'Content-Type': 'application/json', ...identityHeaders() };
  if (token) {
    headers.Authorization = `Bearer ${token}`;
  }

  const options = { method, headers };
  if (body && method !== 'GET') {
    options.body = JSON.stringify(body);
  }

  const timeoutMs = requestOptions.timeout ?? DEFAULT_TIMEOUT_MS;
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), timeoutMs);
  options.signal = controller.signal;

  const apiUrl = await getApiUrl();
  const fullUrl = `${apiUrl}${path}`;

  let response;
  try {
    response = await fetch(fullUrl, options);
  } catch (err) {
    clearTimeout(timeout);
    if (err.name === 'AbortError') {
      const timeoutErr = new Error('Tempo de resposta esgotado');
      timeoutErr.response = null;
      timeoutErr.isTimeout = true;
      throw timeoutErr;
    }
    throw err;
  }
  clearTimeout(timeout);

  let data = null;
  const text = await response.text();
  if (text) {
    try {
      data = JSON.parse(text);
    } catch {
      data = text;
    }
  }

  if (response.status === 401 && logoutHandler && !requestOptions.keepSession) {
    await logoutHandler();
  }

  if (!response.ok) {
    let message = data?.error || `HTTP ${response.status}`;
    if (data?.error === 'validation_error' && Array.isArray(data?.details) && data.details.length > 0) {
      message = data.details[0].msg || message;
    }
    const error = new Error(message);
    error.response = { status: response.status, data };
    throw error;
  }

  return { data, status: response.status };
}

const client = {
  get: (path, requestOptions) => request('GET', path, undefined, requestOptions),
  post: (path, body, requestOptions) => request('POST', path, body, requestOptions),
  put: (path, body, requestOptions) => request('PUT', path, body, requestOptions),
  delete: (path, requestOptions) => request('DELETE', path, undefined, requestOptions),
};

export default client;
