// A task's fields as one quick-add line, in quick.py's syntax. Quick add sends this when its buttons changed
// something and the task has no points yet: an inbox item is only text, so the choices have to ride in the line.
// Dates and times are written in this device's local time.

const pad = (n) => String(n).padStart(2, "0");
const day = (d) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
const clock = (d) => `${pad(d.getHours())}:${pad(d.getMinutes())}`;
// What quick.py takes after @, # and / (Python's \w is Unicode).
const NAME = /^[\p{L}\p{N}_-]+$/u;

/** The line for `f` ({title, due, scheduledAt, repeat, project, section, tags, priority, points, penalty,
 *  effort, dread, firstStep}; any may be missing). A name quick.py can't read (with spaces) is left out. */
export function taskLine(f) {
  const out = [String(f.title || "").trim()];
  if (f.due) { const d = new Date(f.due); out.push(day(d), clock(d)); }
  if (f.repeat) out.push(f.repeat);
  if (f.scheduledAt) { const d = new Date(f.scheduledAt); out.push(`plan:${day(d)}@${clock(d)}`); }
  if (f.project && NAME.test(f.project)) {
    out.push(`@${f.project}`);
    if (f.section && NAME.test(f.section)) out.push(`/${f.section}`);
  }
  for (const t of f.tags || []) if (NAME.test(t)) out.push(`#${t}`);
  if (f.priority && f.priority < 4) out.push(`p${f.priority}`);
  if (f.points > 0) out.push(`${f.points}p`);
  if (f.penalty != null) out.push(`!${f.penalty}`);
  if (f.effort) out.push(`~${f.effort}m`);
  if (f.dread) out.push(`d${f.dread}`);
  if (f.firstStep) out.push(">", f.firstStep);
  return out.filter(Boolean).join(" ");
}
