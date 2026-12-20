// The guide: a walk-through of Bounty in parts (guide.md on the server, via /api/guide). #guide lists the parts with
// your progress and What's new; #guide/<id> is one part, with Back / Next. Its "Try it" links open the real screens,
// and a bar (the tour bar) stays at the bottom while you try, to come back to the part you were on. Parts with a
// check tick themselves off once Bounty sees you did the thing; the rest you tick with "Done".

import { get, post } from "../lib/api.js";
import { markdown } from "../lib/markdown.js";
import { go, link } from "../lib/router.js";
import { changed, state } from "../lib/store.js";
import { $, fill, h, icon, run } from "../lib/ui.js";

const TOUR = "bountyTour"; // the part you left to try something (sessionStorage), for the tour bar
const tour = {
  get: () => { try { return JSON.parse(sessionStorage.getItem(TOUR) || "null"); } catch { return null; } },
  set: (v) => { try { v ? sessionStorage.setItem(TOUR, JSON.stringify(v)) : sessionStorage.removeItem(TOUR); } catch { /* fine */ } },
};

const progress = (body) => post("/api/guide/progress", body).then(async (g) => { await changed(); return g; });

function meter(done, total) {
  return h("div", { class: "guide-meter", role: "progressbar", "aria-valuemin": "0", "aria-valuemax": String(total),
    "aria-valuenow": String(done), "aria-label": "Guide progress" },
  h("span", { style: `width: ${total ? Math.round((done / total) * 100) : 0}%` }));
}

function partRow(p) {
  return h("li", {}, h("a", { href: link("guide", p.id), class: `link-row guide-part${p.done ? " done" : ""}` },
    h("span", { class: "guide-tick", "aria-hidden": "true" }, p.done ? "[x]" : "[ ]"),
    h("span", { class: "guide-n" }, `${p.n}.`),
    h("span", { class: "grow" }, p.title, p.done ? h("span", { class: "sr-only" }, ", done") : null),
    icon("chevron", "ico sm muted")));
}

function news(items) {
  if (!items.length) return null;
  return h("section", { class: "group guide-news" },
    h("div", { class: "group-head" }, h("h2", {}, "What's new")),
    h("ul", { class: "md-list" }, items.map((n) => h("li", {},
      h("strong", {}, `${n.date}: ${n.title}. `), n.new ? h("span", { class: "tag-new" }, "[new] ") : null,
      ...markdown(n.body).flatMap((el) => [...el.childNodes])))));
}

function home(main, g) {
  const next = g.parts.find((p) => p.id === g.next);
  fill(main,
    h("div", { class: "guide-head" },
      ...markdown(g.intro),
      meter(g.done, g.total),
      h("p", { class: "muted small" }, `${g.done} of ${g.total} parts done`),
      h("div", { class: "row" },
        next ? h("button", { type: "button", class: "primary small", onclick: () => go("guide", next.id) },
          g.done ? `Continue: ${next.title}` : "Start the tour") : h("p", {}, "You've been through all of it."),
        g.hidden ? h("button", { type: "button", class: "ghost small", onclick: run(() => progress({ hidden: false })) }, "Show the tour on Today") : null)),
    g.unseen ? news(g.whatsNew.filter((n) => n.new)) : null,
    h("section", { class: "group" }, h("div", { class: "group-head" }, h("h2", {}, "Parts")),
      h("ol", { class: "browse guide-parts", "aria-label": "Parts of the guide" }, g.parts.map(partRow))),
    news(g.unseen ? g.whatsNew.filter((n) => !n.new) : g.whatsNew),
    h("div", { class: "row end" }, h("button", { type: "button", class: "ghost small", onclick: run(async () => {
      await progress({ reset: true });
    }) }, "Start over")));
  // What's new is seen now. No redraw, so the [new] marks stay for this visit; the badge goes with the next poll.
  if (g.unseen || !g.started) post("/api/guide/progress", { seen: true }).catch(() => {});
}

function part(main, g, p) {
  const i = g.parts.indexOf(p);
  const prev = g.parts[i - 1], next = g.parts[i + 1];
  const done = p.auto
    ? h("p", { class: "guide-done" }, icon("check", "ico sm"), " Done: Bounty saw you do this.")
    : h("label", { class: "guide-done" },
      h("input", { type: "checkbox", checked: p.done, onchange: run(async (e) => {
        await progress({ part: p.id, done: e.target.checked });
      }) }), " I've done this part");
  const body = h("div", { class: "guide-body" }, ...markdown(p.body));
  // a Try-it link leaves the guide: remember the part, for the tour bar
  body.addEventListener("click", (e) => {
    const a = e.target.closest("a.md-link");
    if (a && !a.getAttribute("href").startsWith("#guide")) tour.set({ id: p.id, n: p.n, title: p.title });
  });
  fill(main,
    h("p", { class: "muted small" }, h("a", { href: "#guide" }, "Guide"), ` · part ${p.n} of ${g.total}`),
    h("h2", { class: "guide-title" }, p.title),
    meter(g.done, g.total),
    body,
    done,
    h("nav", { class: "row guide-nav", "aria-label": "Guide parts" },
      prev ? h("button", { type: "button", class: "ghost small", onclick: () => go("guide", prev.id) }, icon("back", "ico sm"), ` ${prev.title}`) : null,
      h("span", { class: "spacer" }),
      next ? h("button", { type: "button", class: "primary small", onclick: run(async () => {
        if (!p.done) await progress({ part: p.id, done: true });
        go("guide", next.id);
      }) }, p.done ? "Next: " : "Done, next: ", next.title, " ", icon("chevron", "ico sm"))
        : h("button", { type: "button", class: "primary small", onclick: run(async () => {
          if (!p.done) await progress({ part: p.id, done: true });
          go("guide");
        }) }, "Finish")));
}

export default {
  title: (arg) => (arg ? "Guide" : "The Bounty guide"),
  back: (arg) => (arg ? "#guide" : null),
  async render(main, arg) {
    tour.set(null);
    const g = await get("/api/guide");
    const p = arg ? g.parts.find((x) => x.id === arg) : null;
    if (arg && !p) return fill(main, h("p", { class: "empty" }, "That part isn't in the guide any more. ", h("a", { href: "#guide" }, "All parts")));
    return p ? part(main, g, p) : home(main, g);
  },
};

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
