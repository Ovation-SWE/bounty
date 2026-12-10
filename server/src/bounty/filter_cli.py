"""`bounty filter`, `bounty search`, `bounty bulk` and `bounty layout`: views and filters from the command line.

Registered by cli.parser() with one call (`add_filter_commands`). Same conventions as cli.py: --json prints one
document, and a reviewer's --member reads (and, where allowed, acts on) a member's lists.
"""

import argparse

from .cli import CliError, api, find_project, fmt_task, out

LAYOUTS = ("list", "board", "calendar")


def _find_filter(a, ref: str) -> dict:
    fs = a("GET", "/api/filters")
    for f in fs:
        if str(f["id"]) == ref.strip() or f["name"].lower() == ref.strip().lower():
            return f
    raise CliError(f"No saved filter called {ref}. `bounty filter ls` lists them.")


def fmt_filter(f: dict) -> str:
    star = "*" if f["favorite"] else " "
    extra = "".join(f"  [{x}]" for x in (f["color"], f["layout"] if f["layout"] != "list" else "") if x)
    return f"#{f['id']:<4}{star} {f['name']}: {f['query']}{extra}"


def fmt_groups(r: dict) -> str:
    multi = len(r["groups"]) > 1
    parts = []
    for g in r["groups"]:
        lines = [fmt_task(t) for t in g["tasks"]] or ["  (nothing)" if multi else "No tasks."]
        parts.append((f"== {g['name']} ({len(g['tasks'])})\n" if multi else "") + "\n".join(lines))
    return "\n\n".join(parts)


def cmd_filter_ls(args):
    fs = api(args)("GET", "/api/filters")
    out(args, fs, "\n".join(fmt_filter(f) for f in fs) or "No saved filters. `bounty filter add NAME QUERY` makes one.")


def _fields(args) -> dict:
    d = {k: getattr(args, src, None) for k, src in (("name", "rename"), ("query", "query"), ("color", "color"),
                                                     ("layout", "layout"))}
    d = {k: v for k, v in d.items() if v is not None}
    if args.favorite is not None:
        d["favorite"] = args.favorite
    if getattr(args, "position", None) is not None:
        d["position"] = args.position
    return d


def cmd_filter_add(args):
    f = api(args)("POST", "/api/filters", json={**_fields(args), "name": args.name, "query": " ".join(args.query)})
    out(args, f, f"Saved filter {fmt_filter(f)}")


def cmd_filter_edit(args):
    a = api(args)
    f = _find_filter(a, args.ref)
    f = a("PATCH", f"/api/filters/{f['id']}", json=_fields(args))
    out(args, f, f"Changed {fmt_filter(f)}")


def cmd_filter_rm(args):
    a = api(args)
    f = _find_filter(a, args.ref)
    out(args, a("DELETE", f"/api/filters/{f['id']}"), f"Deleted filter {f['name']}.")


def cmd_filter_run(args):
    """A saved filter by name or id, else the text as a query."""
    a = api(args)
    text = " ".join(args.query)
    saved = None
    if not args.query_only:
        saved = next((f for f in a("GET", "/api/filters") if f["name"].lower() == text.strip().lower()
                      or str(f["id"]) == text.strip()), None)
    r = a("GET", "/api/filter", params={"query": saved["query"] if saved else text, "limit": args.limit})
    if saved:
        r["filter"] = saved
    out(args, r, fmt_groups(r))


def cmd_filter_check(args):
    r = api(args)("GET", "/api/filter/check", params={"query": " ".join(args.query)})
    if not r["ok"]:
        raise CliError(r["error"], 2)
    out(args, r, f"OK: {len(r['groups'])} group(s): " + " , ".join(r["groups"]))


def cmd_search(args):
    params = {"q": " ".join(args.text), "limit": args.limit, **({"status": args.status} if args.status else {})}
    ts = api(args)("GET", "/api/search", params=params)
    text = "\n".join(fmt_task(t) + (f"\n      {t['snippet']}" if t.get("snippet") and args.snippets else "")
                     for t in ts)
    out(args, ts, text or "Nothing found.")


def cmd_bulk(args):
    body: dict = {"action": args.action, "ids": args.ids}
    a = api(args)
    if args.action == "reschedule":
        if args.date is None and args.due is None and not args.clear:
            raise CliError("Say when: --date YYYY-MM-DD, --due ISO-TIME or --clear.")
        if args.date:
            body["date"] = args.date
        else:
            body["due"] = None if args.clear else args.due
        if args.scheduled:
            body["field"] = "scheduledAt"
    if args.action == "move":
        if args.project is not None:
            body["projectId"] = find_project(a, args.project)["id"] if args.project else None
        if args.section is not None:
            if args.section:
                secs = a("GET", "/api/sections", params={"projectId": body["projectId"]} if body.get("projectId") else None)
                hit = [s for s in secs if s["name"].lower() == args.section.lower()]
                if len(hit) != 1:
                    raise CliError(f"No single section called {args.section}; name the --project too.")
                body["sectionId"] = hit[0]["id"]
            else:
                body["sectionId"] = None
        if args.index is not None:
            body["index"] = args.index
    if args.action == "priority":
        if args.priority is None:
            raise CliError("Give --priority 1..4.")
        body["priority"] = args.priority
    if args.action in ("label", "unlabel"):
        if not args.label:
            raise CliError("Give --label NAME.")
        body["label"] = args.label
    if args.idem_key:
        body["idem_key"] = args.idem_key
    r = a("POST", "/api/tasks/bulk", json=body)
    lines = []
    for x in r["results"]:
        if not x["ok"]:
            lines.append(f"#{x['id']:<4} failed: {x['error']}")
        elif x.get("change"):
            lines.append(f"#{x['id']:<4} sent to your reviewer: {x['change']['summary']}")
        elif x.get("task"):
            lines.append(fmt_task(x["task"]))
        else:
            lines.append(f"#{x['id']:<4} {'deleted' if x.get('deleted') else 'done'}")
    summary = f"{r['ok']} of {len(r['results'])} {args.action}" + (f", {r['changes']} waiting for your reviewer"
                                                                   if r["changes"] else "")
    out(args, r, "\n".join(lines + [summary]))


def cmd_layout(args):
    a = api(args)
    if args.kind == "project":
        p = find_project(a, args.ref)
        if args.layout:
            p = a("PATCH", f"/api/projects/{p['id']}", json={"layout": args.layout})
        out(args, p, f"{p['name']}: {p.get('layout', 'list')}")
    else:
        f = _find_filter(a, args.ref)
        if args.layout:
            f = a("PATCH", f"/api/filters/{f['id']}", json={"layout": args.layout})
        out(args, f, f"{f['name']}: {f['layout']}")


def add_filter_commands(cmd, actions) -> None:
    act = actions(cmd("filter", None, "filters: a query language over your tasks, and saved filters"), "action")
    for n in ("ls", "list"):
        act(n, cmd_filter_ls, "saved filters (* favorite)")

    def opts(a, new: bool):
        a.add_argument("--color")
        a.add_argument("--favorite", action=argparse.BooleanOptionalAction, default=None)
        a.add_argument("--layout", choices=LAYOUTS)
        if not new:
            a.add_argument("--name", dest="rename", help="rename it")
            a.add_argument("--query", help="a new query")
            a.add_argument("--position", type=int, help="its place in the list (0 = first)")
    a = act("add", cmd_filter_add, "save a filter, e.g. bounty filter add Focus 'today | overdue'")
    a.add_argument("name")
    a.add_argument("query", nargs="+")
    opts(a, True)
    a = act("edit", cmd_filter_edit, "change a saved filter")
    a.add_argument("ref", help="name or id")
    opts(a, False)
    act("rm", cmd_filter_rm, "delete a saved filter").add_argument("ref", help="name or id")
    a = act("run", cmd_filter_run, "run a query, or a saved filter by name: bounty filter run '@Work & p1, today'")
    a.add_argument("query", nargs="+")
    a.add_argument("--query-only", action="store_true", help="don't look for a saved filter with this name")
    a.add_argument("--limit", type=int, default=500)
    act("check", cmd_filter_check, "check a query without running it").add_argument("query", nargs="+")

    c = cmd("search", cmd_search, "full-text search over task titles, notes and comments")
    c.add_argument("text", nargs="+")
    c.add_argument("--status", choices=["open", "done", "approved", "rejected", "finished", "active", "all"])
    c.add_argument("--limit", type=int, default=50)
    c.add_argument("--snippets", action="store_true", help="show where each matched")

    c = cmd("bulk", cmd_bulk, "one action on many tasks: complete, reschedule, move, priority, label, unlabel, delete")
    c.add_argument("action", choices=["complete", "reschedule", "move", "priority", "label", "unlabel", "delete"])
    c.add_argument("ids", type=int, nargs="+")
    c.add_argument("--date", help="reschedule: YYYY-MM-DD, keeping each task's time of day")
    c.add_argument("--due", help="reschedule: one exact ISO time for all")
    c.add_argument("--clear", action="store_true", help="reschedule: no due time")
    c.add_argument("--scheduled", action="store_true", help="reschedule the planned time, not the due time")
    c.add_argument("--project", help="move: project name ('' for none)")
    c.add_argument("--section", help="move: section name ('' for none)")
    c.add_argument("--index", type=int, help="move: place among siblings (0 = first)")
    c.add_argument("--priority", type=int, choices=[1, 2, 3, 4])
    c.add_argument("--label")
    c.add_argument("--idem-key", help="makes a retried bulk action count once")

    c = cmd("layout", cmd_layout, "show or set how a project or saved filter is laid out: list, board or calendar")
    c.add_argument("kind", choices=["project", "filter"])
    c.add_argument("ref", help="name or id")
    c.add_argument("layout", nargs="?", choices=LAYOUTS)
