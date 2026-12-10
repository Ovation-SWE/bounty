"""`bounty comment`, `bounty attach` and `bounty activity`: what hangs off a task, from the command line.

Registered by cli.parser() with one call (`add_commands`). Same conventions as cli.py: --json prints one
document, and a reviewer's --member reads a member's activity.
"""

import mimetypes
from pathlib import Path

import httpx

from .cli import CliError, api, fmt_due, fmt_size, out


def _text(words: list[str]) -> str:
    text = " ".join(words).strip()
    if text == "-":
        import sys
        text = sys.stdin.read().strip()
    if not text:
        raise CliError("Say something: the comment's text, or - to read it from stdin.")
    return text


# --- comments --------------------------------------------------------------------------------------

def fmt_comment(c: dict) -> str:
    head = f"#{c['id']:<4} {c['author'] or 'someone'}, {fmt_due(c['created'])}" + (" (edited)" if c["edited"] else "")
    files = "".join(f"\n      [file #{a['id']}] {a['name']}" for a in c.get("attachments") or [])
    return head + "\n      " + c["body"].replace("\n", "\n      ") + files


def cmd_comment_add(args):
    c = api(args)("POST", f"/api/tasks/{args.task}/comments", json={"body": _text(args.text)})
    out(args, c, f"Added comment #{c['id']} to task #{c['taskId']}.")


def cmd_comment_list(args):
    cs = api(args)("GET", f"/api/tasks/{args.task}/comments")
    out(args, cs, "\n".join(fmt_comment(c) for c in cs) or "No comments.")


def cmd_comment_edit(args):
    c = api(args)("PATCH", f"/api/comments/{args.id}", json={"body": _text(args.text)})
    out(args, c, f"Edited comment #{c['id']}.")


def cmd_comment_rm(args):
    r = api(args)("DELETE", f"/api/comments/{args.id}")
    out(args, r, f"Deleted comment #{args.id}.")


# --- attachments -----------------------------------------------------------------------------------

def fmt_attachment(a: dict) -> str:
    on = f"  (on comment #{a['commentId']})" if a["commentId"] else ""
    return f"#{a['id']:<4} {a['name']}  {fmt_size(a['size'])}  {a['mime']}  by {a['author'] or 'someone'}{on}"


def _chunks(path: Path, size: int = 64 * 1024):
    with path.open("rb") as f:
        while chunk := f.read(size):
            yield chunk


def cmd_attach_add(args):
    path = Path(args.file)
    if not path.is_file():
        raise CliError(f"No file at {args.file}.")
    name = args.name or path.name
    mime = mimetypes.guess_type(name)[0] or "application/octet-stream"
    params = {"name": name, **({"comment": args.comment} if args.comment else {})}
    a = api(args)("POST", f"/api/tasks/{args.task}/attachments", params=params, content=_chunks(path),
                  headers={"Content-Type": mime, "Content-Length": str(path.stat().st_size)})
    out(args, a, f"Attached {fmt_attachment(a)}")


def cmd_attach_list(args):
    xs = api(args)("GET", f"/api/tasks/{args.task}/attachments")
    out(args, xs, "\n".join(fmt_attachment(a) for a in xs) or "No attachments.")


def cmd_attach_get(args):
    a = api(args)
    info = a("GET", f"/api/attachments/{args.id}/info")
    dest = Path(args.output) if args.output else Path(Path(info["name"]).name or f"attachment-{args.id}")
    if dest.exists() and not args.force and str(dest) != "-":
        raise CliError(f"{dest} already exists. Use -o PATH, or --force to overwrite it.")
    try:
        with a.http.stream("GET", f"/api/attachments/{args.id}") as r:
            if r.status_code >= 400:
                r.read()
                raise CliError(r.json().get("detail", r.text) if r.headers.get("content-type", "").startswith(
                    "application/json") else r.text, 4 if r.status_code in (401, 403) else 2, r.status_code)
            n = 0
            with dest.open("wb") as f:
                for chunk in r.iter_bytes():
                    f.write(chunk)
                    n += len(chunk)
    except httpx.HTTPError as e:
        raise CliError(f"Couldn't reach Bounty at {a.url}: {e}.", 3) from e
    out(args, {**info, "file": str(dest.resolve()), "bytes": n}, f"Saved {info['name']} to {dest} ({fmt_size(n)}).")


def cmd_attach_rm(args):
    r = api(args)("DELETE", f"/api/attachments/{args.id}")
    out(args, r, f"Removed attachment #{args.id}.")


def cmd_attach_limit(args):
    a = api(args)
    r = a("PATCH", "/api/attachments/limits", json={"maxMB": args.mb}) if args.mb is not None \
        else a("GET", "/api/attachments/limits")
    out(args, r, f"Uploads can be up to {r['maxMB']} MB.")


# --- activity --------------------------------------------------------------------------------------

def fmt_activity(e: dict) -> str:
    d = e["data"]
    what = {
        "created": "added", "updated": "changed " + ", ".join(d.get("fields", [])), "completed": "checked off",
        "reopened": "undid the check-off of", "approved": "approved", "rejected": "rejected",
        "deleted": "archived" if d.get("archived") else "deleted", "commented": "commented on",
        "attached": f"attached {d.get('name', 'a file')} to", "change_requested": "asked to change",
    }.get(e["kind"], e["kind"])
    task = f"#{e['taskId']} {d.get('title', '')}".strip() if e["taskId"] else ""
    return f"{fmt_due(e['at'])}  {e['actor'] or 'Bounty'} {what} {task}".rstrip()


def cmd_activity(args):
    params = {"limit": args.limit, **({"task": args.task} if args.task else {}),
              **({"before": args.before} if args.before else {})}
    es = api(args)("GET", "/api/activity", params=params)
    out(args, es, "\n".join(fmt_activity(e) for e in es) or "No activity yet.")


# --- parser ----------------------------------------------------------------------------------------

def add_commands(cmd, actions) -> None:
    act = actions(cmd("comment", None, "comments on a task (yours, or a member's you review)"), "action")
    a = act("add", cmd_comment_add, "comment on a task")
    a.add_argument("task", type=int)
    a.add_argument("text", nargs="+", help="the comment (- reads it from stdin)")
    for n in ("list", "ls"):
        act(n, cmd_comment_list, "a task's comments, oldest first").add_argument("task", type=int)
    a = act("edit", cmd_comment_edit, "change a comment you wrote")
    a.add_argument("id", type=int)
    a.add_argument("text", nargs="+")
    act("rm", cmd_comment_rm, "delete a comment you wrote (and its files)").add_argument("id", type=int)

    act = actions(cmd("attach", None, "files attached to a task"), "action")
    a = act("add", cmd_attach_add, "attach a file to a task")
    a.add_argument("task", type=int)
    a.add_argument("file")
    a.add_argument("--name", help="the name to show (default: the file's)")
    a.add_argument("--comment", type=int, help="attach it to this comment on the task")
    for n in ("list", "ls"):
        act(n, cmd_attach_list, "a task's attachments").add_argument("task", type=int)
    a = act("get", cmd_attach_get, "download an attachment")
    a.add_argument("id", type=int)
    a.add_argument("-o", "--output", help="where to save it (default: its name, here)")
    a.add_argument("--force", action="store_true", help="overwrite an existing file")
    act("rm", cmd_attach_rm, "remove an attachment you added").add_argument("id", type=int)
    act("limit", cmd_attach_limit, "show the upload limit, or (admin) set it in MB")\
        .add_argument("mb", type=int, nargs="?")

    c = cmd("activity", cmd_activity, "what happened to your tasks, newest first (--member: a member you review)")
    c.add_argument("--task", type=int, help="only this task")
    c.add_argument("--limit", type=int, default=30)
    c.add_argument("--before", type=int, help="older than this entry id (to page)")
