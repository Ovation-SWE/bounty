// AI Assist and Filter Assist (only reachable when AI is on).
//   Assist: free text -> proposed one-line tasks, shown as checkable cards. Accepting sends each line through
//           the normal capture path, so a line with points becomes a task and the rest wait in the inbox. A line
//           with "+Sam" or "+anyone" (Assist proposes them when you say who it's for; the For menu sets them)
//           becomes your task and is given away: an offer to Sam, or up for grabs (give.py).
//   Filter: English -> a task query; the matching tasks are shown in a list.

import { aiCall } from "../lib/ai.js";
import { captureMany } from "../lib/capture.js";
import { link } from "../lib/router.js";
import { fill, fmtPts, fmtWhen, h, icon, repeatText, run, showModal } from "../lib/ui.js";
import { openDetail } from "./detail.js";
import { givable } from "../lib/people.js";

function sheet(label, ...kids) {
  const d = h("dialog", { class: "sheet quick", "aria-label": label }, h("form", { method: "dialog", class: "quick-form" }, ...kids));
  d.addEventListener("close", () => d.remove());
  d.addEventListener("click", (e) => { if (e.target === d) d.close(); });
  showModal(d);
  return d;
}

const head = (title, close) => h("div", { class: "row" }, h("h3", { class: "grow" }, title),
  h("button", { type: "button", class: "icon-btn", "aria-label": "Close", onclick: close }, icon("close")));

function chips(p) {
  const r = p.parsed;
  const c = (label, cls = "") => h("span", { class: `chip static ${cls}` }, label);
  return h("div", { class: "chips" },
    p.becomes === "offer" ? c(`→ ${r.toName}: an offer`, "given")
      : p.becomes === "post" ? c("→ anyone: up for grabs", "given")
      : r.to && r.toError ? c(`not given: ${r.toError}`, "dashed")
      : p.becomes === "inbox" ? c("inbox: set points later", "dashed") : null,
    r.due ? c(`Due ${fmtWhen(r.due)}`) : null,
    r.scheduledAt ? c(`▸ Planned ${fmtWhen(r.scheduledAt)}`) : null,
    r.effort ? c(`~${r.effort % 60 ? `${r.effort} min` : `${r.effort / 60}h`}`) : null,
    r.repeat ? c(`↻ ${repeatText(r.repeat)}`) : null,
    r.penalty != null ? c(`−${fmtPts(r.penalty)} if missed`) : null,
    r.project ? c(r.project) : null,
    ...r.tags.map((t) => c(`#${t}`)));
}

// A points token in a line ("40p"), as quick.py reads it.
const PTS_TOKEN = /(?<!\S)\d+(?:\.\d+)?(?:p|pts?|points?)(?!\S)/gi;

/** The line with its points set to `v` (none when empty). */
export function withPoints(line, v) {
  const rest = line.replace(PTS_TOKEN, " ").replace(/\s+/g, " ").trim();
  return v > 0 ? `${rest} ${v}p` : rest;
}

// A "+name" token in a line, as quick.py reads it.
const TO_TOKEN = /(?<!\S)\+[A-Za-z][\w.-]*(?!\S)/g;

/** The line given to `who` (a name, "anyone", or "" for yourself). A name is one word: a first name will do. */
export function withTo(line, who) {
  const rest = line.replace(TO_TOKEN, " ").replace(/\s+/g, " ").trim();
  const word = String(who || "").trim().split(/\s+/)[0].replace(/[^\w.-]/g, "");
  return word ? `${rest} +${word}` : rest;
}

/** Turn free text into proposals and let the person pick which to add, adjusting each one's points. */
export async function runAssist(text) {
  const r = await aiCall("/api/ai/assist", { text });
  if (!r) return;
  const people = await givable();
  const boxes = [];
  const list = h("ul", { class: "plain proposals" }, ...r.proposals.map((p, i) => {
    const box = h("input", { type: "checkbox", checked: true, id: `prop-${i}`, "aria-label": p.parsed.title });
    const item = { line: p.line };
    boxes.push([box, item]);
    const shown = h("div", { class: "muted small proposal-line" }, p.line);
    const pts = h("input", { type: "number", min: "0", step: "any", inputmode: "decimal", value: p.parsed.points ?? "",
      placeholder: "inbox", "aria-label": `Points for ${p.parsed.title}` });
    const cur = p.parsed.to ? (p.parsed.toId == null ? (p.parsed.toError ? "" : "anyone") : p.parsed.toName) : "";
    const forSel = h("select", { "aria-label": `For: ${p.parsed.title}` },
      h("option", { value: "" }, "For me"), h("option", { value: "anyone" }, "For anyone"),
      ...people.map((m) => h("option", { value: m.name }, `For ${m.name}`)));
    forSel.value = [...forSel.options].some((o) => o.value === cur) ? cur : "";
    const redo = () => {
      item.line = withTo(withPoints(p.line, Number(pts.value)), forSel.value);
      shown.textContent = item.line;
    };
    pts.addEventListener("input", redo);
    forSel.addEventListener("change", redo);
    return h("li", { class: "proposal card" }, box,
      h("label", { for: `prop-${i}`, class: "grow" }, h("strong", {}, p.parsed.title), shown, chips(p)),
      h("div", { class: "proposal-side" }, h("label", { class: "proposal-pts" }, pts, h("span", { class: "muted small" }, "pts")),
        people.length || p.parsed.to ? forSel : null));
  }));
  const addBtn = h("button", { class: "primary", value: "add" });
  const count = () => { const n = boxes.filter(([b]) => b.checked).length; addBtn.textContent = n === 1 ? "Add 1" : `Add ${n}`; addBtn.disabled = !n; };
  list.addEventListener("change", count);
  count();
  const d = sheet("Proposed tasks", head("Proposed tasks", () => d.close()),
    r.proposals.length ? h("p", { class: "muted small" }, "Uncheck what you don't want, and change any points or who it's for. Lines without points wait in your inbox;"
      + " a task for someone is offered to them (for anyone: up for grabs) and stays yours until they take it.")
      : h("p", { class: "empty" }, "No tasks found in that."),
    list,
    r.note ? h("p", { class: "muted small" }, r.note) : null,
    h("div", { class: "row end" }, h("button", { type: "button", class: "ghost", onclick: () => d.close() }, "Cancel"),
      r.proposals.length ? addBtn : null));
  d.querySelector("form").addEventListener("submit", run(async (e) => {
    e.preventDefault();
    const lines = boxes.filter(([b]) => b.checked).map(([, item]) => item.line);
    d.close();
    await captureMany(lines);
  }));
}

/** Ask for a list in English and show the tasks it matches. */
export async function runAiFilter(text) {
  const r = await aiCall("/api/ai/filter", { text });
  if (!r) return;
  const list = h("ul", { class: "palette-list" });
  fill(list, ...r.tasks.map((t) => h("li", { role: "button", tabindex: "0",
    onclick: () => { d.close(); openDetail({ task: t }); },
    onkeydown: (e) => { if (e.key === "Enter") { d.close(); openDetail({ task: t }); } } },
  icon(t.status === "open" ? "today" : "check"), h("span", { class: "grow" }, t.title),
  h("span", { class: "muted small" }, [t.due && fmtWhen(t.due), `${fmtPts(t.points)} pts`, t.status !== "open" && t.status].filter(Boolean).join(" · ")))));
  const d = sheet("Ask AI", head(text, () => d.close()),
    h("p", { class: "muted small" }, r.explanation),
    r.query ? h("p", { class: "row" }, h("code", { class: "grow" }, r.query),
      h("a", { class: "button-link ghost small", href: link("query", r.query), onclick: () => d.close() }, "Open as a filter")) : null,
    r.tasks.length ? list : h("p", { class: "empty" }, "No tasks match."));
}
