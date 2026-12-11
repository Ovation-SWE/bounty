"""One cheap call for everything the app's chrome shows: the wallet, the counts on the tabs and badges,
and a revision to poll. Counting is done in SQL; no list is loaded to be counted.

The wallet and the list counts are about one member: yourself, or (with `member`) someone you review.
"Needs you" is always about the person asking, across everyone they review:
    offers to accept or decline and captures to file (their own), plus
    finished tasks to review, change requests to decide and "I'm stuck" signals (of the members they review)
"""

import secrets
from datetime import UTC, datetime, time, timedelta

from . import allowance, apps, comeback, goals, ledger, tasks, work
from .db import Store, iso, now as utcnow

BOOT = secrets.token_hex(4)  # with Store.revision, tells a client the server restarted


def day_bounds(store: Store, user_id: int, when: datetime | None = None) -> tuple[str, str]:
    """Start of today and of tomorrow, in the member's timezone, as stored-format UTC strings."""
    tz = tasks.zone(store, user_id) or UTC  # as quick.py reads "today" without a timezone
    t = (when or utcnow()).astimezone(tz)
    start = datetime.combine(t.date(), time(0), tzinfo=t.tzinfo)
    return iso(start), iso(start + timedelta(days=1))


def revision(store: Store) -> str:
    return f"{BOOT}.{store.revision}"


def summary(store: Store, user: dict, when: datetime | None = None, member: int | None = None) -> dict:
    """`member` must already be one the user may see (members.target)."""
    uid = member if member is not None else user["id"]
    now = iso(when or utcnow())
    today, tomorrow = day_bounds(store, uid, when)
    week = iso(datetime.fromisoformat(tomorrow) + timedelta(days=6))
    t = store.one(
        "SELECT"
        " COUNT(*) FILTER (WHERE status = 'open') AS open,"
        " COUNT(*) FILTER (WHERE status = 'open' AND due < ?) AS overdue,"
        " COUNT(*) FILTER (WHERE status = 'open' AND due >= ? AND due < ?) AS today,"
        " COUNT(*) FILTER (WHERE status = 'open' AND due >= ? AND due < ?) AS upcoming,"
        " COUNT(*) FILTER (WHERE status = 'open' AND due IS NULL) AS undated,"
        " COUNT(*) FILTER (WHERE status = 'done') AS review,"
        " COUNT(*) FILTER (WHERE status IN ('approved', 'done') AND done_at >= ?) AS done_today"
        " FROM tasks WHERE user_id = ? AND status IN ('open', 'done', 'approved')",
        now, now, tomorrow, tomorrow, week, today, uid)
    me = user["id"]
    inbox = store.one("SELECT COUNT(*) AS n FROM inbox WHERE user_id = ? AND status = 'open'", uid)["n"]
    offers = store.one("SELECT COUNT(*) AS n FROM offers WHERE user_id = ? AND status = 'pending'", uid)["n"]
    sent = store.one("SELECT COUNT(*) AS n FROM offers WHERE from_user_id = ? AND status = 'pending'", me)["n"]
    changes = store.one("SELECT COUNT(*) AS n FROM changes WHERE user_id = ? AND status = 'pending'", uid)["n"]
    to_review = store.one("SELECT COUNT(*) AS n FROM tasks t JOIN reviewers v ON v.user_id = t.user_id"
                          " WHERE v.reviewer_id = ? AND t.status = 'done'", me)["n"]
    to_decide = store.one("SELECT COUNT(*) AS n FROM changes c JOIN reviewers v ON v.user_id = c.user_id"
                          " WHERE v.reviewer_id = ? AND c.status = 'pending'", me)["n"]
    stuck = store.one("SELECT COUNT(*) AS n FROM stuck s JOIN reviewers v ON v.user_id = s.user_id"
                      " WHERE v.reviewer_id = ? AND s.resolved_at IS NULL", me)["n"]
    pairs = store.one("SELECT COUNT(*) AS n FROM pairs WHERE status = 'pending' AND created > ?",
                      iso((when or utcnow()) - timedelta(seconds=apps.PAIR_TTL)))["n"]
    if uid == me:
        mine = (offers, inbox)
    else:
        mine = (store.one("SELECT COUNT(*) AS n FROM offers WHERE user_id = ? AND status = 'pending'", me)["n"],
                store.one("SELECT COUNT(*) AS n FROM inbox WHERE user_id = ? AND status = 'open'", me)["n"])
    needs_you = sum(mine) + to_review + to_decide + stuck
    return {
        "rev": revision(store),
        "wallet": ledger.wallet(store, uid),
        "member": uid,
        "counts": {
            "open": t["open"], "overdue": t["overdue"], "today": t["today"], "upcoming": t["upcoming"],
            "undated": t["undated"], "doneToday": t["done_today"], "review": t["review"],
            "inbox": inbox, "offers": offers, "offersSent": sent, "changes": changes, "pairs": pairs,
            "toReview": to_review, "toDecide": to_decide, "stuck": stuck, "needsYou": needs_you,
        },
        "day": {"start": today, "end": tomorrow},
        "goal": goals.today(store, uid, when),  # {daily, doneToday, weekly, doneWeek, dayOff}
        "weekFocus": comeback.focus(store, uid, when),  # this week's picks (up to three task ids), or null
        "work": work.current(store, uid),  # the running work session, or null
        "allowance": allowance.summary(store, uid),  # {remainingMin, load, band} with the allowance on, else null
    }
