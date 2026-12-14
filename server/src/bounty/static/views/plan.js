// The weekly fresh start: pick up to three things for the week, say when and where you'll do each, and give the
// overdue ones a fresh start. Opened from the Sunday-evening (and first-of-the-month) notification, or from Today.

import { get, post } from "../lib/api.js";
import { changed, isMine } from "../lib/store.js";
import { fill, fmtWhen, h, run, toast } from "../lib/ui.js";
import { movedText } from "../components/comeback.js";
import { empty } from "./common.js";

export default {
  title: () => "Plan the week",
  back: () => "#today",
  async render(main) {
    const p = await get("/api/week/plan");
    const picked = new Set(p.focus?.taskIds || []);
    const cues = new Map(p.candidates.map((t) => [t.id, t.cue || ""]));
    const status = h("p", { class: "muted", role: "status" });
    const list = h("ul", { class: "plan-list" });
    const draw = () => list.replaceChildren(...p.candidates.map((t) => {
      const on = picked.has(t.id);
      const box = h("input", { type: "checkbox", checked: on, disabled: !on && picked.size >= p.maxFocus, onchange: () => {
        if (box.checked) picked.add(t.id); else picked.delete(t.id);
        draw();
      } });
      const cue = on ? h("input", { value: cues.get(t.id), maxlength: 500, placeholder: "When and where? e.g. Tuesday after lunch",
        "aria-label": `When and where for ${t.title}`, oninput: (e) => cues.set(t.id, e.target.value) }) : null;
      return h("li", { class: on ? "on" : "" }, h("label", { class: "row" }, box,
        h("span", { class: "grow" }, t.title, t.due ? h("span", { class: "muted small" }, ` · ${t.overdue ? "overdue" : fmtWhen(t.due)}`) : null)), cue);
    }));
    draw();
    const move = p.overdue ? h("select", { "aria-label": "Move the overdue tasks to" },
      h("option", { value: "" }, `Leave the ${p.overdue} overdue where they are`),
      p.landmarks.map((m) => h("option", { value: m.key }, `Move the ${p.overdue} overdue to ${m.label.toLowerCase()}`))) : null;
    if (!isMine()) return fill(main, empty("Only the member plans their own week."));
    fill(main,
      h("p", { class: "muted" }, `Week of ${new Date(`${p.week}T12:00`).toLocaleDateString(undefined, { day: "numeric", month: "long" })}. Pick up to ${p.maxFocus}, and say when you'll do each.`),
      p.candidates.length ? list : empty("Nothing open. A quiet week."),
      move, status,
      h("div", { class: "row end" }, h("button", { type: "button", class: "primary", onclick: run(async () => {
        const ids = [...picked];
        const r = await post("/api/week/plan", { taskIds: ids, cues: Object.fromEntries(ids.map((i) => [i, cues.get(i)])),
          ...(move?.value ? { moveOverdueTo: move.value, idem_key: `week-${p.week}-${move.value}` } : {}) });
        status.textContent = `Planned ${ids.length} for the week.` + (r.moved ? ` Fresh start: ${movedText(r.moved)}` : "");
        toast("Week planned");
        await changed();
      }) }, "Save the plan")));
  },
};
