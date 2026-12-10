// The detail pane: a right-hand column on a wide screen, a bottom sheet on a phone.
// Shows a task (edited in place, saved field by field), an offer, or a change request,
// with the decision buttons and note for each inside it rather than on every row.

import { get, post } from "../lib/api.js";
import { canCheck, canUndo, complete, remove, save, undo } from "../lib/actions.js";
import { changed, reviews, state } from "../lib/store.js";
import { $, add, ask, fill, fmtPts, fmtWhen, fromLocalInput, h, icon, repeatText, run, toast, toLocalInput } from "../lib/ui.js";
import { remindersEditor } from "./reminders.js";
import { repeatPicker } from "./repeat.js";
import { taskExtras } from "./taskExtras.js";

let showing = null; // {kind, id}
let lastFocus = null;

export const detailOpen = () => Boolean(showing);

export function closeDetail() {
  if (!showing) return;
  showing = null;
  const pane = $("#detail");
  pane.hidden = true;
  pane.replaceChildren();
  document.body.classList.remove("detail-open");
  for (const el of document.querySelectorAll(".task.selected")) el.classList.remove("selected");
  lastFocus?.focus?.();
}

/** Open {task}, {taskId}, {offer} or {change}. `focus` names a field to focus (e.g. "due"). */
export async function openDetail(what) {
  lastFocus = document.activeElement;
  let task = what.task;
  if (what.taskId) task = state.tasks.find((t) => t.id === what.taskId) || await get(`/api/tasks/${what.taskId}`);
  const pane = $("#detail");
  let content;
  if (task) { showing = { kind: "task", id: task.id }; content = taskView(task, what.focus); }
  else if (what.offer) { showing = { kind: "offer", id: what.offer.id }; content = offerView(what.offer); }
  else if (what.change) { showing = { kind: "change", id: what.change.id }; content = changeView(what.change); }
  else return;
  fill(pane, content);
  if (task) add(content, taskExtras(task)); // comments, files, activity
  pane.hidden = false;
  document.body.classList.add("detail-open");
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
  fill(pane, add(taskView(t), taskExtras(t)));
}

function head(label, extra = null) {
  return h("div", { class: "detail-head" },
    h("span", { class: "muted" }, label), extra, h("span", { class: "spacer" }),
    h("button", { type: "button", class: "icon-btn close", "aria-label": "Close", onclick: closeDetail }, icon("close")));
}

const field = (label, input, cls = "") => h("label", { class: `field ${cls}` }, h("span", {}, label), input);

// --- task ---------------------------------------------------------------------------------------------

function taskView(t, focus) {
  const editable = t.userId === state.me.id && t.status === "open";
  const statusText = { open: t.overdue ? "Overdue" : "Open", done: "Awaiting review", approved: "Done", rejected: "Rejected", archived: "Archived" }[t.status];
  const wrap = h("div", { class: "detail-body" }, head(statusText,
    h("span", { class: "chip static" }, `${fmtPts(t.points)} pts`)));

  if (!editable) {
    add(wrap, h("h2", { class: "detail-title" }, t.title),
      h("dl", { class: "facts" },
        ...fact("Due", t.due && fmtWhen(t.due)), ...fact("Repeats", t.repeat && repeatText(t.repeat)),
        ...fact("Penalty if missed", t.penalty ? `−${fmtPts(t.penalty)}${t.penalized ? " (charged)" : ""}` : null),
        ...fact("Project", t.project), ...fact("Tags", t.tags.map((x) => `#${x}`).join(" ")),
        ...fact("From", t.offeredBy), ...fact("Finished", t.doneAt && fmtWhen(t.doneAt)),
        ...fact("Review note", t.reviewNote)),
      t.notes ? h("p", { class: "notes" }, t.notes) : null);
    add(wrap, reviewActions(t));
    if (canUndo(t)) add(wrap, h("div", { class: "row" }, h("button", { type: "button", class: "ghost", onclick: run(async () => { await undo(t); closeDetail(); }) }, "Undo check-off")));
    return wrap;
  }

  const saveField = (name, value) => run(async () => { await save(t, { [name]: value }, { quiet: true }); })();
  const title = h("textarea", { name: "title", rows: 1, class: "detail-title", "aria-label": "Title", maxlength: 300 });
  title.value = t.title;
  title.addEventListener("change", () => title.value.trim() && saveField("title", title.value.trim()));
  title.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); title.blur(); } });

  const due = h("input", { name: "due", type: "datetime-local", value: toLocalInput(t.due) });
  due.addEventListener("change", () => saveField("due", fromLocalInput(due.value)));
  const pts = h("input", { name: "points", type: "number", min: "0.01", step: "any", value: t.points, inputmode: "decimal" });
  pts.addEventListener("change", () => Number(pts.value) > 0 && saveField("points", Number(pts.value)));
  const pen = h("input", { name: "penalty", type: "number", min: "0", step: "any", value: t.penalty, inputmode: "decimal" });
  pen.addEventListener("change", () => saveField("penalty", pen.value === "" ? null : Number(pen.value)));
  const project = h("input", { name: "project", list: "projectList", value: t.project, autocomplete: "off" });
  project.addEventListener("change", () => saveField("project", project.value.trim()));
  const tags = h("input", { name: "tags", value: t.tags.join(" "), placeholder: "home quick", autocomplete: "off" });
  tags.addEventListener("change", () => saveField("tags", tags.value));
  const notes = h("textarea", { name: "notes", rows: 4, placeholder: "Notes" });
  notes.value = t.notes;
  notes.addEventListener("change", () => saveField("notes", notes.value));
  const repeat = repeatPicker(t.repeat, {
    dueOf: () => fromLocalInput(due.value),
    onChange: (r) => (r instanceof Error ? toast(r.message) : saveField("repeat", r)),
  });

  add(wrap, title,
    h("div", { class: "fields" },
      field("Due", due), field("Points", pts), field("Penalty if missed", pen),
      field("Repeat", repeat, "wide"), field("Project", project), field("Tags", tags)),
    notes,
    remindersEditor(t),
    t.offeredBy ? h("p", { class: "muted" }, `Offered by ${t.offeredBy}`) : null,
    t.penalized ? h("p", { class: "muted" }, `The penalty of ${fmtPts(t.penalty)} was charged.`) : null,
    h("div", { class: "row detail-actions" },
      canCheck(t) ? h("button", { type: "button", class: "primary", onclick: run(async () => { await complete(t); closeDetail(); }) },
        icon("check"), " Finish") : null,
      h("span", { class: "spacer" }),
      h("button", { type: "button", class: "danger", onclick: run(async () => { if (await remove(t)) closeDetail(); }) }, icon("trash"), " Delete")),
    state.account.hasPartner ? h("p", { class: "muted small" }, `Easing a penalty, moving the due time later or deleting goes to ${state.account.reviewer?.name || "your reviewer"} to approve.`) : null);
  if (focus === "title") title.focus();
  return wrap;
}

function fact(label, value) {
  return value ? [h("dt", {}, label), h("dd", {}, value)] : [];
}

function reviewActions(t) {
  if (!(reviews(t.userId) && t.status === "done")) return "";
  const note = h("textarea", { rows: 2, placeholder: "Note (optional)", "aria-label": "Note" });
  return h("div", { class: "decide" }, note, h("div", { class: "row" },
    h("button", { type: "button", class: "primary", onclick: run(async () => {
      await post(`/api/tasks/${t.id}/approve`, { note: note.value });
      toast("Approved"); closeDetail(); await changed();
    }) }, "Approve"),
    h("button", { type: "button", class: "danger", onclick: run(async () => {
      if (!(await ask({ title: `Reject “${t.title}”?`, body: `This takes back ${fmtPts(t.points)} points.`, ok: "Reject", danger: true }))) return;
      await post(`/api/tasks/${t.id}/reject`, { note: note.value });
      toast("Rejected: points taken back"); closeDetail(); await changed();
    }) }, "Reject")));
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
    const pts = h("input", { type: "number", min: "0.01", step: "any", value: o.points, inputmode: "decimal" });
    const note = h("textarea", { rows: 2, placeholder: "Note, if you decline", "aria-label": "Note" });
    add(wrap, h("div", { class: "decide" }, field("Points if you accept", pts),
      h("div", { class: "row" }, h("button", { type: "button", class: "primary", onclick: run(async () => {
        await post(`/api/offers/${o.id}/accept`, Number(pts.value) !== o.points ? { points: Number(pts.value) } : {});
        toast("Accepted: it's on your list"); closeDetail(); await changed();
      }) }, "Accept")),
      note, h("div", { class: "row" }, h("button", { type: "button", class: "danger", onclick: run(async () => {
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

// --- change request -----------------------------------------------------------------------------------

function changeView(c) {
  const wrap = h("div", { class: "detail-body" }, head("Change request"),
    h("h2", { class: "detail-title" }, c.title), h("p", {}, c.summary),
    c.note ? h("p", { class: "muted" }, `Note: ${c.note}`) : null);
  if (c.status !== "pending") return wrap;
  if (reviews(c.userId)) {
    const note = h("textarea", { rows: 2, placeholder: "Note (optional)", "aria-label": "Note" });
    const decide = (how, msg) => run(async () => {
      await post(`/api/changes/${c.id}/${how}`, { note: note.value }); toast(msg); closeDetail(); await changed();
    });
    add(wrap, h("div", { class: "decide" }, note, h("div", { class: "row" },
      h("button", { type: "button", class: "primary", onclick: decide("approve", "Approved") }, "Approve"),
      h("button", { type: "button", class: "danger", onclick: decide("deny", "Denied") }, "Deny"))));
  } else if (c.userId === state.me.id) {
    add(wrap, h("p", { class: "muted" }, `Waiting for ${state.account.reviewer?.name || "your reviewer"}.`), h("div", { class: "row" },
      h("button", { type: "button", class: "ghost", onclick: run(async () => {
        await post(`/api/changes/${c.id}/cancel`); toast("Cancelled"); closeDetail(); await changed();
      }) }, "Cancel request")));
  }
  return wrap;
}
