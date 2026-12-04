import { useCallback, useEffect, useRef } from 'react';
import { AppState } from 'react-native';
import { useFocusEffect } from '@react-navigation/native';
import { watchChanges } from './changeSignal';

export default function useAutoRefresh(refresh, { intervalMs = 30000, paused = false } = {}) {
  const latest = useRef(refresh);
  const pausedRef = useRef(paused);
  useEffect(() => { latest.current = refresh; }, [refresh]);
  useEffect(() => { pausedRef.current = paused; }, [paused]);

  useFocusEffect(useCallback(() => {
    latest.current();
    const run = () => { if (!pausedRef.current && AppState.currentState === 'active') latest.current(); };
    const timer = setInterval(run, intervalMs);
    const sub = AppState.addEventListener('change', (state) => { if (state === 'active') run(); });
    const unwatch = watchChanges(run);
    return () => { clearInterval(timer); sub.remove(); unwatch(); };
  }, [intervalMs]));
}
