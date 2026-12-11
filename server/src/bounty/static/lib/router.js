// Hash routes: #today, #upcoming, #project/<name>, #settings/notifications ...
// Links from older notifications and shortcuts (#tasks, #offers, #review-12, #capture) still land.

const views = new Map();
let current = { name: null, arg: null };
let onRoute = () => {};

export const register = (name, view) => views.set(name, view);
export const route = () => current;
export const setRouteHandler = (fn) => { onRoute = fn; };

const LEGACY = { tasks: "today", offers: "needs", review: "needs", history: "points", apps: "points/apps" };

/** Turn a hash into {name, arg, open?}. `open` asks the app to open something once (a task, quick add). */
export function parse(hash) {
  let h = decodeURIComponent((hash || "").replace(/^#\/?/, ""));
  let open = null;
  const legacyTask = /^review-(\d+)$/.exec(h);
  if (legacyTask) { open = { task: Number(legacyTask[1]) }; h = "needs"; }
  const taskLink = /^task-(\d+)$/.exec(h); // from a reminder: open the task over the start view
  if (taskLink) { open = { task: Number(taskLink[1]) }; h = ""; }
  const replanLink = /^replan-(\d+)$/.exec(h); // an overdue notice's Re-plan button
  if (replanLink) { open = { replan: Number(replanLink[1]) }; h = ""; }
  if (h === "capture") { open = { add: true }; h = ""; }
  const [name, ...rest] = h.split("/");
  const mapped = LEGACY[name];
  if (mapped) return { ...parse(`#${mapped}${rest.length ? "/" + rest.join("/") : ""}`), open };
  return { name: views.has(name) ? name : null, arg: rest.join("/") || null, open };
}

export const link = (name, arg) => `#${name}${arg ? "/" + encodeURIComponent(arg) : ""}`;

export function go(name, arg = null, { replace = false } = {}) {
  const hash = link(name, arg);
  if (location.hash !== hash) (replace ? history.replaceState(null, "", hash) : history.pushState(null, "", hash));
  show(name, arg);
}

export function show(name, arg) {
  current = { name, arg };
  onRoute(views.get(name), name, arg);
}

window.addEventListener("popstate", () => {
  const p = parse(location.hash);
  if (p.name) show(p.name, p.arg);
});
window.addEventListener("hashchange", () => {
  const p = parse(location.hash);
  if (p.open || (p.name && (p.name !== current.name || p.arg !== current.arg))) onHash(p);
});
let onHash = () => {};
export const setHashHandler = (fn) => { onHash = fn; };
