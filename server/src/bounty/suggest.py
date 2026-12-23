"""Suggested points for a new task, from the member's own past tasks with a like title.

A suggestion is only ever shown (a highlighted chip, "like last time"), never applied by itself, and it reads only
the member's own rows (`user_id`). Penalties are never suggested: they cost real balance.

    like("Gym 6pm")  -> the median points of the member's recent tasks titled "gym" (or, failing that, starting
                        with the same two words), or None when there are fewer than two of them.
"""

from __future__ import annotations

import re
from statistics import median

from .db import Store, points

RECENT = 1000   # how far back to look, in the member's tasks
MIN_SEEN = 2    # a single earlier task isn't a habit

_WORD = re.compile(r"[a-z\u00c0-\uffff]+")


def norm(title: str) -> tuple[str, ...]:
    """The words of a title, lower-case, without numbers and punctuation: "Gym (40 min)!" -> ("gym", "min")."""
    return tuple(_WORD.findall(str(title or "").lower()))


def _history(store: Store, user_id: int) -> list[tuple[tuple[str, ...], float]]:
    rows = store.all("SELECT title, points FROM tasks WHERE user_id = ? AND points > 0 ORDER BY id DESC LIMIT ?",
                     user_id, RECENT)
    return [(norm(r["title"]), points(r["points"])) for r in rows]


def _pick(words: tuple[str, ...], history: list[tuple[tuple[str, ...], float]]) -> dict | None:
    if not words:
        return None
    same = [p for w, p in history if w == words]
    basis = "same title"
    if len(same) < MIN_SEEN and len(words) >= 2:
        same = [p for w, p in history if w[:2] == words[:2]]
        basis = "similar titles"
    if len(same) < MIN_SEEN:
        return None
    return {"points": round(float(median(same)), 2), "seen": len(same), "basis": basis}


def like(store: Store, user_id: int, title: str) -> dict | None:
    """{points, seen, basis} for a task titled `title`, or None."""
    return _pick(norm(title), _history(store, user_id))


def like_many(store: Store, user_id: int, titles: list[str]) -> list[dict | None]:
    """like() for several titles with one read of the history (the inbox list)."""
    history = _history(store, user_id) if titles else []
    return [_pick(norm(t), history) for t in titles]
