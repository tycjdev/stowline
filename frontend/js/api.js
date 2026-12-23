// Talks to the server. Every change sends the CSRF token; a 401 sends you back to sign-in.
let csrf = null;
let onSignedOut = () => {};

export function setCsrf(token) { csrf = token; }
export function whenSignedOut(fn) { onSignedOut = fn; }

export async function api(path, { method = 'GET', body, query } = {}) {
  let url = '/api' + path;
  if (query) {
    const q = new URLSearchParams();
    for (const [k, v] of Object.entries(query)) if (v !== undefined && v !== null && v !== '') q.set(k, v);
    const s = q.toString();
    if (s) url += (url.includes('?') ? '&' : '?') + s;
  }
  const headers = { Accept: 'application/json' };
  if (body !== undefined) headers['Content-Type'] = 'application/json';
  if (method !== 'GET' && csrf) headers['X-CSRF-Token'] = csrf;
  let res;
  try {
    res = await fetch(url, { method, headers, body: body === undefined ? undefined : JSON.stringify(body), credentials: 'same-origin' });
  } catch {
    throw new Error("Can't reach the Stowline server. Check your connection and try again.");
  }
  const data = res.headers.get('content-type')?.includes('json') ? await res.json() : null;
  if (res.status === 401 && path !== '/auth/login') { onSignedOut(); throw new Error(data?.detail || 'Please sign in.'); }
  if (!res.ok) {
    const err = new Error(typeof data?.detail === 'string' ? data.detail : (data?.detail?.[0]?.msg || `Something went wrong (${res.status}). Try again.`));
    err.status = res.status;
    throw err;
  }
  return data;
}

export const get = (p, query) => api(p, { query });
export const post = (p, body) => api(p, { method: 'POST', body });
export const patch = (p, body) => api(p, { method: 'PATCH', body });
export const del = (p) => api(p, { method: 'DELETE' });

export function csvUrl(path, query = {}) {
  const q = new URLSearchParams({ ...Object.fromEntries(Object.entries(query).filter(([, v]) => v !== '' && v != null)), format: 'csv' });
  return `/api${path}?${q}`;
}
