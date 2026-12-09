"""Who may use the data features (export, import, templates, calendar feeds, backups).

Every check for these features goes through here, so per-member scoping is one edit:
    data_user(user)   the person whose tasks, templates and feeds these are: any member, for their own data.
    admin(user)       server-wide chores, such as backups: the admin.
    owner_id(user)    the user_id written to new rows and used to scope reads.
"""

from .tasks import TaskError

ADMIN_ROLES = ("admin",)
DATA_ROLES = ("admin", "member")


def data_user(user: dict) -> dict:
    if user["role"] not in DATA_ROLES:
        raise TaskError("Log in as a member to do that.", 403)
    return user


def admin(user: dict) -> dict:
    if user["role"] not in ADMIN_ROLES:
        raise TaskError("Only the admin can do that.", 403)
    return user


def server_zone(store):
    """The zone for server-wide dates (backup file names): the first admin's timezone, else UTC."""
    from . import recur
    r = store.one("SELECT id FROM users WHERE role = 'admin' ORDER BY id LIMIT 1")
    return recur.zone(store.user_setting(r["id"], "timezone") if r else None)


def zone_of(store, user_id):
    from . import recur
    return recur.zone(store.user_setting(user_id, "timezone"))


def owner_id(user: dict) -> int:
    return user["id"]
