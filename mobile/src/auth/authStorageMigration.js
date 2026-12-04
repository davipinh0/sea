export async function migrateAsyncStorageToSecureStore(keys, asyncStore, secureStore) {
  const migrated = [];
  for (const key of keys) {
    let hadLegacy = false;
    try {
      const legacyValue = await asyncStore.getItem(key);
      if (legacyValue === null || legacyValue === undefined) {
        continue;
      }
      hadLegacy = true;
      const existing = await secureStore.getItemAsync(key);
      if (existing === null || existing === undefined) {
        await secureStore.setItemAsync(key, legacyValue);
      }
      migrated.push(key);
    } catch {

    } finally {
      if (hadLegacy) {
        try {
          await asyncStore.removeItem(key);
        } catch {

        }
      }
    }
  }
  return migrated;
}
