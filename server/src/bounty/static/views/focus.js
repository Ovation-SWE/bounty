// Focus together: work alongside people you know, each on your own task. You see that they're focusing and for how
// long, never what on. Joining starts your own session on one of your tasks, ending when theirs does. Each session
// is its member's own (work.py): the same minutes and the same time back as working alone.

import { get, post } from "../lib/api.js";
import { changed, openTasks, state } from "../lib/store.js";
import { ask, fill, h, icon, run, toast } from "../lib/ui.js";
import { empty } from "./common.js";

const taskOptions = () => openTasks().filter((t) => t.userId === state.me.id).map((t) => [t.id, t.title]);

function startForm(people) {
  const tasks = taskOptions();
  if (!tasks.length) return empty("Add a task first: you focus on one of your own.");
  const task = h("select", { "aria-label": "Task" }, tasks.map(([v, l]) => h("option", { value: String(v) }, l)));
  const minutes = h("select", { "aria-label": "Minutes" }, [25, 15, 5].map((m) => h("option", { value: String(m) }, `${m} minutes`)));
  const boxes = people.map((m) => h("label", { class: "invite" }, h("input", { type: "checkbox", value: String(m.id) }), ` ${m.name}`));
  return h("section", { class: "group" },
    h("div", { class: "group-head" }, h("h2", {}, "Start one")),
    h("div", { class: "row wrap" }, task, minutes),
    people.length ? h("div", { class: "row wrap tight" }, h("span", { class: "muted small" }, "Invite:"), boxes)
      : h("p", { class: "muted small" }, "Nobody to invite yet: people you added, your partner, and people you share a project with can join."),
    h("div", { class: "row end" }, h("button", { type: "button", class: "primary", onclick: run(async () => {
      const invite = boxes.map((b) => b.querySelector("input")).filter((i) => i.checked).map((i) => Number(i.value));
      const w = await post(`/api/tasks/${task.value}/start`, { minutes: Number(minutes.value), together: true, invite });
      toast(w.alreadyRunning ? "You already have a session running." : "Started. People you know can join.");
      await changed();
    }) }, icon("play", "ico sm"), " Start together")));
}

export default {
  title: () => "Focus together",
  async render(main) {
    const [f, ms] = await Promise.all([get("/api/focus"), get("/api/members")]);
    const people = ms.filter((m) => m.id !== state.me.id && m.connected);
    const rows = f.groups.map((g) => h("li", { class: "task" },
      h("div", { class: "body" }, h("span", { class: "title" }, g.people.map((p) => p.name).join(", ")),
        h("div", { class: "meta" }, h("span", {}, `${g.leftMin} min left`))),
      g.joined ? h("span", { class: "muted small" }, "You're in it")
        : h("button", { type: "button", class: "primary small", onclick: run(async () => {
          const opts = taskOptions();
          if (!opts.length) throw new Error("Add a task of your own first.");
          const id = await ask({ title: "Join them", input: "Your task", options: opts, ok: "Join",
            body: `Work on one of your own tasks alongside them, for the ${g.leftMin} minutes left. They won't see which.` });
          if (!id) return;
          await post(`/api/focus/${g.id}/join`, { taskId: Number(id) });
          toast("Joined"); await changed();
        }) }, "Join")));
    fill(main,
      h("section", { class: "group" }, h("div", { class: "group-head" }, h("h2", {}, "Focusing now")),
        rows.length ? h("ul", { class: "tasks" }, rows) : empty("Nobody you know is focusing right now.")),
      state.summary?.work ? h("p", { class: "muted" }, "You have a session running; it's in the bar at the top.") : startForm(people));
  },
};
