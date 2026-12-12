"""Property tests for the pure pressure model, over seeded random task lists."""

import random
from datetime import UTC, date, datetime, timedelta

import pytest

from bounty import pressure
from bounty.pressure import Calendar, compute, items_of

NOW = datetime(2026, 12, 9, 10, 0, tzinfo=UTC)  # a Wednesday
S = dict(pressure.DEFAULTS)
CAL = Calendar(UTC)


def rand_tasks(rng: random.Random, n: int) -> list[dict]:
    out = []
    for i in range(1, n + 1):
        parent = rng.choice([None, None, None, *range(1, i)]) if i > 1 else None
        due = None if rng.random() < 0.3 else NOW + timedelta(hours=rng.uniform(-48, 24 * 70))
        out.append({"id": i, "title": f"t{i}", "parentId": parent,
                    "effort": rng.choice([None, None, 15, 30, 60, 120, 600]),
                    "durationMin": rng.choice([None, None, 45]), "workedMin": rng.choice([0, 0, 10, 40]),
                    "due": due, "priority": rng.randint(1, 4), "created": NOW - timedelta(days=rng.uniform(0, 200)),
                    "dread": rng.choice([None, 1, 5]), "points": rng.randint(0, 50)})
    return out


def allow(tasks, settings=S, cal=CAL, now=NOW) -> int:
    return compute(items_of(tasks, {**pressure.DEFAULTS, **settings}), settings, now, cal, forecast=False)["allowanceMin"]


def cases(n=150):
    for seed in range(n):
        rng = random.Random(seed)
        yield rng, rand_tasks(rng, rng.randint(0, 25))


def test_within_bounds_and_deterministic():
    for _, ts in cases():
        a = allow(ts)
        assert S["allowanceFloorMin"] <= a <= S["allowanceDefaultMin"]
        assert a == allow(ts)


def test_no_tasks_is_the_full_allowance():
    assert allow([]) == S["allowanceDefaultMin"]


def test_completing_never_lowers_and_adding_never_raises():
    for rng, ts in cases():
        if not ts:
            continue
        base = allow(ts)
        # complete a task: it leaves the open list; its sub-tasks go too (they're done with it), and its parent
        # remembers it had children
        victim = rng.choice(ts)
        gone = {victim["id"]}
        changed = True
        while changed:
            changed = False
            for t in ts:
                if t["parentId"] in gone and t["id"] not in gone:
                    gone.add(t["id"])
                    changed = True
        rest = [{**t, "hasChildren": t.get("hasChildren") or t["id"] == victim["parentId"]} for t in ts if t["id"] not in gone]
        assert allow(rest) >= base, (victim, base)
        extra = rand_tasks(rng, 1)[0] | {"id": 999, "parentId": None}
        assert allow([*ts, extra]) <= base


def test_finishing_the_last_sub_task_never_lowers():
    ts = [{"id": 1, "title": "p", "parentId": None, "effort": None, "durationMin": None, "workedMin": 0, "due": NOW + timedelta(hours=5),
           "priority": 4, "created": NOW},
          {"id": 2, "title": "c", "parentId": 1, "effort": 10, "durationMin": None, "workedMin": 0, "due": None,
           "priority": 4, "created": NOW}]
    assert allow([{**ts[0], "hasChildren": True}]) >= allow(ts)


def test_more_capacity_never_lowers():
    for _, ts in cases(80):
        assert allow(ts, {**S, "focusMinPerDay": 360}) >= allow(ts)
        assert allow(ts, cal=Calendar(UTC, off=lambda d: d.weekday() >= 5)) <= allow(ts)


def test_dread_and_points_have_no_effect():
    for rng, ts in cases(80):
        other = [{**t, "dread": rng.choice([None, 1, 5]), "points": rng.randint(0, 999)} for t in ts]
        assert allow(other) == allow(ts)


def test_moving_a_due_later_never_lowers():
    for rng, ts in cases():
        dated = [t for t in ts if t["due"]]
        if not dated:
            continue
        t = rng.choice(dated)
        later = [{**x, "due": x["due"] + timedelta(hours=rng.uniform(1, 24 * 30))} if x is t else x for x in ts]
        assert allow(later) >= allow(ts)


def test_parent_and_sub_task_effort_is_never_counted_twice():
    due = NOW + timedelta(days=2)
    parent = {"id": 1, "title": "p", "parentId": None, "effort": None, "durationMin": None, "workedMin": 0,
              "due": due, "priority": 4, "created": NOW}
    kids = [{"id": i, "title": "c", "parentId": 1, "effort": 60, "durationMin": None, "workedMin": 0, "due": None,
             "priority": 4, "created": NOW} for i in (2, 3)]
    items = items_of([parent, *kids], S)
    assert sorted(i.raw for i in items) == [60, 60]  # the parent has no explicit effort: no item of its own
    assert all(i.due == due for i in items)  # the sub-tasks inherit its due
    items = items_of([{**parent, "effort": 30}, *kids], S)
    assert sorted(i.raw for i in items) == [30, 60, 60]  # its own explicit effort, once


def test_priority_weights_and_inherited_priority():
    t = {"id": 1, "title": "a", "parentId": None, "effort": 100, "durationMin": None, "workedMin": 0, "due": None,
         "priority": 1, "created": NOW}
    kid = {**t, "id": 2, "parentId": 1, "priority": 4}
    assert [i.minutes for i in items_of([t], S)] == [150]
    assert [i.minutes for i in items_of([{**t, "effort": None}, kid], S)] == [150]


def test_worked_minutes_reduce_what_remains():
    t = {"id": 1, "title": "a", "parentId": None, "effort": 60, "durationMin": None, "workedMin": 45, "due": None,
         "priority": 3, "created": NOW}
    assert [i.raw for i in items_of([t], S)] == [15]
    assert items_of([{**t, "workedMin": 90}], S) == []


def test_a_tight_deadline_binds_and_explains():
    ts = [{"id": 1, "title": "thesis", "parentId": None, "effort": 300, "durationMin": None, "workedMin": 0,
           "due": NOW + timedelta(days=2), "priority": 3, "created": NOW},
          {"id": 2, "title": "far", "parentId": None, "effort": 60, "durationMin": None, "workedMin": 0,
           "due": NOW + timedelta(days=40), "priority": 3, "created": NOW}]
    r = compute(items_of(ts, S), S, NOW, CAL)
    assert r["binding"]["items"][0]["title"] == "thesis"
    assert [i["taskId"] for i in r["binding"]["items"]] == [1]
    assert S["allowanceFloorMin"] < r["allowanceMin"] < S["allowanceDefaultMin"]
    assert [f["inDays"] for f in r["forecast"]] == [1, 3, 7, 14]
    # with no progress, the deadline only gets closer, then passes and is overdue
    assert r["forecast"][0]["allowanceMin"] <= r["allowanceMin"]


def test_overdue_work_is_counted_against_a_small_capacity():
    t = {"id": 1, "title": "late", "parentId": None, "effort": 30, "durationMin": None, "workedMin": 0,
         "due": NOW - timedelta(hours=3), "priority": 3, "created": NOW}
    r = compute(items_of([t], S), S, NOW, CAL)
    assert r["load"] == 1 and r["allowanceMin"] == S["allowanceFloorMin"] and r["binding"]["overdue"]


def test_a_paused_day_is_the_full_allowance():
    t = {"id": 1, "title": "late", "parentId": None, "effort": 300, "durationMin": None, "workedMin": 0,
         "due": NOW - timedelta(hours=3), "priority": 3, "created": NOW}
    r = compute(items_of([t], S), S, NOW, Calendar(UTC, paused=lambda d: d == date(2026, 12, 9)))
    assert r["paused"] and r["load"] == 0 and r["allowanceMin"] == S["allowanceDefaultMin"]


def test_old_undated_tasks_matter_a_little():
    t = {"id": 1, "title": "someday", "parentId": None, "effort": 30, "durationMin": None, "workedMin": 0,
         "due": None, "priority": 3, "created": NOW - timedelta(days=120)}
    r = compute(items_of([t] * 1, S), S, NOW, CAL, forecast=False)
    assert r["undatedRamp"] == pytest.approx(0.015)
    many = [{**t, "id": i} for i in range(50)]
    assert compute(items_of(many, S), S, NOW, CAL, forecast=False)["undatedRamp"] == pytest.approx(0.15)


def test_capacity_follows_the_work_window_and_days_off():
    s = {**S, "focusMinPerDay": 240, "workWindow": "08:00-20:00"}
    day = datetime(2026, 12, 9, tzinfo=UTC)
    assert pressure.capacity(day, day + timedelta(days=1), s, CAL) == pytest.approx(240)
    assert pressure.capacity(day + timedelta(hours=14), day + timedelta(days=1), s, CAL) == pytest.approx(120)
    off = Calendar(UTC, off=lambda d: d == date(2026, 12, 9))
    assert pressure.capacity(day, day + timedelta(days=2), s, off) == pytest.approx(240)


def test_curve_bends_the_allowance():
    t = {"id": 1, "title": "x", "parentId": None, "effort": 240, "durationMin": None, "workedMin": 0,
         "due": NOW + timedelta(days=2), "priority": 3, "created": NOW}
    flat = allow([t])
    assert allow([t], {**S, "curve": 2.0}) <= flat <= allow([t], {**S, "curve": 0.5})
