export function devBuild() {
  return typeof __DEV__ !== 'undefined' && __DEV__ === true;
}

export function serverUrlAllowed(url, { allowHttp = devBuild() } = {}) {
  if (typeof url !== 'string') return false;
  if (/^https:\/\/[^/\s]+/i.test(url)) return true;
  return allowHttp && /^http:\/\/[^/\s]+/i.test(url);
}
