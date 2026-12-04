export function createChangeWatcher({ fetchCursor, isActive = () => true, intervalMs = 3000,
  setTimer = setInterval, clearTimer = clearInterval }) {
  const listeners = new Set();
  let cursor = null;
  let timer = null;
  let busy = false;

  async function check() {
    if (busy || !isActive()) return;
    busy = true;
    try {
      const next = await fetchCursor();
      if (next == null) return;
      const changed = cursor !== null && next !== cursor;
      cursor = next;
      if (changed) [...listeners].forEach((fn) => { try { fn(); } catch {  } });
    } catch {

    } finally {
      busy = false;
    }
  }

  function subscribe(fn) {
    listeners.add(fn);
    if (timer === null) { check(); timer = setTimer(check, intervalMs); }
    return () => {
      listeners.delete(fn);
      if (listeners.size === 0 && timer !== null) { clearTimer(timer); timer = null; cursor = null; }
    };
  }

  return { subscribe, check };
}
