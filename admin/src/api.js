import { IDLE_MESSAGE, setLoginFlash } from './utils/sessionGuard.js';
import { confirmChange, reasonHeader } from './utils/changeConfirm.js';

const API_BASE = '/api';

function getCsrfToken() {
  const match = document.cookie.match(/(?:^|;\s*)sea_csrf=([^;]+)/);
  return match ? decodeURIComponent(match[1]) : null;
}

async function apiFetch(path, options = {}) {
  const method = (options.method || 'GET').toUpperCase();
  const needsCsrf = method !== 'GET' && method !== 'HEAD' && method !== 'OPTIONS';
  const csrfToken = needsCsrf ? getCsrfToken() : null;

  const { silentPermissionDenied = false, justified = false, ...fetchOptions } = options;
  const headers = {
    'Content-Type': 'application/json',
    ...(csrfToken && { 'X-CSRF-Token': csrfToken }),
    ...fetchOptions.headers,
  };
  const res = await fetch(`${API_BASE}${path}`, {
    ...fetchOptions,
    headers,
    credentials: 'include',
  });
  if (res.status === 401 && !path.startsWith('/auth/login') && !path.startsWith('/auth/me')) {
    try {
      const body = await res.clone().json();
      if (/inatividade/i.test(body?.error || '')) setLoginFlash(IDLE_MESSAGE);
    } catch {  }
    window.location.href = '/login';
    return;
  }

  if (res.status === 428 && !justified) {
    const peek = await res.clone().json().catch(() => ({}));
    if (peek?.change_confirmation_required) {
      const reason = await confirmChange({ method, path });
      if (reason) {
        return apiFetch(path, {
          ...options,
          justified: true,
          headers: { ...(options.headers || {}), ...reasonHeader(reason) },
        });
      }
    }
  }

  if (res.status === 403) {
    try {
      const peek = await res.clone().json();
      if (peek?.step_up_required) {
        window.dispatchEvent(new CustomEvent('sea:step-up', { detail: { purpose: peek.step_up_required } }));
      }
    } catch {  }
  }
  if (res.status === 403 && !silentPermissionDenied) {
    try {
      const peek = await res.clone().json();
      if (peek?.error === 'Permission denied' && peek?.page_key) {
        window.dispatchEvent(new CustomEvent('sea:permission-denied', {
          detail: { page_key: peek.page_key, path },
        }));
      }
    } catch (_) {  }
  }

  if (needsCsrf && res.ok) window.dispatchEvent(new Event('sea:changed'));
  return res;
}

export const api = {
  get: (path, opts) => apiFetch(path, { ...(opts || {}) }),
  post: (path, body, opts) => apiFetch(path, { method: 'POST', body: JSON.stringify(body), ...(opts || {}) }),
  put: (path, body, opts) => apiFetch(path, { method: 'PUT', body: JSON.stringify(body), ...(opts || {}) }),
  patch: (path, body, opts) => apiFetch(path, { method: 'PATCH', body: JSON.stringify(body), ...(opts || {}) }),
  delete: (path, opts) => apiFetch(path, { method: 'DELETE', ...(opts || {}) }),
};
