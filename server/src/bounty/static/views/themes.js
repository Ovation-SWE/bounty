// Settings › Appearance: the theme picker, the Catppuccin accents, the theme generator, and density.
// Previews are small pieces of page with the theme's variables painted on them (CSS variables inherit), so they
// draw with the same rules as the app.

import { paintVars, prefs, setPref, setPrefs } from "../lib/prefs.js";
import { ACCENTS, BOUNTY, BUILTIN, CATPPUCCIN, HARMONIES, contrast, generate, parseHex, randomSeed, themeVars, tokens } from "../lib/theme.js";
import { ask, fill, h, toast } from "../lib/ui.js";

const systemDark = () => matchMedia("(prefers-color-scheme: dark)").matches;
const HARMONY_NAMES = { complementary: "Complementary", analogous: "Analogous", triadic: "Triadic", split: "Split complementary",
  tetradic: "Tetradic", monochrome: "Monochrome" };
const MODES = [["system", "Follow system"], ["light", "Light"], ["dark", "Dark"], ["background", "From background"]];

// The variables a swatch needs for one of Bounty's own themes (style.css holds the real ones).
function bountyVars(dark) {
  const b = BOUNTY[dark ? "dark" : "light"];
  return { "--bg": b.bg, "--card": b.card, "--fg": b.fg, "--accent-bg": b.accent, "--focus": b.focus, "--good": b.good, "--bad": b.bad };
}
function varsFor(id, p) {
  if (id === "auto") return bountyVars(systemDark());
  if (id === "light" || id === "dark") return bountyVars(id === "dark");
  return themeVars(id, { accent: p.accent, customThemes: p.customThemes, dark: systemDark() });
}

function swatch(vars) {
  const s = h("span", { class: "theme-swatch", "aria-hidden": "true" },
    h("span", { class: "sw-card" }, h("span", { class: "sw-pill" }), h("span", { class: "sw-line" })),
    h("span", { class: "sw-dots" }, h("span", { class: "sw-dot good" }), h("span", { class: "sw-dot bad" }), h("span", { class: "sw-dot focus" })));
  paintVars(s, vars);
  return s;
}

// A small piece of the app, drawn in the theme.
function preview(vars, label) {
  const el = h("div", { class: "theme-preview", role: "img", "aria-label": `Preview, ${label}` },
    h("div", { class: "tp-top" }, h("b", {}, "Today"), h("span", { class: "tp-wallet" }, "120 ", h("small", {}, "pts"))),
    h("div", { class: "tp-row" }, h("span", { class: "tp-check" }), h("span", { class: "grow" }, "Write the report"),
      h("span", { class: "tp-chip" }, "Work"), h("span", { class: "tp-pts" }, "+8")),
    h("div", { class: "tp-row" }, h("span", { class: "tp-check done" }), h("span", { class: "grow tp-muted" }, "Morning run"),
      h("span", { class: "tp-good" }, "+5")),
    h("div", { class: "tp-row" }, h("span", { class: "tp-check" }), h("span", { class: "grow" }, "Call the bank"),
      h("span", { class: "tp-bad" }, "Overdue")),
    h("div", { class: "tp-foot" }, h("span", { class: "tp-warn" }, "Due soon"), h("span", { class: "grow" }),
      h("span", { class: "tp-ghost" }, "Later"), h("span", { class: "tp-primary" }, "Add task")));
  paintVars(el, vars);
  return el;
}

// How each text colour reads on the page (the generator already holds them to AA; this shows the margin).
function report(vars) {
  const pairs = [["Text", "--fg"], ["Secondary text", "--muted"], ["Accent", "--accent"], ["Errors", "--bad"], ["Success", "--good"]];
  return h("p", { class: "muted small theme-report" },
    pairs.map(([l, k]) => `${l} ${contrast(vars[k], vars["--bg"]).toFixed(1)}:1`).join(" · "),
    ` · Button ${contrast(vars["--accent-fg"], vars["--accent-bg"]).toFixed(1)}:1`);
}

function seg(label, options, value, pick) {
  return h("div", { class: "seg wrap", role: "radiogroup", "aria-label": label },
    options.map(([v, l]) => h("button", { type: "button", role: "radio", "aria-checked": String(value === v), class: value === v ? "on" : "",
      onclick: () => pick(v) }, l)));
}

export function appearancePage(el) {
  const p = prefs();
  const custom = Object.entries(p.customThemes || {});
  const choose = (id) => { setPref("theme", id); appearancePage(el); };
  const tile = (id, name, hint) => h("button", { type: "button", role: "radio", class: `theme-tile${p.theme === id ? " on" : ""}`,
    "aria-checked": String(p.theme === id), title: hint || null, onclick: () => choose(id) },
    swatch(varsFor(id, p)), h("span", { class: "theme-name" }, name));

  const grid = h("div", { class: "theme-grid", role: "radiogroup", "aria-label": "Theme" },
    BUILTIN.map(([id, name, hint]) => tile(id, name, hint)),
    custom.map(([id, seed]) => tile(`custom:${id}`, seed.name || "Custom", "Generated")));

  const isCatppuccin = p.theme === "catppuccin" || CATPPUCCIN[p.theme];
  const accents = isCatppuccin && h("div", {},
    h("h3", { class: "mt" }, "Accent"),
    h("div", { class: "accent-grid", role: "radiogroup", "aria-label": "Accent" }, ACCENTS.map((a) => {
      const flav = CATPPUCCIN[p.theme] || CATPPUCCIN[systemDark() ? "frappe" : "latte"];
      const dot = h("span", { class: "accent-dot", "aria-hidden": "true" });
      dot.style.background = flav[a];
      return h("button", { type: "button", role: "radio", "aria-checked": String(p.accent === a), class: `chip${p.accent === a ? " on" : ""}`,
        onclick: () => { setPref("accent", a); appearancePage(el); } }, dot, a[0].toUpperCase() + a.slice(1));
    })));

  const current = p.theme.startsWith("custom:") ? p.theme.slice(7) : null;
  const editing = h("div", {});
  const customActions = current && p.customThemes[current] && h("div", { class: "row wrap mt" },
    h("button", { type: "button", class: "small", onclick: () => generator(editing, el, current) }, "Edit this theme"),
    h("button", { type: "button", class: "small", onclick: () => generator(editing, el, null, { ...p.customThemes[current], name: `${p.customThemes[current].name || "Custom"} copy` }) }, "Duplicate"),
    h("button", { type: "button", class: "small danger", onclick: async () => {
      if (!(await ask({ title: `Delete “${p.customThemes[current].name || "Custom"}”?`, ok: "Delete", danger: true }))) return;
      const rest = { ...p.customThemes };
      delete rest[current];
      setPrefs({ customThemes: rest, theme: "auto" });
      appearancePage(el);
    } }, "Delete"));

  fill(el,
    h("div", { class: "card" },
      h("h3", {}, "Theme"), grid, accents, customActions,
      h("div", { class: "row wrap mt" },
        h("button", { type: "button", class: "small", onclick: () => generator(editing, el, null) }, "Create a theme…")),
      editing),
    h("div", { class: "card" },
      h("h3", {}, "Density"),
      seg("Density", [["comfortable", "Comfortable"], ["compact", "Compact"]], p.density, (v) => { setPref("density", v); appearancePage(el); }),
      h("p", { class: "muted small" }, "Saved on this device only.")));
}

// The generator: one to three seed colours, a harmony and a mode; previews update as the colours move.
function generator(box, page, id, start = null) {
  const p = prefs();
  const seed = { name: "", primary: "#c8851a", harmony: "complementary", mode: "system", ...(start || (id && p.customThemes[id]) || randomSeed()) };
  const colour = (name, label, optional) => {
    const input = h("input", { type: "color", name, value: parseHex(seed[name]) ? seed[name] : "#808080", "aria-label": label });
    const on = optional && h("input", { type: "checkbox", "aria-label": `Use a ${label.toLowerCase()}` });
    if (on) { on.checked = !!parseHex(seed[name]); input.disabled = !on.checked; }
    const sync = () => { if (on) input.disabled = !on.checked; seed[name] = !on || on.checked ? input.value : null; draw(); };
    input.addEventListener("input", sync);
    on?.addEventListener("change", sync);
    return { input, el: h("label", { class: "field" }, h("span", {}, on ? h("span", { class: "row tight" }, on, label) : label), input) };
  };
  const primary = colour("primary", "Primary colour");
  const secondary = colour("secondary", "Second colour", true);
  const background = colour("background", "Background", true);
  const name = h("input", { name: "name", value: seed.name || "", maxlength: "40", placeholder: "My theme", "aria-label": "Name" });
  name.addEventListener("input", () => { seed.name = name.value; });
  const harmony = h("select", { "aria-label": "Harmony" }, Object.keys(HARMONIES).map((k) => h("option", { value: k }, HARMONY_NAMES[k])));
  harmony.value = seed.harmony;
  harmony.addEventListener("change", () => { seed.harmony = harmony.value; draw(); });
  const modeBox = h("div", {});
  const previews = h("div", { class: "theme-previews" });

  function draw() {
    fill(modeBox, seg("Mode", MODES.filter(([m]) => m !== "background" || parseHex(seed.background)),
      seed.mode === "background" && !parseHex(seed.background) ? "system" : seed.mode, (m) => { seed.mode = m; draw(); }));
    const both = seed.mode === "system" || (seed.mode === "background" && !parseHex(seed.background));
    const one = (dark) => { const s = generate(seed, dark), v = tokens(s); return h("div", {}, preview(v, s.dark ? "dark" : "light"), report(v)); };
    fill(previews, both ? [one(false), one(true)] : one(seed.mode === "dark"));
  }

  const save = () => {
    const key = id || Date.now().toString(36);
    const clean = { name: (seed.name || "").trim() || "Custom", primary: seed.primary, harmony: seed.harmony, mode: seed.mode };
    if (parseHex(seed.secondary)) clean.secondary = seed.secondary;
    if (parseHex(seed.background)) clean.background = seed.background;
    setPrefs({ customThemes: { ...prefs().customThemes, [key]: clean }, theme: `custom:${key}` });
    toast(`Theme “${clean.name}” saved`);
    appearancePage(page);
  };
  const shuffle = () => { Object.assign(seed, randomSeed()); primary.input.value = seed.primary; harmony.value = seed.harmony; draw(); };

  fill(box, h("div", { class: "theme-gen mt" },
    h("h3", {}, id ? "Edit theme" : "New theme"),
    h("div", { class: "fields" },
      h("label", { class: "field wide" }, h("span", {}, "Name"), name),
      primary.el, secondary.el, background.el,
      h("label", { class: "field" }, h("span", {}, "Harmony"), harmony)),
    h("p", { class: "muted small" }, "The primary colour becomes the accent. Without a second colour, the harmony picks one from the colour wheel. "
      + "A background tints the greys. Every text colour is adjusted until it reads (WCAG AA)."),
    modeBox, previews,
    h("div", { class: "row wrap end mt" },
      h("button", { type: "button", class: "ghost", onclick: shuffle }, "Surprise me"),
      h("button", { type: "button", class: "ghost", onclick: () => fill(box) }, "Cancel"),
      h("button", { type: "button", class: "primary", onclick: save }, id ? "Save" : "Save and use"))));
  draw();
  name.focus();
}
