"""Import tasks from a Todoist CSV export, or from Bounty's own JSON export.

Imports only add. They never touch the ledger: no earn, no penalty, no revoke. A task that is already
overdue when it arrives is marked as charged (`penalized`) so the scheduler leaves it alone; finishing it
still pays its points.

Todoist CSV (a project exported as a template): columns TYPE, CONTENT, DESCRIPTION, PRIORITY, INDENT,
AUTHOR, RESPONSIBLE, DATE, DATE_LANG, TIMEZONE, DURATION, DURATION_UNIT, DEADLINE, DEADLINE_LANG, and maybe
more. Only TYPE and CONTENT are required; unknown columns are listed and ignored.
    task      a task. "@label" in CONTENT becomes a label, "40p" becomes its points. PRIORITY 1 (highest) to
              4 (none) is kept, and DURATION (minutes or days). A task indented under another (INDENT) becomes
              its sub-task, up to tasks.MAX_DEPTH levels and when the parent became a task too; otherwise its
              notes say "Subtask of: ...".
    section   the rows below it go in that section of the project (with no project: they get it as a label)
    note      a comment on the task above; added to its notes
    meta      layout (view_style=board); ignored
Bounty tasks need points. A task without them gets `defaultPoints`, or goes to the inbox when there is
none. Imported tasks have no penalty unless you ask for one (`penalty`): a bulk import should not start
charging you. The project is `project`, or the file's name.

Bounty JSON (`format: bounty-export`): open tasks and open inbox items, and goals and vacations
(goals.import_doc: your own goal settings are kept if you have any). Finished tasks and the ledger stay
where they were; a backup, not an import, restores a whole Bounty.

Re-importing the same file changes nothing: every row gets a key derived from its content (and, for a
row that repeats in the file, how many times it was seen), kept in `import_keys`.
"""

import csv
import hashlib
import io
import json
import re
from datetime import UTC, datetime, time
from pathlib import PurePath

from . import goals, inbox, quick, recur, tasks
from .access import owner_id
from .db import Store, iso, now as utcnow, parse_time
from .tasks import TaskError

MAX_BYTES = 5 * 1024 * 1024
MAX_ROWS = 5000
KNOWN = {"TYPE", "CONTENT", "DESCRIPTION", "PRIORITY", "INDENT", "AUTHOR", "RESPONSIBLE", "DATE", "DATE_LANG",
         "TIMEZONE", "DURATION", "DURATION_UNIT", "DEADLINE", "DEADLINE_LANG", "IS_COLLAPSED"}
USED = {"TYPE", "CONTENT", "DESCRIPTION", "INDENT", "DATE", "TIMEZONE", "DEADLINE", "PRIORITY", "DURATION",
        "DURATION_UNIT"}
LABEL = re.compile(r"(?<!\S)@([\w-]+)")
POINTS = re.compile(r"(?<!\S)(\d+(?:\.\d+)?)(?:p|pt|pts)(?!\S)", re.I)
MONTHS = {m: i + 1 for i, m in enumerate(("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct",
                                          "nov", "dec"))}
MONTH = r"(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?"


class ImportError_(TaskError):
    pass


def _decode(content: bytes | str) -> str:
    if isinstance(content, str):
        return content.lstrip("﻿")
    if len(content) > MAX_BYTES:
        raise ImportError_("That file is too big to import (5 MB at most).", 413)
    try:
        return content.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise ImportError_("Save the file as UTF-8 and try again.") from None


def detect(text: str) -> str:
    head = text.lstrip()[:2000]
    if head.startswith("{"):
        return "bounty"
    first = head.splitlines()[0].upper() if head else ""
    if "TYPE" in first and "CONTENT" in first:
        return "todoist"
    raise ImportError_("This isn't a Todoist CSV or a Bounty JSON export.")


def _digest(*parts) -> str:
    return hashlib.sha256("\x1f".join(str(p) for p in parts).encode()).hexdigest()[:40]


def _slug(s: str) -> str:
    return re.sub(r"[^\w-]+", "-", s.strip().lower()).strip("-")[:50]


# --- Todoist dates ----------------------------------------------------------------------------------

def _normalize_date(s: str) -> str:
    """Turn Todoist's English dates into words quick.parse_line reads: "Dec 24 2026 at 6pm" -> "2026-12-24 6pm"."""
    s = s.lower().replace(",", " ")

    def ymd(month: str, day: str, year: str | None) -> str:
        m, d = MONTHS[month[:3]], int(day)
        return f"{int(year):04d}-{m:02d}-{d:02d}" if year else f"{m}/{d}"

    s = re.sub(rf"\b{MONTH}\s+(\d{{1,2}})(?:st|nd|rd|th)?(?:\s+(\d{{4}}))?\b", lambda m: ymd(m[1], m[2], m[3]), s)
    s = re.sub(rf"\b(\d{{1,2}})(?:st|nd|rd|th)?\s+{MONTH}(?:\s+(\d{{4}}))?\b", lambda m: ymd(m[2], m[1], m[3]), s)
    s = re.sub(r"\b(at|on|starting)\b", " ", s)
    s = re.sub(r"\bevery weekday\b", "mon tue wed thu fri", s)
    return " ".join(s.split())


def todoist_due(text: str, tz, at: datetime) -> tuple[str | None, str | None, bool]:
    """(due, repeat, understood). A date-only value is due at 23:59, as in quick capture."""
    s = (text or "").strip()
    if not s:
        return None, None, True
    try:
        t = datetime.fromisoformat(s.replace("Z", "+00:00"))
        if len(s) == 10:
            t = datetime.combine(t.date(), time(23, 59))
        if t.tzinfo is None:
            t = t.replace(tzinfo=tz or UTC)
        return iso(t), None, True
    except ValueError:
        pass
    got = quick.parse_line(_normalize_date(s), at, tz)
    if got["title"].strip() or not got["due"]:
        return None, None, False
    return got["due"], got["repeat"], True


# --- planning: what each row would become ---------------------------------------------------------------

def _plan_todoist(store: Store, user: dict, text: str, default_points, penalty, project: str, at: datetime) -> dict:
    reader = csv.DictReader(io.StringIO(text))
    cols = [c.strip().upper() for c in (reader.fieldnames or [])]
    if "TYPE" not in cols or "CONTENT" not in cols:
        raise ImportError_("A Todoist CSV needs TYPE and CONTENT columns.")
    reader.fieldnames = cols
    home = recur.zone(store.user_setting(owner_id(user), "timezone"))
    plan: list[dict] = []
    warnings: list[str] = []
    section = ""
    parents: dict[int, dict] = {}
    seen: dict[str, int] = {}
    last_task: dict | None = None
    for n, row in enumerate(reader, start=2):  # row 1 is the header
        if n - 1 > MAX_ROWS:
            raise ImportError_(f"That file has more than {MAX_ROWS} rows.", 413)
        row = {k: (v or "").strip() for k, v in row.items() if k}
        kind = row.get("TYPE", "").lower()
        content = row.get("CONTENT", "")
        if kind == "section":
            section = content
            last_task = None
            continue
        if kind == "note":
            if last_task and last_task.get("fields") and content:
                f = last_task["fields"]
                f["notes"] = ((f.get("notes") or "") + "\n\n" + content).strip()
            continue
        if kind != "task":
            if kind not in ("", "meta"):
                warnings.append(f"Row {n}: unknown TYPE {row.get('TYPE')!r}, skipped.")
            continue

        tags = LABEL.findall(content)
        title = LABEL.sub(" ", content)
        pts = None
        if m := POINTS.search(title):
            pts = float(m[1])
            title = POINTS.sub(" ", title, count=1)
        title = " ".join(title.split())
        try:
            indent = max(1, int(row.get("INDENT") or 1))
        except ValueError:
            indent = 1
        key_base = _digest("todoist", project, section, indent, content, row.get("DESCRIPTION", ""),
                           row.get("DATE", ""), row.get("DEADLINE", ""))
        seen[key_base] = seen.get(key_base, 0) + 1
        key = f"import:{owner_id(user)}:{_digest(key_base, seen[key_base])}"
        item: dict = {"row": n, "title": title or content, "key": key}
        last_task = None
        if not title:
            plan.append({**item, "action": "skip", "reason": "no title"})
            continue
        parent = parents.get(indent - 1) if indent > 1 else None
        parents[indent] = item
        for deeper in [i for i in parents if i > indent]:
            del parents[deeper]

        notes = row.get("DESCRIPTION", "")
        if section and not project:
            tags.append(_slug(section))
        tz = home
        if row.get("TIMEZONE"):
            try:
                tz = recur.zone(row["TIMEZONE"]) or home
            except recur.RuleError:
                pass
        when = row.get("DATE") or row.get("DEADLINE", "")
        due, repeat, ok = todoist_due(when, tz, at)
        if not ok:
            warnings.append(f"Row {n}: couldn't read the date {when!r}; imported without one.")
            notes = (notes + f"\n\nTodoist date: {when}").strip()

        points_ = pts if pts is not None else default_points
        fields = {"title": title, "notes": notes, "project": project, "tags": [t for t in tags if t],
                  "due": due, "repeat": repeat}
        if section and project:
            fields["section"] = section
        if (prio := row.get("PRIORITY", "")) in ("1", "2", "3", "4"):
            fields["priority"] = int(prio)
        try:
            amount = float(row.get("DURATION") or 0)
        except ValueError:
            amount = 0
        if amount > 0:
            fields["durationMin"] = min(10080, round(amount * (1440 if row.get("DURATION_UNIT", "").lower() == "day" else 1)))
        if parent is not None:
            if indent <= tasks.MAX_DEPTH and parent.get("action") == "create" and points_ is not None:
                item["parentKey"] = parent["key"]
            else:
                fields["notes"] = (f"Subtask of: {parent['title']}\n\n" + notes).strip()
        if points_ is None:
            plan.append({**item, "action": "inbox", "text": _inbox_line(fields, tz)})
            parents[indent] = plan[-1]
            continue
        fields["points"] = points_
        fields["penalty"] = penalty if penalty is not None else 0
        last_task = {**item, "action": "create", "fields": fields}
        plan.append(last_task)
        parents[indent] = last_task
    ignored = [c for c in cols if c not in KNOWN]
    if ignored:
        warnings.append("Ignored columns: " + ", ".join(ignored) + ".")
    return {"items": plan, "warnings": warnings}


def _inbox_line(f: dict, tz) -> str:
    """An inbox line that, when filed, reads back as these fields (quick capture syntax)."""
    bits = [f["title"], *("#" + t for t in f["tags"])]
    if f["project"] and re.fullmatch(r"[\w-]+", f["project"]):
        bits.append("@" + f["project"])
        if f.get("section") and re.fullmatch(r"[\w-]+", f["section"]):
            bits.append("/" + f["section"])
    if f.get("priority", 4) < 4:
        bits.append(f"p{f['priority']}")
    if f["due"]:
        t = parse_time(f["due"]).astimezone(tz) if tz else parse_time(f["due"])
        bits.append(t.strftime("%Y-%m-%d %H:%M"))
    if f["repeat"]:
        bits.append(f["repeat"])
    return " ".join(bits)


def _plan_bounty(store: Store, user: dict, text: str) -> dict:
    try:
        doc = json.loads(text)
    except ValueError:
        raise ImportError_("That JSON file can't be read.") from None
    if not isinstance(doc, dict) or doc.get("format") != "bounty-export":
        raise ImportError_("This JSON isn't a Bounty export (no \"format\": \"bounty-export\").")
    uid = owner_id(user)
    plan: list[dict] = []
    for t in doc.get("tasks") or []:
        if not isinstance(t, dict):
            continue
        title = str(t.get("title") or "")
        item = {"row": f"task {t.get('id')}", "title": title,
                "key": f"import:{uid}:{_digest('bounty', 'task', t.get('id'), t.get('created'), title)}"}
        if t.get("status") != "open":
            plan.append({**item, "action": "skip", "reason": f"{t.get('status')}: only open tasks are imported"})
            continue
        if store.one("SELECT 1 FROM tasks WHERE id = ? AND created = ? AND title = ? AND user_id = ?", t.get("id"), t.get("created"), title, uid):
            plan.append({**item, "action": "skip", "reason": "already in Bounty"})
            continue
        fields = {k: t.get(k) for k in ("title", "notes", "points", "penalty", "project", "tags", "due", "repeat")}
        fields |= {k: t[k] for k in ("priority", "scheduledAt", "durationMin", "effort", "dread", "cue", "firstStep")
                   if t.get(k) is not None}
        plan.append({**item, "action": "create", "fields": fields})
    for i in doc.get("inbox") or []:
        if not isinstance(i, dict):
            continue
        text_ = str(i.get("text") or "")
        item = {"row": f"inbox {i.get('id')}", "title": text_,
                "key": f"import:{uid}:{_digest('bounty', 'inbox', i.get('id'), i.get('created'), text_)}"}
        if i.get("status") != "open":
            plan.append({**item, "action": "skip", "reason": f"{i.get('status')}: only open inbox items are imported"})
        elif store.one("SELECT 1 FROM inbox WHERE id = ? AND created = ? AND text = ? AND user_id = ?", i.get("id"), i.get("created"), text_, uid):
            plan.append({**item, "action": "skip", "reason": "already in Bounty"})
        else:
            plan.append({**item, "action": "inbox", "text": text_})
    return {"items": plan, "warnings": [], "goals": doc.get("goals")}


def _check(store: Store, plan: list[dict]) -> None:
    """Mark rows imported before, and rows Bounty would refuse, as skipped."""
    for p in plan:
        if p["action"] == "skip":
            continue
        if store.one("SELECT 1 FROM import_keys WHERE key = ?", p["key"]):
            p.update(action="skip", reason="imported before")
            continue
        if p["action"] == "create":
            try:
                d = tasks._clean(p["fields"], partial=False)
                if d.get("rrule") and not d.get("due"):
                    raise TaskError("A repeating task needs a due time to repeat from.")
            except TaskError as e:
                p.update(action="skip", reason=str(e))
        elif not p["text"].strip():
            p.update(action="skip", reason="empty")


# --- running ----------------------------------------------------------------------------------------

def run(store: Store, user: dict, content: bytes | str, fmt: str = "auto", default_points: float | None = None,
        penalty: float | None = None, project: str | None = None, filename: str | None = None,
        dry_run: bool = False, at: datetime | None = None) -> dict:
    at = at or utcnow()
    text = _decode(content)
    if not text.strip():
        raise ImportError_("The file is empty.")
    fmt = detect(text) if fmt in (None, "", "auto") else fmt
    if default_points is not None and not 0 < default_points <= 100000:
        raise ImportError_("defaultPoints must be more than 0.")
    if fmt == "todoist":
        if project is None:
            project = PurePath(filename).stem if filename else ""
        planned = _plan_todoist(store, user, text, default_points, penalty, project.strip()[:100], at)
    elif fmt == "bounty":
        planned = _plan_bounty(store, user, text)
    else:
        raise ImportError_("format must be auto, todoist or bounty.")
    items = planned["items"]
    _check(store, items)
    if not dry_run:
        with store.tx():
            for p in items:
                _apply(store, user, p, at)
            goals_result = goals.import_doc(store, user, planned["goals"]) if planned.get("goals") else None
    out = [{k: v for k, v in p.items() if k not in ("key", "fields")}
           | ({"points": p["fields"].get("points"), "due": p["fields"].get("due"), "repeat": p["fields"].get("repeat")}
              if p.get("fields") else {}) for p in items]
    return {"format": fmt, "dryRun": dry_run,
            "created": sum(p["action"] == "create" for p in items),
            "inboxed": sum(p["action"] == "inbox" for p in items),
            "skipped": sum(p["action"] == "skip" for p in items),
            "items": out, "warnings": planned["warnings"],
            **({"goals": goals_result} if not dry_run and planned.get("goals") else {})}


def _apply(store: Store, user: dict, p: dict, at: datetime) -> None:
    if p["action"] == "skip" or store.one("SELECT 1 FROM import_keys WHERE key = ?", p["key"]):
        return
    if p["action"] == "create":
        fields = p["fields"]
        if p.get("parentKey"):
            ref = store.one("SELECT ref FROM import_keys WHERE key = ? AND kind = 'task'", p["parentKey"])
            if ref:
                fields = {**fields, "parentId": int(ref["ref"])}
        t = tasks.create(store, user, fields)
        if t["due"] and parse_time(t["due"]) <= at:
            # Already overdue on arrival: never charge it. The scheduler only looks at penalized = 0.
            store.run("UPDATE tasks SET penalized = 1, reminded = 1 WHERE id = ?", t["id"])
        p["taskId"], ref = t["id"], str(t["id"])
    else:
        i = inbox.add(store, user, p["text"], idem_key=p["key"][:100], parse=False)
        p["itemId"], ref = i["id"], str(i["id"])
    store.run("INSERT INTO import_keys (key, user_id, kind, ref, created) VALUES (?, ?, ?, ?, ?)",
              p["key"], owner_id(user), "task" if p["action"] == "create" else "inbox", ref, iso())
