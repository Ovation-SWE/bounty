// Quick add: one line, read by the server as you type ("gym mon wed fri 6pm 40p #health").
// What it understood shows as chips; tap one to adjust it in the full form ("More options").
// Points are a row of chips under the line (a tap writes "8p" into it). A line without points waits in the
// inbox until you give it some. Looking at a member you review, you get "Offer a task" here instead;
// any member can offer another one a task (openOffer).

import { get, post } from "../lib/api.js";
import { capture } from "../lib/capture.js";
import { changed, isMine, reviews, state } from "../lib/store.js";
import { fill, fmtPts, fmtWhen, fromLocalInput, h, icon, repeatText, run, showModal, toast, toLocalInput } from "../lib/ui.js";
import { Speech, aiOn } from "../lib/ai.js";
import { runAssist } from "./assist.js";
import { repeatPicker } from "./repeat.js";
import { POINT_STEPS, chips as chipRow } from "./pickers.js";

// Points as the line says them: "8p", "8 pts", "8 points", "for 8 points" (what quick.py reads; not "8pm" or "p1").
const POINTS_IN_LINE = /(?:\b(?:for|worth)\s+)?(?<![\w.])\d+(?:\.\d+)?\s*(?:points?|pts?|p)(?!\w)/gi;

// What one task line keeps (inbox.MAX_TEXT); longer text is meant for Assist.
const LINE_MAX = 300;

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
  const line = h("textarea", { name: "line", rows: 1, placeholder: "call mom tomorrow at 6 pm 10 points project home", autocomplete: "off",
    "aria-label": "New task", enterkeyhint: "done" });
  line.value = prefill;
  const grow = () => {
    line.style.height = "auto";
    line.style.height = `${line.scrollHeight + 2}px`;
    line.style.overflowY = line.scrollHeight > line.clientHeight + 2 ? "auto" : "hidden";
  };
  line.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); line.form.requestSubmit(); }
  });
  const chips = h("div", { class: "chips", "aria-live": "polite" });
  const tip = "Type it the way you'd say it. It goes to your Inbox unless you name a project (\u201cproject home\u201d or @home); without points it waits there for them.";
  const longTip = aiOn() ? "That's a lot for one task (a title keeps 300 characters). Tap Assist to turn it into tasks."
    : "That's a lot for one task: a title keeps the first 300 characters.";
  const hint = h("p", { class: "muted small" }, tip);
  // A tap on a points chip rewrites the points in the line, so what you see is what's saved.
  const ptsRow = chipRow("Points", POINT_STEPS.map((v) => [v, `${fmtPts(v)}`]), null, (v) => {
    line.value = `${line.value.replace(POINTS_IN_LINE, " ").replace(/\s+/g, " ").trim()} ${v}p`.trim();
    preview();
  });
  const ptsBox = h("div", { class: "quick-points" }, h("span", { class: "muted small" }, "Points"), ptsRow);
  const more = h("div", { class: "more", hidden: true });
  const moreBtn = h("button", { type: "button", class: "ghost small" }, "More options");
  let parsed = null, expanded = false, f = null;

  const expand = (focusName) => {
    if (!expanded) {
      expanded = true;
      f = fullForm(parsed, line.value);
      fill(more, f.el);
      more.hidden = false;
      moreBtn.hidden = true;
      line.hidden = true;
      chips.hidden = hint.hidden = ptsBox.hidden = true;
    }
    const target = focusName === "repeatKind" ? f.el.querySelector(".repeat [role=radio][tabindex='0']") : f.el.querySelector(`[name=${focusName}]`);
    (target || f.el.querySelector("[name=title]")).focus();
  };
  moreBtn.addEventListener("click", () => expand("points"));

  let timer, seq = 0;
  const preview = () => {
    clearTimeout(timer);
    grow();
    const text = line.value.trim();
    const long = text.length > LINE_MAX;
    hint.textContent = long ? longTip : tip;
    if (!expanded) chips.hidden = ptsBox.hidden = long; // a rant has no points or dates of its own: room for the text
    if (!text || long) { chips.replaceChildren(); parsed = null; ptsRow.set(null); return; }
    timer = setTimeout(async () => {
      const mine = ++seq;
      try {
        const r = await post("/api/parse", { text });
        if (mine !== seq) return;
        parsed = r;
        fill(chips, ...chipsFor(r, expand));
        ptsRow.set(r.points ?? null);
      } catch { /* offline: the line is still captured as typed */ }
    }, 200);
  };
  line.addEventListener("input", preview);
  if (prefill) requestAnimationFrame(preview);

  const form = h("form", { method: "dialog", class: "quick-form" },
    h("div", { class: "row" }, h("h3", { class: "grow" }, "Add a task"),
      h("button", { type: "button", class: "icon-btn", "aria-label": "Close", onclick: () => dlg.close() }, icon("close"))),
    line, chips, ptsBox, hint, more,
    h("div", { class: "row end" }, moreBtn, ...aiButtons(line, () => dlg.close(), () => expanded), h("span", { class: "spacer" }),
      h("button", { class: "primary", value: "add" }, "Add")));

  form.addEventListener("submit", run(async (e) => {
    e.preventDefault();
    if (!expanded) {
      const text = line.value.trim();
      if (!text) return line.focus();
      line.value = "";
      chips.replaceChildren();
      parsed = null;
      ptsRow.set(null);
      dlg.close();
      await capture(text);
      return;
    }
    const body = f.values();
    if (!body.title) throw new Error("A task needs a title.");
    if (body.points == null) {
      // no points yet: into the inbox, as typed
      dlg.close();
      await capture(body.title);
      return;
    }
    await post("/api/tasks", body);
    dlg.close();
    toast(`Added: ${body.title} · ${fmtPts(body.points)} pts`);
    await changed();
  }));
  return shell("Add a task", form);
}

/** With AI on: "Assist" splits what's typed into proposed tasks, and (where the browser can transcribe speech)
 *  a microphone fills the line from what you say, then does the same. With AI off: nothing. */
function aiButtons(line, close, expanded) {
  if (!aiOn()) return [];
  const assist = (text) => { close(); return runAssist(text); };
  const btns = [h("button", { type: "button", class: "ghost small", title: "Let Claude split this into tasks",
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

function chipsFor(r, expand) {
  const chip = (label, name, cls = "") => h("button", { type: "button", class: `chip ${cls}`, onclick: () => expand(name) }, label);
  return [
    r.points != null ? chip(`${fmtPts(r.points)} pts`, "points", "accent") : chip("+ points", "points", "dashed"),
    r.due ? chip(fmtWhen(r.due), "due") : chip("+ date", "due", "dashed"),
    r.scheduledAt ? chip(`▸ ${fmtWhen(r.scheduledAt)}`, "scheduledAt") : null,
    r.repeat ? chip(`↻ ${repeatText(r.repeat)}`, "repeatKind") : null,
    r.penalty != null ? chip(`−${fmtPts(r.penalty)} if missed`, "penalty") : null,
    r.priority ? chip(`P${r.priority}`, "priority", `p${r.priority}`) : null,
    r.project ? chip(`@${r.project}`, "project") : null,
    r.section ? chip(`/${r.section}`, "section") : null,
    ...r.tags.map((t) => chip(`#${t}`, "tags")),
  ];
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
