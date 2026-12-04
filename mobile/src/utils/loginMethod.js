export const LOGIN_METHOD_KEY = 'sea_login_method';

export function loginBody(username, password, method, deviceToken) {
  return {
    username, password,
    ...(method === 'ad' ? { method: 'ad' } : {}),
    ...(deviceToken ? { device_token: deviceToken } : {}),
  };
}

export function serverMessage(err) {
  const data = err?.response?.data;
  return data?.user_facing && data?.error ? data.error : null;
}
