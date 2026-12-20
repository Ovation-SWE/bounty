"""`bounty share`, `bounty board`, `bounty give`, `bounty focus` and `bounty postponed`: working with other members (sharing.py,
board.py, work.py, failures.py). `bounty start --together`, `bounty offers send --shared` and `bounty templates share`
are with their commands."""

import uuid

from .cli import Api, CliError, api, fmt_due, fmt_pts, fmt_task, out, parse_due


def find_shared(a: Api, ref: str) -> dict:
    """A project by name or id among your own and those shared with you."""
    ps = a("GET", "/api/structure")["projects"]
    ref = str(ref).strip()
    hit = next((p for p in ps if str(p["id"]) == ref), None) \
        or next((p for p in ps if p["name"] == ref), None) \
        or next((p for p in ps if p["name"].lower() == ref.lower()), None)
    if not hit:
        raise CliError(f"No project {ref!r}. `bounty projects ls` lists yours; `bounty share ls` the shared ones.")
    return hit


# --- share ---------------------------------------------------------------------------------------------------

def fmt_people(people: list[dict]) -> str:
    return ", ".join(p["name"] + (" (owner)" if p["owner"] else "") for p in people)


def cmd_share_ls(args):
    ps = [p for p in api(args)("GET", "/api/structure")["projects"] if p.get("shared")]
    out(args, ps, "\n".join(f"#{p['id']:<4} {p['name']:<20} {fmt_people(p['people'])}" for p in ps)
        or "No shared projects. Share one with `bounty share add PROJECT NAME`.")


def cmd_share_show(args):
    a = api(args)
    v = a("GET", f"/api/projects/{find_shared(a, args.project)['id']}/shared")
    lines = [f"{v['project']['name']}: {fmt_people(v['people'])}"]
    for t in v["tasks"]:
        done = "x" if t["status"] != "open" else " "
        lines.append(f"  [{done}] #{t['id']:<4} {t['title']:<28} {t['member']:<10} {fmt_pts(t['points'])} pts"
                     + (f"  due {fmt_due(t['due'])}" if t["due"] else ""))
    for p in v["posts"]:
        lines.append(f"  up for grabs: post {p['id']} {p['title']} ({fmt_pts(p['points'])} pts, from {p['from']})")
    for o in v["offers"]:
        lines.append(f"  waiting: {o['title']} for {o['toName']} (from {o['from']})")
    out(args, v, "\n".join(lines))


def cmd_share_add(args):
    a = api(args)
    p = find_shared(a, args.project)
    people = a("POST", f"/api/projects/{p['id']}/members", json={"member": args.name})
    out(args, people, f"{p['name']}: {fmt_people(people)}")


def cmd_share_rm(args):
    a = api(args)
    p = find_shared(a, args.project)
    who = args.name or a("GET", "/api/me")["user"]["name"]
    people = a("DELETE", f"/api/projects/{p['id']}/members/{who}")
    out(args, people, (f"You left {p['name']}." if not args.name else f"{p['name']}: {fmt_people(people)}")
        + " Their tasks stay theirs, with no project." * bool(args.name))


def cmd_share_people(args):
    a = api(args)
    p = find_shared(a, args.project)
    people = a("GET", f"/api/projects/{p['id']}/members")
    out(args, people, fmt_people(people))


# --- board ---------------------------------------------------------------------------------------------------

def fmt_post(p: dict) -> str:
    bits = [f"post {p['id']:<3}", p["title"], f"{fmt_pts(p['points'])} pts"]
    if p["penalty"]:
        bits.append(f"-{fmt_pts(p['penalty'])} if missed")
    if p["due"]:
        bits.append(f"due {fmt_due(p['due'])}")
    if p["project"]:
        bits.append(f"in {p['project']}")
    bits.append(f"from {p['from']}")
    slots, per = p.get("slots", 1), p.get("perPerson", 1)
    if (slots, per) != (1, 1):
        bits.append((f"{p['claimCount']}/{slots} claimed" if slots else f"claimed {p['claimCount']}x")
                    + (", as often as you like" if not per else f", up to {per} each" if per > 1 else ""))
    if p.get("why"):
        bits.append(f"({p['why']})")
    if p["status"] != "open":
        bits.append(p["status"] + (f" by {p['claimer']}" if p["claimer"] else ""))
    return "  ".join(bits)


def cmd_board_ls(args):
    a = api(args)
    params = {"projectId": find_shared(a, args.project)["id"]} if args.project else {}
    r = a("GET", "/api/board", params=params)
    text = "\n".join(fmt_post(p) for p in r["open"]) or "Nothing up for grabs."
    if args.mine:
        text = "\n".join(fmt_post(p) for p in r["mine"]) or "You haven't posted anything."
    out(args, r, text)


def cmd_board_post(args):
    a = api(args)
    body: dict = {"title": args.title, "points": args.points, "idem_key": args.idem_key or str(uuid.uuid4())}
    if args.penalty is not None:
        body["penalty"] = args.penalty
    if args.due:
        body["due"] = parse_due(args.due)
    if args.notes:
        body["notes"] = args.notes
    if args.project:
        body["projectId"] = find_shared(a, args.project)["id"]
    if args.slots is not None:
        body["slots"] = args.slots
    if args.per_person is not None:
        body["perPerson"] = args.per_person
    p = a("POST", "/api/board", json=body)
    out(args, p, f"Posted: {fmt_post(p)}")


def cmd_board_claim(args):
    changes: dict = {}
    if args.points is not None:
        changes["points"] = args.points
    if args.penalty is not None:
        changes["penalty"] = args.penalty
    if args.due is not None:
        changes["due"] = parse_due(args.due)
    r = api(args)("POST", f"/api/board/{args.id}/claim", json=changes)
    out(args, r, f"Claimed. {fmt_task(r['task'])}")


def cmd_board_withdraw(args):
    p = api(args)("POST", f"/api/board/{args.id}/withdraw")
    out(args, p, f"Withdrawn: {p['title']}")


# --- give --------------------------------------------------------------------------------------------------

def cmd_give(args):
    body: dict = {"to": args.to, "idem_key": args.idem_key or str(uuid.uuid4())}
    if args.penalty is not None:
        body["penalty"] = args.penalty
    r = api(args)("POST", f"/api/tasks/{args.id}/give", json=body)
    text = (f"Up for grabs: {fmt_post(r['post'])}" if "post" in r
            else f"Offered to {r['task']['given']['to']}: {r['offer']['title']}")
    out(args, r, text + ". It stays on your list until it's taken.")


# --- focus ---------------------------------------------------------------------------------------------------

def cmd_focus_ls(args):
    r = api(args)("GET", "/api/focus")
    lines = [f"group {g['id']:<4} {', '.join(p['name'] for p in g['people'])}: {g['leftMin']} min left"
             + (" (you're in it)" if g["joined"] else "") for g in r["groups"]]
    out(args, r, "\n".join(lines) or "Nobody you know is focusing right now. Start with `bounty start ID --together`.")


def cmd_focus_join(args):
    r = api(args)("POST", f"/api/focus/{args.group}/join", json={"taskId": args.task})
    names = ", ".join(p["name"] for p in r.get("with") or [])
    out(args, r, f"Joined{' ' + names if names else ''}: {r['plannedMin']} min on #{r['taskId']} {r['title'] or ''}.")


# --- postponed -----------------------------------------------------------------------------------------------

def cmd_postponed(args):
    rows = api(args)("GET", "/api/postponed")
    out(args, rows, "\n".join(
        f"#{p['taskId']:<4} {p['title']:<28} postponed {p['count']}x, due {fmt_due(p['due'])}"
        + ("  private: your partner doesn't see it" if p["private"] else "") for p in rows)
        or "Nothing keeps getting postponed.")


def add_together_commands(cmd, actions) -> None:
    act = actions(cmd("share", None, "shared projects: everyone in one keeps their own tasks and points"), "action")
    act("ls", cmd_share_ls, "projects shared with you, or that you share")
    act("show", cmd_share_show, "a shared project: everyone's tasks in it, open posts, offers waiting")\
        .add_argument("project", help="name or id")
    a = act("add", cmd_share_add, "share your project with a member")
    a.add_argument("project", help="name or id")
    a.add_argument("name", help="the member")
    a = act("rm", cmd_share_rm, "stop sharing with a member (owner), or leave (no name)")
    a.add_argument("project", help="name or id")
    a.add_argument("name", nargs="?", help="the member (leave it out to leave the project yourself)")
    act("people", cmd_share_people, "who's in a project").add_argument("project", help="name or id")

    act = actions(cmd("board", None, "the bounty board: tasks anyone allowed may claim, first come first served"), "action")
    a = act("ls", cmd_board_ls, "posts you could claim")
    a.add_argument("--project", help="only this shared project's")
    a.add_argument("--mine", action="store_true", help="what you posted instead")
    a = act("post", cmd_board_post, "post a task (to members who added you, or to a shared project)")
    a.add_argument("title")
    a.add_argument("-p", "--points", type=float, required=True)
    a.add_argument("--penalty", type=float)
    a.add_argument("--due")
    a.add_argument("--notes")
    a.add_argument("--project", help="a shared project: only its members see it")
    a.add_argument("--slots", type=int, help="how many claims in all (default 1; 0: no limit)")
    a.add_argument("--per-person", type=int, help="how many times one member may claim it (default 1; 0: no limit)")
    a.add_argument("--idem-key", help="makes a retried post count once")
    a = act("claim", cmd_board_claim, "claim a post: it becomes your task")
    a.add_argument("id", type=int)
    a.add_argument("-p", "--points", type=float, help="change the points")
    a.add_argument("--penalty", type=float, help="change the penalty")
    a.add_argument("--due", help="change the due time")
    act("withdraw", cmd_board_withdraw, "take back a post nobody has claimed").add_argument("id", type=int)

    a = cmd("give", cmd_give, "give an open task of yours to a member (an offer) or to anyone (a board post);"
            " it leaves your list once taken")
    a.add_argument("id", type=int, help="your task")
    a.add_argument("to", help='a member\'s name or id, or "anyone"')
    a.add_argument("--penalty", type=float, help="a penalty if they miss it (none unless you say)")
    a.add_argument("--idem-key", help="makes a retried give count once")

    act = actions(cmd("focus", None, "focus together: work alongside people you know, each on your own task"), "action")
    act("ls", cmd_focus_ls, "focus sessions you could join now")
    a = act("join", cmd_focus_join, "join one with one of your own tasks")
    a.add_argument("group", type=int)
    a.add_argument("task", type=int)

    cmd("postponed", cmd_postponed, "your tasks that keep getting postponed: what your partner sees (minus private ones)")
