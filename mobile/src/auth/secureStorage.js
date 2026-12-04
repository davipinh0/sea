import { Platform } from 'react-native';
import AsyncStorage from '@react-native-async-storage/async-storage';
import * as SecureStore from 'expo-secure-store';

import { clearAllAuthFromStores } from './authStorageClear';
import { migrateAsyncStorageToSecureStore } from './authStorageMigration';

export const AUTH_STORAGE_KEYS = [
  'jwt_token',
  'user_data',
  'warehouse_id',
  'login_timestamp',
];

const ON_WEB = Platform.OS === 'web';

export async function getAuthItem(key) {
  return ON_WEB ? AsyncStorage.getItem(key) : SecureStore.getItemAsync(key);
}

export async function setAuthItem(key, value) {
  return ON_WEB ? AsyncStorage.setItem(key, value) : SecureStore.setItemAsync(key, value);
}

export async function deleteAuthItem(key) {
  try {
    if (ON_WEB) await AsyncStorage.removeItem(key);
    else await SecureStore.deleteItemAsync(key);
  } catch {

  }
}

export async function clearAllAuth() {

  return clearAllAuthFromStores(AUTH_STORAGE_KEYS, AsyncStorage, SecureStore);
}

export async function runAuthStorageMigration() {
  return migrateAsyncStorageToSecureStore(AUTH_STORAGE_KEYS, AsyncStorage, SecureStore);
}
