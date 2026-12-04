import * as LocalAuthentication from 'expo-local-authentication';
import { authenticate, identityError, withoutLock } from './appLock';
import { markIdentityConfirmed } from './identityProof';

export async function confirmIdentity(reason) {
  const result = await withoutLock(() => authenticate(LocalAuthentication, {
    promptMessage: reason,
    cancelLabel: 'Cancelar',
    disableDeviceFallback: false,
  }));
  const problem = identityError(result);
  if (!problem) markIdentityConfirmed();
  return problem;
}
