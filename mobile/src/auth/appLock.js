export const BIOMETRIC_USER_KEY = 'sea_biometric_user';

let suspended = 0;

export function suspendLock() {
  suspended += 1;
  let released = false;
  return () => {
    if (released) return;
    released = true;
    suspended = Math.max(0, suspended - 1);
  };
}

export function isLockSuspended() {
  return suspended > 0;
}

export async function withoutLock(fn, releaseDelayMs = 700) {
  const release = suspendLock();
  try {
    return await fn();
  } finally {
    setTimeout(release, releaseDelayMs);
  }
}

export async function authenticate(localAuth, options, { retryDelayMs = 400 } = {}) {
  const result = await localAuth.authenticateAsync(options);
  if (result?.error !== 'app_cancel') return result;
  try {
    await localAuth.cancelAuthenticate();
  } catch {

  }

  await new Promise((resolve) => setTimeout(resolve, retryDelayMs));
  return localAuth.authenticateAsync(options);
}

export function shouldLock(nextState, { enabled }) {
  return !!enabled && nextState === 'background' && !isLockSuspended();
}

export const SECURITY_SECRET = 1;

export function unlockMode({ isEnrolled, securityLevel }) {
  if (isEnrolled) return 'biometric';
  if ((securityLevel ?? 0) >= SECURITY_SECRET) return 'device';
  return 'none';
}

export function sameUser(stored, username) {
  return !!stored && !!username && String(stored).toLowerCase() === String(username).toLowerCase();
}

export function biometricError(result) {
  if (!result || result.success) return null;
  switch (result.error) {
    case 'user_cancel':
    case 'system_cancel':
      return null;
    case 'app_cancel':
      return 'Outra confirmação do celular estava aberta. Toque de novo para confirmar.';
    case 'lockout':
      return 'Muitas tentativas com a digital. Aguarde ou use a senha.';
    case 'not_enrolled':
      return 'Nenhuma digital cadastrada neste celular.';
    case 'not_available':
      return 'O leitor de digital não está disponível.';
    default:
      return 'Digital não reconhecida. Tente de novo ou use a senha.';
  }
}

export function identityError(result) {
  if (result?.success) return null;
  switch (result?.error) {
    case 'user_cancel':
    case 'system_cancel':
      return 'Confirmação cancelada. Confirme com a digital ou o PIN do celular para continuar.';
    case 'passcode_not_set':
    case 'not_enrolled':
      return 'Ative a senha de tela (PIN ou padrão) do celular para usar este processo.';
    default:
      return biometricError(result) || 'Não foi possível confirmar. Tente de novo.';
  }
}
