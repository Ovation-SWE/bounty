"""One cheap call for everything the app's chrome shows: the wallet, the counts on the tabs and badges,
and a revision to poll. Counting is done in SQL; no list is loaded to be counted.

"Needs you" is what is waiting on this person:
    owner     offers to accept or decline, and captures to file
    partner   finished tasks to review, and change requests to decide
"""

import secrets
from datetime import UTC, datetime, time, timedelta

from . import apps, ledger, recur
from .db import Store, iso, now as utcnow

BOOT = secrets.token_hex(4)  # with Store.revision, tells a client the server restarted


def day_bounds(store: Store, when: datetime | None = None) -> tuple[str, str]:
    """Start of today and of tomorrow, in the owner's timezone, as stored-format UTC strings."""
    tz = recur.zone(store.setting("timezone")) or UTC  # as quick.py reads "today" without a timezone
    t = (when or utcnow()).astimezone(tz)
    start = datetime.combine(t.date(), time(0), tzinfo=t.tzinfo)
    return iso(start), iso(start + timedelta(days=1))


def revision(store: Store) -> str:
    return f"{BOOT}.{store.revision}"


def summary(store: Store, user: dict, when: datetime | None = None) -> dict:
    now = iso(when or utcnow())
    today, tomorrow = day_bounds(store, when)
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
        " FROM tasks",
        now, now, tomorrow, tomorrow, week, today)
    owner = user["role"] == "owner"
    inbox = store.one("SELECT COUNT(*) AS n FROM inbox WHERE status = 'open'")["n"] if owner else 0
    if owner:
        offers = store.one("SELECT COUNT(*) AS n FROM offers WHERE status = 'pending'")["n"]
    else:
        offers = store.one("SELECT COUNT(*) AS n FROM offers WHERE status = 'pending' AND from_user_id = ?",
                           user["id"])["n"]
    changes = store.one("SELECT COUNT(*) AS n FROM changes WHERE status = 'pending'")["n"]
    pairs = store.one("SELECT COUNT(*) AS n FROM pairs WHERE status = 'pending' AND created > ?",
                      iso((when or utcnow()) - timedelta(seconds=apps.PAIR_TTL)))["n"]
    needs_you = offers + inbox if owner else t["review"] + changes
    return {
        "rev": revision(store),
        "wallet": ledger.wallet(store),
        "counts": {
            "open": t["open"], "overdue": t["overdue"], "today": t["today"], "upcoming": t["upcoming"],
            "undated": t["undated"], "doneToday": t["done_today"], "review": t["review"],
            "inbox": inbox, "offers": offers, "changes": changes, "pairs": pairs, "needsYou": needs_you,
        },
        "day": {"start": today, "end": tomorrow},
    }
