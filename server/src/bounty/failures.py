"""Failures: what a member's accountability partner hears about.

A failure is an open task with a due time that passed it: recorded once, by the scheduler, at the moment the task
is marked overdue for good (after the rescue window, when its penalty, if any, is charged). Rows are append-only
(triggers refuse UPDATE and DELETE); they keep the title, the due time, the penalty and who gave the task, so they
outlive later edits and deletes.

Private: a task labelled `private` (any case) when it fails is recorded as private. Private failures are the member's
own: the partner never sees them or hears about them. Labelling a task private afterwards doesn't hide a failure
already recorded, so the feed can't be cleaned up after the fact.

The partner's feed: every non-private failure of each member who chose them, failures on tasks the partner gave
(`givenBy` is the partner) first, then newest first. `outcome` says what became of the task since: still open, done
late, or gone. `seen` keeps the partner's badge: failures newer than the last one they saw count as new.

Postponements: moving a due time later is free (edits apply at once), so the partner also sees the open tasks that keep
moving: postponed SHOW_AT times or more in the last WINDOW_DAYS days (from the activity log's `postponed` rows), and
gets one notification when a task reaches SIGNAL_AT. Private tasks are left out, judged when the partner looks.
"""

from collections.abc import Callable
from datetime import timedelta

from fastapi import APIRouter, Depends

from . import activity, members, notify
from .db import Store, iso, now, points

PRIVATE = "private"
WINDOW_DAYS = 14
SHOW_AT = 2
SIGNAL_AT = 3


def is_private(store: Store, task_id: int) -> bool:
    return bool(store.one("SELECT 1 FROM task_labels tl JOIN labels l ON l.id = tl.label_id"
                          " WHERE tl.task_id = ? AND lower(l.name) = ?", task_id, PRIVATE))


def record(store: Store, r) -> int | None:
    """Record task row `r` as failed (once per task). Returns the new failure's id, or None if it was already there.
    Call inside the scheduler's transaction; `notify_partner` sends the notice afterwards."""
    given = r["created_by"] if r["created_by"] not in (None, r["user_id"]) else None
    given_name = members.name_of(store, given) if given else (r["offered_by"] or "")
    cur = store.run("INSERT OR IGNORE INTO failures (user_id, task_id, title, due, penalty, given_by, given_name,"
                    " private, at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    r["user_id"], r["id"], r["title"], r["due"], r["penalty"], given, given_name,
                    int(is_private(store, r["id"])), iso())
    return cur.lastrowid if cur.rowcount else None


def notify_partner(store: Store, failure_id: int | None) -> None:
    if failure_id is None:
        return
    f = store.one("SELECT * FROM failures WHERE id = ?", failure_id)
    partner = members.partner_of(store, f["user_id"])
    if f["private"] or partner is None:
        return
    who = members.name_of(store, f["user_id"])
    yours = " (a task you gave them)" if f["given_by"] == partner else ""
    cost = f", -{points(f['penalty']):g} points" if f["penalty"] else ""
    notify.send(store, partner, f"{who} missed: {f['title']}", f"It went past its due time{cost}{yours}.", "/#partner")


_OUTCOME = """CASE WHEN t.id IS NULL OR t.status = 'archived' THEN 'gone'
                   WHEN t.status IN ('done', 'approved') THEN 'doneLate'
                   WHEN t.status = 'rejected' THEN 'gone'
                   ELSE 'open' END"""


def to_dict(r) -> dict:
    return {"id": r["id"], "userId": r["user_id"], "member": r["member"], "taskId": r["task_id"], "title": r["title"],
            "due": r["due"], "penalty": points(r["penalty"]), "givenBy": r["given_by"], "givenName": r["given_name"],
            "private": bool(r["private"]), "at": r["at"], "outcome": r["outcome"]}


_SELECT = (f"SELECT f.*, u.name AS member, {_OUTCOME} AS outcome FROM failures f JOIN users u ON u.id = f.user_id"
           " LEFT JOIN tasks t ON t.id = f.task_id")


def own(store: Store, user: dict, limit: int = 200) -> list[dict]:
    """Your own failures, newest first, private ones included (marked): what your partner sees, and what they don't."""
    return [to_dict(r) for r in store.all(_SELECT + " WHERE f.user_id = ? ORDER BY f.id DESC LIMIT ?",
                                          user["id"], max(1, min(limit, 1000)))]


def feed(store: Store, partner: dict, limit: int = 200) -> dict:
    """{members: [{id, name, failures}], new, seen}: the non-private failures of everyone who chose you as their
    partner. Within each member, the tasks you gave them first, then newest first."""
    seen = store.user_setting(partner["id"], "partnerSeen", 0) or 0
    out, new = [], 0
    for m in members.partnered(store, partner["id"]):
        rows = store.all(_SELECT + " WHERE f.user_id = ? AND f.private = 0"
                         " ORDER BY (f.given_by IS ?) DESC, f.id DESC LIMIT ?",
                         m["id"], partner["id"], max(1, min(limit, 1000)))
        fs = [to_dict(r) for r in rows]
        new += sum(1 for f in fs if f["id"] > seen)
        out.append({**m, "failures": fs, "postponed": postponed(store, m["id"], partner["id"])})
    return {"members": out, "new": new, "seen": seen}


def new_count(store: Store, partner_id: int) -> int:
    seen = store.user_setting(partner_id, "partnerSeen", 0) or 0
    return store.one("SELECT COUNT(*) AS n FROM failures f JOIN partners p ON p.user_id = f.user_id"
                     " WHERE p.partner_id = ? AND p.accepted IS NOT NULL AND f.private = 0 AND f.id > ?", partner_id, seen)["n"]


def mark_seen(store: Store, partner: dict) -> dict:
    top = store.one("SELECT COALESCE(MAX(f.id), 0) AS n FROM failures f JOIN partners p ON p.user_id = f.user_id"
                    " WHERE p.partner_id = ? AND p.accepted IS NOT NULL AND f.private = 0", partner["id"])["n"]
    store.set_user_setting(partner["id"], "partnerSeen", top)
    return {"seen": top, "new": 0}


# --- postponements ------------------------------------------------------------------------------------------

def postponed(store: Store, user_id: int, partner_id: int | None = None, include_private: bool = False) -> list[dict]:
    """Open tasks of `user_id` postponed SHOW_AT+ times in the last WINDOW_DAYS days, the ones `partner_id` gave
    first, then the most postponed."""
    since = iso(now() - timedelta(days=WINDOW_DAYS))
    rows = store.all(
        "SELECT t.id, t.title, t.due, t.created_by, t.offered_by, COUNT(*) AS n, MAX(a.at) AS last"
        " FROM activity a JOIN tasks t ON t.id = a.task_id WHERE a.user_id = ? AND a.kind = 'postponed' AND a.at >= ?"
        f" AND {activity.NOT_UNDONE}"
        " AND t.status = 'open' GROUP BY t.id HAVING n >= ?"
        " ORDER BY (t.created_by IS ? AND t.created_by IS NOT NULL) DESC, n DESC, last DESC",
        user_id, since, SHOW_AT, partner_id)
    out = []
    for r in rows:
        private = is_private(store, r["id"])
        if private and not include_private:
            continue
        given = r["created_by"] if r["created_by"] not in (None, user_id) else None
        out.append({"taskId": r["id"], "title": r["title"], "due": r["due"], "count": r["n"], "last": r["last"],
                    "givenBy": given, "givenName": members.name_of(store, given) if given else (r["offered_by"] or ""),
                    "private": private})
    return out


def signal_postponed(store: Store, task_id: int) -> None:
    """After a task's due time moved later: tell the member's partner once, when it reaches SIGNAL_AT postponements."""
    r = store.one("SELECT * FROM tasks WHERE id = ?", task_id)
    partner = members.partner_of(store, r["user_id"]) if r else None
    if partner is None or is_private(store, task_id):
        return
    n = store.one(f"SELECT COUNT(*) AS n FROM activity a WHERE a.task_id = ? AND a.kind = 'postponed' AND a.at >= ?"
                  f" AND {activity.NOT_UNDONE}",
                  task_id, iso(now() - timedelta(days=WINDOW_DAYS)))["n"]
    if n != SIGNAL_AT:
        return
    who = members.name_of(store, r["user_id"])
    yours = " It's a task you gave them." if r["created_by"] == partner else ""
    notify.send(store, partner, f"{who} postponed {r['title']} {n} times",
                f"In the last {WINDOW_DAYS} days. A word from you might help.{yours}", "/#partner")


def export(store: Store, user_id: int) -> list[dict]:
    return [to_dict(r) for r in store.all(_SELECT + " WHERE f.user_id = ? ORDER BY f.id", user_id)]


# --- routes ------------------------------------------------------------------------------------------------

def router(store: Store, current_user: Callable) -> APIRouter:
    rt = APIRouter()

    @rt.get("/api/failures")
    def get_own(limit: int = 200, user: dict = Depends(current_user)):
        """Your missed tasks, newest first; `private` ones are never shown to your partner."""
        return own(store, user, limit)

    @rt.get("/api/postponed")
    def get_postponed(user: dict = Depends(current_user)):
        """Your open tasks postponed again and again lately: what your partner sees (`private` ones they don't)."""
        return postponed(store, user["id"], include_private=True)

    @rt.get("/api/partner/failures")
    def get_feed(limit: int = 200, user: dict = Depends(current_user)):
        """As someone's partner: their missed tasks (not private ones), the tasks you gave them first."""
        return feed(store, user, limit)

    @rt.post("/api/partner/failures/seen")
    def post_seen(user: dict = Depends(current_user)):
        """Clear the "new" count on the partner feed."""
        return mark_seen(store, user)

    return rt
