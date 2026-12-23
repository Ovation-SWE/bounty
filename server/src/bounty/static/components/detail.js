// The detail pane: a right-hand column on a wide screen, a bottom sheet on a phone.
// Shows a task (edited in place, saved field by field) or an offer, with the decision buttons
// and note for an offer inside it rather than on every row.

import { get, post } from "../lib/api.js";
import { canCheck, canUndo, complete, remove, save, undo } from "../lib/actions.js";
import { byPosition, changed, projectById, projectTree, sectionsOf, state } from "../lib/store.js";
import { $, add, ask, fill, fmtDuration, fmtPts, fmtTime, fmtWhen, fromLocalInput, h, icon, repeatText, run, toast, toLocalInput } from "../lib/ui.js";
import { DIFFICULTY, DURATIONS, PENALTIES, POINT_STEPS, atTime, chips, clockPicker, dayPicker, numberPicker, onDay, toggles } from "./pickers.js";
import { remindersEditor } from "./reminders.js";
import { openReplan } from "./replan.js";
import { startButton } from "./work.js";
import { imStuck } from "./avoidance.js";
import { bundlesEditor } from "./bundles.js";
import { aiCall, aiOn } from "../lib/ai.js";
import { repeatPicker } from "./repeat.js";
import { taskExtras } from "./taskExtras.js";
import { canGive, giveTask, givable } from "../lib/people.js";

let showing = null; // {kind, id}
let lastFocus = null;

export const detailOpen = () => Boolean(showing);

// Under 1024px the pane is a sheet over the page: a modal dialog. The rest of the page is made inert (no focus,
// no clicks, hidden from screen readers) until it closes. From 1024px it is a column beside the list.
const SHEET = matchMedia("(max-width: 1023px)");
function setModal() {
  const pane = $("#detail");
  const modal = Boolean(showing) && SHEET.matches;
  pane.setAttribute("role", modal ? "dialog" : "complementary");
  if (modal) pane.setAttribute("aria-modal", "true"); else pane.removeAttribute("aria-modal");
  for (const el of [$(".skip"), $("#sidebar"), $(".main-col"), $("#tabbar")]) el.inert = modal;
}
SHEET.addEventListener("change", setModal);

export function closeDetail() {
  if (!showing) return;
  const was = showing;
  showing = null;
  const pane = $("#detail");
  const hadFocus = pane.contains(document.activeElement);
  pane.hidden = true;
  pane.replaceChildren();
  document.body.classList.remove("detail-open");
  setModal();
  for (const el of document.querySelectorAll(".task.selected")) el.classList.remove("selected");
  if (!hadFocus && document.activeElement !== document.body) return; // focus is already somewhere else on purpose
  // Back to what opened it; if the list was redrawn meanwhile, to the same task's row, else to the list.
  const to = lastFocus?.isConnected ? lastFocus
    : (was.kind === "task" && document.querySelector(`#task-${was.id} .body`)) || $("#view");
  to.focus();
}

/** Open {task}, {taskId}, {offer} or {change}. `focus` names a field to focus (e.g. "due"). */
export async function openDetail(what) {
  // Opening another item from inside the pane keeps the original place to come back to.
  if (!$("#detail").contains(document.activeElement)) lastFocus = document.activeElement;
  let task = what.task;
  if (what.taskId) task = state.tasks.find((t) => t.id === what.taskId) || await get(`/api/tasks/${what.taskId}`);
  const pane = $("#detail");
  let content;
  if (task) { showing = { kind: "task", id: task.id }; content = taskView(task, what.focus); }
  else if (what.offer) { showing = { kind: "offer", id: what.offer.id }; content = offerView(what.offer); }
  else return;
  fill(pane, content);
  if (task) add(content, taskExtras(task)); // comments, files, activity
  pane.hidden = false;
  document.body.classList.add("detail-open");
  setModal();
  for (const el of document.querySelectorAll(".task.selected")) el.classList.remove("selected");
  if (task) document.getElementById(`task-${task.id}`)?.classList.add("selected");
  const f = what.focus && pane.querySelector(`[name=${what.focus}]`);
  (f || pane.querySelector(".close")).focus();
}

/** Redraw an open task after the data changed elsewhere (another device, a check-off). */
export function refreshDetail() {
  if (showing?.kind !== "task") return;
  const t = state.tasks.find((x) => x.id === showing.id);
  const pane = $("#detail");
  if (!t || pane.contains(document.activeElement) && document.activeElement.matches("input, textarea, select")) return;
  // A tap on a chip saves and the pane redraws: put focus back on the same chip (same group, same text).
  const a = pane.contains(document.activeElement) ? document.activeElement : null;
  const key = a && [a.closest("[aria-label]")?.getAttribute("aria-label"), a.textContent];
  fill(pane, add(taskView(t), taskExtras(t)));
  if (key) [...pane.querySelectorAll("button, [tabindex]")].find((x) => x.closest("[aria-label]")?.getAttribute("aria-label") === key[0] && x.textContent === key[1])?.focus();
}

function head(label, extra = null) {
  return h("div", { class: "detail-head" },
    h("span", { class: "pane-key", "aria-hidden": "true" }, "[3]-"), h("span", { class: "muted" }, label), extra, h("span", { class: "spacer" }),
    h("button", { type: "button", class: "icon-btn close", "aria-label": "Close", onclick: closeDetail }, icon("close")));
}


// --- task ---------------------------------------------------------------------------------------------

function taskView(t, focus) {
  const editable = t.userId === state.me.id && t.status === "open";
  const statusText = { open: t.overdue ? "Overdue" : "Open", done: "Done", approved: "Done", rejected: "Rejected", archived: "Archived" }[t.status];
  const wrap = h("div", { class: "detail-body" }, head(statusText,
    h("span", { class: "chip static" }, `${fmtPts(t.points)} pts`)));

  if (!editable) {
    add(wrap, h("h2", { class: "detail-title" }, t.title),
      h("dl", { class: "facts" },
        ...fact("Due", t.due && fmtWhen(t.due)), ...fact("Repeats", t.repeat && repeatText(t.repeat)),
        ...fact("Penalty if missed", t.penalty ? `−${fmtPts(t.penalty)}${t.penalized ? " (charged)" : ""}` : null),
        ...fact("Priority", t.priority < 4 && `P${t.priority}`), ...fact("Planned", t.scheduledAt && fmtWhen(t.scheduledAt)),
        ...fact("Takes", t.durationMin && fmtDuration(t.durationMin)),
        ...fact("Effort", t.effort && `${fmtDuration(t.effort)}${t.workedMin ? `, ${fmtDuration(t.workedMin)} done` : ""}`),
        ...fact("Dread", t.dread && `${t.dread} of 5`), ...fact("First step", t.firstStep), ...fact("When", t.cue),
        ...fact("Project", t.project), ...fact("Section", sectionName(t)), ...fact("Sub-task of", parentTitle(t)),
        ...fact("Labels", t.tags.map((x) => `#${x}`).join(" ")),
        ...fact("From", t.offeredBy), ...fact("Finished", t.doneAt && fmtWhen(t.doneAt))),
      t.notes ? h("p", { class: "notes" }, t.notes) : null);
    if (canUndo(t)) add(wrap, h("div", { class: "row" }, h("button", { type: "button", class: "ghost", onclick: run(async () => { await undo(t); closeDetail(); }) }, "Undo check-off")));
    return wrap;
  }

  const saveField = (name, value) => run(async () => { await save(t, { [name]: value }, { quiet: true }); })();
  const title = h("textarea", { name: "title", rows: 1, class: "detail-title", "aria-label": "Title", maxlength: 300 });
  title.value = t.title;
  title.addEventListener("change", () => title.value.trim() && saveField("title", title.value.trim()));
  title.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); title.blur(); } });

  const notes = h("textarea", { name: "notes", rows: 4, placeholder: "Notes" });
  notes.value = t.notes;
  notes.addEventListener("change", () => saveField("notes", notes.value));
  const repeat = repeatPicker(t.repeat, {
    dueOf: () => t.due,
    onChange: (r) => (r instanceof Error ? toast(r.message) : saveField("repeat", r)),
  });
  const prio = chips("Priority", [[1, "P1", { cls: "p1" }], [2, "P2", { cls: "p2" }], [3, "P3", { cls: "p3" }], [4, "None"]],
    t.priority || 4, (v) => saveField("priority", v));
  const project = chips("Project", [[null, "Inbox"], ...projectTree().map(({ project: p, depth }) =>
    [p.id, `${depth ? "› ".repeat(depth) : ""}${p.name}`, { dot: p.color ? `c-${p.color}` : "" }])],
  t.projectId || null, (v) => saveField("projectId", v), { cls: "scroll-chips" }); // many projects scroll sideways
  const secs = sectionsOf(t.projectId);
  const section = t.projectId && secs.length ? chips("Section", [[null, "None"], ...secs.map((x) => [x.id, x.name])],
    t.sectionId || null, (v) => saveField("sectionId", v)) : h("span", { class: "muted small" }, t.projectId ? "This project has no sections." : "Pick a project first.");
  const parent = h("select", { name: "parentId", "aria-label": "Sub-task of" }, h("option", { value: "" }, "None (top level)"),
    parentChoices(t).map((x) => h("option", { value: String(x.id) }, x.title)));
  parent.value = t.parentId ? String(t.parentId) : "";
  parent.addEventListener("change", () => saveField("parentId", parent.value ? Number(parent.value) : null));

  const replanBtn = h("button", { type: "button", class: t.overdue ? "primary" : "ghost", onclick: run(() => openReplan(t)) },
    icon("repeat"), " Re-plan");
  // The smallest next step (with an AI suggestion when it's on) and a cue: "when and where will you do it?"
  const step = h("input", { name: "firstStep", value: t.firstStep || "", maxlength: 200, placeholder: "e.g. open the document",
    "aria-label": "Smallest next step" });
  step.addEventListener("change", () => saveField("firstStep", step.value));
  const suggest = aiOn() ? h("button", { type: "button", class: "ghost small", onclick: run(async () => {
    const r = await aiCall("/api/ai/first-step", { taskId: t.id });
    if (!r) return;
    step.value = r.firstStep;
    step.focus();
    toast("Suggested. Edit it if you like; it's saved when you leave the box.");
  }) }, icon("spark", "ico sm"), " Suggest") : null;
  const cue = h("input", { name: "cue", value: t.cue || "", maxlength: 500, placeholder: "e.g. after lunch, at the desk. If dread hits, I will…",
    "aria-label": "When and where" });
  cue.addEventListener("change", () => saveField("cue", cue.value));
  const askCue = !t.cue && ((t.dread || 0) >= 3 || (t.effort || 0) >= 60 || t.priority === 1);
  const dread = chips("Dread", [[null, "—"], [1, "1"], [2, "2"], [3, "3"], [4, "4"], [5, "5"]], t.dread || null,
    (v) => saveField("dread", v));
  const effort = numberPicker("Effort", t.effort ?? null, DURATIONS, (v) => saveField("effort", v),
    { allowNone: true, fmt: fmtDuration, unit: "minutes" });
  const starts = h("div", { class: "row wrap tight" }, startButton(t, { minutes: 5, label: "Start 5 minutes", cls: "ghost small" }),
    startButton(t, { minutes: 15 }), startButton(t, { minutes: 25 }));
  // Facts and Finish first (docs/ux-review-fixes.md 5.1); the coaching block folds away until it's used or needed.
  const coachOpen = Boolean(t.firstStep || t.cue || askCue || t.overdue);
  const coach = h("details", { class: "coach", open: coachOpen },
    h("summary", {}, "Make it easier to start"),
    h("div", { class: "pfields" },
      pfield("Smallest next step", h("div", { class: "row" }, step, suggest)),
      pfield("When and where", cue, askCue ? "· a plan for when and where helps with this one" : null),
      pfield("Effort", effort, t.workedMin ? `· ${fmtDuration(t.workedMin)} worked so far` : "· how long the work takes"),
      pfield("Dread", dread, "· 1 fine, 5 dreading it; it brings help, never pressure")));
  add(wrap, title,
    h("div", { class: "row wrap detail-actions top" },
      canCheck(t) ? h("button", { type: "button", class: "primary", onclick: run(async () => { await complete(t); closeDetail(); }) },
        icon("check"), " Finish") : null,
      starts,
      t.due && !t.overdue ? replanBtn : null),
    t.overdue ? h("div", { class: "notice calm" }, h("p", {}, "Overdue. It happens: pick a new time, or make it smaller."), replanBtn) : null,
    h("div", { class: "pfields" },
      pfield("Due (deadline)", whenPicker(t, "due", "Deadline", "No deadline", saveField)),
      pfield("Points", numberPicker("Points", t.points, POINT_STEPS, (v) => v > 0 && saveField("points", v), { min: 0.01 }),
        `${DIFFICULTY(t.points)} effort`),
      pfield("Penalty if missed", numberPicker("Penalty if missed", t.penalty || null, PENALTIES, (v) => saveField("penalty", v), { allowNone: true })),
      pfield("Priority", prio),
      pfield("Project", project),
      pfield("Section", section),
      pfield("Labels", labelPicker(t, saveField)),
      pfield("Repeat", repeat),
      pfield("Planned for", whenPicker(t, "scheduledAt", "Planned", "Not planned", saveField)),
      pfield("Takes", numberPicker("Takes", t.durationMin ?? null, DURATIONS, (v) => saveField("durationMin", v),
        { allowNone: true, fmt: fmtDuration, unit: "minutes" })),
      pfield("Sub-task of", parent, "· or drop it on a task in a list")),
    coach,
    notes,
    moveButtons(t),
    remindersEditor(t),
    bundlesEditor(t),
    t.offeredBy ? h("p", { class: "muted" }, `Offered by ${t.offeredBy}`) : null,
    givePart(t),
    t.penalized ? h("p", { class: "muted" }, `The penalty of ${fmtPts(t.penalty)} was charged.`) : null,
    h("div", { class: "row detail-actions" },
      state.account.partner ? h("button", { type: "button", class: "ghost", onclick: run(() => imStuck(t)) }, "I'm stuck") : null,
      h("span", { class: "spacer" }),
      h("button", { type: "button", class: "danger", onclick: run(async () => { if (await remove(t)) closeDetail(); }) }, icon("trash"), " Delete")),
    state.account.partner ? h("p", { class: "muted small" }, t.tags.some((x) => x.toLowerCase() === "private")
      ? `Labelled #private: ${state.account.partner.name} won't hear if this one is missed.`
      : `If this one is missed, ${state.account.partner.name} hears about it. Label it #private to keep it to yourself.`) : null);
  if (focus === "title") title.focus();
  return wrap;
}

/** A field in the pane: its name, its picker and maybe a hint. */
function pfield(label, picker, hint = null) {
  return h("div", { class: "pfield" }, h("div", { class: "pfield-label" }, h("span", {}, label), hint ? h("span", { class: "muted small" }, hint) : null), picker);
}

let clockOpen = null; // which field's clock is showing, kept while the pane redraws after a save

/** A date-time by taps: day chips, then a time on an analog clock (shown by the time chip), or typed exactly. */
function whenPicker(t, field, label, none, saveField) {
  const iso = t[field];
  const set = (d) => saveField(field, d ? d.toISOString() : null);
  const days = dayPicker(label, iso, (k) => set(k ? onDay(iso, new Date(`${k}T00:00`)) : null), { none, other: false });
  const clock = clockPicker(`${label}: time`, iso ? new Date(iso) : null, (hh, mm) => set(atTime(iso, hh, mm)));
  clock.hidden = clockOpen !== field;
  const timeBtn = h("button", { type: "button", class: `chip time-chip${clockOpen === field ? " on" : ""}`, "aria-expanded": String(clockOpen === field),
    onclick: () => {
      clockOpen = clock.hidden ? field : null;
      clock.hidden = !clock.hidden;
      timeBtn.setAttribute("aria-expanded", String(!clock.hidden));
      timeBtn.classList.toggle("on", !clock.hidden);
      if (!clock.hidden) clock.focus();
    } }, icon("clock", "ico sm"), iso ? fmtTime(new Date(iso)) : "Time");
  const exact = h("input", { name: field, type: "datetime-local", value: toLocalInput(iso), class: "when-exact", "aria-label": `${label}, exact date and time` });
  exact.addEventListener("change", () => saveField(field, fromLocalInput(exact.value)));
  return h("div", { class: "when-picker" }, days, h("div", { class: "row wrap tight" }, timeBtn, exact), clock);
}

/** Labels as toggles: every label you have, plus a new one. */
function labelPicker(t, saveField) {
  const on = new Set(t.tags);
  const names = [...new Set([...state.structure.labels.map((l) => l.name), ...t.tags])];
  const sendTags = () => saveField("tags", [...on].join(" "));
  const box = toggles("Labels", names.map((n) => [n, `#${n}`]), (n) => on.has(n), (n, yes) => {
    if (yes) on.add(n); else on.delete(n);
    sendTags();
  });
  box.append(h("button", { type: "button", class: "chip dashed", onclick: run(async () => {
    const name = await ask({ title: "New label", input: "Name, no spaces", ok: "Add" });
    if (!name || !name.trim()) return;
    on.add(name.trim().replace(/\s+/g, "-"));
    sendTags();
  }) }, icon("plus", "ico sm"), " New"));
  return box;
}

function sectionName(t) {
  return t.sectionId ? state.structure.sections.find((x) => x.id === t.sectionId)?.name : null;
}

function parentTitle(t) {
  return t.parentId ? state.tasks.find((x) => x.id === t.parentId)?.title || `#${t.parentId}` : null;
}

/** Open tasks this one could go under: same member, not itself or its own sub-tasks. The server checks depth. */
function parentChoices(t) {
  const mine = new Set([t.id]);
  let grew = true;
  while (grew) {
    grew = false;
    for (const x of state.tasks) if (x.parentId && mine.has(x.parentId) && !mine.has(x.id)) { mine.add(x.id); grew = true; }
  }
  return state.tasks.filter((x) => x.status === "open" && x.userId === t.userId && !mine.has(x.id)
    && (x.projectId === t.projectId || x.id === t.parentId)).sort(byPosition);
}

/** Move up / down among its siblings (same project, section and parent), by hand. */
function moveButtons(t) {
  const sibs = state.tasks.filter((x) => x.status === "open" && x.projectId === t.projectId && x.sectionId === t.sectionId
    && x.parentId === t.parentId).sort(byPosition);
  const i = sibs.findIndex((x) => x.id === t.id);
  if (sibs.length < 2 || i < 0) return null;
  const go = (to) => run(async () => { await post(`/api/tasks/${t.id}/move`, { index: to }); await changed(); });
  const where = projectById(t.projectId)?.name || "this list";
  return h("div", { class: "row wrap" }, h("span", { class: "muted small grow" }, `Order in ${where} (or drag it in the list)`),
    h("button", { type: "button", class: "ghost small", disabled: i === 0, onclick: go(0) }, "Top"),
    h("button", { type: "button", class: "ghost small", disabled: i === 0, onclick: go(i - 1) }, "Up"),
    h("button", { type: "button", class: "ghost small", disabled: i === sibs.length - 1, onclick: go(i + 1) }, "Down"),
    h("button", { type: "button", class: "ghost small", disabled: i === sibs.length - 1, onclick: go(sibs.length - 1) }, "Bottom"));
}

/** The chip steps, with `v` added in order when it isn't one of them (an offer of 7 points still shows its 7). */
const withValue = (steps, v) => (v == null || steps.includes(v) ? steps : [...steps, v].sort((a, b) => a - b));

function fact(label, value) {
  return value ? [h("dt", {}, label), h("dd", {}, value)] : [];
}

// --- giving it away (lib/people.js, give.py) -------------------------------------------------------------

/** "Offered to Sam" with Take back, or a Give button (to a person or anyone). */
function givePart(t) {
  if (t.given) {
    const g = t.given, anyone = g.to === "anyone";
    return h("div", { class: "row wrap" },
      h("p", { class: "muted grow" }, anyone ? "Up for grabs on the board: it leaves your list when someone claims it."
        : `Offered to ${g.to}: it leaves your list if they accept.`),
      h("button", { type: "button", class: "ghost small", onclick: run(async () => {
        await post(g.kind === "post" ? `/api/board/${g.id}/withdraw` : `/api/offers/${g.id}/withdraw`);
        toast("Taken back: it's just yours again"); closeDetail(); await changed();
      }) }, "Take back"));
  }
  if (!canGive(t)) return null;
  return h("div", { class: "row" }, h("button", { type: "button", class: "ghost small", onclick: run(async () => {
    const people = await givable();
    const to = await ask({ title: `Give “${t.title}”`, input: "For", ok: "Give",
      options: [["anyone", "Anyone: put it up for grabs"], ...people.map((p) => [p.id, `${p.name} (they accept or not)`])],
      body: "It stays on your list until they take it. A person can change the points or the penalty when they accept." });
    if (!to) return;
    await giveTask(t, to === "anyone" ? "anyone" : Number(to));
    closeDetail(); await changed();
  }) }, icon("user", "ico sm"), " Give to…"));
}

// --- offer --------------------------------------------------------------------------------------------

function offerView(o) {
  const wrap = h("div", { class: "detail-body" }, head(`Offer from ${o.from}`),
    h("h2", { class: "detail-title" }, o.title),
    h("dl", { class: "facts" }, ...fact("Points", fmtPts(o.points)), ...fact("Due", o.due && fmtWhen(o.due)),
      ...fact("Penalty if missed", o.penalty ? `−${fmtPts(o.penalty)}` : null), ...fact("Project", o.project),
      ...fact("Tags", o.tags.map((x) => `#${x}`).join(" ")), ...fact("Status", o.status !== "pending" && o.status),
      ...fact("Declined because", o.declineNote)),
    o.notes ? h("p", { class: "notes" }, o.notes) : null);
  if (o.status !== "pending") return wrap;
  if (o.toUserId === state.me.id) {
    // Chips, not number boxes: the sender's values are on; tap another to change them (an exact box is still there).
    let points = o.points, penalty = o.penalty || null;
    const pts = numberPicker("Points if you accept", points, withValue(POINT_STEPS, points), (v) => { if (v > 0) points = v; }, { min: 0.01 });
    const pen = numberPicker("Penalty if missed", penalty, withValue(PENALTIES, penalty), (v) => { penalty = v; }, { allowNone: true });
    const note = h("textarea", { rows: 2, placeholder: "Note, if you decline (or tap a reason)", "aria-label": "Note" });
    const reasons = h("div", { class: "chips pick-chips", role: "group", "aria-label": "Reasons to decline" },
      ["No time this week", "Not for me", "Too few points"].map((r) => h("button", { type: "button", class: "chip",
        onclick: () => { note.value = r; note.focus(); } }, r)));
    add(wrap, h("div", { class: "decide" }, pfield("Points if you accept", pts), pfield("Penalty if missed", pen),
      h("div", { class: "row" }, h("button", { type: "button", class: "primary", onclick: run(async () => {
        const body = {};
        if (points !== o.points) body.points = points;
        if ((penalty || 0) !== (o.penalty || 0)) body.penalty = penalty || 0;
        await post(`/api/offers/${o.id}/accept`, body);
        toast("Accepted: it's on your list"); closeDetail(); await changed();
      }) }, "Accept")),
      reasons, note, h("div", { class: "row" }, h("button", { type: "button", class: "danger", onclick: run(async () => {
        await post(`/api/offers/${o.id}/decline`, { note: note.value });
        toast("Declined"); closeDetail(); await changed();
      }) }, "Decline"))));
  } else if (o.fromUserId === state.me.id) {
    add(wrap, h("div", { class: "row" }, h("button", { type: "button", class: "ghost", onclick: run(async () => {
      await post(`/api/offers/${o.id}/withdraw`); toast("Withdrawn"); closeDetail(); await changed();
    }) }, "Withdraw offer")));
  }
  return wrap;
}
