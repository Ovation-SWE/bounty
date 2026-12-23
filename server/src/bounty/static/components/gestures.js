// The one-time card on a touch screen that says what the rows do when you swipe, hold or flick them, since none of
// it shows until you try. Once "Got it" is tapped it never comes back on this device (it's about this screen, so
// it's kept here, not on the account).

import { h } from "../lib/ui.js";

const KEY = "bounty.gesturesSeen";

const touch = () => typeof matchMedia === "function" && matchMedia("(pointer: coarse)").matches;

const seen = () => { try { return localStorage.getItem(KEY) === "1"; } catch { return true; } };

/** The card, or null: only on a touch screen, only once, only when there's a task to try it on. */
export function gestureCard(hasTasks) {
  if (!hasTasks || !touch() || seen()) return null;
  const tip = (what, does) => h("li", {}, h("strong", {}, what), ` ${does}`);
  const card = h("section", { class: "card guide-card gesture-card", "aria-label": "Touch tips" },
    h("div", { class: "grow" },
      h("h2", {}, "Tasks move under your finger"),
      h("ul", { class: "muted small" },
        tip("Swipe right", "to finish a task."),
        tip("Swipe left, or hold it", "to pick it up, then drop it on a day, a time, a priority or a project."),
        tip("Tap the points or the flag", "to step them up; flick down to step them back."))),
    h("div", { class: "row" },
      h("button", { type: "button", class: "primary small", onclick: () => {
        try { localStorage.setItem(KEY, "1"); } catch { /* private mode: it shows again next time */ }
        card.remove();
      } }, "Got it")));
  return card;
}
