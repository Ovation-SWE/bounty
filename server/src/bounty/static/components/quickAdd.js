// Quick add: type a task the way you'd say it ("gym mon wed fri 6pm 40p #health"); the server reads the line as
// you type and what it understood shows as pills under it. The buttons below (Due, Plan, Points, Project,
// Priority, Labels, Repeat) set the same things with a tap, and win over the line. Enter adds and the sheet stays
// open for the next one. A task without points waits in the inbox until you give it some. Long text (a brain
// dump) goes to Assist. Looking at a member you review, you get "Offer a task" here instead; any member can
// offer another one a task (openOffer).

import { get, post } from "../lib/api.js";
import { capture } from "../lib/capture.js";
import { changed, isMine, reviews, state } from "../lib/store.js";
import { fill, fmtPts, fmtWhen, fromLocalInput, h, icon, repeatText, run, showModal, toast, toLocalInput } from "../lib/ui.js";
import { Speech, aiOn } from "../lib/ai.js";
import { runAssist } from "./assist.js";
import { repeatPicker } from "./repeat.js";
import { POINT_STEPS, atTime, chips as chipRow, dayPicker, toggles } from "./pickers.js";
import { taskLine } from "./quickLine.js";

// What one task line keeps (inbox.MAX_TEXT); longer text is meant for Assist.
const LINE_MAX = 300;

// The buttons under the line: [field, icon, label].
const TOOLS = [["due", "today", "Due"], ["scheduledAt", "clock", "Plan"], ["points", "points", "Points"],
  ["project", "folder", "Project"], ["priority", "flag", "Priority"], ["tags", "hash", "Labels"], ["repeat", "repeat", "Repeat"]];
const DUE_TIMES = [["09:00", "9 am"], ["12:00", "Noon"], ["18:00", "6 pm"], ["23:59", "End of day"]];
const PLAN_TIMES = [["09:00", "Morning"], ["13:00", "After lunch"], ["16:00", "Afternoon"], ["19:00", "Evening"]];
const pad = (n) => String(n).padStart(2, "0");
const hm = (iso) => { if (!iso) return null; const d = new Date(iso); return `${pad(d.getHours())}:${pad(d.getMinutes())}`; };
const fmtEffort = (m) => (m % 60 ? `${m} min` : `${m / 60}h`);

let dlg = null;

export function openQuickAdd(prefill = "") {
  if (!state.me) return;
  dlg?.remove();
  dlg = isMine() ? ownerDialog(prefill) : offerDialog(state.viewing, prefill);
  showModal(dlg);
  dlg.querySelector("input, textarea").focus();
}

/** Offer a task to another member (to: a user id, or let them pick). */
export function openOffer(to = null) {
  if (!state.me) return;
  dlg?.remove();
  dlg = offerDialog(to);
  showModal(dlg);
  dlg.querySelector("input, textarea").focus();
}

function shell(title, form) {
  const d = h("dialog", { class: "sheet quick", "aria-label": title }, form);
  d.addEventListener("close", () => d.remove());
  d.addEventListener("click", (e) => { if (e.target === d) d.close(); }); // tap the backdrop
  return d;
}

function ownerDialog(prefill) {
  // A textarea with no length limit, so a long rant can go to Assist. Enter adds, Shift+Enter starts a new line.
  const line = h("textarea", { name: "line", rows: 1, class: "qa-input", placeholder: "What do you need to do?",
    autocomplete: "off", "aria-label": "New task", "aria-describedby": "qaHelp", enterkeyhint: "done" });
  line.value = prefill;
  const set = {};          // what the buttons chose; it wins over what the line says
  let parsed = null;       // what the server read in the line (POST /api/parse)
  let open = null;         // the open tool
  let expanded = false, f = null, added = 0;
  const merged = () => ({ ...(parsed || { title: line.value.trim(), tags: [] }), ...set });
  const isLong = () => line.value.trim().length > LINE_MAX;

  const pills = h("div", { class: "qa-pills" });
  const help = h("p", { id: "qaHelp", class: "qa-help muted small", "aria-live": "polite" });
  const panel = h("div", { class: "qa-panel", id: "qaPanel", hidden: true });
  const toolBtns = Object.fromEntries(TOOLS.map(([k, ic, label]) => [k, h("button", { type: "button", class: "qa-tool",
    "aria-expanded": "false", "aria-controls": "qaPanel", onclick: () => toggle(k) }, icon(ic, "ico sm"), h("span", {}, label))]));
  const moreBtn = h("button", { type: "button", class: "qa-tool", title: "Notes, penalty, section",
    onclick: () => expand("notes") }, icon("menu", "ico sm"), h("span", {}, "More"));
  const tools = h("div", { class: "qa-tools", role: "toolbar", "aria-label": "Set the task's details" }, ...Object.values(toolBtns), moreBtn);
  const box = h("div", { class: "qa-box", onclick: (e) => { if (e.target === box) line.focus(); } }, line, pills);
  const count = h("span", { class: "muted small qa-count", role: "status" });
  const more = h("div", { class: "more", hidden: true });
  const addLabel = h("span", {}, "Add");
  const addBtn = h("button", { class: "primary qa-add", value: "add" }, addLabel);
  const ai = aiButtons(line, () => dlg.close(), () => expanded);
  const keys = h("span", { class: "qa-keys muted small" }, h("kbd", {}, "Enter"), " adds · ", h("kbd", {}, "Shift"), "+",
    h("kbd", {}, "Enter"), " new line");

  const grow = () => {
    line.style.height = "auto";
    line.style.height = `${line.scrollHeight + 2}px`;
    line.style.overflowY = line.scrollHeight > line.clientHeight + 2 ? "auto" : "hidden";
  };
  line.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); line.form.requestSubmit(); }
  });

  /** Set one field from a button (null clears it, even if the line says it). */
  const setField = (k, v) => { set[k] = v; draw(); };

  // --- what the task will be: pills in the box, the help line, the buttons' state, the Add button -------------
  const draw = () => {
    const m = merged(), long = isLong(), text = line.value.trim();
    const pill = (k, label, cls = "", clear = () => setField(k, null)) => h("span", { class: `qa-pill ${cls}` },
      TOOLS.some(([t]) => t === k)
        ? h("button", { type: "button", class: "qa-pill-main", title: "Change", onclick: () => toggle(k, true) }, label)
        : h("span", { class: "qa-pill-main" }, label),
      h("button", { type: "button", class: "qa-pill-x", "aria-label": `Remove ${label}`, title: "Remove", onclick: clear }, icon("close", "ico sm")));
    fill(pills, ...(long || !text ? [] : [
      m.due ? pill("due", `Due ${fmtWhen(m.due)}`, "due") : null,
      m.scheduledAt ? pill("scheduledAt", `▸ Planned ${fmtWhen(m.scheduledAt)}`, "plan") : null,
      m.repeat ? pill("repeat", `↻ ${repeatText(m.repeat)}`) : null,
      m.points ? pill("points", `${fmtPts(m.points)} pts`, "accent") : null,
      m.project ? pill("project", m.project) : null,
      m.priority && m.priority < 4 ? pill("priority", `P${m.priority}`, `p${m.priority}`) : null,
      ...(m.tags || []).map((t) => pill("tags", `#${t}`, "", () => setField("tags", (merged().tags || []).filter((x) => x !== t)))),
      m.effort ? pill("effort", `~${fmtEffort(m.effort)}`) : null,
      m.penalty != null ? pill("penalty", `−${fmtPts(m.penalty)} if missed`) : null,
      m.firstStep ? pill("firstStep", `First: ${m.firstStep}`) : null,
    ]));
    pills.hidden = !pills.childElementCount;
    help.textContent = long
      ? aiOn() ? "That's a lot for one task, so Add hands it to Assist, which splits it into tasks for you to pick."
        : "That's a lot for one task: a title keeps the first 300 characters."
      : !text ? "Type it the way you'd say it, e.g. \u201ccall mom tomorrow 6pm 10p @home\u201d, or use the buttons."
        : (m.points ? `Adds to ${m.project || "your list"} for ${fmtPts(m.points)} pts.`
          : "No points yet, so it waits in your Inbox until you give it some.")
          + (m.due && m.scheduledAt && new Date(m.scheduledAt) > new Date(m.due) ? " It's planned for after it's due." : "");
    tools.hidden = long;
    if (long) toggle(null);
    for (const [k, b] of Object.entries(toolBtns)) {
      const v = m[k];
      b.classList.toggle("set", Array.isArray(v) ? v.length > 0 : k === "priority" ? v > 0 && v < 4 : v != null && v !== "");
      b.setAttribute("aria-expanded", String(open === k));
    }
    const split = long && aiOn();
    addLabel.textContent = split ? "Split into tasks" : !text || m.points ? "Add task" : "Add to Inbox";
    addBtn.replaceChildren(...(split ? [icon("spark"), addLabel] : [addLabel]));
    for (const b of ai) if (b.classList.contains("qa-assist")) b.hidden = split;
    grow();
  };

  // --- the panel under the buttons: one tool at a time -------------------------------------------------------
  const toggle = (k, keep = false) => {
    open = k && (keep || open !== k) ? k : null;
    panel.hidden = !open;
    for (const [t, b] of Object.entries(toolBtns)) b.setAttribute("aria-expanded", String(open === t));
    if (open) {
      fill(panel, ...TOOL_PANELS[open]());
      (panel.querySelector("[aria-checked=true]") || panel.querySelector("button, input"))?.focus({ preventScroll: true });
      panel.scrollIntoView({ block: "nearest" });
    }
  };
  const note = (text) => h("p", { class: "muted small qa-note" }, text);
  const when = (field, label, dflt, none, times, text) => {
    const iso = merged()[field];
    const put = (d) => setField(field, d ? d.toISOString() : null);
    const days = dayPicker(label, iso, (k) => {
      if (!k) { timeRow.set(null); return put(null); }
      const d = new Date(`${k}T00:00`), [hh, mm] = (hm(merged()[field]) || dflt).split(":").map(Number);
      d.setHours(hh, mm);
      put(d);
      timeRow.set(hm(d.toISOString()));
      exact.value = hm(d.toISOString());
    }, { none });
    const timeRow = chipRow(`${label}: time`, times, hm(iso), (v) => {
      const [hh, mm] = v.split(":").map(Number);
      put(atTime(merged()[field], hh, mm));
      exact.value = v;
    });
    const exact = h("input", { type: "time", class: "qa-time", value: hm(iso) || "", "aria-label": `${label}: exact time` });
    exact.addEventListener("change", () => {
      if (!exact.value) return;
      const [hh, mm] = exact.value.split(":").map(Number);
      put(atTime(merged()[field], hh, mm));
      timeRow.set(exact.value);
    });
    return [note(text), days, h("div", { class: "qa-times" }, timeRow, exact)];
  };
  const TOOL_PANELS = {
    due: () => when("due", "Due", "23:59", "No deadline", DUE_TIMES, "The deadline. Missing it can cost the penalty."),
    scheduledAt: () => when("scheduledAt", "Planned for", "09:00", "Not planned", PLAN_TIMES,
      "When you mean to do it. Costs nothing if it slips."),
    points: () => {
      const v = merged().points ?? null;
      const other = h("input", { type: "number", min: "0.01", step: "any", inputmode: "decimal", class: "qa-num", placeholder: "Other",
        "aria-label": "Other points", value: v != null && !POINT_STEPS.includes(v) ? v : "" });
      const row = chipRow("Points", [...POINT_STEPS.map((x) => [x, fmtPts(x)]), [null, "None"]], v, (x) => { other.value = ""; setField("points", x); });
      other.addEventListener("input", () => { const n = Number(other.value); row.set(null); setField("points", other.value && n > 0 ? n : null); });
      return [note("What finishing it earns. Without points it waits in your Inbox."), h("div", { class: "qa-times" }, row, other)];
    },
    project: () => {
      const ps = state.structure.projects.filter((x) => !x.archived).map((x) => [x.name, x.name]);
      const cur = merged().project || "";
      return [chipRow("Project", [["", "No project"], ...ps], cur, (v) => setField("project", v || null),
        { same: (a, b) => String(a).toLowerCase() === String(b).toLowerCase() })];
    },
    priority: () => [chipRow("Priority", [[1, "P1 urgent", { cls: "p1" }], [2, "P2 high", { cls: "p2" }], [3, "P3 medium", { cls: "p3" }],
      [4, "None"]], merged().priority || 4, (v) => setField("priority", v))],
    tags: () => {
      const on = new Set(merged().tags || []);
      const names = [...new Set([...state.structure.labels.map((l) => l.name), ...on])];
      const flip = (n, yes) => { if (yes) on.add(n); else on.delete(n); setField("tags", [...on]); };
      const fresh = h("input", { class: "qa-num qa-label", placeholder: "New label", "aria-label": "New label", enterkeyhint: "done" });
      fresh.addEventListener("keydown", (e) => {
        if (e.key !== "Enter") return;
        e.preventDefault();
        const n = fresh.value.trim().replace(/\s+/g, "-");
        if (!n) return;
        flip(n, true);
        toggle("tags", true);
      });
      return [names.length ? toggles("Labels", names.map((n) => [n, `#${n}`]), (n) => on.has(n), flip) : note("No labels yet."), fresh];
    },
    repeat: () => [note(merged().due ? "Repeats from its due date." : "A repeat needs a due date: set one under Due."),
      repeatPicker(merged().repeat || null, { dueOf: () => merged().due, onChange: (r) => setField("repeat", r) })],
  };

  // --- reading the line as you type ----------------------------------------------------------------------------
  let timer, seq = 0;
  const reparse = async () => {
    const mine = ++seq, text = line.value.trim();
    if (!text || isLong()) { parsed = null; return draw(); }
    try {
      const r = await post("/api/parse", { text });
      if (mine === seq) { parsed = r; draw(); }
    } catch { /* offline: the line is still captured as typed */ }
  };
  const preview = () => { clearTimeout(timer); draw(); timer = setTimeout(reparse, 200); };
  line.addEventListener("input", preview);

  const expand = (focusName) => {
    if (!expanded) {
      expanded = true;
      f = fullForm(merged(), line.value);
      fill(more, f.el);
      more.hidden = false;
      box.hidden = help.hidden = tools.hidden = panel.hidden = keys.hidden = true;
      addLabel.textContent = "Add task";
    }
    const target = f.el.querySelector(`[name=${focusName}]`);
    (target || f.el.querySelector("[name=title]")).focus();
  };

  const form = h("form", { method: "dialog", class: "quick-form qa" },
    h("div", { class: "row qa-head" }, h("h3", { class: "grow" }, "Add a task"), count,
      h("button", { type: "button", class: "icon-btn", "aria-label": "Close", onclick: () => dlg.close() }, icon("close"))),
    box, help, tools, panel, more,
    h("div", { class: "row end qa-foot" }, ...ai, keys, h("span", { class: "spacer" }), addBtn));

  /** Ready for the next task: the sheet stays open. */
  const reset = (title) => {
    seq++;
    clearTimeout(timer);
    line.value = "";
    for (const k of Object.keys(set)) delete set[k];
    parsed = null;
    toggle(null);
    added++;
    count.textContent = `${added} added`;
    if (title) count.title = `Last: ${title}`;
    draw();
    line.focus();
  };

  form.addEventListener("submit", run(async (e) => {
    e.preventDefault();
    if (expanded) {
      const body = f.values();
      if (!body.title) throw new Error("A task needs a title.");
      dlg.close();
      if (body.points == null) { // no points yet: into the inbox, with what the form says
        return capture(taskLine({ ...body, tags: String(body.tags || "").split(/[\s,]+/).filter(Boolean) }));
      }
      await post("/api/tasks", body);
      toast(`Added: ${body.title} · ${fmtPts(body.points)} pts`);
      return changed();
    }
    const text = line.value.trim();
    if (!text) return line.focus();
    if (isLong() && aiOn()) { dlg.close(); return runAssist(text); }
    if (!Object.keys(set).length) { reset(text); return capture(text); } // the line as typed (works offline)
    clearTimeout(timer);
    await reparse();
    const m = merged();
    if (m.repeat && !m.due) { toggle("due", true); throw new Error("A repeating task needs a due date: pick one under Due."); }
    if (m.points) {
      await post("/api/tasks", taskFields(m));
      reset(m.title);
      toast(`Added: ${m.title} · ${fmtPts(m.points)} pts`);
      return changed();
    }
    reset(m.title);
    return capture(taskLine(m));
  }));
  draw();
  if (prefill) preview();
  return shell("Add a task", form);
}

/** The fields POST /api/tasks takes, from what quick add knows (quick.task_fields' shape). */
function taskFields(m) {
  const out = {};
  for (const k of ["title", "points", "penalty", "due", "repeat", "project", "section", "priority", "effort", "dread", "firstStep", "scheduledAt"]) {
    if (m[k] != null && m[k] !== "") out[k] = m[k];
  }
  if (m.tags?.length) out.tags = m.tags;
  return out;
}

/** With AI on: "Assist" splits what's typed into proposed tasks, and (where the browser can transcribe speech)
 *  a microphone fills the line from what you say, then does the same. With AI off: nothing. */
function aiButtons(line, close, expanded) {
  if (!aiOn()) return [];
  const assist = (text) => { close(); return runAssist(text); };
  const btns = [h("button", { type: "button", class: "ghost small qa-assist", title: "Let Claude split this into tasks",
    onclick: run(async () => {
      const text = line.value.trim();
      if (!text || expanded()) return line.focus();
      await assist(text);
    }) }, icon("spark"), " Assist")];
  if (Speech) {
    let rec = null;
    const mic = h("button", { type: "button", class: "icon-btn", "aria-label": "Say it", "aria-pressed": "false", title: "Say it" }, icon("mic"));
    mic.addEventListener("click", () => {
      if (rec) { rec.stop(); return; }
      rec = new Speech();
      rec.lang = navigator.language || "en-US";
      rec.interimResults = true;
      rec.continuous = true;
      const before = line.value.trim();
      let heard = "";
      rec.onresult = (e) => {
        heard = [...e.results].map((r) => r[0].transcript).join(" ").trim();
        line.value = [before, heard].filter(Boolean).join(" ");
        line.dispatchEvent(new Event("input"));
      };
      rec.onerror = (e) => { if (e.error !== "aborted" && e.error !== "no-speech") toast(`Couldn't hear you (${e.error}).`); };
      rec.onend = () => {
        rec = null;
        mic.setAttribute("aria-pressed", "false");
        mic.classList.remove("on");
        const text = line.value.trim();
        if (heard && text) run(() => assist(text))();
      };
      rec.start();
      mic.setAttribute("aria-pressed", "true");
      mic.classList.add("on");
      toast("Listening… tap the microphone again when you're done.");
    });
    btns.push(mic);
  }
  return btns;
}

/** The full form, prefilled from what the line said. From here on the form is what gets saved. */
function fullForm(p, line) {
  const v = p || { title: line, tags: [] };
  const title = h("input", { name: "title", value: v.title || line, required: true, autocomplete: "off", maxlength: 300 });
  const points = h("input", { name: "points", type: "number", min: "0.01", step: "any", value: v.points ?? "", placeholder: "inbox if empty", inputmode: "decimal" });
  const penalty = h("input", { name: "penalty", type: "number", min: "0", step: "any", value: v.penalty ?? "", placeholder: "half the points", inputmode: "decimal" });
  const due = h("input", { name: "due", type: "datetime-local", value: toLocalInput(v.due) });
  const planned = h("input", { name: "scheduledAt", type: "datetime-local", value: toLocalInput(v.scheduledAt) });
  const project = h("input", { name: "project", list: "projectList", value: v.project || "", autocomplete: "off" });
  const section = h("input", { name: "section", value: v.section || "", autocomplete: "off", placeholder: "none" });
  const priority = h("select", { name: "priority" }, [1, 2, 3, 4].map((n) => h("option", { value: String(n) }, n === 4 ? "P4 (none)" : `P${n}`)));
  priority.value = String(v.priority || 4);
  const tags = h("input", { name: "tags", value: (v.tags || []).join(" "), autocomplete: "off" });
  const notes = h("textarea", { name: "notes", rows: 2 });
  const repeat = repeatPicker(v.repeat, { dueOf: () => fromLocalInput(due.value) });
  const lab = (l, i, cls = "") => h("label", { class: `field ${cls}` }, h("span", {}, l), i);
  // The repeat picker is chips (buttons), which can't sit in a <label>: a group named by its own aria-label.
  const group = (l, i, cls = "") => h("div", { class: `field ${cls}` }, h("span", { "aria-hidden": "true" }, l), i);
  return {
    el: h("div", { class: "fields" }, lab("Title", title, "wide"), lab("Points", points), lab("Due", due),
      lab("Planned for", planned), lab("Penalty if missed", penalty), lab("Priority", priority), group("Repeat", repeat, "wide"), lab("Project", project),
      lab("Section", section), lab("Labels", tags),
      lab("Notes", notes, "wide")),
    values() {
      const r = repeat.rule();
      if (r && !due.value) throw new Error("A repeating task needs a due time to repeat from.");
      const out = { title: title.value.trim(), points: points.value === "" ? null : Number(points.value),
        due: fromLocalInput(due.value), repeat: r, project: project.value.trim(), tags: tags.value, notes: notes.value,
        priority: Number(priority.value) };
      if (planned.value) out.scheduledAt = fromLocalInput(planned.value);
      if (v.effort) out.effort = v.effort;
      if (section.value.trim()) out.section = section.value.trim();
      if (penalty.value !== "") out.penalty = Number(penalty.value);
      return out;
    },
  };
}

// --- offer a task to another member --------------------------------------------------------------------

function offerDialog(to = null, prefill = "") {
  const lab = (l, i, cls = "") => h("label", { class: `field ${cls}` }, h("span", {}, l), i);
  const who = h("select", { name: "to", required: true });
  const title = h("input", { name: "title", required: true, autocomplete: "off", value: prefill });
  const points = h("input", { name: "points", type: "number", min: "0.01", step: "any", required: true, inputmode: "decimal" });
  const penalty = h("input", { name: "penalty", type: "number", min: "0", step: "any", placeholder: "none", inputmode: "decimal" });
  const penaltyField = lab("Penalty if missed", penalty);
  const due = h("input", { name: "due", type: "datetime-local" });
  const notes = h("textarea", { name: "notes", rows: 2 });
  const hint = h("p", { class: "muted small" });
  // Only the recipient's reviewer can attach a penalty.
  const sync = () => {
    const mine = reviews(Number(who.value));
    penaltyField.hidden = !mine;
    if (!mine) penalty.value = "";
    hint.textContent = "It joins their list only if they accept." + (mine ? " As their reviewer, you can attach a penalty." : "");
  };
  who.addEventListener("change", sync);
  get("/api/members", { member: null }).then((ms) => {
    const others = ms.filter((m) => m.id !== state.me.id);
    who.replaceChildren(...others.map((m) => h("option", { value: String(m.id) }, m.name)));
    if (!others.length) hint.textContent = "There's nobody else here yet. The admin adds members in Settings › Members.";
    else { if (to) who.value = String(to); sync(); }
  }).catch((e) => toast(e.message));
  const form = h("form", { method: "dialog", class: "quick-form" },
    h("div", { class: "row" }, h("h3", { class: "grow" }, "Offer a task"),
      h("button", { type: "button", class: "icon-btn", "aria-label": "Close", onclick: () => dlg.close() }, icon("close"))),
    hint,
    h("div", { class: "fields" }, lab("To", who, "wide"), lab("Title", title, "wide"), lab("Points", points), penaltyField,
      lab("Due", due), lab("Notes", notes, "wide")),
    h("div", { class: "row end" }, h("button", { class: "primary", value: "send" }, "Send offer")));
  form.addEventListener("submit", run(async (e) => {
    e.preventDefault();
    if (!who.value) throw new Error("Pick who it's for.");
    const body = { to: Number(who.value), title: title.value, points: Number(points.value), notes: notes.value, due: fromLocalInput(due.value) };
    if (penalty.value !== "") body.penalty = Number(penalty.value);
    await post("/api/offers", body);
    dlg.close();
    toast("Offer sent");
    await changed();
  }));
  return shell("Offer a task", form);
}

export const quickAddOpen = () => Boolean(dlg?.open);
