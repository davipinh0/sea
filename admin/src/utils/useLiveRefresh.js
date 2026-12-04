import { useEffect, useRef } from 'react';
import { api } from '../api.js';

export const CHANGED_EVENT = 'sea:changed';
const DEFAULT_INTERVAL_MS = 30000;

const SIGNAL_MS = 3000;

export function announceChange() {
  window.dispatchEvent(new Event(CHANGED_EVENT));
}

let watchers = 0;
let signalTimer = null;
let lastCursor = null;

async function checkSignal() {
  if (document.hidden) return;
  try {
    const res = await api.get('/sea/mudancas', { silentPermissionDenied: true });
    if (!res?.ok) return;
    const { cursor } = await res.json();
    if (cursor === undefined) return;
    if (lastCursor !== null && cursor !== lastCursor) announceChange();
    lastCursor = cursor;
  } catch {

  }
}

export function watchChanges() {
  watchers += 1;
  if (!signalTimer) {
    lastCursor = null;
    checkSignal();
    signalTimer = setInterval(checkSignal, SIGNAL_MS);
  }
  return () => {
    watchers -= 1;
    if (watchers <= 0 && signalTimer) {
      clearInterval(signalTimer);
      signalTimer = null;
      watchers = 0;
    }
  };
}

export function useLiveRefresh(refresh, intervalMs = DEFAULT_INTERVAL_MS) {
  const latest = useRef(refresh);
  useEffect(() => { latest.current = refresh; }, [refresh]);

  useEffect(() => {
    const run = () => { if (!document.hidden) latest.current(); };
    const timer = setInterval(run, intervalMs);
    const stopWatching = watchChanges();
    window.addEventListener(CHANGED_EVENT, run);
    document.addEventListener('visibilitychange', run);
    return () => {
      clearInterval(timer);
      stopWatching();
      window.removeEventListener(CHANGED_EVENT, run);
      document.removeEventListener('visibilitychange', run);
    };
  }, [intervalMs]);
}
