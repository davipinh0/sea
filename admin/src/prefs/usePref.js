import { useContext, useState } from 'react';
import { PrefsContext } from './context.js';

export function usePref(key, fallback) {
  const ctx = useContext(PrefsContext);
  const [local, setLocal] = useState(fallback);
  if (!ctx) return [local, setLocal];
  const value = ctx.prefs && Object.prototype.hasOwnProperty.call(ctx.prefs, key) ? ctx.prefs[key] : fallback;
  return [value, (next) => ctx.save(key, next)];
}
