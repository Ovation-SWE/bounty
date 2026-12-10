// AI Assist and Filter Assist (only reachable when AI is on).
//   Assist: free text -> proposed one-line tasks, shown as checkable cards. Accepting sends each line through
//           the normal capture path, so a line with points becomes a task and the rest wait in the inbox.
//   Filter: English -> a task query; the matching tasks are shown in a list.

import { aiCall } from "../lib/ai.js";
import { captureMany } from "../lib/capture.js";
import { link } from "../lib/router.js";
import { fill, fmtPts, fmtWhen, h, icon, repeatText, run } from "../lib/ui.js";
import { openDetail } from "./detail.js";

function sheet(label, ...kids) {
  const d = h("dialog", { class: "sheet quick", "aria-label": label }, h("form", { method: "dialog", class: "quick-form" }, ...kids));
  d.addEventListener("close", () => d.remove());
  d.addEventListener("click", (e) => { if (e.target === d) d.close(); });
  document.body.append(d);
  d.showModal();
  return d;
}

const head = (title, close) => h("div", { class: "row" }, h("h3", { class: "grow" }, title),
  h("button", { type: "button", class: "icon-btn", "aria-label": "Close", onclick: close }, icon("close")));

function chips(p) {
  const r = p.parsed;
  const c = (label, cls = "") => h("span", { class: `chip static ${cls}` }, label);
  return h("div", { class: "chips" },
    p.becomes === "task" ? c(`${fmtPts(r.points)} pts`, "accent") : c("inbox: set points later", "dashed"),
    r.due ? c(fmtWhen(r.due)) : null,
    r.repeat ? c(`↻ ${repeatText(r.repeat)}`) : null,
    r.penalty != null ? c(`−${fmtPts(r.penalty)} if missed`) : null,
    r.project ? c(r.project) : null,
    ...r.tags.map((t) => c(`#${t}`)));
}

/** Turn free text into proposals and let the person pick which to add. */
export async function runAssist(text) {
  const r = await aiCall("/api/ai/assist", { text });
  if (!r) return;
  const boxes = [];
  const list = h("ul", { class: "plain proposals" }, ...r.proposals.map((p, i) => {
    const box = h("input", { type: "checkbox", checked: true, id: `prop-${i}`, "aria-label": p.parsed.title });
    boxes.push([box, p]);
    return h("li", { class: "proposal card" }, box,
      h("label", { for: `prop-${i}`, class: "grow" }, h("strong", {}, p.parsed.title), h("div", { class: "muted small" }, p.line), chips(p)));
  }));
  const addBtn = h("button", { class: "primary", value: "add" });
  const count = () => { const n = boxes.filter(([b]) => b.checked).length; addBtn.textContent = n === 1 ? "Add 1" : `Add ${n}`; addBtn.disabled = !n; };
  list.addEventListener("change", count);
  count();
  const d = sheet("Proposed tasks", head("Proposed tasks", () => d.close()),
    r.proposals.length ? h("p", { class: "muted small" }, "Uncheck what you don't want. Lines without points wait in your inbox.")
      : h("p", { class: "empty" }, "No tasks found in that."),
    list,
    r.note ? h("p", { class: "muted small" }, r.note) : null,
    h("div", { class: "row end" }, h("button", { type: "button", class: "ghost", onclick: () => d.close() }, "Cancel"),
      r.proposals.length ? addBtn : null));
  d.querySelector("form").addEventListener("submit", run(async (e) => {
    e.preventDefault();
    const lines = boxes.filter(([b]) => b.checked).map(([, p]) => p.line);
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
