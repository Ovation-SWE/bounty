// The re-plan sheet: a fresh start for a task. A new time (landmarks first: this evening, tomorrow morning, this
// weekend, next Monday, the first of next month, or any time), then "What's the smallest next step?" and "When and
// where will you do it?". The new time goes through the normal edit path: with a reviewer it may wait for them, and
// the sheet says so instead of pretending it's done.

import { get, post } from "../lib/api.js";
import { aiCall, aiOn } from "../lib/ai.js";
import { changed, state } from "../lib/store.js";
import { fmtWhen, fromLocalInput, h, run, showModal, toast } from "../lib/ui.js";

/** Open the sheet for a task (an object or an id). Resolves when it closes. */
export async function openReplan(taskOrId) {
  const id = typeof taskOrId === "number" ? taskOrId : taskOrId.id;
  const opts = await get(`/api/tasks/${id}/replan`);
  const t = opts.task;
  if (t.userId !== state.me?.id || t.status !== "open") { toast("Only an open task of your own can be re-planned."); return; }
  let pick = opts.landmarks[1]?.key || opts.landmarks[0]?.key || null;
  let exact = null;
  const status = h("p", { class: "muted small", role: "status" });
  const choices = h("div", { class: "chips", role: "radiogroup", "aria-label": "New time" });
  const exactInput = h("input", { type: "datetime-local", "aria-label": "Or pick a time", class: "when-exact" });
  const drawChoices = () => choices.replaceChildren(...opts.landmarks.map((m) => h("button", {
    type: "button", role: "radio", "aria-checked": String(pick === m.key), class: `chip${pick === m.key ? " on" : ""}`,
    onclick: () => { pick = m.key; exact = null; exactInput.value = ""; drawChoices(); },
  }, h("span", {}, m.label), h("span", { class: "muted small" }, ` ${fmtWhen(m.at)}`))));
  drawChoices();
  exactInput.addEventListener("change", () => { exact = fromLocalInput(exactInput.value); pick = exact ? null : pick; drawChoices(); });

  const step = h("input", { name: "firstStep", value: t.firstStep || "", maxlength: 200, placeholder: "e.g. open the document" });
  const cue = h("input", { name: "cue", value: t.cue || "", maxlength: 500, placeholder: "e.g. after lunch, at the desk" });
  const suggest = aiOn() ? h("button", { type: "button", class: "ghost small", onclick: run(async () => {
    const r = await aiCall("/api/ai/first-step", { taskId: id });
    if (!r) return;
    step.value = r.firstStep;
    step.focus();
  }) }, "Suggest") : null;

  const intro = opts.rescue
    ? `Pick a new time before ${fmtWhen(opts.rescueUntil)} and there's no penalty.`
    : t.overdue ? "It happens. Pick a new time, or make it smaller." : "A fresh start: a new time and a small first step.";
  const dlg = h("dialog", { class: "ask replan", "aria-label": `Re-plan ${t.title}` }, h("form", { method: "dialog" },
    h("h3", {}, `Re-plan: ${t.title}`),
    h("p", { class: "muted" }, intro),
    choices, exactInput,
    h("label", { class: "field" }, h("span", {}, "What's the smallest next step?"), h("div", { class: "row" }, step, suggest)),
    h("label", { class: "field" }, h("span", {}, "When and where will you do it?"), cue),
    opts.needsReviewer ? h("p", { class: "muted small" }, `A later time goes to ${state.account.reviewer?.name || "your reviewer"} to approve.`) : null,
    status,
    h("div", { class: "row end" },
      h("button", { value: "cancel", class: "ghost", formnovalidate: true }, "Not now"),
      h("button", { value: "ok", class: "primary" }, "Re-plan"))));
  return new Promise((resolve) => {
    dlg.addEventListener("close", async () => {
      dlg.remove();
      if (dlg.returnValue !== "ok") return resolve(null);
      const body = { firstStep: step.value, cue: cue.value, ...(exact ? { due: exact } : pick ? { landmark: pick } : {}) };
      try {
        const r = await post(`/api/tasks/${id}/replan`, body);
        toast(r.change ? `Sent to ${state.account.reviewer?.name || "your reviewer"}: the new time waits for them.`
          : `Re-planned for ${fmtWhen(r.task.due)}.`);
        await changed();
        resolve(r);
      } catch (e) { toast(e.message); resolve(null); }
    });
    showModal(dlg);
    choices.querySelector("[aria-checked=true]")?.focus();
  });
}
