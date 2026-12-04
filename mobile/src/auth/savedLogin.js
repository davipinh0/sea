import { sameUser } from './appLock';

export const SAVED_LOGIN_KEY = 'sea_saved_login';

export async function saveLogin(secureStore, username, password) {
  if (!username || !password) return;
  await secureStore.setItemAsync(SAVED_LOGIN_KEY, JSON.stringify({ username, password }));
}

export async function clearSavedLogin(secureStore) {
  try {
    await secureStore.deleteItemAsync(SAVED_LOGIN_KEY);
  } catch {

  }
}

export async function loadSavedLogin(secureStore, biometricUser) {
  let raw;
  try {
    raw = await secureStore.getItemAsync(SAVED_LOGIN_KEY);
  } catch {
    return null;
  }
  if (!raw) return null;
  let saved;
  try {
    saved = JSON.parse(raw);
  } catch {
    return null;
  }
  if (!saved || typeof saved.username !== 'string' || typeof saved.password !== 'string' || !saved.password) {
    return null;
  }
  return sameUser(biometricUser, saved.username) ? saved : null;
}

export async function forgetOtherUser(secureStore, username) {
  let raw = null;
  try {
    raw = await secureStore.getItemAsync(SAVED_LOGIN_KEY);
  } catch {
    return;
  }
  if (!raw) return;
  let savedUser = null;
  try {
    savedUser = JSON.parse(raw)?.username;
  } catch {

  }
  if (!sameUser(savedUser, username)) await clearSavedLogin(secureStore);
}
