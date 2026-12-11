"""The daily allowance (pressure and recovery, P5). Filled in by P5; P3 needs only `relieve`."""

from datetime import datetime

from .db import Store


def relieve(store: Store, user_id: int, minutes: int, when: datetime | None = None) -> int:
    return 0
