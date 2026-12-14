// The bounty board: tasks posted for anyone allowed to take them; the first to claim one gets it on their own list.
// You see posts from the members you take offers from (you added them, or they're your partner) and every post in
// your shared projects. A post reaches the members who added you and the people whose partner you are.

import { newTeamTask, postRow } from "../components/team.js";
import { get } from "../lib/api.js";
import { fill, h, icon } from "../lib/ui.js";
import { empty } from "./common.js";

function group(title, rows, hint = null, emptyText = null) {
  return h("section", { class: "group" },
    h("div", { class: "group-head" }, h("h2", {}, title), rows.length ? h("span", { class: "count" }, rows.length) : null),
    hint ? h("p", { class: "muted small" }, hint) : null,
    rows.length ? h("ul", { class: "tasks" }, rows) : (emptyText ? empty(emptyText) : null));
}

export default {
  title: () => "Board",
  async render(main) {
    const b = await get("/api/board");
    fill(main,
      h("div", { class: "row end" }, h("button", { type: "button", class: "primary small", onclick: () => newTeamTask() },
        icon("plus", "ico sm"), " Post a bounty")),
      group("Up for grabs", b.open.map(postRow),
        "From people you take offers from, and from your shared projects. The first to claim one gets it; it then pays into your wallet like any task.",
        "Nothing up for grabs right now."),
      group("Your posts", b.mine.map(postRow),
        "Posts reach the members who added you (Settings › People) and the people whose partner you are. In a shared project, its members.",
        null));
  },
};
