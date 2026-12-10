"""Export: everything a person has in Bounty, as one JSON document, or their tasks as CSV.

JSON holds tasks (every status), ledger entries, the inbox, offers, templates, streaks and settings.
Secrets never leave: the ntfy token, the VAPID private key, and anything else that names a token, key,
secret or password. Token hashes (sessions, apps, invites, feeds) are not exported either.

The JSON export is also an import format (`importer.py` reads its tasks and inbox back, never its ledger).
"""

import csv
import io
import json
import re

from . import extras_api, goals, inbox, offers, streaks, tasks, templates
from .db import Store, iso, points
from .version import API_VERSION

FORMAT = "bounty-export"
SCHEMA = 1
SECRET_SETTINGS = {"ntfyToken", "vapidPrivatePem"}
SECRET_NAME = re.compile(r"token|secret|key|pem|password", re.I)
CSV_COLUMNS = ("id", "title", "notes", "points", "penalty", "project", "tags", "due", "repeat", "status",
               "created", "doneAt", "reviewedAt", "series", "offeredBy")
TEXT_COLUMNS = {"title", "notes", "project", "tags", "offeredBy"}


def _tasks(store: Store, user: dict) -> list[dict]:
    return [tasks.to_dict(r) for r in store.all("SELECT * FROM tasks WHERE user_id = ? ORDER BY id", user["id"])]


def _entries(store: Store, user: dict) -> list[dict]:
    return [{"id": r["id"], "kind": r["kind"], "points": points(r["points"]), "taskId": r["task_id"],
             "appId": r["app_id"], "item": r["item"], "note": r["note"], "device": r["device"],
             "idemKey": r["idem_key"], "at": r["at"], "recorded": r["recorded"]}
            for r in store.all("SELECT * FROM entries WHERE user_id = ? ORDER BY id", user["id"])]


def public_settings(store: Store) -> dict:
    return {k: v for k, v in store.settings().items() if k not in SECRET_SETTINGS and not SECRET_NAME.search(k)}


def export_json(store: Store, user: dict) -> dict:
    return {
        "format": FORMAT, "schema": SCHEMA, "api": API_VERSION, "exported": iso(),
        "user": {"id": user["id"], "name": user["name"]},
        "tasks": _tasks(store, user),
        "entries": _entries(store, user),
        "inbox": [inbox.to_dict(r) for r in store.all("SELECT * FROM inbox WHERE user_id = ? ORDER BY id", user["id"])],
        "offers": [offers.to_dict(r) for r in store.all("SELECT * FROM offers WHERE user_id = ? ORDER BY id", user["id"])],
        "templates": templates.list_templates(store, user),
        "streaks": streaks.list_streaks(store, user["id"], include_ended=True),
        "settings": public_settings(store),
        "goals": goals.export(store, user["id"]),  # goals, weekdays off, vacations
        **extras_api.export_doc(store, user["id"]),  # comments, attachment metadata, activity
    }


def _cell(col: str, v) -> str:
    if v is None:
        return ""
    if isinstance(v, list):
        v = " ".join(v)
    v = str(v) if not isinstance(v, float) else f"{v:g}"
    # A spreadsheet runs a cell that starts with = + - @ as a formula. Titles can come from anyone with an
    # invite link, so text cells that would be read that way get a leading apostrophe.
    if col in TEXT_COLUMNS and v[:1] in ("=", "+", "-", "@", "\t", "\r"):
        v = "'" + v
    return v


def export_csv(store: Store, user: dict) -> str:
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\r\n")
    w.writerow(CSV_COLUMNS)
    for t in _tasks(store, user):
        w.writerow([_cell(c, t.get(c)) for c in CSV_COLUMNS])
    return buf.getvalue()


def dumps(doc: dict) -> str:
    return json.dumps(doc, indent=2, ensure_ascii=False)
