// The theme generator (static/lib/theme.js): every preset and every generated theme meets the same WCAG rules
// tests/test_a11y.py holds style.css's own themes to.
import assert from "node:assert/strict";
import { test } from "node:test";
import { ACCENTS, CATPPUCCIN, HARMONIES, contrast, generate, randomSeed, specFor, tokens } from "../src/bounty/static/lib/theme.js";

function checkAA(t, where) {
  for (const text of ["--fg", "--muted", "--accent", "--bad", "--good", "--warn"]) {
    for (const bg of ["--bg", "--bg2", "--card"]) {
      const c = contrast(t[text], t[bg]);
      assert.ok(c >= 4.5, `${where}: ${text} on ${bg} is ${c.toFixed(2)}:1`);
    }
  }
  assert.ok(contrast(t["--fg"], t["--bg"]) >= 7, `${where}: body text`);
  assert.ok(contrast(t["--accent-fg"], t["--accent-bg"]) >= 4.5, `${where}: primary button`);
  assert.ok(contrast(t["--bad-fg"], t["--bad"]) >= 4.5, `${where}: count badge`);
  assert.ok(contrast(t["--focus"], t["--bg"]) >= 3, `${where}: focus ring`);
  for (const [k, v] of Object.entries(t)) if (k !== "--shadow" && k !== "color-scheme") assert.match(v, /^#[0-9a-f]{6}$/, `${where}: ${k}`);
}

test("every Catppuccin flavour and accent meets AA", () => {
  for (const flav of Object.keys(CATPPUCCIN)) for (const a of ACCENTS) checkAA(tokens(specFor(flav, { accent: a })), `${flav}/${a}`);
});

test("generated themes meet AA, light and dark, whatever the seeds", () => {
  let n = 0, seedState = 7;
  const rand = () => ((seedState = (seedState * 16807) % 2147483647) / 2147483647);  // repeatable
  const hex = () => `#${Math.floor(rand() * 0xffffff).toString(16).padStart(6, "0")}`;
  for (let i = 0; i < 300; i++) {
    const seed = { ...randomSeed(rand), primary: hex(), harmony: Object.keys(HARMONIES)[i % 6],
      secondary: i % 3 === 0 ? hex() : undefined, background: i % 4 === 0 ? hex() : undefined,
      mode: ["system", "light", "dark", "background"][i % 4] };
    for (const dark of [false, true]) { checkAA(tokens(generate(seed, dark)), JSON.stringify(seed)); n++; }
  }
  for (const primary of ["#000000", "#ffffff", "#ffff00", "#0000ff", "#808080"]) {
    for (const mode of ["light", "dark"]) checkAA(tokens(generate({ primary, mode })), `${primary} ${mode}`);
  }
  assert.ok(n === 600);
});

test("modes: light and dark are fixed, system follows, background reads the seed", () => {
  assert.equal(generate({ primary: "#3366ff", mode: "light" }, true).dark, false);
  assert.equal(generate({ primary: "#3366ff", mode: "dark" }, false).dark, true);
  assert.equal(generate({ primary: "#3366ff", mode: "system" }, true).dark, true);
  assert.equal(generate({ primary: "#3366ff", mode: "background", background: "#101418" }, false).dark, true);
  assert.equal(generate({ primary: "#3366ff", mode: "background", background: "#f4f1ea" }, true).dark, false);
});

test("specFor: Bounty's own themes are style.css's, custom ones come from their seeds", () => {
  for (const id of ["auto", "light", "dark", "custom:missing"]) assert.equal(specFor(id, { customThemes: {} }), null);
  assert.equal(specFor("catppuccin", { dark: true }).name, "Catppuccin Frappé");
  assert.equal(specFor("catppuccin", { dark: false }).name, "Catppuccin Latte");
  const s = specFor("custom:a", { customThemes: { a: { name: "Sea", primary: "#1a9e9e", mode: "dark" } } });
  assert.equal(s.name, "Sea");
  assert.equal(s.dark, true);
});
