// Quick add: type a task the way you'd say it ("gym mon wed fri 6pm 40p #health"); the server reads the line as
// you type and what it understood shows as pills under it. The buttons below (Due, Plan, Points, Project,
// Priority, Labels, Repeat) set the same things with a tap, and win over the line. Enter adds and the sheet stays
// open for the next one. A task without points waits in the inbox until you give it some. Long text (a brain
// dump) goes to Assist.
//
// "For" gives the task away as it's made: to a member (an offer they accept or not) or to anyone (a board post,
// first to claim it), the same as typing "+Sam" or "+anyone" in the line. It's added to your list first and then
// given (POST /api/tasks/{id}/give), so it stays yours until they take it. openOffer(to) opens this with For set.

import { post } from "../lib/api.js";
import { capture } from "../lib/capture.js";
import { listLines, offerLines } from "../lib/intake.js";
import { changed, projectByName, sectionsOf, state } from "../lib/store.js";
import { route } from "../lib/router.js";
import { fill, fmtPts, fmtWhen, fromLocalInput, h, icon, repeatText, run, showModal, toast, toLocalInput } from "../lib/ui.js";
import { Speech, aiOn } from "../lib/ai.js";
import { runAssist } from "./assist.js";
import { repeatPicker } from "./repeat.js";
import { giveTask, givable, givableNow } from "../lib/people.js";
import { POINT_STEPS, atTime, chips as chipRow, dayPicker, toggles } from "./pickers.js";
import { taskLine } from "./quickLine.js";

// What one task line keeps (inbox.MAX_TEXT); longer text is meant for Assist.
const LINE_MAX = 300;

// The buttons under the line: [field, icon, label].
const TOOLS = [["due", "today", "Due"], ["scheduledAt", "clock", "Plan"], ["points", "points", "Points"],
  ["project", "folder", "Project"], ["priority", "flag", "Priority"], ["tags", "hash", "Labels"], ["repeat", "repeat", "Repeat"], ["to", "user", "For"]];
const DUE_TIMES = [["09:00", "9 am"], ["12:00", "Noon"], ["18:00", "6 pm"], ["23:59", "End of day"]];
const PLAN_TIMES = [["09:00", "Morning"], ["13:00", "After lunch"], ["16:00", "Afternoon"], ["19:00", "Evening"]];
const pad = (n) => String(n).padStart(2, "0");
const hm = (iso) => { if (!iso) return null; const d = new Date(iso); return `${pad(d.getHours())}:${pad(d.getMinutes())}`; };
const fmtEffort = (m) => (m % 60 ? `${m} min` : `${m / 60}h`);

let dlg = null;

/** A due time that has passed: how long ago, and the same clock time the next day it's still ahead. */
export function passed(due, now = new Date()) {
  const d = new Date(due), min = Math.round((now - d) / 60000);
  if (!(min > 0)) return null;
  const next = new Date(now);
  next.setHours(d.getHours(), d.getMinutes(), 0, 0);
  if (next <= now) next.setDate(next.getDate() + 1);
  const ago = min < 60 ? `${min} minute${min === 1 ? "" : "s"} ago` : min < 60 * 36 ? `${Math.round(min / 60)} hour${Math.round(min / 60) === 1 ? "" : "s"} ago`
    : `${Math.round(min / 1440)} days ago`;
  return { ago, next };
}

/** /** Quick add. `to`: a member's id, "anyone", or "pick" (open the For chips). `preset`: fields already chosen
 *  (a "+" dropped on a day or a project, lib/dnd.js); without one, the screen you're on (a project, a label). */
export function openQuickAdd(prefill = "", { to = null, preset = null } = {}) {
  if (!state.me) return;
  dlg?.remove();
  dlg = ownerDialog(prefill || (preset ? "" : contextLine()), to, preset ?? contextPreset());
  showModal(dlg);
  const input = dlg.querySelector("input, textarea");
  input.focus();
  input.setSelectionRange?.(input.value.length, input.value.length);
}

/** Quick add, for giving a task to someone (to: a user id), or to anyone; with no `to`, pick who. */
export const openOffer = (to = null) => openQuickAdd("", { to: to ?? "pick" });

/** The "For" pill and the help line's words for where a task goes. */
const forName = (m) => (m.to === "anyone" ? "anyone" : m.toName || m.to);

function shell(title, form) {
  const d = h("dialog", { class: "sheet quick", "aria-label": title }, form);
  d.addEventListener("close", () => d.remove());
  d.addEventListener("click", (e) => { if (e.target === d) d.close(); }); // tap the backdrop
  return d;
}

/** What the screen you're on says about a new task: its project (one of yours) or its label. */
export function contextPreset(r = route()) {
  if (r.name === "project" && r.arg) {
    const p = projectByName(r.arg);
    return p && p.mine !== false ? { project: p.name } : {};
  }
  return {};
}
/** On a label's screen the line starts with that label, so it can still be removed or joined by others. */
const contextLine = (r = route()) => (r.name === "tag" && r.arg && /^[\w-]+$/.test(r.arg) ? `#${r.arg} ` : "");

/** The preset a drop of the "+" makes ({kind, value} from the dock or a list target): the fields it sets. */
export function presetFrom(kind, value, field = "due") {
  if (kind === "priority") return { priority: Number(value) };
  if (kind === "project") return Number(value) ? { project: state.structure.projects.find((p) => p.id === Number(value))?.name } : {};
  if (kind === "when") return value ? { [field]: value.toISOString() } : {};
  if (kind === "drop") {
    const [k, a, b] = String(value).split(":");
    if (k === "day") { const d = new Date(`${a}T00:00`); d.setHours(field === "due" ? 23 : 9, field === "due" ? 59 : 0); return { [field]: d.toISOString() }; }
    if (k === "priority") return { priority: Number(a) };
    if (k === "project" || k === "section") {
      const p = state.structure.projects.find((x) => x.id === Number(a));
      if (!p) return {};
      const sec = k === "section" && Number(b) ? sectionsOf(p.id).find((x) => x.id === Number(b)) : null;
      return { project: p.name, ...(sec ? { section: sec.name } : {}) };
    }
  }
  return {};
}

function ownerDialog(prefill, presetTo = null, preset = {}) {
  // A textarea with no length limit, so a long rant can go to Assist. Enter adds, Shift+Enter starts a new line.
  const line = h("textarea", { name: "line", rows: 1, class: "qa-input", placeholder: "What do you need to do?",
    autocomplete: "off", "aria-label": "New task", "aria-describedby": "qaHelp", enterkeyhint: "done" });
  line.value = prefill;
  const set = Object.fromEntries(Object.entries(preset || {}).filter(([, v]) => v != null)); // the buttons' (and a drop's) choices: they win over the line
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
  // a pasted list: one task per line (or, if you'd rather, pasted as it is)
  line.addEventListener("paste", (e) => {
    const text = e.clipboardData?.getData("text/plain") || "";
    if (listLines(text).length < 2 || line.value.trim()) return;
    e.preventDefault();
    offerLines(text).then((done) => {
      if (done) { dlg.close(); return; }
      line.value = text;
      line.dispatchEvent(new Event("input"));
    }).catch((err) => toast(err.message));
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
      m.points ? pill("points", `${fmtPts(m.points)} pts`, "accent")
        : m.suggested?.points ? h("button", { type: "button", class: "qa-pill suggested", title: `What you usually give it (${m.suggested.basis})`,
          onclick: () => setField("points", m.suggested.points) }, `${fmtPts(m.suggested.points)} pts? like last time`) : null,
      m.project ? pill("project", m.section ? `${m.project} / ${m.section}` : m.project) : null,
      m.priority && m.priority < 4 ? pill("priority", `P${m.priority}`, `p${m.priority}`) : null,
      ...(m.tags || []).map((t) => pill("tags", `#${t}`, "", () => setField("tags", (merged().tags || []).filter((x) => x !== t)))),
      m.effort ? pill("effort", `~${fmtEffort(m.effort)}`) : null,
      m.penalty != null ? pill("penalty", `−${fmtPts(m.penalty)} if missed`) : null,
      m.firstStep ? pill("firstStep", `First: ${m.firstStep}`) : null,
      m.to ? pill("to", m.to === "anyone" ? "→ Anyone" : `→ ${forName(m)}`, m.toError ? "bad" : "give", () => giveTo(null)) : null,
    ]));
    pills.hidden = !pills.childElementCount;
    const late = !long && text && m.due ? passed(m.due) : null;
    if (late) {  // "today 9am" at 3pm: say so, with the next time it comes round one tap away (Enter still adds it as it is)
      fill(help, `That was ${late.ago}. `, h("button", { type: "button", class: "link qa-late",
        onclick: () => setField("due", late.next.toISOString()) }, `Make it ${fmtWhen(late.next.toISOString())}`));
    } else help.textContent = long
      ? aiOn() ? "That's a lot for one task, so Add hands it to Assist, which splits it into tasks for you to pick."
        : "That's a lot for one task: a title keeps the first 300 characters."
      : !text ? "Type it the way you'd say it, e.g. \u201ccall mom tomorrow 6pm 10p @home\u201d, or use the buttons."
        : m.to ? giveHelp(m)
        : (m.points ? `Adds to ${m.project || "your list"} for ${fmtPts(m.points)} pts.`
          : "No points yet, so it waits in your Inbox until you give it some.")
          + (m.due && m.scheduledAt && new Date(m.scheduledAt) > new Date(m.due) ? " It's planned for after it's due." : "");
    tools.hidden = long;
    if (long) toggle(null);
    for (const [k, b] of Object.entries(toolBtns)) {
      const v = m[k];
      b.classList.toggle("set", Array.isArray(v) ? v.length > 0 : k === "priority" ? v > 0 && v < 4 : v != null && v !== "");
      if (k === "to") b.querySelector("span").textContent = m.to ? `For ${m.to === "anyone" ? "anyone" : forName(m)}` : "For";
      b.setAttribute("aria-expanded", String(open === k));
    }
    const split = long && aiOn();
    addLabel.textContent = split ? "Split into tasks" : m.to && text && !m.toError
      ? (m.to === "anyone" ? "Put up for grabs" : `Offer to ${forName(m)}`)
      : !text || m.points ? "Add task" : "Add to Inbox";
    addBtn.replaceChildren(...(split ? [icon("spark"), addLabel] : [addLabel]));
    for (const b of ai) if (b.classList.contains("qa-assist")) b.hidden = split;
    grow();
  };

  /** Who it's for, from the For chips: null (you), "anyone", or {id, name}. Wins over a +name in the line. */
  const giveTo = (p) => {
    if (p == null) Object.assign(set, { to: null, toId: null, toName: null, toError: null });
    else if (p === "anyone") Object.assign(set, { to: "anyone", toId: null, toName: "anyone", toError: null });
    else Object.assign(set, { to: p.name, toId: p.id, toName: p.name, toError: null });
    draw();
  };
  const giveHelp = (m) => {
    if (m.toError) return `Can't give it: ${m.toError} Pick someone under For.`;
    if (m.repeat) return "A repeating task can't be given: an offer is one task. Remove the repeat, or keep it yourself.";
    if (!m.points) return "Give it points first (under Points): that's what they earn.";
    return m.to === "anyone"
      ? `Up for grabs for ${fmtPts(m.points)} pts: the first to claim it gets it. It's yours until then.`
      : `Offered to ${forName(m)} for ${fmtPts(m.points)} pts: it joins their list if they accept, and stays yours until then.`;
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
      const sug = merged().suggested;
      const row = chipRow("Points", [...POINT_STEPS.map((x) => [x, fmtPts(x), x === sug?.points ? { cls: "suggested", title: "Like last time" } : {}]),
        [null, "None"]], v, (x) => { other.value = ""; setField("points", x); });
      other.addEventListener("input", () => { const n = Number(other.value); row.set(null); setField("points", other.value && n > 0 ? n : null); });
      return [note(sug?.points ? `What finishing it earns. Marked: what you usually give it (${sug.basis}).`
        : "What finishing it earns. Without points it waits in your Inbox."), h("div", { class: "qa-times" }, row, other)];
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
    to: () => {
      const people = givableNow(), m = merged();
      if (!people.length) givable().then((ps) => { if (ps.length && open === "to") toggle("to", true); });
      const cur = !m.to ? "" : m.to === "anyone" ? "anyone" : String(m.toId ?? "");
      const opts = [["", "Me"], ["anyone", "Anyone", { title: "Put it on the board: the first to claim it gets it" }],
        ...people.map((p) => [String(p.id), p.name])];
      return [note(people.length
        ? "Give it away as you add it. A person accepts or not; anyone means the first to claim it. You can also type +Sam or +anyone."
        : "Anyone means the board: the first to claim it gets it. To offer to a person, they add you as a contact first (Settings › People)."),
      chipRow("For", opts, cur, (v) => giveTo(!v ? null : v === "anyone" ? "anyone" : people.find((p) => String(p.id) === v)))];
    },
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
      if (merged().to) addLabel.textContent = "Add task";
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
  const keep = { ...set }; // where the sheet was opened (a project, a day): the next task goes there too
  const reset = (title) => {
    seq++;
    clearTimeout(timer);
    line.value = "";
    for (const k of Object.keys(set)) delete set[k];
    Object.assign(set, keep);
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
      const m0 = merged();
      if (m0.to && !m0.toError) { // the For it had when it grew into the full form
        if (body.points == null) throw new Error("Give it points first: that's what they earn.");
        if (body.repeat) throw new Error("A repeating task can't be given. Remove the repeat first.");
        dlg.close();
        const task = await post("/api/tasks", body);
        try { await giveTask(task, m0.toId ?? "anyone", { penalty: body.penalty ?? null }); }
        catch (err) { toast(`Added to your list, but not given: ${err.message}`); }
        return changed();
      }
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
    // the line as typed (works offline); a +name in it goes the long way, so a wrong name says so here
    if (!Object.keys(set).length && !/(^|\s)\+[A-Za-z]/.test(text)) { reset(text); return capture(text); }
    clearTimeout(timer);
    await reparse();
    const m = merged();
    if (m.to) {
      if (m.toError) { toggle("to", true); throw new Error(m.toError); }
      if (m.repeat) { toggle("repeat", true); throw new Error("A repeating task can't be given. Remove the repeat first."); }
      if (!m.points) { toggle("points", true); throw new Error("Give it points first: that's what they earn."); }
      const task = await post("/api/tasks", taskFields(m));
      reset(m.title);
      try { await giveTask(task, m.toId ?? (m.to === "anyone" ? "anyone" : m.toName), { penalty: m.penalty ?? null }); }
      catch (err) { toast(`Added to your list, but not given: ${err.message}`); }
      return changed();
    }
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
  if (presetTo === "pick") toggle("to");
  else if (presetTo === "anyone") giveTo("anyone");
  else if (presetTo != null) {
    givable().then((ps) => {
      const p = ps.find((x) => x.id === Number(presetTo));
      if (p) giveTo(p); else toggle("to");
    });
  }
  givable(); // warm the people list for the For chips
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

/** Where the browser can transcribe speech, a microphone fills the line from what you say: quick add reads it like
 *  anything typed ("call mom tomorrow 6pm 10 points"), pills and all, and you press Add. With AI on, "Assist" splits
 *  what's typed into proposed tasks, and a long ramble that's said goes there by itself. */
function aiButtons(line, close, expanded) {
  const assist = (text) => { close(); return runAssist(text); };
  const btns = aiOn() ? [h("button", { type: "button", class: "ghost small qa-assist", title: "Let Claude split this into tasks",
    onclick: run(async () => {
      const text = line.value.trim();
      if (!text || expanded()) return line.focus();
      await assist(text);
    }) }, icon("spark"), " Assist")] : [];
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
        if (heard && text && text.length > LINE_MAX && aiOn()) run(() => assist(text))();
        else line.focus();
      };
      rec.start();
      mic.setAttribute("aria-pressed", "true");
      mic.classList.add("on");
      if (!window.BountyAndroid) toast("Listening… say it like you'd type it, then tap the microphone again.");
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
    el: h("div", { class: "fields" }, v.to && !v.toError ? h("p", { class: "muted small wide" },
      v.to === "anyone" ? "For anyone: it goes up for grabs once added." : `For ${v.toName || v.to}: they get an offer once it's added.`) : null,
      lab("Title", title, "wide"), lab("Points", points), lab("Due", due),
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

export const quickAddOpen = () => Boolean(dlg?.open);
