const BEARER_RE = /Bearer\s+[A-Za-z0-9._~+/=-]+/g;
const URL_USERINFO_RE = /(https?:\/\/)[^@/\s"'`]+:[^@/\s"'`]+@/g;

const JWT_RE = /\b[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b/g;

export function scrubLogString(input) {
  if (input === null || input === undefined) return '';
  let s = typeof input === 'string' ? input : String(input);
  s = s.replace(BEARER_RE, 'Bearer REDACTED');
  s = s.replace(URL_USERINFO_RE, '$1');
  s = s.replace(JWT_RE, 'REDACTED_JWT');
  return s;
}

export function logBoundaryError(error, errorInfo) {
  const isProd = typeof import.meta !== 'undefined' && import.meta?.env?.PROD;
  if (isProd) {
    const name = (error && error.name) || 'Erro';
    const message = scrubLogString(error && error.message);
    // eslint-disable-next-line no-console
    console.error(`[ErrorBoundary] ${name}: ${message}`);
    return;
  }
  const safeMessage = scrubLogString(error && error.message);
  const safeStack = scrubLogString(errorInfo && errorInfo.componentStack);
  // eslint-disable-next-line no-console
  console.error('[ErrorBoundary]', safeMessage, safeStack);
}
