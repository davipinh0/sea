import { AppState } from 'react-native';
import client from '../api/client';
import { createChangeWatcher } from '../utils/changeSignal';

const watcher = createChangeWatcher({
  fetchCursor: async () => (await client.get('/api/sea/mudancas'))?.data?.cursor ?? null,
  isActive: () => AppState.currentState === 'active',
});

export const watchChanges = watcher.subscribe;
