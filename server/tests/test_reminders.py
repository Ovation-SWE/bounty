"""Reminders: absolute, relative and location, several per task, fired once by the scheduler."""

import json
from datetime import timedelta

import httpx
import pytest

from bounty import notify, reminders, scheduler
from bounty.db import iso, now as _now, parse_time
from conftest import member, topic, uid


def now():
    return _now().replace(microsecond=0)  # stored times have whole seconds


def task(c, title="Call mum", due=None, **kw):
    body = {"title": title, "points": 10, **kw}
    if due is not None:
        body["due"] = iso(due)
    r = c.post("/api/tasks", json=body)
    assert r.status_code == 200, r.text
    return r.json()


def remind(c, task_id, **data):
    r = c.post(f"/api/tasks/{task_id}/reminders", json=data)
    assert r.status_code == 200, r.text
    return r.json()


def fired(ntfy_log):
    return [n["title"] for n in ntfy_log]


def counts(store, at):
    return {k: v for k, v in scheduler.tick(store, at).items() if k != "backup"}


@pytest.fixture
def bob(app, owner):
    return member(app, owner, "bob")


def test_an_absolute_reminder_fires_once(owner, store, ntfy_log):
    topic(owner, "me")
    t = task(owner, "Water plants")  # no due time: no default reminder either
    at = now() + timedelta(hours=1)
    r = remind(owner, t["id"], kind="absolute", at=iso(at))
    assert r["nextFireAt"] == iso(at) and r["firedAt"] is None
    assert counts(store, at - timedelta(minutes=1)) == {"penalized": 0, "reminded": 0}
    assert counts(store, at) == {"penalized": 0, "reminded": 1}
    assert counts(store, at) == {"penalized": 0, "reminded": 0}  # the same tick again
    assert counts(store, at + timedelta(minutes=1)) == {"penalized": 0, "reminded": 0}
    assert fired(ntfy_log) == ["Reminder: Water plants"]
    got = owner.get(f"/api/tasks/{t['id']}/reminders").json()[0]
    assert got["nextFireAt"] is None and got["firedAt"] == iso(at)
    n = owner.get("/api/notifications").json()[0]
    assert n["title"] == "Reminder: Water plants" and n["url"] == f"/#task-{t['id']}"
    # the Android poller's buttons: the task, the reminder and what can be done from the notification
    assert n["task"] == t["id"] and n["reminder"] == r["id"] and n["actions"] == ["done", "snooze10", "snooze60"]


def test_a_relative_reminder_fires_before_due_and_replaces_the_default(owner, store, ntfy_log):
    topic(owner, "me")
    due = now() + timedelta(days=2)
    t = task(owner, "Report", due)
    r = remind(owner, t["id"], kind="relative", offsetMin=24 * 60)
    assert r["anchor"] == "due" and parse_time(r["nextFireAt"]) == parse_time(t["due"]) - timedelta(days=1)
    remind(owner, t["id"], kind="relative", offsetMin=10)
    assert counts(store, due - timedelta(days=1)) == {"penalized": 0, "reminded": 1}
    # 60 minutes before due: the default would fire, but the task has its own reminders
    assert counts(store, due - timedelta(minutes=59)) == {"penalized": 0, "reminded": 0}
    assert counts(store, due - timedelta(minutes=10)) == {"penalized": 0, "reminded": 1}
    assert counts(store, due - timedelta(minutes=9)) == {"penalized": 0, "reminded": 0}
    assert fired(ntfy_log) == ["Reminder: Report", "Reminder: Report"]


def test_moving_the_due_time_moves_relative_reminders(owner, store):
    due = now() + timedelta(days=1)
    t = task(owner, "Pay rent", due)
    r = remind(owner, t["id"], kind="relative", offsetMin=30)
    later = due + timedelta(days=3)
    owner.patch(f"/api/tasks/{t['id']}", json={"due": iso(later)})
    got = owner.get(f"/api/tasks/{t['id']}/reminders").json()[0]
    assert parse_time(got["nextFireAt"]) == later - timedelta(minutes=30)
    owner.patch(f"/api/tasks/{t['id']}", json={"due": None})
    assert owner.get(f"/api/tasks/{t['id']}/reminders").json()[0]["nextFireAt"] is None
    assert r["id"] == got["id"]


def test_a_relative_reminder_already_past_fires_at_once_if_due_is_ahead(owner, store):
    t = task(owner, "Soon", now() + timedelta(hours=3))
    r = remind(owner, t["id"], kind="relative", offsetMin=24 * 60)  # "1 day before" a task due in 3 hours
    assert parse_time(r["nextFireAt"]) <= now()
    assert counts(store, now())["reminded"] == 1
    assert counts(store, now())["reminded"] == 0
    past = task(owner, "Gone", now() - timedelta(hours=1))
    assert remind(owner, past["id"], kind="relative", offsetMin=30)["nextFireAt"] is None


def test_scheduled_anchor_needs_the_column(owner, store):
    t = task(owner, "x", now() + timedelta(days=1))
    cols = {r[1] for r in store.conn.execute("PRAGMA table_info(tasks)")}
    r = owner.post(f"/api/tasks/{t['id']}/reminders", json={"kind": "relative", "offsetMin": 5, "anchor": "scheduled"})
    if "scheduled_at" in cols:  # after the scheduling phase is merged
        assert r.status_code == 200
    else:
        assert r.status_code == 400 and "scheduled" in r.json()["detail"]


def test_snooze_fires_again_later(owner, store, ntfy_log):
    topic(owner, "me")
    t = task(owner, "Stretch")
    at = now() + timedelta(minutes=1)
    r = remind(owner, t["id"], kind="absolute", at=iso(at))
    assert counts(store, at)["reminded"] == 1
    s = owner.post(f"/api/reminders/{r['id']}/snooze", json={"minutes": 10}).json()
    assert s["snoozedUntil"] == s["nextFireAt"]
    when = parse_time(s["nextFireAt"])
    assert timedelta(minutes=9) < when - now() <= timedelta(minutes=10)
    assert counts(store, when - timedelta(minutes=1))["reminded"] == 0
    assert counts(store, when)["reminded"] == 1
    assert counts(store, when)["reminded"] == 0
    got = owner.get(f"/api/tasks/{t['id']}/reminders").json()[0]
    assert got["snoozedUntil"] is None and got["nextFireAt"] is None
    assert fired(ntfy_log) == ["Reminder: Stretch"] * 2
    assert owner.post(f"/api/reminders/{r['id']}/snooze", json={"minutes": 0}).status_code == 400


def test_a_repeating_reminder_nags_until_the_task_is_done(owner, store):
    t = task(owner, "Take pills")
    at = now() + timedelta(minutes=5)
    r = remind(owner, t["id"], kind="absolute", at=iso(at), repeatMin=60)
    assert counts(store, at)["reminded"] == 1
    got = owner.get(f"/api/tasks/{t['id']}/reminders").json()[0]
    assert parse_time(got["nextFireAt"]) == at + timedelta(hours=1)
    assert counts(store, at + timedelta(minutes=30))["reminded"] == 0
    assert counts(store, at + timedelta(hours=3, minutes=1))["reminded"] == 1  # a missed stretch fires once
    assert parse_time(owner.get(f"/api/tasks/{t['id']}/reminders").json()[0]["nextFireAt"]) == at + timedelta(hours=4)
    owner.post(f"/api/tasks/{t['id']}/done")
    assert counts(store, at + timedelta(hours=4))["reminded"] == 0
    assert owner.get(f"/api/tasks/{t['id']}/reminders").json()[0]["nextFireAt"] is None
    assert r["repeatMin"] == 60


def test_the_next_round_of_a_repeating_task_keeps_its_reminders(owner, store):
    due = now() + timedelta(hours=5)
    t = task(owner, "Gym", due, repeat="daily")
    remind(owner, t["id"], kind="relative", offsetMin=30)
    remind(owner, t["id"], kind="absolute", at=iso(due - timedelta(hours=2)))
    remind(owner, t["id"], kind="location", lat=52.37, lng=4.89, radiusM=200, trigger="arrive", placeName="Gym")
    owner.post(f"/api/tasks/{t['id']}/done")
    nxt = [x for x in owner.get("/api/tasks", params={"status": "open"}).json() if x["title"] == "Gym"][0]
    rs = {r["kind"]: r for r in owner.get(f"/api/tasks/{nxt['id']}/reminders").json()}
    assert set(rs) == {"relative", "absolute", "location"}
    new_due = parse_time(nxt["due"])
    assert parse_time(rs["relative"]["nextFireAt"]) == new_due - timedelta(minutes=30)
    assert parse_time(rs["absolute"]["at"]) == new_due - timedelta(hours=2)
    assert rs["location"]["placeName"] == "Gym" and rs["location"]["nextFireAt"] is None
    # the finished round's reminders are left as they were, and never fire
    assert counts(store, due - timedelta(minutes=30))["reminded"] == 0


def test_location_reminders_are_never_fired_by_the_server(owner, store, ntfy_log):
    topic(owner, "me")
    t = task(owner, "Buy milk")
    r = remind(owner, t["id"], kind="location", lat=51.5, lng=-0.12, trigger="leave", placeName="Office")
    assert r["nextFireAt"] is None and r["radiusM"] == 150 and r["trigger"] == "leave"
    for d in (0, 1, 60, 60 * 24 * 30):
        assert counts(store, now() + timedelta(minutes=d))["reminded"] == 0
    assert [n["title"] for n in ntfy_log] == ["Nothing is on fire"]  # 30 days on: the one gentle nudge, no reminder
    ntfy_log.clear()
    assert owner.post(f"/api/reminders/{r['id']}/snooze", json={"minutes": 10}).status_code == 400
    listed = owner.get("/api/reminders", params={"kind": "location"}).json()
    assert [x["id"] for x in listed] == [r["id"]] and listed[0]["task"]["title"] == "Buy milk"
    f = owner.post(f"/api/reminders/{r['id']}/fired", json={}).json()
    assert f["firedAt"] and ntfy_log == []  # the phone showed it; nothing is sent from the server
    # a location reminder alone keeps the default due-soon reminder
    t2 = task(owner, "Pick up parcel", now() + timedelta(minutes=30))
    remind(owner, t2["id"], kind="location", lat=1, lng=2)
    assert counts(store, now())["reminded"] == 1
    assert owner.post(f"/api/tasks/{t['id']}/reminders", json={"kind": "location", "lat": 99, "lng": 0}).status_code == 400
    abs_ = remind(owner, t["id"], kind="absolute", at=iso(now() + timedelta(hours=1)))
    assert owner.post(f"/api/reminders/{abs_['id']}/fired", json={}).status_code == 400
    # done tasks drop out of the list the phone reads
    owner.post(f"/api/tasks/{t['id']}/done")
    assert [x["task"]["title"] for x in owner.get("/api/reminders", params={"kind": "location"}).json()] == ["Pick up parcel"]


def test_the_old_default_reminder_still_works(owner, store, ntfy_log):
    """Existing members, who never added a reminder, are reminded `reminderMinutes` before due as before."""
    topic(owner, "me")
    owner.patch("/api/settings", json={"reminderMinutes": 45})
    task(owner, "Soon", now() + timedelta(minutes=40))
    task(owner, "Not yet", now() + timedelta(minutes=50))
    assert counts(store, now())["reminded"] == 1
    assert counts(store, now())["reminded"] == 0
    assert fired(ntfy_log) == ["Due soon: Soon"]


def test_crud_and_idempotent_add(owner, store):
    t = task(owner, "x", now() + timedelta(days=1))
    a = remind(owner, t["id"], kind="relative", offsetMin=60, idem_key="k1")
    assert remind(owner, t["id"], kind="relative", offsetMin=60, idem_key="k1")["id"] == a["id"]
    assert len(owner.get(f"/api/tasks/{t['id']}/reminders").json()) == 1
    p = owner.patch(f"/api/reminders/{a['id']}", json={"offsetMin": 120}).json()
    assert p["offsetMin"] == 120 and parse_time(p["nextFireAt"]) == parse_time(t["due"]) - timedelta(hours=2)
    assert owner.patch(f"/api/reminders/{a['id']}", json={"kind": "absolute"}).status_code == 400
    for bad in ({"kind": "nope"}, {"kind": "absolute"}, {"kind": "absolute", "at": "soonish"},
                {"kind": "relative", "offsetMin": -5}, {"kind": "relative", "anchor": "start"},
                {"kind": "absolute", "at": iso(now()), "repeatMin": 1}):
        assert owner.post(f"/api/tasks/{t['id']}/reminders", json=bad).status_code == 400, bad
    assert owner.delete(f"/api/reminders/{a['id']}").json() == {"ok": True}
    assert owner.get(f"/api/tasks/{t['id']}/reminders").json() == []
    # deleting the task takes its reminders with it
    remind(owner, t["id"], kind="relative", offsetMin=5)
    owner.delete(f"/api/tasks/{t['id']}")
    assert store.one("SELECT COUNT(*) AS n FROM reminders")["n"] == 0


def test_wallets_are_separate(app, owner, bob, store):
    mine = task(owner, "mine", now() + timedelta(days=1))
    r = remind(owner, mine["id"], kind="relative", offsetMin=30)
    me = uid(owner)
    assert bob.get(f"/api/tasks/{mine['id']}/reminders").status_code == 404
    assert bob.post(f"/api/tasks/{mine['id']}/reminders", json={"kind": "relative", "offsetMin": 5}).status_code == 404
    for method, path in (("patch", f"/api/reminders/{r['id']}"), ("delete", f"/api/reminders/{r['id']}"),
                         ("post", f"/api/reminders/{r['id']}/snooze"), ("post", f"/api/reminders/{r['id']}/fired")):
        kw = {} if method == "delete" else {"json": {}}
        assert getattr(bob, method)(path, **kw).status_code == 404, path
    assert bob.get("/api/reminders").json() == []
    assert bob.get("/api/reminders", params={"member": me}).status_code == 403


def test_a_reviewer_reads_but_does_not_change(app, owner, partner, store):
    """pal reviews me: pal sees my reminders, but only I set them."""
    mine = task(owner, "mine", now() + timedelta(days=1))
    r = remind(owner, mine["id"], kind="relative", offsetMin=30)
    me = uid(owner)
    assert [x["id"] for x in partner.get(f"/api/tasks/{mine['id']}/reminders").json()] == [r["id"]]
    assert [x["id"] for x in partner.get("/api/reminders", params={"member": me}).json()] == [r["id"]]
    assert partner.get("/api/reminders").json() == []  # pal's own
    assert partner.post(f"/api/tasks/{mine['id']}/reminders", json={"kind": "relative", "offsetMin": 5}).status_code == 403
    assert partner.post(f"/api/reminders/{r['id']}/snooze", json={"minutes": 5}).status_code == 403
    assert partner.delete(f"/api/reminders/{r['id']}").status_code == 403
    # and I can't read pal's
    theirs = task(partner, "theirs", now() + timedelta(days=1))
    remind(partner, theirs["id"], kind="relative", offsetMin=5)
    assert owner.get(f"/api/tasks/{theirs['id']}/reminders").status_code == 404
    assert owner.get("/api/reminders", params={"member": uid(partner)}).status_code == 403


def test_reminders_go_to_their_member(app, owner, bob, store, ntfy_log):
    topic(owner, "me-topic")
    topic(bob, "bob-topic")
    at = now() + timedelta(minutes=3)
    remind(owner, task(owner, "mine")["id"], kind="absolute", at=iso(at))
    remind(bob, task(bob, "bobs")["id"], kind="absolute", at=iso(at))
    assert counts(store, at)["reminded"] == 2
    assert {(n["url"].rsplit("/", 1)[1], n["title"]) for n in ntfy_log} == \
        {("me-topic", "Reminder: mine"), ("bob-topic", "Reminder: bobs")}
    assert [n["title"] for n in bob.get("/api/notifications").json()] == ["Reminder: bobs"]


def test_web_push_carries_actions_and_ntfy_a_view_action(owner, store, monkeypatch):
    pushed, posted = [], []
    monkeypatch.setattr(notify, "_webpush", lambda s, u, title, body, url, extra=None: pushed.append(
        json.loads(json.dumps({**(extra or {}), "title": title, "url": url}))))
    monkeypatch.setattr(notify, "transport", httpx.MockTransport(
        lambda req: posted.append(dict(req.headers)) or httpx.Response(200)))
    owner.patch("/api/settings", json={"publicUrl": "https://bounty.example", "ntfyTopic": "me"})
    t = task(owner, "Call")
    at = now() + timedelta(minutes=1)
    r = remind(owner, t["id"], kind="absolute", at=iso(at))
    scheduler.tick(store, at)
    assert pushed == [{"task": t["id"], "reminder": r["id"], "actions": ["done", "snooze10", "snooze60"],
                       "title": "Reminder: Call", "url": f"/#task-{t['id']}"}]
    assert posted[0]["actions"] == f"view, Open task, https://bounty.example/#task-{t['id']}, clear=true"
    assert "authorization" not in posted[0]  # no credential rides in a notification


def test_the_service_worker_can_snooze_a_default_reminder(owner, store):
    """A 'Due soon' push has no reminder of its own: Snooze adds an absolute one, which then fires."""
    t = task(owner, "Soon", now() + timedelta(minutes=30))
    assert counts(store, now())["reminded"] == 1
    at = now() + timedelta(minutes=10)
    remind(owner, t["id"], kind="absolute", at=iso(at), idem_key="snooze-1")
    assert counts(store, at)["reminded"] == 1


def test_the_tick_reads_only_due_reminders(owner, store):
    plan = store.all("EXPLAIN QUERY PLAN SELECT * FROM reminders WHERE next_fire_at IS NOT NULL AND next_fire_at <= ?"
                     " ORDER BY next_fire_at LIMIT ?", iso(now()), 500)
    assert any("reminders_next" in r["detail"] for r in plan)


def test_cli_remind(app, owner, tmp_path, monkeypatch, capsys):
    from fastapi.testclient import TestClient

    from bounty import cli

    monkeypatch.setattr(cli, "CONFIG", tmp_path / "cli.json")
    token = owner.post("/api/login", json={"name": "me", "password": "owner-pass"}).json()["token"]
    monkeypatch.setenv("BOUNTY_TOKEN", token)

    def init(self, url, tok):
        self.url = url
        self.http = TestClient(app, headers={"Authorization": f"Bearer {tok}"})
    monkeypatch.setattr(cli.Api, "__init__", init)

    def run(*argv):
        code = cli.main(["--json", *argv])
        o = capsys.readouterr().out
        return code, json.loads(o)

    t = task(owner, "Dentist", now() + timedelta(days=2))
    code, a = run("remind", "add", str(t["id"]), "--before", "1h30m")
    assert code == 0 and a["kind"] == "relative" and a["offsetMin"] == 90
    code, b = run("remind", "add", str(t["id"]), "--at", "+2h", "--every", "30m")
    assert code == 0 and b["kind"] == "absolute" and b["repeatMin"] == 30
    code, c = run("remind", "add", str(t["id"]), "--place", "Dentist", "--lat", "52.1", "--lng", "5.1",
                  "--radius", "300", "--leave")
    assert code == 0 and c["kind"] == "location" and c["trigger"] == "leave" and c["radiusM"] == 300
    code, ls = run("remind", "list", str(t["id"]))
    assert code == 0 and [x["id"] for x in ls] == [a["id"], b["id"], c["id"]]
    code, mine = run("remind", "list", "--kind", "location")
    assert [x["id"] for x in mine] == [c["id"]]
    code, s = run("remind", "snooze", str(b["id"]), "--for", "1h")
    assert code == 0 and s["snoozedUntil"]
    assert run("remind", "rm", str(a["id"])) == (0, {"ok": True})
    code, err = run("remind", "add", str(t["id"]))
    assert code != 0 and "error" in err
    assert reminders.KINDS == ("absolute", "relative", "location")
