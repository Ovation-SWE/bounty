"""`bounty guide`: the in-app walk-through (guide.py) in the terminal, with the same progress as the web app.

Registered by cli.parser() with one call (`add_guide_commands`). --json prints one document.
"""

import re

from .cli import CliError, api, out

_COMMENT = re.compile(r"<!--.*?-->\s*", re.S)


def _find(g: dict, ref: str) -> dict:
    for p in g["parts"]:
        if ref == p["id"] or (ref.isdigit() and int(ref) == p["n"]):
            return p
    raise CliError(f"No part {ref!r} in the guide. `bounty guide` lists them.")


def _news(items: list[dict]) -> list[str]:
    return [f"  {n['date']}{' (new)' if n['new'] else ''}  {n['title']}" for n in items]


def cmd_guide_ls(args):
    g = api(args)("GET", "/api/guide")
    lines = [f"{g['title']}: {g['done']} of {g['total']} parts done"]
    lines += [f"  [{'x' if p['done'] else ' '}] {p['n']:>2}. {p['title']}  ({p['id']})" for p in g["parts"]]
    if g["next"]:
        lines.append(f"Next: bounty guide show {g['next']}")
    if g["whatsNew"]:
        lines += ["", "What's new:", *_news(g["whatsNew"][:3])]
    out(args, g, "\n".join(lines))


def cmd_guide_show(args):
    a = api(args)
    g = a("GET", "/api/guide")
    p = _find(g, args.part) if args.part else _find(g, g["next"] or g["parts"][0]["id"])
    body = _COMMENT.sub("", p["body"])
    later = [x for x in g["parts"] if x["n"] > p["n"]]
    tail = f"\n\nNext: bounty guide show {later[0]['id']}" if later else ""
    done = "  [done]" if p["done"] else f"\n\n(bounty guide done {p['id']} when you've read it)"
    out(args, p, f"{p['n']}. {p['title']}{'  [done]' if p['done'] else ''}\n\n{body}"
        + ("" if p["done"] else done) + tail)


def cmd_guide_done(args):
    a = api(args)
    p = _find(a("GET", "/api/guide"), args.part)
    g = a("POST", "/api/guide/progress", json={"part": p["id"], "done": not args.undo})
    out(args, g, f"{'Unticked' if args.undo else 'Done'}: {p['title']} ({g['done']} of {g['total']})")


def cmd_guide_new(args):
    g = api(args)("POST", "/api/guide/progress", json={"seen": True})
    out(args, g["whatsNew"], "\n".join(f"{n['date']}  {n['title']}\n  {n['body']}" for n in g["whatsNew"])
        or "Nothing new yet.")


def cmd_guide_hide(args):
    g = api(args)("POST", "/api/guide/progress", json={"hidden": not args.show})
    out(args, g, "The tour card on Today is " + ("back." if args.show else "put away. The guide stays under Guide."))


def cmd_guide_reset(args):
    g = api(args)("POST", "/api/guide/progress", json={"reset": True})
    out(args, g, "Starting over: no parts ticked by hand.")


def add_guide_commands(cmd, actions) -> None:
    c = cmd("guide", cmd_guide_ls, "the walk-through of Bounty, part by part, with your progress")
    s = c.add_subparsers(dest="action", required=False, metavar="action")

    def act(n, fn, help_):
        a = s.add_parser(n, help=help_, description=help_)
        a.set_defaults(fn=fn)
        return a
    act("ls", cmd_guide_ls, "the parts, which are done, and what's new")
    act("show", cmd_guide_show, "read a part (default: the next one not done)")\
        .add_argument("part", nargs="?", help="its number or id")
    a = act("done", cmd_guide_done, "tick a part off")
    a.add_argument("part", help="its number or id")
    a.add_argument("--undo", action="store_true", help="untick it")
    act("new", cmd_guide_new, "what's new in Bounty (marks it seen)")
    act("hide", cmd_guide_hide, "put away the tour card on Today")\
        .add_argument("--show", action="store_true", help="bring it back")
    act("reset", cmd_guide_reset, "start the guide over")
