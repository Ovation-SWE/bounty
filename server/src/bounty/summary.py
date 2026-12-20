"""One cheap call for everything the app's chrome shows: the wallet, the counts on the tabs and badges,
and a revision to poll. Counting is done in SQL; no list is loaded to be counted.

The wallet and the counts are the asking member's own. "Needs you" is what waits on them: offers to accept or decline,
captures to file, and, as someone's accountability partner, their missed tasks you haven't seen yet (`partnerNew`).
`board` (posts you could claim) and `focus` (focus-together groups you could join) are counted but don't need you.
"""

import secrets
from datetime import UTC, datetime, time, timedelta

from . import allowance, apps, board, comeback, failures, goals, guide, ledger, tasks, work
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
        " COUNT(*) FILTER (WHERE status IN ('approved', 'done') AND done_at >= ?) AS done_today"
        " FROM tasks WHERE user_id = ? AND status IN ('open', 'done', 'approved')",
        now, now, tomorrow, tomorrow, week, today, uid)
    me = user["id"]
    inbox = store.one("SELECT COUNT(*) AS n FROM inbox WHERE user_id = ? AND status = 'open'", uid)["n"]
    offers = store.one("SELECT COUNT(*) AS n FROM offers WHERE user_id = ? AND status = 'pending'", uid)["n"]
    sent = store.one("SELECT COUNT(*) AS n FROM offers WHERE from_user_id = ? AND status = 'pending'", me)["n"]
    stuck = store.one("SELECT COUNT(*) AS n FROM stuck WHERE user_id = ? AND resolved_at IS NULL", uid)["n"]
    partner_new = failures.new_count(store, me)
    pairs = store.one("SELECT COUNT(*) AS n FROM pairs WHERE status = 'pending' AND created > ?",
                      iso((when or utcnow()) - timedelta(seconds=apps.PAIR_TTL)))["n"]
    asks = store.one("SELECT COUNT(*) AS n FROM partners WHERE partner_id = ? AND accepted IS NULL", me)["n"]
    needs_you = offers + inbox + partner_new + asks
    return {
        "rev": revision(store),
        "wallet": ledger.wallet(store, uid),
        "member": uid,
        "counts": {
            "open": t["open"], "overdue": t["overdue"], "today": t["today"], "upcoming": t["upcoming"],
            "undated": t["undated"], "doneToday": t["done_today"],
            "inbox": inbox, "offers": offers, "offersSent": sent, "pairs": pairs,
            "stuck": stuck, "partnerNew": partner_new, "partnerRequests": asks, "needsYou": needs_you,
            "board": board.open_count(store, me), "focus": sum(1 for g in work.groups(store, user)["groups"] if not g["joined"]),
            "guideNew": guide.unseen(store, me),  # What's new lines in the guide you haven't seen
        },
        "day": {"start": today, "end": tomorrow},
        "goal": goals.today(store, uid, when),  # {daily, doneToday, weekly, doneWeek, dayOff}
        "weekFocus": comeback.focus(store, uid, when),  # this week's picks (up to three task ids), or null
        "work": work.current(store, uid),  # the running work session, or null
        "allowance": allowance.summary(store, uid),  # {remainingMin, load, band} with the allowance on, else null
        "guide": guide.card(store, me),  # the "take the tour" card on Today, or null once finished or put away
    }
