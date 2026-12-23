// DOM and formatting helpers. All user text goes through textContent: h() never parses HTML.

export const $ = (s, root = document) => root.querySelector(s);
export const $$ = (s, root = document) => [...root.querySelectorAll(s)];

export function h(tag, attrs = {}, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v == null || v === false) continue;
    if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else if (k === "class") el.className = v;
    else if (k === "dataset") Object.assign(el.dataset, v);
    else el.setAttribute(k, v === true ? "" : v);
  }
  for (const kid of kids.flat()) if (kid != null && kid !== false) el.append(kid);
  return el;
}

/** Like el.replaceChildren, but skips null, false and "" the way h() does (a bare null would print "null"). */
export function fill(el, ...kids) {
  el.replaceChildren(...kids.flat().filter((k) => k != null && k !== false && k !== ""));
  return el;
}

/** Like el.append, skipping null, false and "". */
export function add(el, ...kids) {
  el.append(...kids.flat().filter((k) => k != null && k !== false && k !== ""));
  return el;
}

// A small inline SVG icon from a fixed set (no user data reaches it).
const PATHS = {
  today: "M8 2v3M16 2v3M3.5 9h17M5 4.5h14a1.5 1.5 0 0 1 1.5 1.5v13A1.5 1.5 0 0 1 19 20.5H5A1.5 1.5 0 0 1 3.5 19V6A1.5 1.5 0 0 1 5 4.5Z M12 13.5a1.5 1.5 0 1 0 0 .01",
  upcoming: "M8 2v3M16 2v3M3.5 9h17M5 4.5h14a1.5 1.5 0 0 1 1.5 1.5v13A1.5 1.5 0 0 1 19 20.5H5A1.5 1.5 0 0 1 3.5 19V6A1.5 1.5 0 0 1 5 4.5Z M8 13h2M14 13h2M8 16.5h2",
  plus: "M12 5v14M5 12h14",
  browse: "M4 6h16M4 12h16M4 18h10",
  points: "M12 3l2.6 5.6 6 .7-4.5 4.1 1.2 6L12 16.4 6.7 19.4l1.2-6L3.4 9.3l6-.7Z",
  search: "M10.5 4a6.5 6.5 0 1 0 0 13 6.5 6.5 0 0 0 0-13ZM20 20l-4.6-4.6",
  bell: "M6 16V11a6 6 0 0 1 12 0v5l1.5 2h-15ZM10 20.5a2 2 0 0 0 4 0",
  inbox: "M3.5 13.5 6 5h12l2.5 8.5V19H3.5Zm0 0H9l1 2h4l1-2h5.5",
  hash: "M9 4 7 20M17 4l-2 16M4.5 9h16M3.5 15h16",
  folder: "M3.5 6.5A1.5 1.5 0 0 1 5 5h4l2 2h8a1.5 1.5 0 0 1 1.5 1.5V18A1.5 1.5 0 0 1 19 19.5H5A1.5 1.5 0 0 1 3.5 18Z",
  flame: "M12 3s5 4.5 5 9.5a5 5 0 0 1-10 0c0-2 1-3.5 2-4.5 0 2 1 3 2 3 0-3 1-5.5 1-8Z",
  check: "M5 12.5 10 17.5 19 7",
  gear: "M12 9a3 3 0 1 0 0 6 3 3 0 0 0 0-6ZM19.4 13.5l1.6 1.2-2 3.4-1.9-.7a7 7 0 0 1-2 1.1L14.8 21h-4l-.3-2a7 7 0 0 1-2-1.1l-1.9.7-2-3.4 1.6-1.2a7 7 0 0 1 0-2.3L4.6 9.6l2-3.4 1.9.7a7 7 0 0 1 2-1.1L10.8 3h4l.3 2a7 7 0 0 1 2 1.1l1.9-.7 2 3.4-1.6 1.2a7 7 0 0 1 0 2.3Z",
  close: "M6 6l12 12M18 6 6 18",
  back: "M15 5l-7 7 7 7",
  chevron: "M9 5l7 7-7 7",
  menu: "M4 7h16M4 12h16M4 17h16",
  sidebar: "M4 5h16v14H4ZM9.5 5v14",
  clock: "M12 3.5a8.5 8.5 0 1 0 0 17 8.5 8.5 0 0 0 0-17ZM12 7.5V12l3 2",
  repeat: "M4 12a7 7 0 0 1 12-5l2 2M20 12a7 7 0 0 1-12 5l-2-2M18 4v5h-5M6 20v-5h5",
  trash: "M5 7h14M10 7V4.5h4V7M6.5 7l1 13h9l1-13",
  apps: "M4 4h7v7H4ZM13 4h7v7h-7ZM4 13h7v7H4ZM13 13h7v7h-7Z",
  history: "M4 12a8 8 0 1 0 2.4-5.7L4 8.5M4 4v4.5h4.5M12 8v4l3 2",
  user: "M12 4a4 4 0 1 0 0 8 4 4 0 0 0 0-8ZM4.5 20a7.5 7.5 0 0 1 15 0",
  spark: "M12 3l1.8 5.2L19 10l-5.2 1.8L12 17l-1.8-5.2L5 10l5.2-1.8ZM18.5 15.5l.8 2.2 2.2.8-2.2.8-.8 2.2-.8-2.2-2.2-.8 2.2-.8Z",
  chart: "M4 20h16M7 16v-4M11 16V8M15 16v-6M19 16V5",
  mic: "M12 3.5a2.5 2.5 0 0 0-2.5 2.5v6a2.5 2.5 0 0 0 5 0V6A2.5 2.5 0 0 0 12 3.5ZM6 11.5a6 6 0 0 0 12 0M12 17.5v3",
  filter: "M4 5h16l-6 7.5V19l-4-2v-4.5Z",
  book: "M12 6.5C10.5 5 8 4.5 4 4.5v14c4 0 6.5.5 8 2 1.5-1.5 4-2 8-2v-14c-4 0-6.5.5-8 2ZM12 6.5v14",
  flag: "M5 21V4M5 4h11l-2 4 2 4H5",
  play: "M8 5.5v13l10-6.5Z",
  pause: "M8 5v14M16 5v14",
  list: "M9 6h11M9 12h11M9 18h11M4.5 6h.01M4.5 12h.01M4.5 18h.01",
  board: "M4 4h4.5v16H4ZM10 4h4v11h-4ZM15.5 4H20v13h-4.5Z",
  people: "M9 11a3.5 3.5 0 1 0 0-7 3.5 3.5 0 0 0 0 7ZM2.5 20c.5-3.5 3.2-6 6.5-6s6 2.5 6.5 6M16 4.5a3.5 3.5 0 0 1 0 6.5M18.5 14.5c1.7.8 2.8 2.9 3 5.5",
};
const ICONS = new Map(); // built once per name and class, then copied
export function icon(name, cls = "ico") {
  const key = `${name} ${cls}`;
  let svg = ICONS.get(key);
  if (!svg) ICONS.set(key, svg = drawIcon(name, cls));
  return svg.cloneNode(true);
}
function drawIcon(name, cls) {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("class", cls);
  svg.setAttribute("aria-hidden", "true");
  const p = document.createElementNS("http://www.w3.org/2000/svg", "path");
  p.setAttribute("d", PATHS[name] || PATHS.chevron);
  svg.append(p);
  return svg;
}

// --- toast ------------------------------------------------------------------------------------------

/** Say `msg` to screen readers through the page's one polite live region (#live), without showing anything. */
let liveTimer;
export function announce(msg) {
  const live = $("#live");
  if (!live) return;
  // Clear, then set on the next frame: the same text twice in a row is still read out.
  live.textContent = "";
  clearTimeout(liveTimer);
  liveTimer = setTimeout(() => { live.textContent = msg; }, 60);
}

// A toast is shown for a few seconds (longer with an action), and stays while the pointer or focus is on it.
// Its action (e.g. Undo) is also on the `z` key while it shows (app.js), for keyboard and screen reader users.
let toastTimer, toastAct = null;
const hideToast = () => { $("#toast").hidden = true; toastAct = null; };
export function toast(msg, action) {
  const t = $("#toast");
  const runIt = () => { hideToast(); announce(`${action.label}: done`); action.run(); };
  fill(t, h("span", {}, msg), action ? h("button", { type: "button", onclick: runIt }, action.label) : null);
  t.hidden = false;
  toastAct = action ? runIt : null;
  announce(action ? `${msg}. ${action.label}: press Z.` : msg);
  const wait = action ? 8000 : 3500;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(hideToast, wait);
  t.onpointerenter = t.onfocusin = () => clearTimeout(toastTimer);
  t.onpointerleave = t.onfocusout = () => { clearTimeout(toastTimer); toastTimer = setTimeout(hideToast, wait / 2); };
}
/** What the toast says now ("" when none shows). */
export const toastText = () => ($("#toast").hidden ? "" : $("#toast span")?.textContent || "");
/** Run the showing toast's action, if it has one. True if it ran. */
export function runToastAction() {
  if (!toastAct || $("#toast").hidden) return false;
  toastAct();
  return true;
}

export const run = (fn) => async (e) => {
  e?.preventDefault?.();
  try { await fn(e); } catch (err) {
    toast(err instanceof TypeError ? "Can't reach Bounty right now." : err.message);
  }
};

/** A form whose fields save themselves: a checkbox or a select as soon as it changes, a text field when you leave it
 *  or press Enter. `save(input)` sends that one field; a failure says why and puts the field back. */
export function autosave(form, save) {
  const was = new Map();
  form.addEventListener("focusin", (e) => { if (!was.has(e.target)) was.set(e.target, e.target.type === "checkbox" ? e.target.checked : e.target.value); });
  form.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && e.target.tagName === "INPUT" && e.target.type !== "checkbox") { e.preventDefault(); e.target.blur(); }
  });
  form.addEventListener("submit", (e) => e.preventDefault());
  form.addEventListener("change", async (e) => {
    const el = e.target;
    if (!el.name) return;
    try {
      await save(el);
      was.set(el, el.type === "checkbox" ? el.checked : el.value);
      toast("Saved");
    } catch (err) {
      toast(err instanceof TypeError ? "Can't reach Bounty right now." : err.message);
      if (was.has(el)) { if (el.type === "checkbox") el.checked = was.get(el); else el.value = was.get(el); }
    }
  });
  return form;
}

// --- dialogs: in-page replacements for confirm() and prompt() ----------------------------------------

/** Show a <dialog> modally (it traps focus and closes on Escape) and, when it closes, put focus back where it was,
 *  unless something else (a dialog it opened, a new view) has taken focus since. */
export function showModal(dlg) {
  const prev = document.activeElement;
  dlg.addEventListener("close", () => {
    const a = document.activeElement;
    if ((!a || a === document.body || dlg.contains(a) || !a.isConnected) && prev?.isConnected && prev !== document.body) prev.focus();
  });
  if (!dlg.isConnected) document.body.append(dlg);
  dlg.showModal();
  return dlg;
}

/** Ask a question in a <dialog>. Resolves to false (cancelled), true, the typed text when `input` is set, or the
 *  chosen value when `options` ([[value, label]]) is: a select, labelled by `input`. */
export function ask({ title, body = "", ok = "OK", danger = false, input = null, value = "", options = null, password = false }) {
  return new Promise((resolve) => {
    const field = options ? h("select", { "aria-label": input || title }, options.map(([v, l]) => h("option", { value: String(v) }, l)))
      : input ? h("input", { placeholder: input, value, "aria-label": input,
        ...(password ? { type: "password", autocomplete: "current-password", required: true } : {}) }) : null;
    if (options && value !== "") field.value = String(value);
    const dlg = h("dialog", { class: "ask", "aria-label": title },
      h("form", { method: "dialog" },
        h("h3", {}, title),
        body ? h("p", { class: "muted" }, body) : null,
        field,
        h("div", { class: "row end" },
          h("button", { value: "cancel", class: "ghost", formnovalidate: true }, h("span", { class: "kc always", "aria-hidden": "true" }, "[esc] "), "Cancel"),
          h("button", { value: "ok", class: danger ? "danger solid" : "primary" }, ok))));
    dlg.addEventListener("close", () => {
      const yes = dlg.returnValue === "ok";
      dlg.remove();
      resolve(yes ? (field ? field.value : true) : false);
    });
    showModal(dlg);
    (field || dlg.querySelector("button[value=ok]")).focus();
  });
}

/** Show a URL or secret once, with a copy button (instead of prompt()). */
export function showOnce({ title, body, text }) {
  const out = h("input", { value: text, readonly: true, "aria-label": title });
  const dlg = h("dialog", { class: "ask", "aria-label": title }, h("form", { method: "dialog" },
    h("h3", {}, title), h("p", { class: "muted" }, body), out,
    h("div", { class: "row end" },
      h("button", { type: "button", class: "ghost", onclick: async () => {
        try { await navigator.clipboard.writeText(text); toast("Copied"); } catch { out.select(); }
      } }, "Copy"),
      h("button", { value: "ok", class: "primary" }, "Done"))));
  dlg.addEventListener("close", () => dlg.remove());
  showModal(dlg);
  out.select();
}

// --- formatting -------------------------------------------------------------------------------------

const NUMBER = new Intl.NumberFormat(undefined, { maximumFractionDigits: 2 });
export const fmtPts = (n) => NUMBER.format(Math.round(n * 100) / 100);

// Making an Intl formatter costs far more than using one, and toLocaleString makes one per call: keep them.
const FORMATS = new Map();
/** A Date in the device's language: `options` as for Date.toLocaleString. */
export function fmtDate(d, options) {
  const key = JSON.stringify(options);
  let f = FORMATS.get(key);
  if (!f) FORMATS.set(key, f = new Intl.DateTimeFormat(undefined, options));
  return f.format(d);
}

const DAY = 86400000;
export const startOfDay = (d) => new Date(d.getFullYear(), d.getMonth(), d.getDate());
export const addDays = (d, n) => new Date(d.getFullYear(), d.getMonth(), d.getDate() + n, d.getHours(), d.getMinutes());
export const dayKey = (d) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
export const dayDiff = (d, from = new Date()) => Math.round((startOfDay(d) - startOfDay(from)) / DAY);

export const fmtTime = (d) => fmtDate(d, { hour: "numeric", minute: "2-digit" });

export function fmtDay(d, { long = false } = {}) {
  const diff = dayDiff(d);
  if (diff === 0) return "Today";
  if (diff === 1) return "Tomorrow";
  if (diff === -1) return "Yesterday";
  if (diff > 1 && diff < 7) return fmtDate(d, { weekday: long ? "long" : "short" });
  return fmtDate(d, { weekday: "short", day: "numeric", month: "short",
    ...(d.getFullYear() !== new Date().getFullYear() ? { year: "numeric" } : {}) });
}

export function fmtWhen(iso) {
  if (!iso) return "";
  const d = new Date(iso);
  return `${fmtDay(d)} ${fmtTime(d)}`;
}

export const toLocalInput = (iso) => {
  if (!iso) return "";
  const d = new Date(iso);
  const pad = (n) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
};
export const fromLocalInput = (v) => (v ? new Date(v).toISOString() : null);

export const fmtDuration = (m) => (m >= 60 ? `${Math.floor(m / 60)}h${m % 60 ? ` ${m % 60}m` : ""}` : `${m}m`);

export const DAYS = ["MO", "TU", "WE", "TH", "FR", "SA", "SU"];
export function repeatText(r) {
  if (!r) return "";
  if (r === "daily") return "daily";
  const [k, a] = r.split(":");
  if (k === "every") return a === "1" ? "daily" : `every ${a} days`;
  if (k === "weekly") return `weekly ${a.split(",").map((d) => d[0] + d[1].toLowerCase()).join(" ")}`;
  return `monthly on the ${a}`;
}
