"""Bounty benchmark: seed a large database and time the calls the app makes.

    cd server && uv run python ../scripts/bench.py              # in-process, against a temporary copy
    cd server && uv run python ../scripts/bench.py --url http://nas:8777 --token bty_usr_...   # a live server

Targets (see the plan): API p95 under 50 ms, idle memory under 200 MB, first load under 150 KB gzipped.
In-process mode seeds ~20k tasks and ~10k ledger entries for the member it times, plus another member with a
quarter as much (their accountability partner), so every query has someone else's rows to skip. Against a live server nothing is written.
Run it on the NAS itself for numbers that mean anything.
"""

import argparse
import gzip
import json
import random
import resource
import re
import statistics
import sys
import tempfile
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STATIC = ROOT / "server" / "src" / "bounty" / "static"
CALLS = [
    "/api/summary",
    "/api/tasks?status=active",
    "/api/tasks?status=active&tag=t3",
    "/api/tasks?status=approved&limit=50",
    "/api/tasks?q=task%201234",
    "/api/facets",
    "/api/structure",
    "/api/projects",
    "/api/labels",
    "/api/tasks?status=active&projectId=3&sort=position",
    "/api/tasks?status=active&projectId=0",
    "/api/ledger?limit=50",
    "/api/streaks",
    "/api/offers?status=pending",
    "/api/partner/failures",
    "/api/insights?days=7",
    "/api/insights?days=30",
    "/api/insights/projects/3",
    "/api/goals",
    # Phase 4: filters run as SQL, search through the FTS5 index
    "/api/filter?query=today%20%7C%20overdue",
    "/api/filter?query=%23t3%20%26%20!subtask%20%26%20next%2030%20days,%20p1%20%7C%20no%20date",
    "/api/filter?query=%40%40p3%20%26%20points%20%3E%2020",
    "/api/search?q=task%201234",
    "/api/search?q=task&limit=50",
    # pressure and recovery: the allowance runs the pressure model over every open task
    "/api/allowance",
    "/api/avoidance",
    "/api/comeback",
]
TARGET_P95_MS, TARGET_RSS_MB, TARGET_SHELL_KB = 50, 200, 150


def seed(store, n_tasks: int) -> None:
    """Member 1 (timed) gets `n_tasks`; member 2, member 1's partner, gets a quarter as many."""
    rnd = random.Random(7)
    now = datetime.now(UTC)
    statuses = ["open"] * 2 + ["approved"] * 7 + ["rejected"]
    with store.tx():
        store.run("INSERT INTO users (id, name, role, pw_hash, created) VALUES (1, 'bench', 'admin', 'x', ?)",
                  now.isoformat())
        store.run("INSERT INTO users (id, name, role, pw_hash, created) VALUES (2, 'other', 'member', 'x', ?)",
                  now.isoformat())
        store.run("INSERT INTO partners (user_id, partner_id, created) VALUES (1, 2, ?)", now.isoformat())
        tasks, entries = [], []
        for user, n in ((1, n_tasks), (2, n_tasks // 4)):
            for i in range(n):
                st = rnd.choice(statuses)
                due = (now + timedelta(hours=rnd.randint(-24 * 400, 24 * 30))).isoformat(timespec="seconds")
                pts = rnd.randint(1, 50) * 100
                tags = json.dumps(sorted({f"t{rnd.randint(0, 20)}" for _ in range(rnd.randint(0, 3))}))
                done = due if st != "open" else None
                tasks.append((user, f"task {i}", "", pts, pts // 2, f"p{rnd.randint(0, 15)}", tags, due, st, due, done,
                              int(st == "open" and due < now.isoformat())))
                if st != "open":
                    entries.append((user, "earn", pts, len(tasks), done, done))
                if rnd.random() < 0.5:
                    entries.append((user, "spend", -rnd.randint(1, 500), None, due, due))
        store.conn.executemany(
            "INSERT INTO tasks (user_id, title, notes, points, penalty, project, tags, due, status, created, done_at,"
            " penalized) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", tasks)
        store.conn.executemany("INSERT INTO entries (user_id, kind, points, task_id, at, recorded)"
                               " VALUES (?, ?, ?, ?, ?, ?)", entries)
        # projects and labels from the seeded names, as the migration made them for older databases
        from bounty.migrations import link_projects_and_labels
        link_projects_and_labels(store.conn)
        store.run("UPDATE tasks SET parent_id = id - 1 WHERE id % 10 = 0 AND user_id = 1")  # some sub-tasks
        store.set_user_setting(1, "timezone", "America/Denver")  # as the web app sets it; days follow DST
        store.set_user_setting(1, "allowanceMode", True)  # so /api/summary computes the allowance too
        store.run("UPDATE tasks SET effort_min = 15 + (id % 8) * 15 WHERE id % 3 = 0 AND user_id = 1")
    print(f"seeded {len(tasks)} tasks, {len(entries)} ledger entries for 2 members")


def time_calls(get, rounds: int) -> list[tuple[str, float, float]]:
    rows = []
    for path in CALLS:
        get(path)  # warm
        ms = []
        for _ in range(rounds):
            t = time.perf_counter()
            r = get(path)
            ms.append((time.perf_counter() - t) * 1000)
            if r.status_code != 200:
                sys.exit(f"{path}: HTTP {r.status_code} {r.text[:200]}")
        ms.sort()
        rows.append((path, statistics.median(ms), ms[max(0, int(len(ms) * 0.95) - 1)]))
    return rows


def shell_size() -> int:
    """Gzipped bytes of what the first page needs: the HTML, the CSS and the modules it preloads (the other screens
    load once the page is up; tests/test_static.py keeps that list right)."""
    html = STATIC / "index.html"
    modules = re.findall(r'rel="modulepreload" href="/([^"]+)"', html.read_text())
    files = [html, STATIC / "style.css", *(STATIC / m for m in modules)]
    return sum(len(gzip.compress(f.read_bytes(), 6)) for f in files)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--url")
    ap.add_argument("--token")
    ap.add_argument("--tasks", type=int, default=20000)
    ap.add_argument("--rounds", type=int, default=60)
    args = ap.parse_args()

    if args.url:
        import httpx
        http = httpx.Client(base_url=args.url, headers={"Authorization": f"Bearer {args.token}"}, timeout=10)
        rows = time_calls(http.get, args.rounds)
        rss = None
    else:
        from fastapi.testclient import TestClient

        from bounty import auth
        from bounty.app import create_app

        tmp = tempfile.mkdtemp(prefix="bounty-bench-")
        app = create_app(Path(tmp) / "bench.db", run_scheduler=False)
        store = app.state.store
        seed(store, args.tasks)
        token = auth.new_token(auth.USER_PREFIX)
        store.run("INSERT INTO sessions (token_hash, user_id, label, created) VALUES (?, 1, 'bench', 'now')",
                  auth.token_hash(token))
        http = TestClient(app, headers={"Authorization": f"Bearer {token}"})
        from bounty import scheduler
        t = time.perf_counter()
        scheduler.tick(store)
        tick_ms = (time.perf_counter() - t) * 1000
        rows = time_calls(http.get, args.rounds)
        rows.append(("scheduler.tick()", tick_ms, tick_ms))
        rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / (1024 * 1024 if sys.platform == "darwin" else 1024)

    worst = 0.0
    print(f"\n{'call':<42} {'p50 ms':>8} {'p95 ms':>8}")
    for path, p50, p95 in rows:
        flag = "  over" if p95 > TARGET_P95_MS else ""
        print(f"{path:<42} {p50:8.1f} {p95:8.1f}{flag}")
        worst = max(worst, p95)
    shell = shell_size() / 1024
    print(f"\nworst p95  {worst:.1f} ms   (target < {TARGET_P95_MS})")
    if rss is not None:
        print(f"peak RSS   {rss:.0f} MB   (this process, seeding included; target idle < {TARGET_RSS_MB})")
    print(f"app shell  {shell:.0f} KB gzipped   (target < {TARGET_SHELL_KB})")
    return 0 if worst <= TARGET_P95_MS and shell <= TARGET_SHELL_KB else 1


if __name__ == "__main__":
    sys.exit(main())
