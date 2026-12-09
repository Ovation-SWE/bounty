"""Who may use the data features (export, import, templates, calendar feeds, backups).

Every check for these features goes through here, so per-member scoping is one edit:
    data_user(user)   the person whose tasks, templates and feeds these are. Today the owner.
    admin(user)       server-wide chores, such as backups. Today the owner.
    owner_id(user)    the user_id written to new rows and used to scope reads.
"""

from .tasks import TaskError

ADMIN_ROLES = ("owner", "admin")
DATA_ROLES = ("owner", "admin")


def data_user(user: dict) -> dict:
    if user["role"] not in DATA_ROLES:
        raise TaskError("Only the owner can do that.", 403)
    return user


def admin(user: dict) -> dict:
    if user["role"] not in ADMIN_ROLES:
        raise TaskError("Only the owner can do that.", 403)
    return user


def owner_id(user: dict) -> int:
    return user["id"]
