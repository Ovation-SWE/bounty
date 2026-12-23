// The five-minute start: a work session on a task, with a timer under the header. The server holds the truth
// (GET /api/summary carries `work`), so the timer survives a reload. Stopping early is fine and costs nothing; when
// the time is up it asks "Done. Keep going, or stop?".

import { post } from "../lib/api.js";
import { changed, onChange, state } from "../lib/store.js";
import { $, announce, fill, h, icon, run, toast } from "../lib/ui.js";

let tick = null;
let drawn = null; // the session the bar shows, as it was: the state moves far more often than this

/** Start a session on a task (5, 15 or 25 minutes). */
export async function startWork(t, minutes = 5) {
  const w = await post(`/api/tasks/${t.id}/start`, { minutes });
  if (w.alreadyRunning) toast(`Already working on “${w.title}”.`);
  else announce(`Started ${minutes} minutes on ${t.title}. Stopping early is fine.`);
  await changed();
  return w;
}

/** A small Start button for a row or the pane. */
export function startButton(t, { minutes = 5, label = null, cls = "ghost small" } = {}) {
  if (t.userId !== state.me?.id || t.status !== "open") return null;
  return h("button", { type: "button", class: `${cls} start-btn`, "aria-label": label || `Start ${minutes} minutes on ${t.title}`,
    onclick: run(() => startWork(t, minutes)) }, icon("play", "ico sm"), label ? ` ${label}` : ` ${minutes}m`);
}

async function stop(w, outcome) {
  const r = await post(`/api/work/${w.id}/stop`, outcome ? { outcome } : {});
  toast(r.minutes >= 1 ? `${r.minutes} min on “${w.title}”.` + (r.reliefMin ? ` ${r.reliefMin} min back on today's time.` : "")
    : "Stopped. That's fine.");
  await changed();
}

let told;  // what the Android app last heard: it shows the session as an ongoing notification (WorkSession.kt)
function tellAndroid(w) {
  const key = w ? `${w.id}:${w.endsAt}` : "";
  if (key === told || !window.BountyAndroid?.workSession) return;
  told = key;
  window.BountyAndroid.workSession(w ? JSON.stringify(w) : "");
}

function draw() {
  const bar = $("#workBar");
  if (!bar) return;
  const w = state.summary?.work || null;
  if (state.summary) tellAndroid(w);
  const key = JSON.stringify(w);
  if (key === drawn) return;
  drawn = key;
  clearInterval(tick);
  if (!w) { bar.hidden = true; bar.replaceChildren(); return; }
  bar.hidden = false;
  const clock = h("span", { class: "work-clock", "aria-live": "off" });
  const ends = new Date(w.endsAt).getTime();
  let asked = false;
  const update = () => {
    const left = Math.round((ends - Date.now()) / 1000);
    if (left > 0) { clock.textContent = `${Math.floor(left / 60)}:${String(left % 60).padStart(2, "0")}`; return; }
    if (asked) return;
    asked = true;
    clearInterval(tick);
    announce("Time's up. Done. Keep going, or stop?");
    fill(bar, h("span", { class: "grow" }, "Done. Keep going, or stop?"),
      h("button", { type: "button", class: "primary small", onclick: run(async () => {
        await post(`/api/work/${w.id}/stop`, { outcome: "done" });
        await post(`/api/tasks/${w.taskId}/start`, { minutes: 5 });
        await changed();
      }) }, "Keep going 5 min"),
      h("button", { type: "button", class: "ghost small", onclick: run(() => stop(w, "done")) }, "Stop"));
  };
  const mates = (w.with || []).map((p) => p.name);
  fill(bar, icon("play", "ico sm"), h("span", { class: "grow" }, h("span", { class: "sr-only" }, "Working on "), w.title || "a task",
    mates.length ? h("span", { class: "muted small" }, ` · with ${mates.join(", ")}`) : null), clock,
    h("button", { type: "button", class: "ghost small", onclick: run(() => stop(w)) }, "Stop"));
  update();
  tick = setInterval(update, 1000);
}

onChange(() => draw());
