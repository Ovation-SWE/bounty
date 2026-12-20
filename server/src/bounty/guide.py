"""The in-app guide: a walk-through of Bounty in parts, with each member's progress.

The text lives in `guide.md` next to this module, one part per `## ` heading. A part starts with a comment that names
it, `<!-- id=first-task check=task -->`: `id` is what progress and links (`#guide/<id>`) use, so it never changes when
the title does; `check` (optional) names a test that marks the part done by itself once the member has done the thing
(made a task, paired an app). The `## What's new` part is a dated list, newest first: `- **YYYY-MM-DD: Title.** text`.
Every new feature adds a line there and a step in the part where a member meets it (CLAUDE.md).

Progress is the member's own, kept in user_settings: `guideDone` (part ids ticked by hand), `guideSeen` (the newest
What's new date they have seen) and `guideHidden` (the "take the tour" card on Today was put away). It never touches
tasks or the ledger.
"""

import re
from functools import lru_cache
from pathlib import Path
from typing import Any, Callable

from fastapi import APIRouter, Body, Depends, HTTPException

from .db import Store

SOURCE = Path(__file__).with_name("guide.md")
WHATS_NEW = "What's new"
_MARK = re.compile(r"^<!--\s*(.*?)\s*-->\s*$")
_NEWS = re.compile(r"^- \*\*(\d{4}-\d{2}-\d{2}): (.+?)\*\*\s*(.*)$")

# check name -> SQL that finds one row once the member has done it (`?` is the member's id)
CHECKS: dict[str, str] = {
    "task": "SELECT 1 FROM tasks WHERE user_id = ? LIMIT 1",
    "finished": "SELECT 1 FROM entries WHERE user_id = ? AND kind = 'earn' LIMIT 1",
    "capture": "SELECT 1 FROM inbox WHERE user_id = ? LIMIT 1",
    "project": "SELECT 1 FROM projects WHERE user_id = ? LIMIT 1",
    "reminder": "SELECT 1 FROM reminders WHERE user_id = ? LIMIT 1",
    "work": "SELECT 1 FROM work_sessions WHERE user_id = ? LIMIT 1",
    "filter": "SELECT 1 FROM filters WHERE user_id = ? LIMIT 1",
    "app": "SELECT 1 FROM apps WHERE user_id = ? LIMIT 1",
    "partner": "SELECT 1 FROM partners WHERE user_id = ? AND accepted IS NOT NULL LIMIT 1",
    "contact": "SELECT 1 FROM contacts WHERE user_id = ? LIMIT 1",
    "give": "SELECT 1 FROM offers WHERE from_user_id = ? UNION ALL SELECT 1 FROM posts WHERE user_id = ? LIMIT 1",
    "shared": "SELECT 1 FROM project_members WHERE user_id = ? OR added_by = ? LIMIT 1",
    "notify": "SELECT 1 FROM push_subs WHERE user_id = ? UNION ALL SELECT 1 FROM user_settings"
              " WHERE user_id = ? AND key = 'ntfyTopic' LIMIT 1",
}


@lru_cache(maxsize=4)
def _parse(text: str) -> dict:
    title, intro, parts, news = "", [], [], []
    cur: dict | None = None
    for line in text.splitlines():
        if line.startswith("# ") and not title:
            title = line[2:].strip()
        elif line.startswith("## "):
            cur = {"title": line[3:].strip(), "id": None, "check": None, "lines": []}
            parts.append(cur)
        elif cur is None:
            intro.append(line)
        elif not cur["lines"] and cur["id"] is None and (m := _MARK.match(line)):
            fields = dict(kv.split("=", 1) for kv in m.group(1).split() if "=" in kv)
            cur["id"], cur["check"] = fields.get("id"), fields.get("check")
        else:
            cur["lines"].append(line)
    out = []
    for p in parts:
        body = "\n".join(p["lines"]).strip()
        if p["title"] == WHATS_NEW:
            for line in p["lines"]:
                if m := _NEWS.match(line):
                    news.append({"date": m.group(1), "title": m.group(2).rstrip("."), "body": m.group(3)})
            continue
        if not p["id"]:
            raise ValueError(f"guide.md: the part {p['title']!r} has no <!-- id=... --> line")
        if p["check"] and p["check"] not in CHECKS:
            raise ValueError(f"guide.md: unknown check {p['check']!r} in {p['title']!r}")
        out.append({"id": p["id"], "title": p["title"], "check": p["check"], "body": body})
    ids = [p["id"] for p in out]
    if len(set(ids)) != len(ids):
        raise ValueError("guide.md: two parts share an id")
    news.sort(key=lambda n: n["date"], reverse=True)
    return {"title": title, "intro": "\n".join(intro).strip(), "parts": out, "whatsNew": news}


def content() -> dict:
    """The parsed guide (read from disk each time it changes, so an edit shows without a restart)."""
    return _parse(SOURCE.read_text(encoding="utf-8"))


def _setting(store: Store, uid: int, key: str, default):
    v = store.user_setting(uid, key, default)
    return default if v is None else v


def unseen(store: Store, uid: int) -> int:
    """What's new lines newer than the member last saw. 0 until they first open the guide (then the tour is new)."""
    seen = store.user_setting(uid, "guideSeen")
    if not seen:
        return 0
    return sum(1 for n in content()["whatsNew"] if n["date"] > seen)


def checked(store: Store, uid: int, name: str) -> bool:
    sql = CHECKS[name]
    return store.one(sql, *([uid] * sql.count("?"))) is not None


def view(store: Store, uid: int) -> dict:
    g = content()
    ticked = set(_setting(store, uid, "guideDone", []))
    parts = []
    for i, p in enumerate(g["parts"], 1):
        auto = bool(p["check"]) and checked(store, uid, p["check"])
        parts.append({**p, "n": i, "done": p["id"] in ticked or auto, "auto": auto})
    seen = store.user_setting(uid, "guideSeen")
    news = [{**n, "new": bool(seen) and n["date"] > seen} for n in g["whatsNew"]]
    done = sum(p["done"] for p in parts)
    return {
        "title": g["title"], "intro": g["intro"], "parts": parts, "whatsNew": news,
        "done": done, "total": len(parts), "unseen": sum(n["new"] for n in news),
        "started": bool(ticked) or bool(seen), "hidden": bool(_setting(store, uid, "guideHidden", False)),
        "next": next((p["id"] for p in parts if not p["done"]), None),
    }


def card(store: Store, uid: int) -> dict | None:
    """The tour card on Today: {done, total, next, started} until the member finishes the guide or puts it away."""
    if _setting(store, uid, "guideHidden", False):
        return None
    v = view(store, uid)
    if not v["next"]:
        return None
    return {"done": v["done"], "total": v["total"], "next": v["next"], "started": v["started"]}


def progress(store: Store, uid: int, part: str | None = None, done: bool | None = None, seen: bool = False,
             hidden: bool | None = None, reset: bool = False) -> dict:
    ids = [p["id"] for p in content()["parts"]]
    if reset:
        for k in ("guideDone", "guideSeen", "guideHidden"):
            store.set_user_setting(uid, k, None)
    if part is not None:
        if part not in ids:
            raise KeyError(part)
        ticked = [i for i in _setting(store, uid, "guideDone", []) if i in ids and i != part]
        if done is not False:
            ticked.append(part)
        store.set_user_setting(uid, "guideDone", ticked or None)
    if seen:
        news = content()["whatsNew"]
        store.set_user_setting(uid, "guideSeen", news[0]["date"] if news else "0000-00-00")
    if hidden is not None:
        store.set_user_setting(uid, "guideHidden", True if hidden else None)
    return view(store, uid)


def router(store: Store, current_user: Callable) -> APIRouter:
    r = APIRouter()

    @r.get("/api/guide")
    def get_guide(user: dict = Depends(current_user)):
        """The guide's parts (markdown), What's new, and your progress: which parts are done (`auto`: Bounty saw you do
        it), how many What's new lines you haven't seen, and the next part to read."""
        return view(store, user["id"])

    @r.post("/api/guide/progress")
    def guide_progress(user: dict = Depends(current_user), part: str | None = Body(None), done: bool | None = Body(None),
                       seen: bool = Body(False), hidden: bool | None = Body(None), reset: bool = Body(False)) -> Any:
        """Tick a part (`part`, `done`: false unticks it), mark What's new as seen, put the Today card away
        (`hidden`), or start over (`reset`). Only your own progress."""
        try:
            return progress(store, user["id"], part, done, seen, hidden, reset)
        except KeyError:
            raise HTTPException(404, f"No part {part!r} in the guide.") from None

    return r
