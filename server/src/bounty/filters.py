"""Filters: a Todoist-style query language, run as SQL, and each member's saved filters.

A query is terms joined by operators; `,` splits it into groups, each its own list (like Todoist):

    today | overdue                        &  and,  |  or,  !  not,  ( )  grouping
    @Work & p1, #errand & next 7 days      two groups
    !subtask & no date & points > 10

Projects and labels use Bounty's quick-add signs, not Todoist's: `@project` and `#label` (Todoist has them the other
way round), so one line reads the same in quick add and in a filter. `project:` and `label:` say the same in words.
A name runs to the next operator; quote it (`@"R&D"`) if it holds one. `*` in a name is a wildcard.

    Dates (the member's timezone)    today  tomorrow  yesterday  overdue (od)  no date  has date
                                     next N days (today and the N-1 after)  N days
                                     due: X  due before: X  due after: X   (X: today, tomorrow, mon..sun,
                                     2026-12-24, dec 24, +3d, an ISO time)
                                     scheduled  no scheduled  scheduled: X  scheduled before: X  scheduled after: X
                                     created: X  created before: X  created after: X
    Where                            @project  @@project (and its sub-projects)  project: name  no project
                                     #label  label: name  no labels   /section  section: name  no section
    What                             p1..p4  priority: N  no priority   subtask  has subtasks  recurring  offered
                                     points > 10 (>, >=, <, <=, =)  penalty > 0  effort > 30 (minutes)  dread >= 4
                                     has: cue  no cue  has: first step  no first step  no effort
                                     search: words  "words"   (full-text: title, notes and comments)
    Status                           only open tasks, unless a group names one: status: open | done (awaiting
                                     review) | approved | rejected | finished (approved or done) | active | all
                                     `all` alone matches everything.

Parsing never builds SQL from the user's text: every value goes in as a parameter. Errors say where (`pos`, 0-based).
Saved filters (`filters` table) have a name, a query, a colour, a favourite flag, an order and a layout.
"""

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta, tzinfo
from typing import Any

from fastapi import APIRouter, Body, Depends

from . import members, tasks
from .db import Store, iso, now
from .web import fast

LAYOUTS = ("list", "board", "calendar")
MAX_GROUPS = 10
MAX_QUERY = 1000
STATUSES = {"open": ["open"], "done": ["done"], "review": ["done"], "approved": ["approved"],
            "rejected": ["rejected"], "finished": ["done", "approved"], "active": ["open", "done"],
            "all": ["open", "done", "approved", "rejected"], "any": ["open", "done", "approved", "rejected"]}
WEEKDAYS = {n: i for i, ns in enumerate([("mon", "monday"), ("tue", "tues", "tuesday"), ("wed", "wednesday"),
                                          ("thu", "thur", "thurs", "thursday"), ("fri", "friday"),
                                          ("sat", "saturday"), ("sun", "sunday")]) for n in ns}
MONTHS = {m: i + 1 for i, m in enumerate(("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov",
                                          "dec"))}


class FilterError(ValueError):
    def __init__(self, message: str, pos: int | None = None, status: int = 400):
        super().__init__(message if pos is None else f"{message} (at character {pos + 1})")
        self.pos = pos
        self.status = status


# --- lexing and parsing -------------------------------------------------------------------------------

@dataclass
class Tok:
    kind: str  # "op" or "term"
    text: str
    pos: int
    phrase: bool = False  # began with a quote: "words" to search for


def lex(query: str) -> list[Tok]:
    """Operators `& | ! ( ) ,` and the terms between them. Quotes keep operators inside a term; a term that
    starts with a quote is a phrase to search for."""
    out: list[Tok] = []
    buf: list[str] = []
    start, lead, in_q = None, False, False

    def flush():
        nonlocal buf, start, lead
        text = "".join(buf).strip()
        if text or lead:
            out.append(Tok("term", text, start, lead))
        buf, start, lead = [], None, False

    for i, c in enumerate(query):
        if in_q:
            if c == '"':
                in_q = False
            else:
                buf.append(c)
        elif c == '"':
            in_q = True
            if start is None:
                start, lead = i, True
        elif c in "&|(),":
            flush()
            out.append(Tok("op", c, i))
        elif c == "!" and start is None:
            out.append(Tok("op", c, i))
        else:
            if start is None and not c.isspace():
                start = i
            buf.append(c)
    if in_q:
        raise FilterError("A quote isn't closed", start)
    flush()
    return out


class _Parser:
    def __init__(self, toks: list[Tok], src: str):
        self.toks, self.i, self.src = toks, 0, src

    def peek(self) -> Tok | None:
        return self.toks[self.i] if self.i < len(self.toks) else None

    def take(self, text: str) -> bool:
        t = self.peek()
        if t and t.kind == "op" and t.text == text:
            self.i += 1
            return True
        return False

    def end_pos(self) -> int:
        return len(self.src)

    def expr(self):
        node = self.conj()
        while self.take("|"):
            node = ("or", node, self.conj())
        return node

    def conj(self):
        node = self.unary()
        while self.take("&"):
            node = ("and", node, self.unary())
        return node

    def unary(self):
        if self.take("!"):
            return ("not", self.unary())
        t = self.peek()
        if t is None:
            raise FilterError("Something is missing at the end", self.end_pos())
        if t.kind == "op" and t.text == "(":
            self.i += 1
            node = self.expr()
            if not self.take(")"):
                n = self.peek()
                raise FilterError("A ( isn't closed", t.pos) if n is None else \
                    FilterError(f"Expected ) or an operator, not {n.text!r}", n.pos)
            return node
        if t.kind == "op":
            raise FilterError(f"Expected a filter, not {t.text!r}", t.pos)
        self.i += 1
        return ("term", t)


def parse(query: str) -> list[tuple[str, Any]]:
    """[(group text, tree)] for each comma-separated group. Raises FilterError with a position."""
    query = str(query or "")
    if len(query) > MAX_QUERY:
        raise FilterError(f"Keep a filter under {MAX_QUERY} characters.")
    if not query.strip():
        raise FilterError("Type a filter, e.g. today | overdue.")
    toks = lex(query)
    groups, cur = [], []
    for t in toks:
        if t.kind == "op" and t.text == ",":
            groups.append((cur, t.pos))
            cur = []
        else:
            cur.append(t)
    groups.append((cur, len(query)))
    if len(groups) > MAX_GROUPS:
        raise FilterError(f"A filter can have at most {MAX_GROUPS} groups.")
    out = []
    begin = 0
    for g, end in groups:
        if not g:
            raise FilterError("A group is empty", min(end, len(query) - 1) if query else 0)
        p = _Parser(g, query)
        p.end_pos = lambda end=end: end  # errors at a group's end point at its comma
        tree = p.expr()
        if p.peek() is not None:
            n = p.peek()
            raise FilterError(f"Expected & or | before {n.text!r}" if n.kind == "term" else f"Unexpected {n.text!r}",
                              n.pos)
        out.append((query[begin:end].strip(), tree))
        begin = end + 1
    return out


# --- compiling to SQL ---------------------------------------------------------------------------------

@dataclass
class Ctx:
    store: Store
    user_id: int
    tz: tzinfo
    now: datetime
    fts: bool
    statuses: set = field(default_factory=set)

    @property
    def today(self) -> date:
        return self.now.astimezone(self.tz).date()

    def start(self, d: date) -> str:
        return iso(datetime.combine(d, time(0), self.tz))


def _like(name: str) -> str:
    """A name as a LIKE pattern: case-insensitive (ASCII), `*` a wildcard, % and _ literal."""
    return name.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_").replace("*", "%")


def fts_query(text: str) -> str | None:
    """Words as an FTS5 query: every word, each as a prefix. Only \\w characters reach FTS5."""
    words = re.findall(r"\w+", str(text or ""), re.UNICODE)[:20]
    return " ".join(f'"{w}"*' for w in words) or None


def _date(ctx: Ctx, text: str, pos: int) -> tuple[date | None, datetime | None]:
    """A date (a whole day) or an exact time."""
    s = " ".join(text.lower().split())
    t = ctx.today
    if s in ("today", "tod"):
        return t, None
    if s in ("tomorrow", "tom"):
        return t + timedelta(days=1), None
    if s == "yesterday":
        return t - timedelta(days=1), None
    if s in ("now",):
        return None, ctx.now
    if s in WEEKDAYS:
        return t + timedelta(days=(WEEKDAYS[s] - t.weekday()) % 7), None
    if m := re.fullmatch(r"([+-])?(\d{1,4}) ?(d|days?|w|weeks?)( ago)?", s):
        n = int(m[2]) * (7 if m[3].startswith("w") else 1)
        return t + timedelta(days=-n if (m[1] == "-" or m[4]) else n), None
    if m := re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", s):
        try:
            return date(int(m[1]), int(m[2]), int(m[3])), None
        except ValueError:
            pass
    m = re.fullmatch(r"([a-z]{3})[a-z]* (\d{1,2})(?:,? (\d{4}))?", s) or None
    m2 = re.fullmatch(r"(\d{1,2}) ([a-z]{3})[a-z]*(?: (\d{4}))?", s) or None
    if (m and m[1] in MONTHS) or (m2 and m2[2] in MONTHS):
        mon, day, yr = (MONTHS[m[1]], int(m[2]), m[3]) if m and m[1] in MONTHS else (MONTHS[m2[2]], int(m2[1]), m2[3])
        try:
            d = date(int(yr) if yr else t.year, mon, day)
            if not yr and d < t - timedelta(days=60):  # "jan 5" in December means next year's
                d = date(t.year + 1, mon, day)
            return d, None
        except ValueError:
            pass
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}[t ]\d{1,2}:\d{2}.*", s):
        try:
            x = datetime.fromisoformat(text.strip().replace("Z", "+00:00").replace(" ", "T", 1))
            return None, x if x.tzinfo else x.replace(tzinfo=ctx.tz)
        except ValueError:
            pass
    raise FilterError(f"Not a date: {text.strip()!r} (try today, mon, 2026-12-24 or dec 24)", pos)


def _when(ctx: Ctx, col: str, rel: str, text: str, pos: int) -> tuple[str, list]:
    """`col` compared with a date or time: rel is ':' (on that day), 'before' or 'after'."""
    d, exact = _date(ctx, text, pos)
    if exact is not None:
        v = iso(exact)
        return {"before": (f"{col} < ?", [v]), "after": (f"{col} > ?", [v])}.get(rel, (f"{col} = ?", [v]))
    if rel == "before":
        return f"{col} < ?", [ctx.start(d)]
    if rel == "after":
        return f"{col} >= ?", [ctx.start(d + timedelta(days=1))]
    return f"{col} >= ? AND {col} < ?", [ctx.start(d), ctx.start(d + timedelta(days=1))]


def _between(ctx: Ctx, col: str, a: date, b: date) -> tuple[str, list]:
    return f"{col} >= ? AND {col} < ?", [ctx.start(a), ctx.start(b)]


def _name(text: str, pos: int, what: str) -> str:
    v = text.strip()
    if not v:
        raise FilterError(f"Name a {what}", pos)
    return v


LABEL_SQL = ("t.id IN (SELECT tl.task_id FROM task_labels tl JOIN labels l ON l.id = tl.label_id"
             " WHERE l.user_id = ? AND l.name LIKE ? ESCAPE '\\')")
PROJECT_SQL = "t.project_id IN (SELECT id FROM projects WHERE user_id = ? AND name LIKE ? ESCAPE '\\')"
PROJECT_TREE_SQL = ("t.project_id IN (WITH RECURSIVE sub(id) AS (SELECT id FROM projects WHERE user_id = ? AND name"
                    " LIKE ? ESCAPE '\\' UNION SELECT p.id FROM projects p JOIN sub ON p.parent_id = sub.id)"
                    " SELECT id FROM sub)")
SECTION_SQL = "t.section_id IN (SELECT id FROM sections WHERE user_id = ? AND name LIKE ? ESCAPE '\\')"
CMP = {">": ">", ">=": ">=", "<": "<", "<=": "<=", "=": "=", ":": "=", "==": "="}


def _search(ctx: Ctx, text: str, pos: int) -> tuple[str, list]:
    if not text.strip():
        raise FilterError("Say what to search for", pos)
    q = fts_query(text)
    if ctx.fts and q:
        return "t.id IN (SELECT rowid FROM task_fts WHERE task_fts MATCH ?)", [q]
    like = f"%{_like(text.strip())}%"
    return ("(t.title LIKE ? ESCAPE '\\' OR t.notes LIKE ? ESCAPE '\\' OR t.id IN"
            " (SELECT task_id FROM comments WHERE body LIKE ? ESCAPE '\\'))"), [like, like, like]


def term(ctx: Ctx, tok: Tok) -> tuple[str, list]:
    """One term as (SQL over `tasks t`, parameters)."""
    raw, pos = tok.text, tok.pos
    s = " ".join(raw.split())
    low = s.lower()
    uid = ctx.user_id
    if tok.phrase:
        return _search(ctx, s, pos)  # a bare "quoted phrase" searches
    td = ctx.today
    simple = {
        "today": lambda: _between(ctx, "t.due", td, td + timedelta(days=1)),
        "tod": lambda: _between(ctx, "t.due", td, td + timedelta(days=1)),
        "tomorrow": lambda: _between(ctx, "t.due", td + timedelta(days=1), td + timedelta(days=2)),
        "tom": lambda: _between(ctx, "t.due", td + timedelta(days=1), td + timedelta(days=2)),
        "yesterday": lambda: _between(ctx, "t.due", td - timedelta(days=1), td),
        "overdue": lambda: ("t.due < ?", [iso(ctx.now)]),
        "od": lambda: ("t.due < ?", [iso(ctx.now)]),
        "no date": lambda: ("t.due IS NULL", []),
        "no due date": lambda: ("t.due IS NULL", []),
        "has date": lambda: ("t.due IS NOT NULL", []),
        "scheduled": lambda: ("t.scheduled_at IS NOT NULL", []),
        "no scheduled": lambda: ("t.scheduled_at IS NULL", []),
        "unscheduled": lambda: ("t.scheduled_at IS NULL", []),
        "no priority": lambda: ("t.priority = 4", []),
        "no project": lambda: ("t.project_id IS NULL", []),
        "no labels": lambda: ("NOT EXISTS (SELECT 1 FROM task_labels x WHERE x.task_id = t.id)", []),
        "no label": lambda: ("NOT EXISTS (SELECT 1 FROM task_labels x WHERE x.task_id = t.id)", []),
        "no section": lambda: ("t.section_id IS NULL", []),
        "subtask": lambda: ("t.parent_id IS NOT NULL", []),
        "subtasks": lambda: ("t.parent_id IS NOT NULL", []),
        "has subtasks": lambda: ("EXISTS (SELECT 1 FROM tasks c WHERE c.parent_id = t.id AND c.status != 'archived')", []),
        "recurring": lambda: ("t.rrule IS NOT NULL", []),
        "repeating": lambda: ("t.rrule IS NOT NULL", []),
        "offered": lambda: ("t.offered_by IS NOT NULL", []),
        "has: cue": lambda: ("t.cue != ''", []),
        "has:cue": lambda: ("t.cue != ''", []),
        "no cue": lambda: ("t.cue = ''", []),
        "has: first step": lambda: ("t.first_step != ''", []),
        "has:first step": lambda: ("t.first_step != ''", []),
        "no first step": lambda: ("t.first_step = ''", []),
        "no effort": lambda: ("t.effort_min IS NULL", []),
        "all": lambda: ("1", []),
    }
    if low in simple:
        if low == "all":
            ctx.statuses.update(STATUSES["all"])
        return simple[low]()
    if m := re.fullmatch(r"p([1-4])|priority:? ?([1-4])", low):
        return "t.priority = ?", [int(m[1] or m[2])]
    if m := re.fullmatch(r"(?:next )?(\d{1,3}) days?", low):
        n = int(m[1])
        return _between(ctx, "t.due", td, td + timedelta(days=max(1, n)))
    if m := re.fullmatch(r"(due|date|scheduled|created)(?: (before|after))?:(.*)", s, re.I):
        col = {"due": "t.due", "date": "t.due", "scheduled": "t.scheduled_at", "created": "t.created"}[m[1].lower()]
        return _when(ctx, col, (m[2] or ":").lower(), m[3], pos + s.index(":") + 1)
    if m := re.fullmatch(r"(points|penalty) ?(>=|<=|==|>|<|=|:) ?(\d+(?:\.\d+)?)", low):
        return f"t.{m[1]} {CMP[m[2]]} ?", [round(float(m[3]) * 100)]
    if m := re.fullmatch(r"(effort|dread) ?(>=|<=|==|>|<|=|:) ?(\d{1,5})", low):
        return f"t.{'effort_min' if m[1] == 'effort' else 'dread'} {CMP[m[2]]} ?", [int(m[3])]
    if m := re.fullmatch(r"status: ?([a-z]+)", low):
        if m[1] not in STATUSES:
            raise FilterError(f"status is one of: {', '.join(STATUSES)}", pos)
        ctx.statuses.update(STATUSES[m[1]])
        sts = STATUSES[m[1]]
        return f"t.status IN ({', '.join('?' * len(sts))})", list(sts)
    if m := re.fullmatch(r"search:(.*)", s, re.I):
        return _search(ctx, m[1], pos)
    if s.startswith("@@"):
        return PROJECT_TREE_SQL, [uid, _like(_name(s[2:], pos, "project"))]
    if s.startswith("@"):
        return PROJECT_SQL, [uid, _like(_name(s[1:], pos, "project"))]
    if m := re.fullmatch(r"(projects?|labels?|section):(.*)", s, re.I):
        kind, name = m[1].lower(), _name(m[2], pos, m[1].lower().rstrip("s"))
        sql = {"project": PROJECT_SQL, "projects": PROJECT_TREE_SQL, "label": LABEL_SQL, "labels": LABEL_SQL,
               "section": SECTION_SQL}[kind]
        return sql, [uid, _like(name)]
    if s.startswith("#"):
        return LABEL_SQL, [uid, _like(_name(s[1:], pos, "label"))]
    if s.startswith("/"):
        return SECTION_SQL, [uid, _like(_name(s[1:], pos, "section"))]
    hint = f" To search for it, write search: {s}" if not re.search(r"[:<>=]", s) else ""
    raise FilterError(f"Unknown filter {s!r}.{hint}", pos)


def _compile(ctx: Ctx, node) -> tuple[str, list]:
    kind = node[0]
    if kind == "term":
        return term(ctx, node[1])
    if kind == "not":
        sql, args = _compile(ctx, node[1])
        return f"NOT COALESCE(({sql}), 0)", args  # NULL (e.g. no due date) counts as false, so NOT is true
    a_sql, a_args = _compile(ctx, node[1])
    b_sql, b_args = _compile(ctx, node[2])
    return f"({a_sql}) {'AND' if kind == 'and' else 'OR'} ({b_sql})", a_args + b_args


def has_fts(store: Store) -> bool:
    # Kept once found: it's made when the database is and never dropped. (Asking costs a scan of the schema.)
    if not store.__dict__.get("fts"):
        store.fts = bool(store.one("SELECT 1 FROM sqlite_master WHERE name = 'task_fts'"))
    return store.fts


def context(store: Store, user_id: int, at: datetime | None = None) -> Ctx:
    return Ctx(store, user_id, tasks.zone(store, user_id) or UTC, at or now(), has_fts(store))


def compile_group(ctx: Ctx, tree) -> tuple[str, list]:
    """WHERE clause for one group: the member's own tasks, open only unless the group names a status."""
    ctx.statuses = set()
    sql, args = _compile(ctx, tree)
    where = "t.user_id = ? AND t.status != 'archived'"
    if not ctx.statuses:
        where += " AND t.status = 'open'"
    return f"{where} AND ({sql})", [ctx.user_id, *args]


ORDER = ("ORDER BY CASE t.status WHEN 'open' THEN 0 WHEN 'done' THEN 1 ELSE 2 END, t.due IS NULL, t.due,"
         " t.priority, t.position, t.id")


def run(store: Store, user_id: int, query: str, limit: int = 500, at: datetime | None = None) -> dict:
    """{query, groups: [{name, query, tasks}]}: each group's tasks, soonest due first."""
    groups = parse(query)
    ctx = context(store, user_id, at)
    limit = max(1, min(int(limit), 1000))
    out = []
    for text, tree in groups:
        where, args = compile_group(ctx, tree)
        rows = store.all(f"SELECT t.* FROM tasks t WHERE {where} {ORDER} LIMIT ?", *args, limit)
        at = now().isoformat()
        out.append({"name": text, "query": text, "tasks": [tasks.to_dict(r, at) for r in rows]})
    return {"query": query, "groups": out}


def check(query: str) -> dict:
    """Does this query parse? {ok, error, pos, groups} (for a live hint as someone types)."""
    try:
        groups = parse(query)
        ctx = Ctx(None, 0, UTC, now(), True)  # compile too: unknown words are found here
        for _, tree in groups:
            compile_group(ctx, tree)
        return {"ok": True, "error": None, "pos": None, "groups": [g for g, _ in groups]}
    except FilterError as e:
        return {"ok": False, "error": str(e), "pos": e.pos, "groups": []}


def quote(name: str) -> str:
    """A name as a query term's value: quoted if it holds an operator."""
    name = str(name).replace('"', "")
    return f'"{name}"' if re.search(r"[&|!(),]", name) else name


def from_params(params: dict) -> str | None:
    """The older Filter Assist params (status, project, tag, q, dueBefore, dueAfter) as a query."""
    parts = []
    if params.get("status"):
        parts.append(f"status: {params['status']}")
    if params.get("project"):
        parts.append("@" + quote(params["project"]))
    if params.get("tag"):
        parts.append("#" + quote(params["tag"]))
    if params.get("q"):
        words = " ".join(re.findall(r"\w+", params["q"]))
        if words:
            parts.append(f"search: {words}")
    if params.get("dueBefore"):
        parts.append(f"due before: {params['dueBefore']}")
    if params.get("dueAfter"):
        parts.append(f"due after: {params['dueAfter']}")
    return " & ".join(parts) or None


# --- full-text search ---------------------------------------------------------------------------------

def search(store: Store, user_id: int, text: str, status: str | None = None, limit: int = 50) -> list[dict]:
    """The member's tasks whose title, notes or comments hold every word (as a prefix), best match first.
    Without `status`, everything but archived tasks; `active` is open or awaiting review."""
    q = fts_query(text)
    if not q:
        return []
    limit = max(1, min(int(limit), 200))
    sts = STATUSES.get(status or "", [status] if status else None)
    st_sql = f" AND t.status IN ({', '.join('?' * len(sts))})" if sts else " AND t.status != 'archived'"
    if has_fts(store):
        rows = store.all("SELECT t.*, snippet(task_fts, -1, '', '', '…', 12) AS snip FROM task_fts f"
                         " JOIN tasks t ON t.id = f.rowid WHERE task_fts MATCH ? AND t.user_id = ?" + st_sql +
                         " ORDER BY CASE t.status WHEN 'open' THEN 0 ELSE 1 END, bm25(task_fts, 10.0, 3.0, 1.0)"
                         " LIMIT ?", q, user_id, *(sts or []), limit)
        return [{**tasks.to_dict(r), "snippet": r["snip"]} for r in rows]
    like = f"%{_like(' '.join(re.findall(r'[^ ]+', text.strip())))}%"
    rows = store.all("SELECT t.* FROM tasks t WHERE t.user_id = ? AND (t.title LIKE ? ESCAPE '\\' OR t.notes LIKE ?"
                     " ESCAPE '\\' OR t.id IN (SELECT task_id FROM comments WHERE body LIKE ? ESCAPE '\\'))" + st_sql +
                     " ORDER BY t.id DESC LIMIT ?", user_id, like, like, like, *(sts or []), limit)
    return [{**tasks.to_dict(r), "snippet": ""} for r in rows]


# --- saved filters ------------------------------------------------------------------------------------

def to_dict(r) -> dict:
    return {"id": r["id"], "name": r["name"], "query": r["query"], "color": r["color"],
            "favorite": bool(r["favorite"]), "position": r["position"], "layout": r["layout"],
            "userId": r["user_id"], "created": r["created"]}


def list_filters(store: Store, user_id: int) -> list[dict]:
    return [to_dict(r) for r in store.all("SELECT * FROM filters WHERE user_id = ? ORDER BY favorite DESC,"
                                          " position, id", user_id)]


def _visible(store: Store, viewer: dict, filter_id: int):
    r = store.one("SELECT * FROM filters WHERE id = ?", filter_id)
    if not r or not members.can_view(store, viewer, r["user_id"]):
        raise FilterError(f"No filter #{filter_id}.", status=404)
    return r


def _clean(store: Store, user_id: int, data: dict, but: int | None = None) -> dict:
    from .projects import ProjectError, label_color
    cols: dict = {}
    if "name" in data:
        name = " ".join(str(data["name"] or "").split())[:100]
        if not name:
            raise FilterError("A filter needs a name.")
        if store.one("SELECT 1 FROM filters WHERE user_id = ? AND name = ? COLLATE NOCASE AND id IS NOT ?",
                     user_id, name, but):
            raise FilterError(f"There's already a filter called {name}.", status=409)
        cols["name"] = name
    if "query" in data:
        q = str(data["query"] or "").strip()
        ok = check(q)
        if not ok["ok"]:
            raise FilterError(ok["error"])
        cols["query"] = q
    if "color" in data:
        try:
            cols["color"] = label_color(data["color"])
        except ProjectError as e:
            raise FilterError(str(e)) from None
    if "favorite" in data:
        cols["favorite"] = int(bool(data["favorite"]))
    if "layout" in data:
        cols["layout"] = layout(data["layout"])
    return cols


def layout(v) -> str:
    v = str(v or "list").strip().lower()
    if v not in LAYOUTS:
        raise FilterError(f"layout is one of: {', '.join(LAYOUTS)}.")
    return v


def create(store: Store, user: dict, data: dict, member: int | None = None) -> dict:
    owner = members.target(store, user, member)
    if not data.get("name") or not str(data.get("query") or "").strip():
        raise FilterError("A filter needs a name and a query.")
    with store.tx():
        cols = _clean(store, owner, data)
        pos = store.one("SELECT COALESCE(MAX(position), 0) + 1 AS p FROM filters WHERE user_id = ?", owner)["p"]
        fid = store.run("INSERT INTO filters (user_id, name, query, color, favorite, layout, position, created)"
                        " VALUES (?, ?, ?, ?, ?, ?, ?, ?)", owner, cols["name"], cols["query"], cols.get("color", ""),
                        cols.get("favorite", 0), cols.get("layout", "list"), pos, iso()).lastrowid
    return to_dict(store.one("SELECT * FROM filters WHERE id = ?", fid))


def update(store: Store, user: dict, filter_id: int, data: dict) -> dict:
    from .projects import reorder
    with store.tx():
        r = _visible(store, user, filter_id)
        cols = _clean(store, r["user_id"], data, filter_id)
        if cols:
            store.run(f"UPDATE filters SET {', '.join(f'{k} = ?' for k in cols)} WHERE id = ?", *cols.values(),
                      filter_id)
        if data.get("position") is not None:
            reorder(store, "filters", "user_id = ?", [r["user_id"]], filter_id, data["position"])
    return to_dict(store.one("SELECT * FROM filters WHERE id = ?", filter_id))


def delete(store: Store, user: dict, filter_id: int) -> dict:
    with store.tx():
        _visible(store, user, filter_id)
        store.run("DELETE FROM filters WHERE id = ?", filter_id)
    return {"ok": True, "id": filter_id}


def router(store: Store, current_user: Callable) -> APIRouter:
    r = APIRouter()

    def target(user: dict, member: int | None) -> int:
        return members.target(store, user, member)

    @r.get("/api/filter")
    def run_query(query: str, limit: int = 500, member: int | None = None, user: dict = Depends(current_user)):
        """Run a query: {query, groups: [{name, query, tasks}]}. A bad query is a 400 saying where."""
        return fast(run(store, target(user, member), query, limit))

    @r.get("/api/filter/check")
    def check_query(query: str = "", _: dict = Depends(current_user)):
        return check(query)

    @r.get("/api/search")
    def search_tasks(q: str, status: str | None = None, limit: int = 50, member: int | None = None,
                     user: dict = Depends(current_user)):
        """Full-text search over title, notes and comments, best match first, each with a `snippet`."""
        return fast(search(store, target(user, member), q, status, limit))

    @r.get("/api/filters")
    def get_filters(member: int | None = None, user: dict = Depends(current_user)):
        return list_filters(store, target(user, member))

    @r.post("/api/filters")
    def post_filter(data: dict[str, Any] = Body(...), member: int | None = None, user: dict = Depends(current_user)):
        return create(store, user, data, member)

    @r.get("/api/filters/{filter_id}")
    def get_filter(filter_id: int, user: dict = Depends(current_user)):
        return to_dict(_visible(store, user, filter_id))

    @r.patch("/api/filters/{filter_id}")
    def patch_filter(filter_id: int, data: dict[str, Any] = Body(...), user: dict = Depends(current_user)):
        return update(store, user, filter_id, data)

    @r.delete("/api/filters/{filter_id}")
    def delete_filter(filter_id: int, user: dict = Depends(current_user)):
        return delete(store, user, filter_id)

    @r.get("/api/filters/{filter_id}/run")
    def run_saved(filter_id: int, limit: int = 500, user: dict = Depends(current_user)):
        f = _visible(store, user, filter_id)
        return fast({**run(store, f["user_id"], f["query"], limit), "filter": to_dict(f)})

    return r
