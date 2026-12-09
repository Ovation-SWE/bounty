// Per-device look: theme and density. Kept in localStorage; the page works without it.

const KEY = "bountyPrefs";
const DEFAULTS = { theme: "auto", density: "comfortable" };

export function prefs() {
  try { return { ...DEFAULTS, ...JSON.parse(localStorage.getItem(KEY) || "{}") }; } catch { return { ...DEFAULTS }; }
}

export function setPref(k, v) {
  const p = { ...prefs(), [k]: v };
  try { localStorage.setItem(KEY, JSON.stringify(p)); } catch { /* private mode */ }
  applyPrefs(p);
}

export function applyPrefs(p = prefs()) {
  const root = document.documentElement;
  if (p.theme === "auto") delete root.dataset.theme; else root.dataset.theme = p.theme;
  root.dataset.density = p.density;
}
