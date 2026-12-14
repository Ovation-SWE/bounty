// Themes: the colours style.css draws with (--bg, --card, --fg, --accent...). Pure functions, no DOM:
// prefs.js applies what themeVars() returns, and tests/theme.test.mjs runs them in node.
//
// Bounty's own look (auto / light / dark) is style.css itself and needs no variables. Every other theme is a
// *spec*: a ladder of neutrals plus a few colours, named after the Catppuccin roles (base, mantle, crust,
// surface0..2, overlay0, subtext0, text). tokens() maps any spec onto the page's tokens and nudges every text
// colour until it meets WCAG AA on every surface it sits on, so presets and generated themes all pass
// test_a11y's rules, whatever colours went in.
//
// A generated theme stores only its seeds, {name, primary, secondary?, background?, harmony, mode};
// generate() derives the rest. The colour math is Oklab in polar form (OKLCH): equal steps of L look like
// equal steps of lightness at every hue, which is what a ladder of neutrals and accents "of the same weight" need.

export const ACCENTS = ["rosewater", "flamingo", "pink", "mauve", "red", "maroon", "peach", "yellow",
  "green", "teal", "sky", "sapphire", "blue", "lavender"];
const ROLES = ["text", "subtext1", "subtext0", "overlay2", "overlay1", "overlay0", "surface2", "surface1",
  "surface0", "base", "mantle", "crust"];
const hexes = (s) => s.trim().split(/\s+/).map((x) => `#${x}`);
const flavour = (name, dark, accents, neutrals) => {
  const p = { name, dark };
  hexes(accents).forEach((x, i) => { p[ACCENTS[i]] = x; });
  hexes(neutrals).forEach((x, i) => { p[ROLES[i]] = x; });
  return p;
};
// https://catppuccin.com/palette: accents in ACCENTS order, then neutrals in ROLES order
export const CATPPUCCIN = {
  latte: flavour("Catppuccin Latte", false,
    "dc8a78 dd7878 ea76cb 8839ef d20f39 e64553 fe640b df8e1d 40a02b 179299 04a5e5 209fb5 1e66f5 7287fd",
    "4c4f69 5c5f77 6c6f85 7c7f93 8c8fa1 9ca0b0 acb0be bcc0cc ccd0da eff1f5 e6e9ef dce0e8"),
  frappe: flavour("Catppuccin Frappé", true,
    "f2d5cf eebebe f4b8e4 ca9ee6 e78284 ea999c ef9f76 e5c890 a6d189 81c8be 99d1db 85c1dc 8caaee babbf1",
    "c6d0f5 b5bfe2 a5adce 949cbb 838ba7 737994 626880 51576d 414559 303446 292c3c 232634"),
  macchiato: flavour("Catppuccin Macchiato", true,
    "f4dbd6 f0c6c6 f5bde6 c6a0f6 ed8796 ee99a0 f5a97f eed49f a6da95 8bd5ca 91d7e3 7dc4e4 8aadf4 b7bdf8",
    "cad3f5 b8c0e0 a5adcb 939ab7 8087a2 6e738d 5b6078 494d64 363a4f 24273a 1e2030 181926"),
  mocha: flavour("Catppuccin Mocha", true,
    "f5e0dc f2cdcd f5c2e7 cba6f7 f38ba8 eba0ac fab387 f9e2af a6e3a1 94e2d5 89dceb 74c7ec 89b4fa b4befe",
    "cdd6f4 bac2de a6adc8 9399b2 7f849c 6c7086 585b70 45475a 313244 1e1e2e 181825 11111b"),
};

// The themes on offer besides the generated ones. "auto", "light" and "dark" are style.css's own.
export const BUILTIN = [
  ["auto", "Bounty", "Light or dark, as the system is"],
  ["light", "Bounty light", ""],
  ["dark", "Bounty dark", ""],
  ["catppuccin", "Catppuccin", "Latte by day, Frappé by night"],
  ["latte", "Latte", ""], ["frappe", "Frappé", ""], ["macchiato", "Macchiato", ""], ["mocha", "Mocha", ""],
];
// Bounty's own colours, for the swatches in Settings (style.css is the source of truth for the page).
export const BOUNTY = {
// The swatch shows the page (bg: the sidebar's tier) with a pane on it (card), as the TUI draws them.
  light: { bg: "#e6e9ef", card: "#eff1f5", fg: "#4c4f69", accent: "#c0103a", focus: "#7a2fd9", good: "#2a7019", bad: "#c0103a" },  // Latte + Red
  dark: { bg: "#11111b", card: "#1e1e2e", fg: "#cdd6f4", accent: "#f38ba8", focus: "#cba6f7", good: "#a6e3a1", bad: "#f38ba8" },   // Mocha + Red
};

export const HARMONIES = {  // hue offsets from the primary, in degrees, after colour-wheel convention
  complementary: [180, 150],
  analogous: [30, -30],
  triadic: [120, 240],
  split: [150, 210],
  tetradic: [90, 180],
  monochrome: [0, 0],
};

// ------------------------------------------------------------ colour math

const toLin = (c) => (c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4);
const toGam = (c) => (c <= 0.0031308 ? 12.92 * c : 1.055 * c ** (1 / 2.4) - 0.055);
export function parseHex(hex) {
  let x = String(hex ?? "").trim().replace(/^#/, "");
  if (x.length === 3) x = [...x].map((c) => c + c).join("");
  if (!/^[0-9a-f]{6}$/i.test(x)) return null;
  return [0, 2, 4].map((i) => parseInt(x.slice(i, i + 2), 16) / 255);
}
const toHex = (rgb) => `#${rgb.map((c) => Math.round(Math.min(1, Math.max(0, c)) * 255).toString(16).padStart(2, "0")).join("")}`;

function rgbToOklch(rgb) {
  const [r, g, b] = rgb.map(toLin);
  const l = Math.cbrt(0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b);
  const m = Math.cbrt(0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b);
  const s = Math.cbrt(0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b);
  const L = 0.2104542553 * l + 0.793617785 * m - 0.0040720468 * s;
  const A = 1.9779984951 * l - 2.428592205 * m + 0.4505937099 * s;
  const B = 0.0259040371 * l + 0.7827717662 * m - 0.808675766 * s;
  return { l: L, c: Math.hypot(A, B), h: ((Math.atan2(B, A) * 180) / Math.PI + 360) % 360 };
}
function oklchToRgbRaw({ l: L, c, h }) {
  const A = c * Math.cos((h * Math.PI) / 180), B = c * Math.sin((h * Math.PI) / 180);
  const l = (L + 0.3963377774 * A + 0.2158037573 * B) ** 3;
  const m = (L - 0.1055613458 * A - 0.0638541728 * B) ** 3;
  const s = (L - 0.0894841775 * A - 1.291485548 * B) ** 3;
  return [
    4.0767416621 * l - 3.3077115913 * m + 0.2309699292 * s,
    -1.2684380046 * l + 2.6097574011 * m - 0.3413193965 * s,
    -0.0041960863 * l - 0.7034186147 * m + 1.707614701 * s,
  ];
}
const inGamut = (rgb) => rgb.every((v) => v >= -1e-4 && v <= 1 + 1e-4);
export function oklchToHex(col) {
  const lc = { l: Math.min(1, Math.max(0, col.l)), c: Math.max(0, col.c), h: col.h };
  if (!inGamut(oklchToRgbRaw(lc))) {  // keep lightness and hue, give up chroma
    let lo = 0, hi = lc.c;
    for (let i = 0; i < 20; i++) { const mid = (lo + hi) / 2; if (inGamut(oklchToRgbRaw({ ...lc, c: mid }))) lo = mid; else hi = mid; }
    lc.c = lo;
  }
  return toHex(oklchToRgbRaw(lc).map(toGam));
}
export const oklch = (hex) => rgbToOklch(parseHex(hex) || [0, 0, 0]);

// WCAG 2 contrast (the same formula as tests/test_a11y.py)
const luminance = (hex) => { const [r, g, b] = (parseHex(hex) || [0, 0, 0]).map(toLin); return 0.2126 * r + 0.7152 * g + 0.0722 * b; };
export function contrast(a, b) {
  const [x, y] = [luminance(a), luminance(b)].sort((p, q) => q - p);
  return (x + 0.05) / (y + 0.05);
}
export function mix(a, b, t) {  // t of a over b, in sRGB (what color-mix(in srgb) does)
  const p = parseHex(a), q = parseHex(b);
  return toHex(p.map((v, i) => v * t + q[i] * (1 - t)));
}
const hueDist = (a, b) => ((b - a + 540) % 360) - 180;  // signed, -180..180
const worst = (hex, against) => Math.min(...against.map((b) => contrast(hex, b)));

// Move a colour's lightness away from the surfaces until it reaches `ratio` on all of them, keeping hue and as
// much chroma as the gamut allows: the smallest change that makes it legible.
function legible(col, against, ratio, lighter) {
  const c = { ...col };
  for (let i = 0; i < 101 && worst(oklchToHex(c), against) < ratio; i++) {
    c.l = Math.min(1, Math.max(0, c.l + (lighter ? 0.01 : -0.01)));
    if (c.l === 0 || c.l === 1) break;
  }
  return c;
}
const readable = (hex, against, ratio, lighter) => oklchToHex(legible(oklch(hex), against, ratio, lighter));

// Text on a filled colour (a primary button, a count badge): white or near-black, whichever reads; if neither
// reaches 4.5:1 the fill moves away from the better one until it does.
function onFill(fill) {
  const ink = contrast("#ffffff", fill) >= contrast("#16171d", fill) ? "#ffffff" : "#16171d";
  return { fill: readable(fill, [ink], 4.5, ink !== "#ffffff"), ink };
}

// ------------------------------------------------------------ generator
// From one to three seed colours: the primary becomes the accent, the neutrals are tinted with the background
// seed (or faintly with the primary's hue), a second accent comes from the seed or from the chosen harmony on
// the colour wheel, and the semantic colours (warnings, errors, success) keep their conventional hues but are
// pulled toward the primary ("harmonized") and given the accent's weight so they sit together.
export function generate(seed, systemDark = true) {
  const P = oklch(parseHex(seed.primary) ? seed.primary : "#c8851a");
  const bg = parseHex(seed.background) ? oklch(seed.background) : null;
  const dark = seed.mode === "light" ? false : seed.mode === "dark" ? true : seed.mode === "background" && bg ? bg.l < 0.6 : systemDark;
  const nh = bg && bg.c > 0.008 ? bg.h : P.h;
  // tinted neutrals: Catppuccin's are about 0.03 chroma when dark, 0.015 when light
  const nc = bg ? Math.min(bg.c, 0.07) : Math.min(dark ? 0.035 : 0.018, P.c * (dark ? 0.25 : 0.12) + 0.006);
  // a ladder in Catppuccin's proportions (Frappé / Latte, measured in OKLCH); a background seed sets the base
  // lightness, held inside the range that suits the mode
  const baseL = bg ? (dark ? Math.min(0.36, Math.max(0.16, bg.l)) : Math.min(0.985, Math.max(0.9, bg.l))) : dark ? 0.24 : 0.965;
  const steps = dark
    ? { crust: -0.045, mantle: -0.025, base: 0, surface0: 0.07, surface1: 0.135, surface2: 0.2, overlay0: 0.27, subtext0: 0.45, text: 0.62 }
    : { crust: -0.06, mantle: -0.03, base: 0, surface0: -0.085, surface1: -0.135, surface2: -0.18, overlay0: -0.28, subtext0: -0.43, text: -0.6 };
  const spec = { dark, name: seed.name || "Custom" };
  for (const [role, d] of Object.entries(steps)) {
    const chroma = role === "text" || role === "subtext0" ? Math.min(0.06, nc * 1.4) : nc;
    spec[role] = oklchToHex({ l: baseL + d, c: chroma, h: nh });
  }
  // accents: Catppuccin-like weight (pastel on dark, saturated on light)
  const weight = (col) => ({ l: dark ? Math.max(col.l, 0.72) : Math.min(col.l, 0.58), c: Math.min(col.c, dark ? 0.15 : 0.2), h: col.h });
  const accentCol = weight(P);
  spec.accent = oklchToHex(accentCol);
  const offsets = HARMONIES[seed.harmony] || HARMONIES.complementary;
  const at = (deg) => ({ l: accentCol.l, c: Math.max(accentCol.c, 0.06), h: (P.h + deg + 360) % 360 });
  const second = parseHex(seed.secondary) ? weight(oklch(seed.secondary)) : at(offsets[0]);
  if (seed.harmony === "monochrome" && !parseHex(seed.secondary)) {  // a tint (dark) or shade (light) of the primary
    second.l = dark ? Math.min(0.93, accentCol.l + 0.1) : Math.max(0.25, accentCol.l - 0.13);
    second.c = accentCol.c * 0.7;
  }
  spec.secondary = oklchToHex(second);
  // semantic hues, harmonized: turned up to 15° toward the primary
  const harmonize = (hue) => {
    const d = hueDist(hue, P.h);
    return oklchToHex({ l: accentCol.l, c: Math.min(Math.max(accentCol.c, 0.09), 0.16), h: (hue + Math.sign(d) * Math.min(15, Math.abs(d) * 0.5) + 360) % 360 });
  };
  spec.gen = harmonize(65);
  spec.danger = harmonize(25);
  spec.success = harmonize(145);
  return spec;
}

// ------------------------------------------------------------ spec -> tokens

export function catppuccinSpec(flav, accentName) {
  const p = CATPPUCCIN[flav] || CATPPUCCIN.frappe;
  const accent = p[accentName] ? accentName : "mauve";
  const secondary = accent === "blue" ? "lavender" : "blue";
  return { ...p, accent: p[accent], secondary: p[secondary], gen: p.peach, danger: p.red, success: p.green };
}

// The tokens style.css reads, every text colour checked: 7:1 for body text, 4.5:1 for the rest on --bg, --bg2
// and --card; 3:1 for the focus ring.
export function tokens(s) {
  const d = s.dark;
  const bg = s.base;
  const bg2 = d ? mix(s.surface0, s.base, 0.4) : s.mantle;
  const card = d ? mix(s.surface0, s.base, 0.7) : mix("#ffffff", s.base, 0.7);
  const on = [bg, bg2, card];
  const text = (hex, ratio = 4.5) => readable(hex, on, ratio, d);
  const accent = onFill(s.accent);
  const bad = text(s.danger);
  const badInk = contrast("#ffffff", bad) >= contrast("#16171d", bad) ? "#ffffff" : "#16171d";
  const good = text(s.success);
  const focus = readable(s.secondary, [bg], 3, d);
  const shadowRgb = d ? "0 0 0" : (parseHex(s.text) || [0, 0, 0]).map((v) => Math.round(v * 255)).join(" ");
  return {
    "--bg": bg, "--bg2": bg2, "--card": card, "--line": d ? mix(s.surface1, card, 0.6) : s.surface0,
    "--fg": text(s.text, 7), "--muted": text(s.subtext0),
    "--accent": text(s.accent), "--accent-bg": accent.fill, "--accent-fg": accent.ink,
    "--good": good, "--bad": bad, "--bad-fg": contrast(badInk, bad) >= 4.5 ? badInk : (d ? "#000000" : "#ffffff"),
    "--warn": text(s.gen), "--focus": focus,
    "--shadow": `0 8px 30px rgb(${shadowRgb} / ${d ? 0.5 : 0.14})`,
    "--earn": good, "--spend": focus,
    "color-scheme": d ? "dark" : "light",
  };
}
export const VARS = Object.keys(tokens(catppuccinSpec("frappe", "mauve")));

// The spec for a theme id, or null for Bounty's own (style.css). `dark` is the system's preference.
export function specFor(id, { accent = "mauve", customThemes = {}, dark = false } = {}) {
  if (CATPPUCCIN[id]) return catppuccinSpec(id, accent);
  if (id === "catppuccin") return catppuccinSpec(dark ? "frappe" : "latte", accent);
  if (String(id).startsWith("custom:")) {
    const seed = customThemes[id.slice(7)];
    if (seed) return generate(seed, dark);
  }
  return null;
}
export const themeVars = (id, opts) => { const s = specFor(id, opts); return s && tokens(s); };
// Does this theme change with the system's light/dark setting?
export const followsSystem = (id, customThemes = {}) => id === "auto" || id === "catppuccin"
  || (String(id).startsWith("custom:") && !["light", "dark", "background"].includes(customThemes[id.slice(7)]?.mode));

// A pleasant starting point: a mid-chroma primary at a random hue, and a random harmony.
export function randomSeed(rand = Math.random) {
  const names = Object.keys(HARMONIES).filter((k) => k !== "monochrome");
  return {
    primary: oklchToHex({ l: 0.62 + rand() * 0.12, c: 0.1 + rand() * 0.08, h: rand() * 360 }),
    harmony: names[Math.floor(rand() * names.length)],
  };
}
