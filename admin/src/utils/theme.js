const KEY = 'sea_theme';

function systemPrefersDark() {
  return typeof window.matchMedia === 'function' && window.matchMedia('(prefers-color-scheme: dark)').matches;
}

export function currentTheme() {
  let saved = null;
  try {
    saved = window.localStorage.getItem(KEY);
  } catch {

  }
  if (saved === 'dark' || saved === 'light') return saved;
  return systemPrefersDark() ? 'dark' : 'light';
}

export function applyTheme(theme = currentTheme()) {
  document.documentElement.setAttribute('data-theme', theme);
  return theme;
}

export function setTheme(theme) {
  try {
    window.localStorage.setItem(KEY, theme);
  } catch {

  }
  return applyTheme(theme);
}
