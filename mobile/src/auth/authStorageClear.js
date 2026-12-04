export async function clearAllAuthFromStores(keys, asyncStore, secureStore) {
  await Promise.all(
    keys.map(async (k) => {
      try {
        await secureStore.deleteItemAsync(k);
      } catch {

      }
    }),
  );
  await Promise.all(
    keys.map(async (k) => {
      try {
        await asyncStore.removeItem(k);
      } catch {

      }
    }),
  );
}
