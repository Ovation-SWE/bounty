"""Optional Claude API features: Assist (free text -> proposed tasks), Filter Assist (English -> a task query) and
First step (a task -> one physical action under five minutes).

Off until the owner adds a Claude API key (Settings > AI, or `bounty ai key set`). The key lives in the settings
table under `aiKey`, is never returned by any endpoint, and is never logged. Task text leaves the server only
when someone uses an AI feature, and every call takes `preview: true`, which returns the exact request that
would go to Anthropic (minus the key) and sends nothing.

What goes to Anthropic: the text typed or spoken, the current date and time, the owner's timezone, and the
names of existing projects and tags. Never task titles, notes, points or history, except First step: asked for one
task, it sends that task's title, notes and the titles of its open sub-tasks (never points, dates or other tasks).
First step saves nothing: the member accepts or edits the answer.

Assist never creates anything. The model answers in Bounty's one-line syntax and each line is read back by
`quick.py` (through `inbox.read_line`), so the server's own parser stays the single source of truth. The client
accepts a proposal by sending its line through the normal capture path (POST /api/capture).

Responses are constrained with structured outputs (`output_config.format`, a JSON schema) and validated again
here; anything malformed is refused with a clear error rather than half-used.
"""

import json
import re
from datetime import datetime, timedelta

import httpx

from . import goals, inbox, ledger, recur, tasks
from .db import Store, iso, now, parse_time
from .tasks import TaskError

API_URL = "https://api.anthropic.com"
API_VERSION = "2026-10-21"
FALLBACK_BETA = "server-side-fallback-2026-07-01"
transport: httpx.BaseTransport | None = None  # tests swap in httpx.MockTransport; nothing here calls out in tests
TIMEOUT = httpx.Timeout(180.0, connect=5.0)  # a long Assist text takes a while to answer

KEY_SETTING, MODEL_SETTING, LIMIT_SETTING = "aiKey", "aiModel", "aiDailyLimit"
# The key is one bill: each member (not the admin) gets this many AI requests a day (UTC), unless the admin changes it
# (`dailyLimit`: a number, or null for no limit). Previews are free.
DEFAULT_DAILY_LIMIT = 50
SECRET_SETTINGS = frozenset({KEY_SETTING})  # never returned, exported or logged

# A small, fast model by default; the larger ones cost more and think harder.
DEFAULT_MODEL = "claude-haiku-5-5"
MODELS = [
    {"id": "claude-haiku-5-5", "label": "Claude Haiku 5.5: fast and cheap (default)"},
    {"id": "claude-sonnet-5-5", "label": "Claude Sonnet 5.5: more careful"},
    {"id": "claude-opus-5-5", "label": "Claude Opus 5.5: most capable, costs the most"},
]
# Models that can hand a declined request to another model server-side (Haiku has no fallback).
FALLBACK_MODELS = {"claude-opus-5-5", "claude-sonnet-5-5"}
MODEL_ID = re.compile(r"^claude-[a-z0-9.-]{1,60}$")

MAX_FILTER_TEXT = 300
# Assist takes text of any length (a long rant, a dictated brain dump); only the model's context window bounds it.
MAX_PROPOSALS = 200
ASSIST_MAX_TOKENS = 32000  # room for many task lines from a long text

SENDS = ("When you use an AI feature, Bounty sends Anthropic what you typed or said, today's date and time, your "
         "timezone, and the names of your projects and tags. It never sends your notes. "
         "Assist also sends, so it can set dates and points the way you do: your recent tasks' titles with their "
         "points and effort, how many tasks are due or planned on each of the next three weeks' days, your days "
         "off, your daily goal, and your average points earned and spent per day. "
         "First step sends the one task you ask about: its title, notes and sub-task titles. "
         "Test key sends only the model name.")


class AiError(TaskError):
    """An AI call that can't go ahead or didn't work. `status` is the HTTP status the route answers with
    (never 401: the web app treats that as "logged out")."""


# --- who may do this ---------------------------------------------------------------------------------
# One place for the access rules. The key is the server's (one bill), so the admin sets it; any member
# may then use the features, always on their own lists.

def may_configure(user: dict) -> bool:
    """Set or clear the key and the model: the admin."""
    return user["role"] == "admin"


def may_use(user: dict) -> bool:
    """Run Assist and Filter Assist on your own list: any member."""
    return user["role"] in ("admin", "member")


def _require(ok: bool, what: str) -> None:
    if not ok:
        raise AiError(f"Only the owner can {what}.", 403)


# --- settings ----------------------------------------------------------------------------------------

def _key(store: Store) -> str | None:
    return store.setting(KEY_SETTING) or None


def model(store: Store) -> str:
    return store.setting(MODEL_SETTING) or DEFAULT_MODEL


def daily_limit(store: Store) -> int | None:
    v = store.setting(LIMIT_SETTING)
    if v is None:
        return DEFAULT_DAILY_LIMIT
    return None if v == "none" else int(v)


def _today() -> str:
    return now().strftime("%Y-%m-%d")


def used_today(store: Store, user_id: int) -> int:
    u = store.user_setting(user_id, "aiUsed") or {}
    return int(u.get("calls", 0)) if u.get("day") == _today() else 0


def _meter(store: Store, user: dict) -> None:
    """Count one AI request against the member's daily limit, or refuse it. The admin isn't limited."""
    limit = daily_limit(store)
    if user["role"] == "admin" or limit is None:
        return
    with store.tx():
        used = used_today(store, user["id"])
        if used >= limit:
            raise AiError(f"You've used today's {limit} AI requests. They start again at midnight UTC.", 429)
        store.set_user_setting(user["id"], "aiUsed", {"day": _today(), "calls": used + 1})


def status(store: Store, user: dict) -> dict:
    """What a client needs to know. Never the key, nor any part of it."""
    key_set = _key(store) is not None
    return {"enabled": key_set, "keySet": key_set, "model": model(store), "models": MODELS,
            "canConfigure": may_configure(user), "canUse": may_use(user), "sends": SENDS,
            "dailyLimit": daily_limit(store), "usedToday": used_today(store, user["id"]),
            "limited": user["role"] != "admin" and daily_limit(store) is not None}


def configure(store: Store, user: dict, data: dict) -> dict:
    """`key`: a new key, or "" / null to remove it (AI is then off). `model`: a model id. `dailyLimit`: AI requests
    each member may make a day (1 to 10000), or null for no limit."""
    _require(may_configure(user), "set up AI")
    unknown = set(data) - {"key", "model", "dailyLimit"}
    if unknown:
        raise AiError(f"Unknown AI setting {min(unknown)!r}.")
    if "key" in data:
        k = data["key"]
        if k in (None, ""):
            store.set_setting(KEY_SETTING, None)
        else:
            k = str(k).strip()
            if not k or len(k) > 300 or any(c.isspace() for c in k):
                raise AiError("That doesn't look like a Claude API key.")
            store.set_setting(KEY_SETTING, k)
    if "model" in data:
        m = data["model"]
        if m in (None, ""):
            store.set_setting(MODEL_SETTING, None)
        elif not isinstance(m, str) or not MODEL_ID.match(m):
            raise AiError("A model id looks like claude-haiku-5-5.")
        else:
            store.set_setting(MODEL_SETTING, m)
    if "dailyLimit" in data:
        n = data["dailyLimit"]
        if n is None or n == "":
            store.set_setting(LIMIT_SETTING, "none")
        elif isinstance(n, bool) or not isinstance(n, int) or not 1 <= n <= 10000:
            raise AiError("dailyLimit is a number from 1 to 10000, or null for no limit.")
        else:
            store.set_setting(LIMIT_SETTING, n)
    return status(store, user)


# --- the request -------------------------------------------------------------------------------------

def _headers(store: Store, key: str | None, body: dict | None) -> dict:
    h = {"anthropic-version": API_VERSION}
    if body is not None:
        h["content-type"] = "application/json"
        if "fallbacks" in body:
            h["anthropic-beta"] = FALLBACK_BETA
    if key:
        h["x-api-key"] = key
    return h


def _messages_body(store: Store, system: str, user_text: str, schema: dict, max_tokens: int) -> dict:
    m = model(store)
    body = {
        "model": m,
        "max_tokens": max_tokens,
        "system": system,
        "output_config": {"effort": "low", "format": {"type": "json_schema", "schema": schema}},
        "messages": [{"role": "user", "content": user_text}],
    }
    if m in FALLBACK_MODELS:
        body["fallbacks"] = "default"  # a safety decline is retried on another model, inside the same call
    return body


def _preview(store: Store, method: str, path: str, body: dict | None) -> dict:
    return {"preview": True, "sends": SENDS,
            "request": {"method": method, "url": API_URL + path, "headers": _headers(store, None, body), "body": body}}


def _send(store: Store, method: str, path: str, body: dict | None) -> dict:
    key = _key(store)
    if not key:
        raise AiError("AI is off. Add a Claude API key in Settings › AI (or `bounty ai key set`).", 409)
    try:
        with httpx.Client(timeout=TIMEOUT, transport=transport) as c:
            r = c.request(method, API_URL + path, headers=_headers(store, key, body),
                          content=None if body is None else json.dumps(body))
    except httpx.TimeoutException:
        raise AiError("Anthropic didn't answer in time. Try again in a moment.", 504) from None
    except httpx.HTTPError:
        raise AiError("Couldn't reach Anthropic. Is this server online?", 503) from None
    if r.status_code >= 400:
        raise _api_error(store, r)
    try:
        return r.json()
    except ValueError:
        raise AiError("Anthropic sent an answer Bounty couldn't read.", 502) from None


def _api_error(store: Store, r: httpx.Response) -> AiError:
    try:
        err = r.json().get("error") or {}
    except (ValueError, AttributeError):
        err = {}
    msg = str(err.get("message") or "")[:300]
    s = r.status_code
    if s == 401:
        return AiError("Anthropic refused the API key. Check it in Settings › AI.", 400)
    if s == 403:
        return AiError("This API key isn't allowed to do that" + (f": {msg}" if msg else "."), 400)
    if s == 404:
        return AiError(f"The model {model(store)} isn't available to this API key. Pick another in Settings › AI.", 400)
    if s == 402:
        return AiError("Anthropic says there's a billing problem with this API key.", 400)
    if s == 429:
        return AiError("Anthropic is rate-limiting this key. Try again in a minute.", 429)
    if s in (500, 502, 503, 504, 529):
        return AiError("Anthropic is busy or having trouble. Try again in a minute.", 503)
    if s == 400 and "too long" in msg.lower():
        return AiError("That's more text than the model can read at once. Split it into a few parts.", 413)
    return AiError("Anthropic refused the request" + (f": {msg}" if msg else "."), 502)


def _json_answer(resp: dict) -> dict:
    """The model's JSON answer, or a clear error. Content can start with thinking blocks: read by type."""
    stop = resp.get("stop_reason")
    if stop == "refusal":
        raise AiError("The model declined this request. Try wording it differently.", 422)
    if stop == "max_tokens":
        raise AiError("The answer was too long and got cut off. Try less text at once.", 502)
    text = "".join(b.get("text", "") for b in resp.get("content") or [] if isinstance(b, dict) and b.get("type") == "text")
    try:
        out = json.loads(text)
    except ValueError:
        raise AiError("The model's answer wasn't valid JSON, so nothing was used. Try again.", 502) from None
    if not isinstance(out, dict):
        raise AiError("The model's answer had the wrong shape, so nothing was used. Try again.", 502)
    return out


def _bad(what: str) -> AiError:
    return AiError(f"The model's answer had the wrong shape ({what}), so nothing was used. Try again.", 502)


# --- context ------------------------------------------------------------------------------------------

def _context(store: Store, user_id: int | None) -> str:
    tz_name = store.user_setting(user_id, "timezone") or "UTC"
    local = now().astimezone(recur.zone(tz_name))
    f = tasks.facets(store, user_id) if user_id is not None else {"projects": [], "tags": []}
    names = lambda xs: ", ".join(xs) if xs else "(none)"
    return (f"Now: {local.strftime('%A %Y-%m-%d %H:%M')} ({tz_name})\n"
            f"Existing projects: {names(f['projects'])}\n"
            f"Existing tags: {names(f['tags'])}")


# --- Assist ------------------------------------------------------------------------------------------

CALENDAR_DAYS = 21  # how far ahead Assist sees the member's load, day by day
EXAMPLES = 40       # recent tasks sent as the member's points scale
STATS_DAYS = 90     # the window for the points stats


def _pts(cents: int | float | None) -> str:
    return f"{(cents or 0) / 100:g}"


def _assist_context(store: Store, user_id: int | None) -> str:
    """What Assist needs to set due dates, planned dates and points like the member would: a day-by-day
    calendar (load and days off) and their points scale. No notes; task titles only as points examples."""
    base = _context(store, user_id)
    if user_id is None:
        return base
    tz = tasks.zone(store, user_id)
    t = now()
    today = t.astimezone(tz).date()
    start, end = goals.day_start(today, tz), goals.day_start(today + timedelta(days=CALENDAR_DAYS), tz)
    load: dict[str, dict[str, int]] = {}
    for col, key in (("due", "due"), ("scheduled_at", "planned")):
        expr, args = goals.day_sql(col, tz, start, end)
        for r in store.all(f"SELECT {expr} AS d, COUNT(*) AS n FROM tasks WHERE user_id = ? AND status = 'open'"
                           f" AND {col} >= ? AND {col} < ? GROUP BY d", *args, user_id, iso(start), iso(end)):
            load.setdefault(r["d"], {})[key] = r["n"]
    off = goals.days_off(store, user_id)
    overdue = store.one("SELECT COUNT(*) AS n FROM tasks WHERE user_id = ? AND status = 'open' AND due < ?",
                        user_id, iso(t))["n"]
    cal = []
    for i in range(CALENDAR_DAYS):
        d = today + timedelta(days=i)
        n = load.get(d.isoformat(), {})
        name = " (today)" if i == 0 else " (tomorrow)" if i == 1 else ""
        cal.append(f"{d.isoformat()} {d.strftime('%a')}{name}: {n.get('due', 0)} due, {n.get('planned', 0)} planned"
                   + (", DAY OFF" if off(d) else ""))

    since = iso(t - timedelta(days=STATS_DAYS))
    vals = sorted(r["points"] for r in store.all(
        "SELECT points FROM tasks WHERE user_id = ? AND points > 0 AND created >= ?", user_id, since))
    q = lambda f: _pts(vals[min(len(vals) - 1, int(f * len(vals)))])  # noqa: E731
    stats = (f"{len(vals)} tasks in the last {STATS_DAYS} days: lowest {_pts(vals[0])}, 25% {q(.25)}, median {q(.5)},"
             f" 75% {q(.75)}, highest {_pts(vals[-1])}" if vals else "no tasks with points yet")
    month = iso(t - timedelta(days=30))
    flow = {r["kind"]: r["p"] for r in store.all(
        "SELECT kind, COALESCE(SUM(points), 0) AS p FROM entries WHERE user_id = ? AND at >= ? AND kind IN"
        " ('earn', 'spend') GROUP BY kind", user_id, month)}
    examples = []
    for r in store.all("SELECT title, points, effort_min, rrule FROM tasks WHERE user_id = ? AND points > 0"
                       " AND status != 'archived' ORDER BY created DESC, id DESC LIMIT ?", user_id, EXAMPLES):
        bits = [f"{_pts(r['points'])}p"] + ([f"~{r['effort_min']}m"] if r["effort_min"] else []) \
            + (["repeats"] if r["rrule"] else [])
        examples.append(f"- {' '.join(r['title'].split())[:120]}: {', '.join(bits)}")
    from . import give
    people = give.people(store, user_id)
    return (f"{base}\n"
            f"People you can give tasks to: {', '.join(people) or '(none)'}\n"
            f"Days off (weekdays): {', '.join(store.user_setting(user_id, 'daysOff', [])) or '(none)'}\n"
            f"Daily goal: {store.user_setting(user_id, 'goalDaily', goals.DEFAULT_DAILY)} tasks done a day\n"
            f"Overdue open tasks: {overdue}\n\n"
            f"Calendar, the next {CALENDAR_DAYS} days (open tasks due and planned on each day):\n" + "\n".join(cal) +
            f"\n\nPoints: {stats}.\n"
            f"Last 30 days: earned {_pts(flow.get('earn', 0) / 30)} a day on average, spent"
            f" {_pts(-flow.get('spend', 0) / 30)} a day; balance now {ledger.balance(store, user_id):g}.\n"
            "Recent tasks and their points (the member's own scale):\n" + ("\n".join(examples) or "(none yet)"))


ASSIST_SYSTEM = """You turn what someone wrote or said (often a long, rambling brain dump) into tasks for Bounty, a
todo app where finishing a task earns its points, and points pay for time in other apps.
Each task is ONE line in Bounty's quick-add syntax. Bounty's own parser reads each line, so follow the syntax exactly.

Three different things, don't mix them up:
- DUE (the deadline): missing it can cost a penalty. Only when the person says or clearly implies a deadline
  ("by friday", "before March", "rent is due on the 1st", "dentist at 3pm tomorrow").
- PLANNED (plan:): when the person means to do it. It costs nothing if it slips. Use it when they say when they'll
  do it ("I'll do the taxes saturday morning"), and to spread work out: a task with a deadline more than a day
  away, or a vague "this week" / "soon" task, gets a planned day before its due day, on a light day (few tasks due
  or planned in the calendar below), never on a DAY OFF unless they said so. Don't plan repeating tasks.
- POINTS: what finishing it earns. Give EVERY task points, on the member's own scale (the recent tasks below):
  match similar tasks there; more for longer, harder or more dreaded work. Stay inside their usual range and keep
  a quick chore well below a big job. With no history: 5 for a few minutes, 10 to 20 for about an hour, 30 to 60
  for half a day or more. Points the person states win.

Syntax (a word is recognised only when it matches exactly; everything else is the title):
- Due day: today, tomorrow, or a date 2027-02-28 (prefer the date form, read from the calendar below).
- Due time of day: 6pm, 6:30pm, 18:00, noon. Without a time a due day means 23:59.
- From now: +30m, +2h, +3d (a due time).
- Planned: plan:2027-02-20 or plan:2027-02-20@2pm (one token, no spaces; without @time it means 9am).
- Repeats: daily, every 2 days, weekly, monthly, every mon, weekly:MO,WE,FR, monthly:15.
  TWO OR MORE weekday words in one line make a weekly repeat on those days ("gym mon wed fri").
  So a one-off task never has a weekday word: use the date.
- Points: 40p (always). Penalty if missed: !8, only when the person names one.
- Effort: ~30m, ~2h, when the person says how long it takes or it's obvious.
- Project: @Name (one, no spaces). Tags: #name (any number, no spaces).
- Priority: p1 (highest), p2, p3; only when the person says it's urgent or important. No word means none.
- For someone else: +Name gives the task to that person (an offer they can accept), +anyone puts it up for grabs
  for whoever takes it first. Only when the person says someone else should do it ("ask Sam to...", "get Alex
  to...", "anyone can..."), and only with a name from "People you can give tasks to" below (a first name is
  enough when it's clear). Leave a task for themselves without it. A task for someone else never repeats.

Rules:
- One line per separate task. Keep the person's own words for the title, short and in sentence case.
- Put the title first and the syntax after it. Never let title words look like syntax: no weekday names, no
  today/tomorrow/daily/weekly/monthly/every/noon/due/plan, no times or dates, nothing starting with #, @, !, ~ or +,
  and no number followed by p in the title.
- Work dates out from "Now" and the calendar below. "before March" means due on the last day of February; "this
  weekend" means the coming Saturday. Never put a planned day after the due day.
- "three times a week" means a repeat on three spread-out weekdays, e.g. mon wed fri.
- Use @project and #tags only from the existing names listed below (same spelling), and only when they clearly
  fit. Never invent new ones.
- If part of the text isn't a task (venting, background), leave it out. "note" is one or two short sentences:
  what you left out, and anything the person should check (e.g. a guessed deadline). Otherwise "".
"""

ASSIST_SCHEMA = {
    "type": "object",
    "properties": {
        "tasks": {"type": "array", "items": {
            "type": "object", "properties": {"line": {"type": "string"}},
            "required": ["line"], "additionalProperties": False}},
        "note": {"type": "string"},
    },
    "required": ["tasks", "note"],
    "additionalProperties": False,
}


def assist_body(store: Store, text: str, user_id: int | None = None) -> dict:
    text = str(text or "").strip()
    if not text:
        raise AiError("Type or say what you need to do.")
    user_text = f"{_assist_context(store, user_id)}\n\n<text>\n{text}\n</text>"
    return _messages_body(store, ASSIST_SYSTEM, user_text, ASSIST_SCHEMA, ASSIST_MAX_TOKENS)


def read_proposals(store: Store, user: dict, answer: dict) -> dict:
    """Check the model's answer and read every line with Bounty's own parser."""
    lines, note = answer.get("tasks"), answer.get("note", "")
    if not isinstance(lines, list) or not isinstance(note, str):
        raise _bad("tasks")
    if len(lines) > MAX_PROPOSALS:
        raise _bad(f"more than {MAX_PROPOSALS} tasks")
    proposals, skipped = [], []
    for item in lines:
        line = item.get("line") if isinstance(item, dict) else None
        if not isinstance(line, str):
            raise _bad("a task without a line")
        line = " ".join(line.split())[:inbox.MAX_TEXT]
        if not line:
            continue
        parsed = inbox.read_line(store, user, line)
        if not parsed["title"]:
            skipped.append(line)
            continue
        becomes = "task" if parsed["points"] else "inbox"
        if parsed.get("to") and parsed["points"]:  # for someone else; one that can't go to them waits in the inbox
            becomes = "inbox" if parsed.get("toError") or parsed.get("repeat") else \
                "post" if parsed["toId"] is None else "offer"
        proposals.append({"line": line, "parsed": parsed, "becomes": becomes})
    return {"proposals": proposals, "note": note.strip()[:500], "skipped": skipped}


def assist(store: Store, user: dict, text: str, preview: bool = False) -> dict:
    _require(may_use(user), "use AI")
    body = assist_body(store, text, user["id"])
    if preview:
        return _preview(store, "POST", "/v1/messages", body)
    _meter(store, user)
    return {"preview": False, **read_proposals(store, user, _json_answer(_send(store, "POST", "/v1/messages", body)))}


# --- Filter Assist -----------------------------------------------------------------------------------

STATUSES = ["active", "open", "done", "approved", "rejected", "archived"]

FILTER_SYSTEM = """You turn a request for a list of tasks into a query for Bounty, a todo app.
Fields (null when the request doesn't say):
- status: "active" (open; the default for "my tasks"), "open", "approved" (checked off, finished), "done" (old:
  awaiting review), "rejected" (old), "archived". "overdue" means status "open" with dueBefore = now.
  Use null only for "everything, finished or not".
- project: one existing project name, exactly as listed below.
- tag: one existing tag name, exactly as listed below, without #.
- q: words to search for in titles and notes. Only when no project or tag fits.
- dueBefore / dueAfter: ISO 8601 date-times with the timezone offset, worked out from "Now" below.
  "this week" ends at 23:59:59 on the coming sunday; "today" ends at 23:59:59 today.
- explanation: one short sentence saying what the list shows, e.g. "Open tasks in Work that are overdue".
- query: the same request in Bounty's filter language, when it can say it (null otherwise). Terms: today, tomorrow,
  overdue, no date, next N days, due before: YYYY-MM-DD, due after: YYYY-MM-DD, p1..p4, @project, @@project (with
  sub-projects), #label, /section, subtask, recurring, no labels, points > N, search: words, status: open|done|
  approved|rejected|finished|all (open is the default). Join with & (and), | (or), ! (not) and parentheses; a comma
  starts another group. Names exactly as listed below; quote a name that has & | ! ( ) or , in it.
"""

_nullable = lambda t: {"anyOf": [t, {"type": "null"}]}
FILTER_SCHEMA = {
    "type": "object",
    "properties": {
        "status": _nullable({"type": "string", "enum": STATUSES}),
        "project": _nullable({"type": "string"}),
        "tag": _nullable({"type": "string"}),
        "q": _nullable({"type": "string"}),
        "dueBefore": _nullable({"type": "string"}),
        "dueAfter": _nullable({"type": "string"}),
        "explanation": {"type": "string"},
        "query": _nullable({"type": "string"}),
    },
    "required": ["status", "project", "tag", "q", "dueBefore", "dueAfter", "explanation", "query"],
    "additionalProperties": False,
}


def filter_body(store: Store, text: str, user_id: int | None = None) -> dict:
    text = str(text or "").strip()
    if not text:
        raise AiError("Say which tasks you want to see.")
    if len(text) > MAX_FILTER_TEXT:
        raise AiError(f"Keep it under {MAX_FILTER_TEXT} characters.")
    user_text = f"{_context(store, user_id)}\n\n<request>\n{text}\n</request>"
    return _messages_body(store, FILTER_SYSTEM, user_text, FILTER_SCHEMA, 2048)


def read_filter(answer: dict) -> dict:
    """`params` holds what GET /api/tasks takes (status, project, tag, q) plus dueBefore / dueAfter, which
    clients apply themselves. Later versions may add fields; clients should ignore what they don't know."""
    params: dict = {}
    for k in ("status", "project", "tag", "q"):
        v = answer.get(k)
        if v is None:
            continue
        if not isinstance(v, str):
            raise _bad(k)
        v = v.strip().lstrip("#") if k == "tag" else v.strip()
        if k == "status" and v not in STATUSES:
            raise _bad("status")
        if v:
            params[k] = v[:100]
    for k in ("dueBefore", "dueAfter"):
        v = answer.get(k)
        if v is None or v == "":
            continue
        if not isinstance(v, str):
            raise _bad(k)
        try:
            params[k] = iso(parse_time(v))
        except ValueError:
            raise _bad(k) from None
    explanation = answer.get("explanation")
    if not isinstance(explanation, str):
        raise _bad("explanation")
    # `query` (added later): the same in the filter language; the model's own if it parses, else made from params
    from . import filters
    query = answer.get("query")
    if not (isinstance(query, str) and query.strip() and filters.check(query)["ok"]):
        query = filters.from_params(params)
    return {"params": params, "explanation": explanation.strip()[:300], "query": query and query.strip()[:1000]}


def run_filter(store: Store, user_id: int, params: dict, limit: int = 200) -> list[dict]:
    """The tasks a filter selects. The date bounds are applied here, after the server-side query."""
    found = tasks.list_tasks(store, user_id, params.get("status"), params.get("project"), params.get("tag"), params.get("q"),
                             limit=1000)
    before = parse_time(params["dueBefore"]) if params.get("dueBefore") else None
    after = parse_time(params["dueAfter"]) if params.get("dueAfter") else None
    if before or after:
        def keep(t: dict) -> bool:
            if not t["due"]:
                return False
            d: datetime = parse_time(t["due"])
            return (before is None or d <= before) and (after is None or d >= after)
        found = [t for t in found if keep(t)]
    return found[:limit]


def ai_filter(store: Store, user: dict, text: str, preview: bool = False) -> dict:
    _require(may_use(user), "use AI")
    body = filter_body(store, text, user["id"])
    if preview:
        return _preview(store, "POST", "/v1/messages", body)
    _meter(store, user)
    got = read_filter(_json_answer(_send(store, "POST", "/v1/messages", body)))
    return {"preview": False, **got, "tasks": run_filter(store, user["id"], got["params"])}


# --- First step -------------------------------------------------------------------------------------

FIRST_STEP_SYSTEM = """You help someone start a task they may be avoiding. Give ONE first step:
- a single physical action that takes under five minutes, a verb and an object ("Open the thesis document and
  write one heading", "Put the gym bag by the door");
- concrete, small enough to feel easy, and directly useful for the task;
- at most 100 characters, no preamble, no advice, no judgement.
"""

FIRST_STEP_SCHEMA = {
    "type": "object",
    "properties": {"step": {"type": "string"}},
    "required": ["step"],
    "additionalProperties": False,
}


def first_step_body(store: Store, user: dict, task_id: int) -> dict:
    r = tasks.visible(store, user, task_id)
    if r["user_id"] != user["id"]:
        raise AiError("Only the member whose task it is asks for its first step.", 403)
    kids = [k["title"] for k in store.all("SELECT title FROM tasks WHERE parent_id = ? AND status = 'open' ORDER BY"
                                          " position, id LIMIT 20", task_id)]
    text = f"<task>\n{r['title']}\n</task>"
    if r["notes"].strip():
        text += f"\n<notes>\n{r['notes'][:2000]}\n</notes>"
    if kids:
        text += "\n<subtasks>\n" + "\n".join(kids) + "\n</subtasks>"
    return _messages_body(store, FIRST_STEP_SYSTEM, text, FIRST_STEP_SCHEMA, 512)


def first_step(store: Store, user: dict, task_id: int, preview: bool = False) -> dict:
    """Suggest one first step for a task. Nothing is saved: the member accepts or edits it."""
    _require(may_use(user), "use AI")
    body = first_step_body(store, user, task_id)
    if preview:
        return _preview(store, "POST", "/v1/messages", body)
    _meter(store, user)
    step = _json_answer(_send(store, "POST", "/v1/messages", body)).get("step")
    if not isinstance(step, str) or not step.strip():
        raise _bad("step")
    return {"preview": False, "taskId": task_id, "firstStep": " ".join(step.split())[:100]}


# --- Test key ------------------------------------------------------------------------------------------

def test_key(store: Store, user: dict, preview: bool = False) -> dict:
    """Check the key and the model with one free call: GET /v1/models/{model}. No task data is sent."""
    _require(may_configure(user), "test the AI key")
    path = f"/v1/models/{model(store)}"
    if preview:
        return _preview(store, "GET", path, None)
    got = _send(store, "GET", path, None)
    return {"preview": False, "ok": True, "model": got.get("id") or model(store),
            "name": got.get("display_name") or got.get("id") or model(store)}


# --- routes --------------------------------------------------------------------------------------------

def mount(app, store: Store, current_user) -> None:
    """Register /api/ai*. `current_user` is the app's login dependency."""
    from fastapi import Body, Depends

    @app.get("/api/ai")
    def ai_status(user: dict = Depends(current_user)):
        return status(store, user)

    @app.patch("/api/ai")
    def ai_configure(data: dict = Body(...), user: dict = Depends(current_user)):
        return configure(store, user, data)

    @app.post("/api/ai/test")
    def ai_test(user: dict = Depends(current_user), preview: bool = Body(False, embed=True)):
        return test_key(store, user, preview)

    @app.post("/api/ai/assist")
    def ai_assist(user: dict = Depends(current_user), text: str = Body(...), preview: bool = Body(False)):
        return assist(store, user, text, preview)

    @app.post("/api/ai/first-step")
    def ai_first_step(user: dict = Depends(current_user), taskId: int = Body(...), preview: bool = Body(False)):
        """One physical first step under five minutes for a task of yours. Saves nothing."""
        return first_step(store, user, taskId, preview)

    @app.post("/api/ai/filter")
    def ai_filter_route(user: dict = Depends(current_user), text: str = Body(...), preview: bool = Body(False)):
        return ai_filter(store, user, text, preview)
