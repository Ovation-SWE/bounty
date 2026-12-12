// Temptation bundles in the task pane: "while I work on this, <app item> is free". Shown only when the member has
// paired apps. The app sees the free window in /api/v1/allowance while a work session on the task runs.

import { del, get, post } from "../lib/api.js";
import { state } from "../lib/store.js";
import { fill, h, icon, run, toast } from "../lib/ui.js";

export function bundlesEditor(t) {
  const mine = t.userId === state.me?.id && t.status === "open";
  const list = h("ul", { class: "reminders" });
  const box = h("div", { class: "reminders-box wide", hidden: true },
    h("h3", { class: "small muted" }, "Free while you work on it"), list);
  const load = async () => {
    const [bs, apps] = await Promise.all([get(`/api/tasks/${t.id}/bundles`), mine ? get("/api/apps", { member: null }) : []]);
    const live = apps.filter((a) => !a.revoked);
    box.hidden = !bs.length && !live.length;
    fill(list, ...bs.map((b) => h("li", { class: "row" }, icon("play", "ico sm"),
      h("span", {}, `${b.app.name}: ${b.item || "anything"}`), h("span", { class: "spacer" }),
      mine ? h("button", { type: "button", class: "icon-btn", "aria-label": `Remove ${b.app.name} bundle`,
        onclick: run(async () => { await del(`/api/bundles/${b.id}`); await load(); }) }, icon("close", "ico sm")) : null)));
    if (!bs.length) fill(list, h("li", { class: "muted small" }, "Pair an app's treat with this task: it's free only during a work session on it."));
    if (!mine || !live.length) return;
    const app = h("select", { "aria-label": "App" }, live.map((a) => h("option", { value: String(a.id) }, a.name)));
    const item = h("input", { placeholder: "item, e.g. podcasts (empty: anything)", maxlength: 200, "aria-label": "Item" });
    list.append(h("li", { class: "row wrap" }, app, item, h("button", { type: "button", class: "ghost small", onclick: run(async () => {
      await post(`/api/tasks/${t.id}/bundles`, { appId: Number(app.value), item: item.value });
      toast("Bundled. Start a session on this task to unlock it.");
      await load();
    }) }, "Add")));
  };
  load().catch((e) => { box.hidden = false; fill(list, h("li", { class: "muted small" }, e.message)); });
  return box;
}
