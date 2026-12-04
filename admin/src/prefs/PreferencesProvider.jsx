import { useCallback, useEffect, useMemo, useState } from 'react';
import { api } from '../api.js';
import { useAuth } from '../auth.jsx';
import { setTheme } from '../utils/theme.js';
import { PrefsContext } from './context.js';

export default function PreferencesProvider({ children }) {
  const { user } = useAuth();

  const who = user?.username || null;
  const [loadedFor, setLoaded] = useState({ user: null, prefs: null });
  const prefs = who && loadedFor.user === who ? loadedFor.prefs : null;

  useEffect(() => {
    if (!who) return undefined;
    let cancelled = false;
    api.get('/sea/preferencias', { silentPermissionDenied: true }).then(async (res) => {
      if (cancelled) return;
      const loaded = res?.ok ? ((await res.json()).prefs || {}) : {};
      if (cancelled) return;

      if (loaded.tema === 'dark' || loaded.tema === 'light') setTheme(loaded.tema);
      setLoaded({ user: who, prefs: loaded });
    });
    return () => { cancelled = true; };
  }, [who]);

  const save = useCallback((key, value) => {
    setLoaded((current) => ({ ...current, prefs: { ...(current.prefs || {}), [key]: value } }));
    api.put('/sea/preferencias', { prefs: { [key]: value } });
  }, []);

  const value = useMemo(() => ({ prefs, save }), [prefs, save]);
  return <PrefsContext.Provider value={value}>{children}</PrefsContext.Provider>;
}
