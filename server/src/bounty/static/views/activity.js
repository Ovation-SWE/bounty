// Activity: what happened to your tasks (or, as their reviewer, a member's), newest first.

import { activityText } from "../components/taskExtras.js";
import { openDetail } from "../components/detail.js";
import { get } from "../lib/api.js";
import { add, fill, fmtWhen, h, run, toast } from "../lib/ui.js";
import { empty } from "./common.js";

const PAGE = 50;

export default {
  title: () => "Activity",
  back: () => "#browse",
  async render(main) {
    const list = h("ol", { class: "timeline feed" });
    const more = h("button", { type: "button", class: "ghost", hidden: true }, "Older");
    let before = null;
    const page = async () => {
      const es = await get("/api/activity", { limit: PAGE, ...(before ? { before } : {}) });
      add(list, es.map(row));
      if (es.length) before = es[es.length - 1].id;
      more.hidden = es.length < PAGE;
      return es.length;
    };
    more.addEventListener("click", run(page));
    const n = await page();
    fill(main, n ? list : empty("Nothing has happened yet."), h("div", { class: "row end" }, more));
  },
};

function row(e) {
  const title = e.data.title || (e.taskId ? `#${e.taskId}` : "");
  const gone = e.kind === "deleted" && !e.data.archived;
  return h("li", {},
    h("span", { class: "muted small" }, fmtWhen(e.at)), " ",
    h("strong", {}, e.actor || "Bounty"), " ", activityText(e), title ? " · " : "",
    title && e.taskId && !gone
      ? h("a", { href: "#", onclick: run(async () => {
        try { await openDetail({ taskId: e.taskId }); } catch { toast("That task is gone."); }
      }) }, title)
      : title);
}
