// The /api client. GETs revalidate with the ETag the server sends, so an unchanged list costs a 304.
// Every call is about the logged-in member's own data: nobody reads anyone else's.

let onLoggedOut = () => {};
export const setLoggedOutHandler = (fn) => { onLoggedOut = fn; };

export async function api(method, path, body, timeout = 0) {
  const r = await fetch(path, {
    signal: timeout && AbortSignal.timeout ? AbortSignal.timeout(timeout) : undefined,
    method, credentials: "same-origin", cache: method === "GET" ? "no-cache" : "no-store",
    headers: body === undefined ? {} : { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  }).catch((e) => { throw e instanceof TypeError ? e : new TypeError(e.message); }); // no answer: the same as no network
  let data = null;
  try { data = await r.json(); } catch { /* empty */ }
  if (r.status === 401 && !path.startsWith("/api/login") && !path.startsWith("/api/setup") && !path.startsWith("/api/signup")) {
    onLoggedOut();
    throw new Error("Please log in.");
  }
  if (!r.ok) {
    let d = data?.detail ?? `Error ${r.status}`;
    if (Array.isArray(d)) d = d.map((x) => x.msg).join("; ");
    throw new Error(d);
  }
  return data;
}

const query = (params) => new URLSearchParams(Object.entries(params).filter(([, v]) => v != null && v !== ""));
export const get = (path, params, timeout) => {
  const q = params ? query(params).toString() : "";
  return api("GET", q ? `${path}?${q}` : path, undefined, timeout);
};
export const post = (path, body) => api("POST", path, body ?? {});
export const patch = (path, body) => api("PATCH", path, body);
export const del = (path) => api("DELETE", path);
