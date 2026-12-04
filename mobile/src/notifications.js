import { AppState, Platform } from 'react-native';
import AsyncStorage from '@react-native-async-storage/async-storage';
import Constants from 'expo-constants';
import * as Notifications from 'expo-notifications';
import { withoutLock } from './auth/appLock';
import client from './api/client';
import { watchChanges } from './hooks/changeSignal';
import { pickNew } from './utils/notificationPolling';

const CHANNEL = 'sea-avisos';
const SOUND = 'sea_aviso.wav';
const POLL_MS = 30000;
const TOKEN_KEY = 'sea_push_token';

export const KIND_SCREEN = {
  RETIRADA_SOLICITADA: 'Retirada',
  RETIRADA_APROVADA: 'Retirada',
  RETIRADA_CANCELADA: 'Retirada',
  RETIRADA_ENTREGUE: 'Retirada',
  RECEBIMENTO: 'Armazenar',
  ARMAZENAGEM_CONCLUIDA: 'Estoque',
};

export const LOGIN_APPROVAL = 'login_approval';

export function onLoginApprovalPush(onLoginApproval) {
  const isApproval = (n) => n?.request?.content?.data?.kind === LOGIN_APPROVAL;
  const received = Notifications.addNotificationReceivedListener((n) => { if (isApproval(n)) onLoginApproval(); });
  const tapped = Notifications.addNotificationResponseReceivedListener((r) => { if (isApproval(r.notification)) onLoginApproval(); });
  return () => { received.remove(); tapped.remove(); };
}

export const KIND_LABEL = {
  RETIRADA_SOLICITADA: 'Solicitação de retirada',
  RETIRADA_APROVADA: 'Retirada aprovada',
  RETIRADA_CANCELADA: 'Retirada cancelada',
  RETIRADA_ENTREGUE: 'Retirada entregue',
  RECEBIMENTO: 'Recebimento de materiais',
  ARMAZENAGEM_CONCLUIDA: 'Armazenamento concluído',
};

Notifications.setNotificationHandler({
  handleNotification: async (notification) => {

    const remote = notification.request.trigger?.type === 'push';
    const show = !(remote && AppState.currentState === 'active');
    return { shouldShowBanner: show, shouldShowList: show, shouldPlaySound: show, shouldSetBadge: false };
  },
});

async function allowed() {
  if (Platform.OS === 'android') {
    await Notifications.setNotificationChannelAsync(CHANNEL, {
      name: 'Avisos do SEA', importance: Notifications.AndroidImportance.HIGH, sound: SOUND,
    });
  }
  const current = await Notifications.getPermissionsAsync();
  if (current.granted) return true;
  if (!current.canAskAgain) return false;
  return (await withoutLock(() => Notifications.requestPermissionsAsync())).granted;
}

export async function getDeviceToken() {
  return AsyncStorage.getItem(TOKEN_KEY).catch(() => null);
}

export async function registerDevice({ secureLock = false } = {}) {
  try {
    if (!(await allowed())) return;
    const projectId = Constants.expoConfig?.extra?.eas?.projectId;
    if (!projectId) return;
    const { data: token } = await Notifications.getExpoPushTokenAsync({ projectId });
    const deviceName = String(Platform.constants?.Model || Platform.OS).slice(0, 100);
    await client.post('/api/sea/push/registrar', { token, secure_lock: !!secureLock, device_name: deviceName });
    await AsyncStorage.setItem(TOKEN_KEY, token);
  } catch {

  }
}

export async function unregisterDevice() {
  try {
    const token = await AsyncStorage.getItem(TOKEN_KEY);
    if (!token) return;
    await client.post('/api/sea/push/remover', { token });
  } catch {

  }
}

export function startPolling(onNew) {
  let last = null;
  let stopped = false;

  async function poll() {
    if (stopped || AppState.currentState !== 'active') return;
    try {
      const first = last === null;
      const resp = await client.get(`/api/sea/notificacoes${first ? '' : `?after=${last}`}`);
      const picked = pickNew(resp.data?.notifications, last);
      last = picked.last;
      if (first || picked.fresh.length === 0) return;
      announce(picked.fresh);
      onNew?.(picked.fresh);
    } catch {

    }
  }

  poll();
  const timer = setInterval(poll, POLL_MS);

  const sub = AppState.addEventListener('change', (state) => {
    if (state === 'active') { last = null; poll(); }
  });
  const unwatch = watchChanges(poll);
  return () => { stopped = true; clearInterval(timer); sub.remove(); unwatch(); };
}

function announce(list) {
  [...list].reverse().forEach((n) => {
    Notifications.scheduleNotificationAsync({
      content: {
        title: n.title, body: n.message, sound: SOUND,
        data: { kind: n.kind, notification_id: n.notification_id },
      },
      trigger: Platform.OS === 'android' ? { channelId: CHANNEL } : null,
    }).catch(() => {});
  });
}

export function onNotificationTap(navigate) {
  const sub = Notifications.addNotificationResponseReceivedListener((response) => {
    const kind = response.notification.request.content.data?.kind;

    if (kind === LOGIN_APPROVAL) return;
    navigate(KIND_SCREEN[kind] || 'Notificacoes');
  });
  return () => sub.remove();
}
