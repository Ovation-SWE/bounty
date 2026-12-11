// The repeat picker, used by quick add and the task detail. Reads and writes recur.py's rule strings.

import { DAYS, h } from "../lib/ui.js";
import { chips } from "./pickers.js";

const WEEKDAYS = "weekly:MO,TU,WE,TH,FR";

/**
 * A repeat picker. `value` is a rule string or null; `dueOf()` returns the due date (needed for monthly).
 * onChange(rule) fires with the new rule string or null.
 */
export function repeatPicker(value, { dueOf = () => null, onChange = () => {} } = {}) {
  const kindOf = (r) => !r ? "" : r === "daily" || r === "every:1" ? "daily" : r === WEEKDAYS ? "weekdays"
    : r.split(":")[0];
  // The kind is a row of chips (a tap each); weekly shows the weekday toggles, "every N days" a number.
  const kind = { value: kindOf(value) };
  const kindChips = chips("Repeat", [["", "Never"], ["daily", "Daily"], ["weekdays", "Weekdays"], ["weekly", "Weekly on…"],
    ["every", "Every N days"], ["monthly", "Monthly"]], kind.value, (v) => { kind.value = v; fire(); });
  const n = h("input", { type: "number", min: "2", max: "365", value: value?.startsWith("every:") ? value.split(":")[1] : "2",
    "aria-label": "Every how many days", class: "pts" });
  const chosen = value?.startsWith("weekly:") && value !== WEEKDAYS ? value.split(":")[1].split(",") : [];
  const days = h("div", { class: "days", role: "group", "aria-label": "Weekdays" }, ...DAYS.map((d) =>
    h("label", { class: "wkday" }, h("input", { type: "checkbox", value: d, checked: chosen.includes(d) }),
      h("span", {}, d[0] + d[1].toLowerCase()))));
  const everyRow = h("label", { class: "inline" }, "every ", n, " days");
  const box = h("div", { class: "repeat" }, kindChips, everyRow, days);

  const sync = () => {
    everyRow.hidden = kind.value !== "every";
    days.hidden = kind.value !== "weekly";
  };
  const rule = () => {
    switch (kind.value) {
      case "": return null;
      case "daily": return "daily";
      case "weekdays": return WEEKDAYS;
      case "every": return `every:${Math.max(2, Number(n.value) || 2)}`;
      case "weekly": {
        const picked = [...days.querySelectorAll("input:checked")].map((i) => i.value);
        if (!picked.length) throw new Error("Pick at least one weekday.");
        return `weekly:${picked.join(",")}`;
      }
      default: {
        const due = dueOf();
        if (!due) throw new Error("A monthly repeat needs a due date.");
        return `monthly:${new Date(due).getDate()}`;
      }
    }
  };
  const fire = () => {
    sync();
    if (kind.value === "weekly" && !days.querySelector("input:checked")) return; // wait for a day
    try { onChange(rule()); } catch (e) { onChange(e); }
  };
  n.addEventListener("change", fire);
  days.addEventListener("change", fire);
  sync();
  box.rule = rule;
  return box;
}
