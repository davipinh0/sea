const ENTRY = /assets\/index-[\w-]+\.js/;
const MIN_INTERVAL_MS = 30000;

let lastCheck = 0;

function runningEntry() {
  const script = document.querySelector('script[src*="assets/index-"]');
  return script ? (script.getAttribute('src').match(ENTRY) || [null])[0] : null;
}

export async function reloadIfNewVersion() {
  const current = runningEntry();
  if (!current) return;
  const now = Date.now();
  if (now - lastCheck < MIN_INTERVAL_MS) return;
  lastCheck = now;
  let html;
  try {
    const res = await fetch('/index.html', { cache: 'no-store', credentials: 'omit' });
    if (!res.ok) return;
    html = await res.text();
  } catch {
    return;
  }
  const published = (html.match(ENTRY) || [null])[0];
  if (published && published !== current) window.location.reload();
}
