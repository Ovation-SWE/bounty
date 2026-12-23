// One gentle card on Today for a task that keeps slipping: "This one keeps slipping. Want a hand?" Never a list,
// never red. The help: a first step, splitting it (Assist), five minutes, or telling your accountability partner you're stuck.
// "Not now" hides it for a week.

import { get, post } from "../lib/api.js";
import { changed, state } from "../lib/store.js";
import { ask, h, run, toast } from "../lib/ui.js";
import { runAssist } from "./assist.js";
import { openDetail } from "./detail.js";
import { startWork } from "./work.js";

let cache = { rev: null, cards: [] };

/** The card (or nothing): a placeholder filled once GET /api/avoidance answers, refetched when data changes. */
export function avoidanceCard() {
  const slot = h("div", { class: "avoid-slot" });
  const rev = state.summary?.rev;
  const draw = (cards) => {
    const c = cards[0];
    if (!c) return slot.replaceChildren();
    const t = c.task;
    const help = {
      shrink: h("button", { type: "button", class: "ghost small", onclick: () => openDetail({ task: t, focus: "firstStep" }) }, "Make it smaller"),
      split: h("button", { type: "button", class: "ghost small", onclick: run(() => runAssist(`Split “${t.title}” into small steps`)) }, "Split it"),
      start: h("button", { type: "button", class: "primary small", onclick: run(() => startWork(t, 5)) }, "5 minutes"),
      askForHelp: h("button", { type: "button", class: "ghost small", onclick: run(() => imStuck(t)) }, "I'm stuck"),
    };
    slot.replaceChildren(h("section", { class: "notice calm avoid", "aria-label": "A hand with a task" },
      h("p", {}, h("strong", {}, t.title), ". ", c.message),
      h("div", { class: "row wrap tight" }, c.offers.map((o) => help[o]),
        h("button", { type: "button", class: "ghost small", onclick: run(async () => {
          await post(`/api/avoidance/${t.id}/dismiss`);
          cache = { rev: null, cards: [] };
          slot.replaceChildren();
        }) }, "Not now"))));
  };
  // what it said last time shows until the answer is in, so the page doesn't jump
  draw(cache.cards.filter((c) => state.tasks.some((t) => t.id === c.task.id)));
  if (cache.rev !== rev) get("/api/avoidance").then((cards) => { cache = { rev, cards }; draw(cards); }).catch(() => {});
  return slot;
}

/** Tell your accountability partner you're stuck on a task: no penalty, nothing about the task changes. */
export async function imStuck(t) {
  const who = state.account.partner?.name || "Your partner";
  const note = await ask({ title: `Stuck on “${t.title}”?`, input: "What's in the way? (optional)", ok: `Tell ${who}`,
    body: `${who} gets a note: not late, just stuck. Mark it resolved under Needs you once you are moving again.` });
  if (note === false) return;
  await post(`/api/tasks/${t.id}/stuck`, { note });
  toast(`${who} knows.`);
  await changed();
}
