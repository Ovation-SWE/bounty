// A task's reminders, in the detail pane: the list, and a form to add one. Several per task:
// at a time (optionally repeating), some time before it's due, or at a place (fired only by the Android app).
// Without time reminders of its own, a task gets your default "due soon" reminder (Settings).

import { del, get, post } from "../lib/api.js";
import { state } from "../lib/store.js";
import { fill, fmtWhen, fromLocalInput, h, icon, run, toast } from "../lib/ui.js";
import { chips } from "./pickers.js";

const PRESETS = [
  ["at", "At a time…"], ["rel:0", "When it's due"], ["rel:10", "10 min before"], ["rel:30", "30 min before"],
  ["rel:60", "1 hour before"], ["rel:1440", "1 day before"], ["custom", "Custom, before it's due…"],
  ["place", "At a place (Android)…"],
];
const REPEATS = [["", "Once"], ["30", "Every 30 min"], ["60", "Every hour"], ["1440", "Every day"]];

function minutesText(n) {
  if (!n) return "when it's due";
  if (n % 1440 === 0) return `${n / 1440} day${n === 1440 ? "" : "s"} before`;
  if (n % 60 === 0) return `${n / 60} hour${n === 60 ? "" : "s"} before`;
  return `${n} min before`;
}

export function reminderText(r) {
  if (r.kind === "absolute") {
    const every = REPEATS.find(([v]) => Number(v) === r.repeatMin)?.[1].toLowerCase() || (r.repeatMin ? `every ${r.repeatMin} min` : "");
    return `${fmtWhen(r.at)}${every ? `, ${every}` : ""}`;
  }
  if (r.kind === "relative") return `${minutesText(r.offsetMin)}${r.anchor === "scheduled" ? " (scheduled time)" : ""}`;
  const place = r.placeName || `${r.lat.toFixed(4)}, ${r.lng.toFixed(4)}`;
  return `${r.trigger === "leave" ? "Leaving" : "Arriving at"} ${place} (${r.radiusM} m, Android)`;
}

/** The reminders section for task `t`. Loads its reminders itself; only the task's member can change them. */
export function remindersEditor(t) {
  const mine = t.userId === state.me?.id && t.status === "open";
  const list = h("ul", { class: "reminders" });
  const box = h("div", { class: "reminders-box wide" }, h("h3", { class: "small muted" }, "Reminders"), list);

  const load = () => get(`/api/tasks/${t.id}/reminders`).then((rs) => {
    fill(list, ...rs.map((r) => h("li", { class: "row" },
      icon("bell", "ico sm"),
      h("span", { class: r.firedAt && !r.nextFireAt && r.kind !== "location" ? "muted" : "" }, reminderText(r)),
      r.snoozedUntil ? h("span", { class: "muted small" }, `snoozed to ${fmtWhen(r.snoozedUntil)}`) : null,
      h("span", { class: "spacer" }),
      mine ? h("button", { type: "button", class: "icon-btn", "aria-label": "Remove reminder",
        onclick: run(async () => {
          await del(`/api/reminders/${r.id}`);
          if (r.kind === "location") window.BountyAndroid?.checkNow?.();
          await load();
        }) }, icon("close", "ico sm")) : null)));
    if (!rs.length) fill(list, h("li", { class: "muted small" }, t.due ? "Only your default reminder before it's due." : "None."));
  }).catch((e) => fill(list, h("li", { class: "muted small" }, e.message)));
  load();
  if (!mine) return box;

  // --- add ---
  // One tap adds a "before it's due" reminder; the other kinds open their few fields and an Add button.
  const preset = { value: "" };
  const at = h("input", { type: "datetime-local", "aria-label": "Remind at" });
  const repeat = h("select", { "aria-label": "Repeat reminder" }, ...REPEATS.map(([v, l]) => h("option", { value: v }, l)));
  const n = h("input", { type: "number", min: "0", value: "2", class: "pts", "aria-label": "How long before" });
  const unit = h("select", { "aria-label": "Unit" }, h("option", { value: "1" }, "min"), h("option", { value: "60", selected: true }, "hours"),
    h("option", { value: "1440" }, "days"));
  const place = h("input", { placeholder: "Place name", maxlength: 100, "aria-label": "Place name" });
  const lat = h("input", { type: "number", step: "any", placeholder: "Latitude", "aria-label": "Latitude", inputmode: "decimal" });
  const lng = h("input", { type: "number", step: "any", placeholder: "Longitude", "aria-label": "Longitude", inputmode: "decimal" });
  const radius = h("input", { type: "number", min: "50", max: "50000", value: "150", class: "pts", "aria-label": "Radius in metres" });
  const trigger = h("select", { "aria-label": "When" }, h("option", { value: "arrive" }, "on arriving"), h("option", { value: "leave" }, "on leaving"));
  const here = h("button", { type: "button", class: "ghost", onclick: () => {
    if (!navigator.geolocation) return toast("This browser can't tell where you are.");
    navigator.geolocation.getCurrentPosition((p) => {
      lat.value = p.coords.latitude.toFixed(6); lng.value = p.coords.longitude.toFixed(6);
    }, (e) => toast(e.message), { enableHighAccuracy: true, timeout: 15000 });
  } }, "Here");

  const atRow = h("div", { class: "row wrap" }, at, repeat);
  const customRow = h("div", { class: "row wrap" }, n, unit, h("span", { class: "muted small" }, "before it's due"));
  const placeRow = h("div", { class: "place-fields" },
    h("div", { class: "row wrap" }, place, here),
    h("div", { class: "row wrap" }, lat, lng),
    h("div", { class: "row wrap" }, trigger, h("span", { class: "muted small" }, "within"), radius, h("span", { class: "muted small" }, "m")),
    h("p", { class: "muted small" }, "Location reminders fire only in the Bounty Android app, which watches the place in the background."));
  const noDue = h("p", { class: "muted small" }, "Set a due time first: this counts back from it.");

  const sync = () => {
    const v = preset.value;
    addBtn.hidden = !["at", "custom", "place"].includes(v);
    atRow.hidden = v !== "at";
    customRow.hidden = v !== "custom";
    placeRow.hidden = v !== "place";
    noDue.hidden = !(v.startsWith("rel:") || v === "custom") || Boolean(t.due);
  };

  const body = () => {
    const v = preset.value;
    if (v === "at") {
      if (!at.value) throw new Error("Pick a time.");
      return { kind: "absolute", at: fromLocalInput(at.value), ...(repeat.value ? { repeatMin: Number(repeat.value) } : {}) };
    }
    if (v.startsWith("rel:")) return { kind: "relative", offsetMin: Number(v.slice(4)), anchor: "due" };
    if (v === "custom") return { kind: "relative", offsetMin: Math.max(0, Math.round(Number(n.value) * Number(unit.value))), anchor: "due" };
    if (lat.value === "" || lng.value === "") throw new Error("Give the place's latitude and longitude (or tap Here).");
    return { kind: "location", lat: Number(lat.value), lng: Number(lng.value), radiusM: Number(radius.value) || 150,
      trigger: trigger.value, placeName: place.value.trim() };
  };
  const addBtn = h("button", { type: "button", class: "ghost", onclick: run(() => addIt()) }, icon("plus", "ico sm"), " Add");
  async function addIt() {
    const b = body();
    await post(`/api/tasks/${t.id}/reminders`, { ...b, idem_key: crypto.randomUUID?.() || String(Date.now() + Math.random()) });
    toast("Reminder added");
    if (b.kind === "location") window.BountyAndroid?.checkNow?.(); // in the Android app: set the geofence now
    await load();
  }
  const quick = chips("Add a reminder", [...PRESETS.map(([v, l]) => [v, l.replace("Custom, before it's due…", "Custom…").replace("At a place (Android)…", "At a place…")])],
    "", run(async (v) => {
      preset.value = v;
      sync();
      if (!v.startsWith("rel:")) return;
      if (!t.due) return; // noDue says why
      await addIt();
      preset.value = ""; quick.set(""); sync();
    }));

  box.append(quick, atRow, customRow, placeRow, noDue, h("div", { class: "row" }, addBtn));
  sync();
  return box;
}
