// Tap-first pickers for a task's fields: chip rows, a cycling button (click up, right-click down, flick on touch),
// a stepper and an analog clock. The detail pane, the drag dock and the task row build on these, so setting a
// field is a tap or a drag; each picker that takes a number or a date still has an "exact" input for typing.

import { addDays, dayKey, fmtDuration, fmtPts, fmtTime, h, startOfDay } from "../lib/ui.js";

// --- cycles ---------------------------------------------------------------------------------------------------

/** Priority 4 (none) → 3 → 2 → 1 → back to 4; down goes the other way. */
export const priorityUp = (p) => (p <= 1 ? 4 : p - 1);
export const priorityDown = (p) => (p >= 4 ? 1 : p + 1);
export const PRIORITY_NAMES = { 1: "P1 urgent", 2: "P2 high", 3: "P3 medium", 4: "No priority" };

/** Points as difficulty: an effort scale, wrapping at either end. A value between steps goes to the next step. */
export const POINT_STEPS = [1, 2, 3, 5, 8, 13, 20, 30, 50];
export const pointsUp = (v) => POINT_STEPS.find((s) => s > v + 1e-9) ?? POINT_STEPS[0];
export const pointsDown = (v) => [...POINT_STEPS].reverse().find((s) => s < v - 1e-9) ?? POINT_STEPS.at(-1);
export const DIFFICULTY = (v) => (v <= 2 ? "easy" : v <= 5 ? "medium" : v <= 13 ? "hard" : "epic");

/**
 * Make `el` (a button) a cycler: click, Enter or ↑ steps up; right-click, shift-click or ↓ steps down; on touch,
 * a tap steps up and a flick down steps down (a flick up steps up). `step(dir)` is called with +1 or -1.
 */
export function cycler(el, step) {
  let y0 = null, flicked = false;
  el.addEventListener("click", (e) => {
    e.preventDefault(); e.stopPropagation();
    if (flicked) { flicked = false; return; }
    step(e.shiftKey ? -1 : 1);
  });
  el.addEventListener("contextmenu", (e) => { e.preventDefault(); e.stopPropagation(); step(-1); });
  el.addEventListener("keydown", (e) => {
    if (e.key === "ArrowUp" || e.key === "ArrowDown") { e.preventDefault(); e.stopPropagation(); step(e.key === "ArrowUp" ? 1 : -1); }
  });
  el.addEventListener("pointerdown", (e) => { if (e.pointerType === "touch") y0 = e.clientY; });
  el.addEventListener("pointerup", (e) => {
    if (y0 == null) return;
    const dy = e.clientY - y0;
    y0 = null;
    if (Math.abs(dy) > 16) { flicked = true; step(dy < 0 ? 1 : -1); }
  });
  el.addEventListener("pointercancel", () => { y0 = null; });
  el.classList.add("cycler");
  return el;
}

/** Run `fn` once things go quiet for `ms` (several quick clicks on a cycler make one save). */
export function settle(fn, ms = 650) {
  let timer = 0;
  const f = (...a) => { clearTimeout(timer); timer = setTimeout(() => fn(...a), ms); };
  f.now = (...a) => { clearTimeout(timer); fn(...a); };
  return f;
}

// --- chips ----------------------------------------------------------------------------------------------------

/**
 * A row of chips, one of which is on: a radio group. `options` are [value, label, extra?] where extra is
 * {cls, title}. `same(a, b)` compares values (default ===). `onPick(value)` fires on a tap.
 */
export function chips(label, options, current, onPick, { same = (a, b) => a === b, cls = "" } = {}) {
  const group = h("div", { class: `chips pick-chips ${cls}`, role: "radiogroup", "aria-label": label });
  const draw = (cur, tapped = null) => {
    // two chips can mean the same thing (In 2 days and Next week on a Saturday): only one is on, the tapped one
    const first = tapped ?? options.findIndex(([v]) => same(v, cur));
    group.replaceChildren(...options.map(([v, text, extra = {}], i) => {
      const on = i === first;
      return h("button", { type: "button", role: "radio", "aria-checked": String(on), class: `chip${on ? " on" : ""} ${extra.cls || ""}`,
        title: extra.title || null, tabindex: on || (!options.some(([x]) => same(x, cur)) && v === options[0][0]) ? "0" : "-1",
        onclick: () => { draw(v, i); onPick(v); } }, extra.dot ? h("span", { class: `dot-color ${extra.dot}` }) : null, text);
    }));
  };
  // Arrow keys move between chips, as in any radio group.
  group.addEventListener("keydown", (e) => {
    const list = [...group.querySelectorAll("button")];
    const i = list.indexOf(document.activeElement);
    const to = { ArrowRight: i + 1, ArrowDown: i + 1, ArrowLeft: i - 1, ArrowUp: i - 1 }[e.key];
    if (to == null || i < 0) return;
    e.preventDefault();
    list[(to + list.length) % list.length].focus();
  });
  draw(current);
  group.set = (cur) => draw(cur);
  return group;
}

/** Toggle chips: several can be on. onToggle(value, on). */
export function toggles(label, options, isOn, onToggle) {
  return h("div", { class: "chips pick-chips", role: "group", "aria-label": label },
    options.map(([v, text]) => {
      const b = h("button", { type: "button", class: `chip${isOn(v) ? " on" : ""}`, "aria-pressed": String(isOn(v)) }, text);
      b.addEventListener("click", () => {
        const on = b.getAttribute("aria-pressed") !== "true";
        b.setAttribute("aria-pressed", String(on));
        b.classList.toggle("on", on);
        onToggle(v, on);
      });
      return b;
    }));
}

// --- days and times -------------------------------------------------------------------------------------------

/** Quick days: [label, Date]. "Weekend" is the coming Saturday; "Next week" the coming Monday. */
export function quickDays(now = new Date()) {
  const sat = addDays(now, ((6 - now.getDay() + 7) % 7) || 7);
  const mon = addDays(now, ((8 - now.getDay()) % 7) || 7);
  return [["Today", now], ["Tomorrow", addDays(now, 1)], ["In 2 days", addDays(now, 2)], ["Weekend", sat], ["Next week", mon]];
}

/** The same clock time on `day` (or `hour`:00 for a date that had none). */
export function onDay(iso, day, hour = 18) {
  const old = iso ? new Date(iso) : null;
  const d = startOfDay(day);
  d.setHours(old ? old.getHours() : hour, old ? old.getMinutes() : 0);
  return d;
}

/** `hh:mm` on `iso`'s day (or `day`). With no day at all: today, or tomorrow if that time has passed. */
export function atTime(iso, hh, mm, day = null) {
  const base = day ? new Date(day) : iso ? new Date(iso) : new Date();
  const d = startOfDay(base);
  d.setHours(hh, mm);
  if (!day && !iso && d < new Date()) d.setDate(d.getDate() + 1);
  return d;
}

/** Day chips + a date input for any other day. onPick("YYYY-MM-DD" | null). */
export function dayPicker(label, iso, onPick, { none = "No date", other: withOther = true } = {}) {
  const cur = iso ? dayKey(new Date(iso)) : null;
  const opts = quickDays().map(([l, d]) => [dayKey(d), l, { title: d.toLocaleDateString(undefined, { weekday: "long", day: "numeric", month: "short" }) }]);
  opts.push([null, none]);
  const other = h("input", { type: "date", "aria-label": `${label}: another day`, class: "day-other", value: cur || "" });
  const row = chips(label, opts, cur, (k) => { other.value = k || ""; onPick(k); });
  other.addEventListener("change", () => { if (other.value) { row.set(other.value); onPick(other.value); } });
  return h("div", { class: "day-picker" }, row, withOther ? other : null);
}

// --- the clock ------------------------------------------------------------------------------------------------

const NS = "http://www.w3.org/2000/svg";
const svg = (tag, attrs = {}, text = null) => {
  const el = document.createElementNS(NS, tag);
  for (const [k, v] of Object.entries(attrs)) el.setAttribute(k, v);
  if (text != null) el.textContent = text;
  return el;
};
const C = 100, R_OUT = 96, R_MID = 62, R_IN = 22;

/** The time at a point on a clock face (client coordinates): the angle gives the hour and minute (to 15 minutes),
 *  the ring gives morning (inner) or afternoon (outer). Null outside the face. */
export function timeAt(face, x, y) {
  const b = face.getBoundingClientRect();
  const s = 200 / b.width;
  const dx = (x - b.left) * s - C, dy = (y - b.top) * s - C;
  const r = Math.hypot(dx, dy);
  if (r > R_OUT + 6 || r < R_IN) return null;
  let a = Math.atan2(dx, -dy) * 180 / Math.PI;
  if (a < 0) a += 360;
  let min = Math.round((a / 360) * 720 / 15) * 15 % 720;
  const pm = r > R_MID;
  return { hh: Math.floor(min / 60) + (pm ? 12 : 0), mm: min % 60 };
}

const fmtHM = (hh, mm) => { const d = new Date(); d.setHours(hh, mm, 0, 0); return fmtTime(d); };

/**
 * An analog clock. Tap or drag on it to set a time: the angle is the time, the inner ring is AM and the outer
 * ring PM. Arrow keys move it by 15 minutes (it is a slider to a screen reader). onPick(hh, mm) fires on release
 * or Enter. `value`: a Date or null.
 */
export function clockPicker(label, value, onPick) {
  let cur = value ? { hh: value.getHours(), mm: value.getMinutes() } : null;
  const face = clockFace();
  const read = h("span", { class: "clock-read" });
  const box = h("div", { class: "clock", role: "slider", tabindex: "0", "aria-label": label, "aria-valuemin": "0", "aria-valuemax": "1425" },
    face, read);
  const show = (t) => {
    face.hand(t);
    read.textContent = t ? fmtHM(t.hh, t.mm) : "Tap a time";
    box.setAttribute("aria-valuenow", String(t ? t.hh * 60 + t.mm : 0));
    box.setAttribute("aria-valuetext", t ? fmtHM(t.hh, t.mm) : "No time");
  };
  show(cur);
  let down = false;
  face.addEventListener("pointerdown", (e) => {
    const t = timeAt(face, e.clientX, e.clientY);
    if (!t) return;
    down = true; face.setPointerCapture(e.pointerId); cur = t; show(t); e.preventDefault();
  });
  face.addEventListener("pointermove", (e) => { if (!down) return; const t = timeAt(face, e.clientX, e.clientY); if (t) { cur = t; show(t); } });
  face.addEventListener("pointerup", () => { if (!down) return; down = false; if (cur) onPick(cur.hh, cur.mm); });
  face.addEventListener("pointercancel", () => { down = false; });
  box.addEventListener("keydown", (e) => {
    const step = { ArrowUp: 15, ArrowRight: 15, ArrowDown: -15, ArrowLeft: -15, PageUp: 60, PageDown: -60 }[e.key];
    if (step) {
      e.preventDefault();
      const m = ((cur ? cur.hh * 60 + cur.mm : 18 * 60 - step) + step + 1440) % 1440;
      cur = { hh: Math.floor(m / 60), mm: m % 60 }; show(cur);
    } else if (e.key === "Enter" && cur) { e.preventDefault(); onPick(cur.hh, cur.mm); }
  });
  box.addEventListener("focusout", (e) => { if (!box.contains(e.relatedTarget) && cur && box.dataset.dirty) onPick(cur.hh, cur.mm); });
  box.addEventListener("keyup", (e) => { if (e.key.startsWith("Arrow") || e.key.startsWith("Page")) box.dataset.dirty = "1"; });
  return box;
}

/** The face alone (also drawn in the drag dock). face.hand({hh, mm} | null) moves the hand. */
export function clockFace() {
  const face = svg("svg", { viewBox: "0 0 200 200", class: "clock-face", "aria-hidden": "true" });
  face.append(svg("circle", { cx: C, cy: C, r: R_OUT, class: "ring-pm" }), svg("circle", { cx: C, cy: C, r: R_MID, class: "ring-am" }),
    svg("circle", { cx: C, cy: C, r: R_IN, class: "ring-hub" }));
  for (let i = 1; i <= 12; i++) {
    const a = (i / 12) * 2 * Math.PI;
    face.append(svg("text", { x: C + Math.sin(a) * 80, y: C - Math.cos(a) * 80 + 4, class: "num pm" }, String(i)));
    face.append(svg("text", { x: C + Math.sin(a) * 44, y: C - Math.cos(a) * 44 + 3.5, class: "num am" }, String(i)));
  }
  face.append(svg("text", { x: C, y: C - R_MID - 3, class: "band" }, "PM"), svg("text", { x: C, y: C - 27, class: "band" }, "AM"));
  const hand = svg("line", { x1: C, y1: C, x2: C, y2: C, class: "hand" });
  const knob = svg("circle", { cx: C, cy: C, r: 0, class: "knob" });
  face.append(hand, knob, svg("circle", { cx: C, cy: C, r: 3, class: "pin" }));
  face.hand = (t) => {
    if (!t) { hand.setAttribute("x2", C); hand.setAttribute("y2", C); knob.setAttribute("r", 0); return; }
    const a = (((t.hh % 12) * 60 + t.mm) / 720) * 2 * Math.PI, r = t.hh >= 12 ? 80 : 44;
    const x = C + Math.sin(a) * r, y = C - Math.cos(a) * r;
    hand.setAttribute("x2", x); hand.setAttribute("y2", y);
    knob.setAttribute("cx", x); knob.setAttribute("cy", y); knob.setAttribute("r", 11);
  };
  return face;
}

// --- numbers --------------------------------------------------------------------------------------------------

/**
 * A number set by chips (`steps`), by − / + (which cycle through the steps) or by typing. onPick(number | null).
 * `fmt` labels a value; `allowNone` adds a "None" chip.
 */
export function numberPicker(label, value, steps, onPick, { fmt = fmtPts, allowNone = false, min = 0, unit = "" } = {}) {
  const opts = steps.map((s) => [s, fmt(s)]);
  if (allowNone) opts.unshift([null, "None"]);
  const input = h("input", { type: "number", min: String(min), step: "any", inputmode: "decimal", value: value ?? "", class: "num-exact",
    "aria-label": `${label}, exact${unit ? ` (${unit})` : ""}`, placeholder: unit || "exact" });
  const row = chips(label, opts, value ?? null, (v) => { input.value = v ?? ""; onPick(v); },
    { same: (a, b) => (a == null || b == null ? a == null && b == null : Math.abs(a - b) < 1e-9) });
  input.addEventListener("change", () => {
    const v = input.value === "" ? null : Number(input.value);
    if (v != null && !(v >= min)) return;
    if (v == null && !allowNone) return;
    row.set(v); onPick(v);
  });
  return h("div", { class: "num-picker" }, row, input);
}

export const DURATIONS = [5, 15, 30, 45, 60, 90, 120, 180];
export const fmtMinutes = (m) => fmtDuration(m);
export const PENALTIES = [1, 2, 5, 10, 20, 50];
