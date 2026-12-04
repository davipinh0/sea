import { useEffect, useState } from 'react';
import { api } from '../api.js';
import { useAuth } from '../auth.jsx';
import { applyAreaCatalog } from '../utils/sea.js';

export default function AreaCatalogGate({ children }) {
  const { user } = useAuth();

  const who = user?.username || null;
  const [loadedFor, setLoadedFor] = useState(null);

  useEffect(() => {
    if (!who) return undefined;
    let cancelled = false;
    api.get('/sea/areas', { silentPermissionDenied: true })
      .then(async (res) => { if (res?.ok) applyAreaCatalog(await res.json()); })
      .catch(() => {})
      .finally(() => { if (!cancelled) setLoadedFor(who); });
    return () => { cancelled = true; };
  }, [who]);

  if (who && loadedFor !== who) return null;
  return children;
}
