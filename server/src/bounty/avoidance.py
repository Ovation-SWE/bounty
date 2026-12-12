"""Avoidance signals and offers of help (pressure and recovery, P4), and "I'm stuck" (P7).

Dread earns help, not weight. A task the member keeps steering around gets one gentle card ("This one keeps slipping.
Want a hand?") with a few kinds of help, never a list, never red. Read from existing data with SQL only:

    snoozes      3 or more snoozes plus postponements (its due time moved later) in the last 14 days
    dread        dread 4 or 5, and untouched (no edit, session, comment, re-plan) for 7 days
    slipped      a repeating task whose last two rounds both went overdue

Offers: `shrink` (suggest a first step; only when it has none), `split` (Assist proposals; only with AI on and no
sub-tasks yet), `start` (5 minutes), `askForHelp` (tell the reviewer you're stuck; only with a reviewer).
Dismissing a card hides that task's card for 7 days (`avoidanceHidden` in user_settings). A reviewer sees a member's
cards read-only (`member`).

"I'm stuck" (`POST /api/tasks/{id}/stuck {note?}`, the task's member only): the reviewer gets a notification and a
"Needs you" item: "<member> is stuck on <task>. Not late, just stuck." They answer in the task's comments (which
resolves it) or resolve it. Nothing about the task changes, and there is no penalty.
"""

from collections.abc import Callable
from datetime import datetime, timedelta

from fastapi import APIRouter, Body, Depends

from . import activity, members, notify, tasks
from .db import Store, iso, now as utcnow, parse_time
from .tasks import TaskError

SNOOZE_DAYS, SNOOZES = 14, 3
DREAD, UNTOUCHED_DAYS = 4, 7
HIDE_DAYS = 7
TOUCHES = ("updated", "started", "stopped", "replanned", "commented", "postponed", "snoozed", "attached")


def signals(store: Store, user_id: int, when: datetime | None = None) -> dict[int, list[str]]:
    """{task id: [signal, ...]} for the member's open tasks."""
    t = when or utcnow()
    out: dict[int, list[str]] = {}
    for r in store.all("SELECT a.task_id FROM activity a JOIN tasks t ON t.id = a.task_id AND t.status = 'open'"
                       " WHERE a.user_id = ? AND a.kind IN ('snoozed', 'postponed') AND a.at >= ?"
                       " GROUP BY a.task_id HAVING COUNT(*) >= ?", user_id, iso(t - timedelta(days=SNOOZE_DAYS)), SNOOZES):
        out.setdefault(r["task_id"], []).append("snoozes")
    marks = ", ".join("?" * len(TOUCHES))
    since = iso(t - timedelta(days=UNTOUCHED_DAYS))
    for r in store.all(f"SELECT t.id FROM tasks t WHERE t.user_id = ? AND t.status = 'open' AND t.dread >= ?"
                       f" AND t.created < ? AND NOT EXISTS (SELECT 1 FROM activity a WHERE a.task_id = t.id"
                       f" AND a.at >= ? AND a.kind IN ({marks}))", user_id, DREAD, since, since, *TOUCHES):
        out.setdefault(r["id"], []).append("dread")
    for r in store.all("""WITH rounds AS (
            SELECT COALESCE(series, id) AS s, penalized,
                   ROW_NUMBER() OVER (PARTITION BY COALESCE(series, id) ORDER BY due DESC) AS rn
            FROM tasks WHERE user_id = ? AND rrule IS NOT NULL AND due < ? AND status != 'archived'),
        slipped AS (SELECT s FROM rounds WHERE rn <= 2 GROUP BY s HAVING COUNT(*) = 2 AND SUM(penalized) = 2)
        SELECT t.id FROM tasks t JOIN slipped ON slipped.s = COALESCE(t.series, t.id)
        WHERE t.user_id = ? AND t.status = 'open' AND t.spawned = 0""", user_id, iso(t), user_id):
        out.setdefault(r["id"], []).append("slipped")
    return out


def _hidden(store: Store, user_id: int, when: datetime) -> dict[str, str]:
    h = store.user_setting(user_id, "avoidanceHidden", {}) or {}
    return {k: v for k, v in h.items() if parse_time(v) > when}


def cards(store: Store, user: dict, member: int | None = None, when: datetime | None = None) -> list[dict]:
    """[{task, signals, offers}], the strongest first; hidden ones left out."""
    uid = members.target(store, user, member)
    t = when or utcnow()
    sig = signals(store, uid, t)
    hidden = _hidden(store, uid, t)
    ids = [i for i in sig if str(i) not in hidden]
    if not ids:
        return []
    from . import ai
    ai_on = ai._key(store) is not None
    reviewer = members.has_reviewer(store, uid)
    rows = store.all(f"SELECT * FROM tasks WHERE id IN ({', '.join('?' * len(ids))})", *ids)
    out = []
    for r in rows:
        kids = store.one("SELECT 1 FROM tasks WHERE parent_id = ? AND status = 'open'", r["id"])
        offers = (["shrink"] if not r["first_step"] else []) + (["split"] if ai_on and not kids else []) + ["start"] \
            + (["askForHelp"] if reviewer else [])
        out.append({"task": tasks.to_dict(r), "signals": sig[r["id"]], "offers": offers,
                    "message": "This one keeps slipping. Want a hand?"})
    out.sort(key=lambda c: (-len(c["signals"]), -(c["task"]["dread"] or 0), c["task"]["id"]))
    return out


def dismiss(store: Store, user: dict, task_id: int, when: datetime | None = None) -> dict:
    r = tasks.visible(store, user, task_id)
    if r["user_id"] != user["id"]:
        raise TaskError("Only the member hides their own cards.", 403)
    t = when or utcnow()
    h = _hidden(store, user["id"], t)
    h[str(task_id)] = iso(t + timedelta(days=HIDE_DAYS))
    store.set_user_setting(user["id"], "avoidanceHidden", h)
    return {"hiddenUntil": h[str(task_id)]}


# --- I'm stuck -------------------------------------------------------------------------------------------

def stuck_dict(r) -> dict:
    return {"id": r["id"], "taskId": r["task_id"], "title": r["title"], "userId": r["user_id"], "member": r["member"],
            "note": r["note"], "created": r["created"], "resolvedAt": r["resolved_at"]}


_STUCK = ("SELECT s.*, t.title, u.name AS member FROM stuck s JOIN tasks t ON t.id = s.task_id"
          " JOIN users u ON u.id = s.user_id")


def stuck(store: Store, user: dict, task_id: int, note: str = "") -> dict:
    with store.tx():
        r = tasks.visible(store, user, task_id)
        if r["user_id"] != user["id"]:
            raise TaskError("Only the member whose task it is says they're stuck on it.", 403)
        reviewer = members.reviewer_of(store, user["id"])
        if reviewer is None:
            raise TaskError("You have no reviewer to tell.", 409)
        note = " ".join(str(note or "").split())[:500]
        store.run("UPDATE stuck SET resolved_at = ? WHERE task_id = ? AND resolved_at IS NULL", iso(), task_id)
        cur = store.run("INSERT INTO stuck (user_id, task_id, note, created) VALUES (?, ?, ?, ?)",
                        user["id"], task_id, note, iso())
        activity.record(store, user["id"], user["id"], "stuck", task_id, note=note or None)
    notify.send(store, reviewer, f"{user['name']} is stuck on {r['title']}",
                "Not late, just stuck." + (f" “{note}”" if note else "") + " Reply in the task's comments.",
                f"/#task-{task_id}")
    return stuck_dict(store.one(_STUCK + " WHERE s.id = ?", cur.lastrowid))


def list_stuck(store: Store, user: dict, member: int | None = None, open_only: bool = True) -> list[dict]:
    """The stuck signals of the members you review (and your own), or with `member`, that member's."""
    ids = [members.target(store, user, member)] if member is not None else [user["id"], *members.reviewee_ids(store, user["id"])]
    sql = _STUCK + f" WHERE s.user_id IN ({', '.join('?' * len(ids))})" + (" AND s.resolved_at IS NULL" if open_only else "")
    return [stuck_dict(r) for r in store.all(sql + " ORDER BY s.id DESC LIMIT 200", *ids)]


def resolve(store: Store, user: dict, stuck_id: int) -> dict:
    r = store.one("SELECT * FROM stuck WHERE id = ?", stuck_id)
    if not r or not members.can_view(store, user, r["user_id"]):
        raise TaskError(f"No stuck signal #{stuck_id}.", 404)
    store.run("UPDATE stuck SET resolved_at = COALESCE(resolved_at, ?) WHERE id = ?", iso(), stuck_id)
    return stuck_dict(store.one(_STUCK + " WHERE s.id = ?", stuck_id))


def answered(store: Store, task_id: int, author_id: int | None) -> None:
    """A comment on the task by the member's reviewer answers their "I'm stuck" (comments.add)."""
    r = store.one("SELECT user_id FROM tasks WHERE id = ?", task_id)
    if r and author_id is not None and members.reviews(store, author_id, r["user_id"]):
        store.run("UPDATE stuck SET resolved_at = ? WHERE task_id = ? AND resolved_at IS NULL", iso(), task_id)


# --- routes ----------------------------------------------------------------------------------------------

def router(store: Store, current_user: Callable) -> APIRouter:
    rt = APIRouter()

    @rt.get("/api/avoidance")
    def get_cards(member: int | None = None, user: dict = Depends(current_user)):
        """Tasks that keep slipping, with the help on offer (a reviewer reads a member's, read-only)."""
        return cards(store, user, member)

    @rt.post("/api/avoidance/{task_id}/dismiss")
    def post_dismiss(task_id: int, user: dict = Depends(current_user)):
        """Hide this task's card for 7 days."""
        return dismiss(store, user, task_id)

    @rt.post("/api/tasks/{task_id}/stuck")
    def post_stuck(task_id: int, note: str = Body("", embed=True), user: dict = Depends(current_user)):
        """Tell your reviewer you're stuck on this task. Nothing about the task changes."""
        return stuck(store, user, task_id, note)

    @rt.get("/api/stuck")
    def get_stuck(member: int | None = None, all: bool = False, user: dict = Depends(current_user)):
        return list_stuck(store, user, member, not all)

    @rt.post("/api/stuck/{stuck_id}/resolve")
    def post_resolve(stuck_id: int, user: dict = Depends(current_user)):
        return resolve(store, user, stuck_id)

    return rt
