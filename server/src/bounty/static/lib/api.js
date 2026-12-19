// The /api client. GETs revalidate with the ETag the server sends, so an unchanged list costs a 304.
// While a reviewer looks at a member's lists (setMember), every GET carries ?member=<id>; pass
// {member: null} in a GET's params for the reviewer's own view (Needs you). The server checks access.

let onLoggedOut = () => {};
export const setLoggedOutHandler = (fn) => { onLoggedOut = fn; };

export async function api(method, path, body) {
  const r = await fetch(path, {
    method, credentials: "same-origin", cache: method === "GET" ? "no-cache" : "no-store",
    headers: body === undefined ? {} : { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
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

let member = null;
export const setMember = (id) => { member = id ?? null; };

const query = (params) => new URLSearchParams(Object.entries(params).filter(([, v]) => v != null && v !== ""));
export const get = (path, params) => {
  const p = { ...(member != null && !(params && "member" in params) ? { member } : {}), ...(params || {}) };
  return api("GET", Object.keys(p).length ? `${path}?${query(p)}` : path);
};
/** A write about the member being viewed (add a task to their list, a bonus or fine). */
export const scoped = (path) => (member == null ? path : `${path}?member=${member}`);
export const post = (path, body) => api("POST", path, body ?? {});
export const patch = (path, body) => api("PATCH", path, body);
export const del = (path) => api("DELETE", path);
