// Getting text into Bounty without typing it: paste a list (in quick add, or anywhere on the page) and each line
// becomes a task; drop text or a link from another app onto the page and quick add opens with it. Every line goes
// through the capture queue (works offline) and the server's one-line parser, like anything typed: a line with
// points is a task at once, one without waits in the Inbox.

import { captureMany } from "./capture.js";
import { changed } from "./store.js";
import { ask, toast } from "./ui.js";

const MAX_LINES = 100;

/** The lines of a pasted list, without bullets, checkboxes or numbers: "- [ ] call mom" -> "call mom". */
export function listLines(text) {
  return String(text || "").split(/\r?\n/)
    .map((l) => l.replace(/^\s*(?:[-*•‣◦+]\s+|\d{1,3}[.)]\s+|\[[ xX]?\]\s+|[-*]\s+\[[ xX]?\]\s+)+/, "").trim())
    .filter(Boolean);
}

/** Several lines: ask, then capture each as a task. Resolves true when they were added (false: do the normal
 *  thing with the text). One line: false. */
export async function offerLines(text) {
  const lines = listLines(text);
  if (lines.length < 2) return false;
  const some = lines.slice(0, MAX_LINES);
  const yes = await ask({ title: `Add ${some.length} tasks?`,
    body: `One task per line: “${some.slice(0, 3).join("”, “")}”${some.length > 3 ? "…" : ""}. Lines with points become `
      + `tasks; the rest wait in your Inbox for points.${lines.length > MAX_LINES ? ` Only the first ${MAX_LINES}.` : ""}`
      + " Cancel pastes it as it is.",
    ok: `Add ${some.length} tasks` });
  if (!yes) return false;
  await captureMany(some);
  toast(`${some.length} added`);
  await changed();
  return true;
}

/** Paste anywhere on the page (not into a field): a list adds tasks, a line opens quick add with it. Dropping text or
 *  a link from another app does the same. */
export function initIntake(openQuickAdd) {
  const busy = () => document.querySelector("dialog[open]") || document.getElementById("app")?.hidden;
  document.addEventListener("paste", (e) => {
    if (busy() || e.target.closest?.("input, textarea, select, [contenteditable]")) return;
    const text = e.clipboardData?.getData("text/plain");
    if (!text?.trim()) return;
    e.preventDefault();
    offerLines(text).then((done) => { if (!done) openQuickAdd(listLines(text).join(" ") || text.trim()); })
      .catch((err) => toast(err.message));
  });
  // only drags that start outside the page: links and text dragged within it stay what they are
  let inside = false;
  document.addEventListener("dragstart", () => { inside = true; });
  document.addEventListener("dragend", () => { inside = false; });
  const textDrag = (e) => !inside && !e.dataTransfer?.types.includes("Files")
    && (e.dataTransfer?.types.includes("text/plain") || e.dataTransfer?.types.includes("text/uri-list"));
  document.addEventListener("dragover", (e) => {
    if (busy() || !textDrag(e)) return;
    e.preventDefault();
    e.dataTransfer.dropEffect = "copy";
  });
  document.addEventListener("drop", (e) => {
    if (busy() || !textDrag(e)) return;
    e.preventDefault();
    const text = e.dataTransfer.getData("text/plain") || e.dataTransfer.getData("text/uri-list");
    if (!text?.trim()) return;
    offerLines(text).then((done) => { if (!done) openQuickAdd(listLines(text).join(" ") || text.trim()); })
      .catch((err) => toast(err.message));
  });
}
