// The guide outside its own screen: the card on Today, the tour bar while you try something, and the calls and the
// place both share with views/guide.js (which loads only when it's opened).

import { post } from "../lib/api.js";
import { go } from "../lib/router.js";
import { changed, state } from "../lib/store.js";
import { $, fill, h, icon, run } from "../lib/ui.js";

const TOUR = "bountyTour"; // the part you left to try something (sessionStorage), for the tour bar
export const tour = {
  get: () => { try { return JSON.parse(sessionStorage.getItem(TOUR) || "null"); } catch { return null; } },
  set: (v) => { try { v ? sessionStorage.setItem(TOUR, JSON.stringify(v)) : sessionStorage.removeItem(TOUR); } catch { /* fine */ } },
};

export const progress = (body) => post("/api/guide/progress", body).then(async (g) => { await changed(); return g; });

/** The card on Today that invites a member into the guide, until they finish it or put it away. */
export function guideCard() {
  const c = state.summary?.guide;
  if (!c) return null;
  return h("section", { class: "card guide-card", "aria-label": "The guide" },
    h("div", { class: "grow" },
      h("h2", {}, c.started ? "Carry on with the guide" : "New to Bounty? Take the tour"),
      h("p", { class: "muted small" }, c.started ? `${c.done} of ${c.total} parts done.`
        : `${c.total} short parts, each with something to try. Bounty ticks them off as you go.`)),
    h("div", { class: "row" },
      h("button", { type: "button", class: "primary small", onclick: () => go("guide", c.next) }, c.started ? "Continue" : "Start"),
      h("button", { type: "button", class: "ghost small", onclick: run(() => progress({ hidden: true })) }, "Not now")));
}

/** The bar at the bottom while you try something from a part: back to that part, or put the bar away. */
export function tourBar(name) {
  let bar = $("#tourBar");
  const t = name === "guide" ? null : tour.get();
  if (!t) { if (bar) bar.hidden = true; return; }
  if (!bar) {
    bar = h("div", { id: "tourBar", class: "tour-bar", role: "region", "aria-label": "Guide" });
    document.body.append(bar);
  }
  fill(bar, icon("book", "ico sm"), h("span", { class: "grow" }, `Guide · ${t.n}. ${t.title}`),
    h("button", { type: "button", class: "primary small", onclick: () => go("guide", t.id) }, "Back to the guide"),
    h("button", { type: "button", class: "icon-btn", "aria-label": "Close the guide bar", onclick: () => { tour.set(null); bar.hidden = true; } }, icon("close", "ico sm")));
  bar.hidden = false;
}
