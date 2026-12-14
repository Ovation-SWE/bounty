// Per-device look and keys: theme, accent, generated themes, density, and whether single-key shortcuts are on
// (WCAG 2.1.4). Kept in localStorage; the page works without it.
//
// theme: "auto" | "light" | "dark" (style.css's own) | a Catppuccin flavour | "catppuccin" | "custom:<id>".
// Any theme but Bounty's own is painted as inline variables on <html> (lib/theme.js), and cached under
// THEME_CACHE so index.html can paint them before the stylesheet does (no flash of the default).

import { VARS, followsSystem, themeVars } from "./theme.js";

const KEY = "bountyPrefs";
export const THEME_CACHE = "bountyTheme";
const DEFAULTS = { theme: "auto", density: "comfortable", accent: "mauve", customThemes: {}, singleKeys: true };
const systemDark = matchMedia("(prefers-color-scheme: dark)");

export function prefs() {
  try { return { ...DEFAULTS, ...JSON.parse(localStorage.getItem(KEY) || "{}") }; } catch { return { ...DEFAULTS }; }
}

export const setPref = (k, v) => setPrefs({ [k]: v });

export function setPrefs(patch) {
  const p = { ...prefs(), ...patch };
  try { localStorage.setItem(KEY, JSON.stringify(p)); } catch { /* private mode */ }
  applyPrefs(p);
}

/** Paint a set of theme variables on an element (the page, or a preview); null clears them. */
export function paintVars(el, vars) {
  for (const k of VARS) el.style.removeProperty(k);
  if (vars) for (const [k, v] of Object.entries(vars)) el.style.setProperty(k, v);
}

export function applyPrefs(p = prefs()) {
  const root = document.documentElement;
  const vars = themeVars(p.theme, { accent: p.accent, customThemes: p.customThemes, dark: systemDark.matches });
  paintVars(root, vars);
  const scheme = vars ? vars["color-scheme"] : p.theme === "auto" ? null : p.theme;
  if (scheme) root.dataset.theme = scheme; else delete root.dataset.theme;
  root.dataset.density = p.density;
  if (p.singleKeys === false) root.dataset.keys = "off"; else delete root.dataset.keys;
  try { if (vars) localStorage.setItem(THEME_CACHE, JSON.stringify(vars)); else localStorage.removeItem(THEME_CACHE); } catch { /* private mode */ }
  // the browser's own chrome (the address bar, the installed app's title bar) takes the page colour
  const paper = vars?.["--bg"];
  for (const m of document.querySelectorAll('meta[name="theme-color"]')) {
    if (!m.dataset.default) m.dataset.default = m.content;
    m.content = paper || m.dataset.default;
  }
}

// Themes that follow the system repaint when it switches.
systemDark.addEventListener("change", () => { const p = prefs(); if (followsSystem(p.theme, p.customThemes)) applyPrefs(p); });
