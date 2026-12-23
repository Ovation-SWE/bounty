"""Working with other members without power over them: shared projects, the bounty board, offers inside a shared
project, "done" receipts, focus together, shared templates and the partner's postponement signal.

Cast: "me" (the admin), "sam" and "pat" (members), "eve" (a member nobody is connected to).
"""

from datetime import timedelta

import pytest

from bounty.db import iso, now
from conftest import contact, member, topic, uid


def soon(hours=5):
    return iso(now() + timedelta(hours=hours))


def task(c, title, points=10, **kw):
    r = c.post("/api/tasks", json={"title": title, "points": points, **kw})
    assert r.status_code == 200, r.text
    return r.json()


def titles(log, who):
    return [n["title"] for n in log if n["url"].endswith("/" + who)]


@pytest.fixture
def sam(app, owner):
    return member(app, owner, "sam")


@pytest.fixture
def pat(app, owner):
    return member(app, owner, "pat")


@pytest.fixture
def eve(app, owner):
    return member(app, owner, "eve")


@pytest.fixture
def house(owner, sam, pat):
    """My project "House", shared with sam and pat."""
    p = owner.post("/api/projects", json={"name": "House"}).json()
    assert owner.post(f"/api/projects/{p['id']}/members", json={"member": "sam"}).status_code == 200
    people = owner.post(f"/api/projects/{p['id']}/members", json={"member": "pat"}).json()
    assert [(x["name"], x["owner"]) for x in people] == [("me", True), ("sam", False), ("pat", False)]
    return p


# --- shared projects ---------------------------------------------------------------------------------------------

def test_sharing_a_project_shows_it_and_lets_members_add_their_own_tasks(owner, sam, pat, eve, house, ntfy_log):
    s = sam.get("/api/structure").json()
    shared = next(p for p in s["projects"] if p["id"] == house["id"])
    assert shared["shared"] and not shared["mine"] and shared["parentId"] is None
    assert [x["name"] for x in shared["people"]] == ["me", "sam", "pat"]
    mine = next(p for p in owner.get("/api/structure").json()["projects"] if p["id"] == house["id"])
    assert mine["mine"] and mine["shared"]
    # a member adds their own task in it, by id or by name; it pays into their own wallet
    t = task(sam, "Mop", 8, projectId=house["id"])
    assert (t["userId"], t["projectId"], t["project"]) == (uid(sam), house["id"], "House")
    assert task(pat, "Dust", 5, project="house")["projectId"] == house["id"]
    sam.post(f"/api/tasks/{t['id']}/done")
    assert sam.get("/api/wallet").json()["balance"] == 8 and owner.get("/api/wallet").json()["balance"] == 0
    # everyone in it sees everyone's tasks in it; someone outside sees nothing
    v = owner.get(f"/api/projects/{house['id']}/shared").json()
    assert {(x["title"], x["member"]) for x in v["tasks"]} == {("Mop", "sam"), ("Dust", "pat")}
    assert eve.get(f"/api/projects/{house['id']}/shared").status_code == 404
    assert eve.post("/api/tasks", json={"title": "x", "points": 1, "projectId": house["id"]}).status_code == 404
    # ...but only the owner changes the project
    assert sam.patch(f"/api/projects/{house['id']}", json={"name": "Mine"}).status_code == 404
    assert sam.post(f"/api/projects/{house['id']}/members", json={"member": "eve"}).status_code == 403
    # and nobody sees a member's tasks elsewhere, or edits theirs
    other = task(sam, "Secret plan", 3)
    assert owner.get(f"/api/tasks/{other['id']}").status_code == 404
    dust = next(x for x in v["tasks"] if x["title"] == "Dust")
    assert sam.patch(f"/api/tasks/{dust['id']}", json={"points": 1}).status_code == 404


def test_private_tasks_stay_out_of_the_shared_view(owner, sam, house):
    task(sam, "Therapy", 5, projectId=house["id"], labels=["Private"])
    task(sam, "Bins", 5, projectId=house["id"])
    assert [x["title"] for x in owner.get(f"/api/projects/{house['id']}/shared").json()["tasks"]] == ["Bins"]
    assert {x["title"] for x in sam.get(f"/api/projects/{house['id']}/shared").json()["tasks"]} == {"Therapy", "Bins"}


def test_leaving_or_being_removed_keeps_your_tasks(owner, sam, pat, house, ntfy_log):
    t = task(sam, "Mop", 8, projectId=house["id"])
    p = task(pat, "Dust", 5, projectId=house["id"])
    topic(owner, "me-topic")
    people = sam.delete(f"/api/projects/{house['id']}/members/sam").json()
    assert [x["name"] for x in people] == ["me", "pat"]
    assert sam.get(f"/api/tasks/{t['id']}").json()["projectId"] is None
    assert "sam left House" in titles(ntfy_log, "me-topic")
    assert not any(x["id"] == house["id"] for x in sam.get("/api/structure").json()["projects"])
    # the owner can remove others but not leave
    assert pat.delete(f"/api/projects/{house['id']}/members/me").status_code == 400
    assert pat.delete(f"/api/projects/{house['id']}/members/sam").status_code == 403  # only the owner removes others
    owner.delete(f"/api/projects/{house['id']}/members/pat")
    assert pat.get(f"/api/tasks/{p['id']}").json()["projectId"] is None


# --- offers inside a shared project ---------------------------------------------------------------------------

def test_members_of_a_shared_project_can_assign_each_other_tasks_in_it(owner, sam, pat, eve, house):
    # no contact needed between sam and pat inside the project, but they still accept
    o = sam.post("/api/offers", json={"to": "pat", "title": "Fix the tap", "points": 20, "projectId": house["id"]})
    assert o.status_code == 200, o.text
    assert o.json()["projectId"] == house["id"]
    assert pat.post("/api/offers", json={"to": "sam", "title": "Elsewhere", "points": 1}).status_code == 403
    assert owner.post("/api/offers", json={"to": "eve", "title": "x", "points": 1, "projectId": house["id"]}).status_code == 403
    v = owner.get(f"/api/projects/{house['id']}/shared").json()
    assert [(x["title"], x["toName"]) for x in v["offers"]] == [("Fix the tap", "pat")]
    t = pat.post(f"/api/offers/{o.json()['id']}/accept", json={"penalty": 0}).json()["task"]
    assert (t["userId"], t["projectId"], t["offeredBy"], t["penalty"]) == (uid(pat), house["id"], "sam", 0)


# --- the bounty board --------------------------------------------------------------------------------------------

def test_board_posts_reach_who_let_you_offer_and_the_first_claim_wins(owner, sam, pat, eve, ntfy_log):
    contact(sam, "me")
    contact(pat, "me")
    topic(sam, "sam-topic")
    topic(eve, "eve-topic")
    topic(owner, "me-topic")
    post = owner.post("/api/board", json={"title": "Wash the car", "points": 30, "penalty": 10, "due": soon(),
                                         "idem_key": "car-1"})
    assert post.status_code == 200, post.text
    p = post.json()
    assert owner.post("/api/board", json={"title": "Wash the car", "points": 30, "idem_key": "car-1"}).json()["id"] == p["id"]
    assert "Up for grabs: Wash the car" in titles(ntfy_log, "sam-topic")
    assert not titles(ntfy_log, "eve-topic")
    assert [x["title"] for x in sam.get("/api/board").json()["open"]] == ["Wash the car"]
    assert eve.get("/api/board").json()["open"] == []
    assert eve.post(f"/api/board/{p['id']}/claim").status_code == 404
    assert owner.get("/api/summary").json()["counts"]["board"] == 0
    assert sam.get("/api/summary").json()["counts"]["board"] == 1
    got = sam.post(f"/api/board/{p['id']}/claim", json={"penalty": 0}).json()
    t = got["task"]
    assert (t["userId"], t["points"], t["penalty"], t["offeredBy"]) == (uid(sam), 30, 0, "me")
    assert got["post"]["status"] == "claimed" and got["post"]["claimer"] == "sam"
    assert "sam claimed: Wash the car" in titles(ntfy_log, "me-topic")
    late = pat.post(f"/api/board/{p['id']}/claim")
    assert late.status_code == 409 and "sam" in late.json()["detail"]
    assert owner.post(f"/api/board/{p['id']}/withdraw").status_code == 409
    assert [x["status"] for x in owner.get("/api/board").json()["mine"]] == ["claimed"]


def test_withdrawing_and_board_posts_in_a_shared_project(owner, sam, pat, eve, house):
    p = owner.post("/api/board", json={"title": "Bins", "points": 5, "projectId": house["id"]}).json()
    assert p["project"] == "House"
    assert eve.post("/api/board", json={"title": "x", "points": 1, "projectId": house["id"]}).status_code == 404
    assert [x["title"] for x in pat.get("/api/board", params={"projectId": house["id"]}).json()["open"]] == ["Bins"]
    assert [x["title"] for x in owner.get(f"/api/projects/{house['id']}/shared").json()["posts"]] == ["Bins"]
    assert sam.post(f"/api/board/{p['id']}/withdraw").status_code == 403
    t = pat.post(f"/api/board/{p['id']}/claim").json()["task"]
    assert t["projectId"] == house["id"] and t["userId"] == uid(pat)
    q = owner.post("/api/board", json={"title": "Lawn", "points": 5, "projectId": house["id"]}).json()
    assert owner.post(f"/api/board/{q['id']}/withdraw").json()["status"] == "withdrawn"
    assert sam.post(f"/api/board/{q['id']}/claim").status_code == 409
    # the poster may take their own post back as a task for themselves
    r = owner.post("/api/board", json={"title": "Gutters", "points": 5, "projectId": house["id"]}).json()
    mine = owner.post(f"/api/board/{r['id']}/claim").json()["task"]
    assert mine["userId"] == uid(owner) and mine["offeredBy"] is None


# --- done receipts ------------------------------------------------------------------------------------------------

def test_the_giver_hears_when_a_task_is_finished_but_never_about_a_miss(owner, sam, ntfy_log):
    contact(sam, "me")
    topic(owner, "me-topic")
    o = owner.post("/api/offers", json={"to": "sam", "title": "Walk the dog", "points": 10}).json()
    t = sam.post(f"/api/offers/{o['id']}/accept").json()["task"]
    sam.post(f"/api/tasks/{t['id']}/done")
    assert "sam finished: Walk the dog" in titles(ntfy_log, "me-topic")
    # not for your own tasks, and not for private ones
    own = task(owner, "Mine", 1)
    owner.post(f"/api/tasks/{own['id']}/done")
    o2 = owner.post("/api/offers", json={"to": "sam", "title": "Gift", "points": 10}).json()
    t2 = sam.post(f"/api/offers/{o2['id']}/accept").json()["task"]
    sam.patch(f"/api/tasks/{t2['id']}", json={"labels": ["private"]})
    sam.post(f"/api/tasks/{t2['id']}/done")
    assert [x for x in titles(ntfy_log, "me-topic") if "finished" in x] == ["sam finished: Walk the dog"]


# --- focus together -----------------------------------------------------------------------------------------------

def test_focus_together_is_seen_and_joined_by_connected_members_only(owner, sam, pat, eve, ntfy_log):
    contact(sam, "me")  # me and sam are connected; pat and eve aren't
    topic(sam, "sam-topic")
    mine = task(owner, "Write report", 5)
    assert owner.post(f"/api/tasks/{mine['id']}/start", json={"minutes": 25, "invite": ["eve"]}).status_code == 403
    s = owner.post(f"/api/tasks/{mine['id']}/start", json={"minutes": 25, "invite": ["sam"]}).json()
    assert s["together"] and s["groupId"] == s["id"]
    assert "me is focusing for 25 minutes" in titles(ntfy_log, "sam-topic")
    g = sam.get("/api/focus").json()["groups"]
    assert [(x["id"], [p["name"] for p in x["people"]], x["joined"]) for x in g] == [(s["id"], ["me"], False)]
    assert pat.get("/api/focus").json()["groups"] == []
    assert sam.get("/api/summary").json()["counts"]["focus"] == 1
    # no task titles for anyone else
    assert "Write report" not in str(g)
    theirs = task(sam, "Taxes", 5)
    assert sam.post(f"/api/focus/{s['id']}/join", json={"taskId": mine["id"]}).status_code == 404  # not their task
    j = sam.post(f"/api/focus/{s['id']}/join", json={"taskId": theirs["id"]}).json()
    assert j["groupId"] == s["id"] and j["taskId"] == theirs["id"] and j["plannedMin"] <= 25
    assert [p["name"] for p in j["with"]] == ["me"]
    assert [p["name"] for p in owner.get("/api/work/current").json()["with"]] == ["sam"]
    assert pat.post(f"/api/focus/{s['id']}/join", json={"taskId": task(pat, "x", 1)["id"]}).status_code == 404
    # each session stays its member's own
    sam.post(f"/api/work/{j['id']}/stop")
    assert owner.get("/api/work/current").json()["with"] == []


def test_a_plain_session_is_nobodys_business(owner, sam):
    contact(sam, "me")
    owner.post(f"/api/tasks/{task(owner, 'Solo', 1)['id']}/start", json={"minutes": 5})
    assert sam.get("/api/focus").json()["groups"] == []


# --- shared templates ---------------------------------------------------------------------------------------------

def test_sharing_a_template_gives_a_copy(owner, sam, eve, ntfy_log):
    task(owner, "Strip beds", 5, project="Reset")
    owner.post("/api/templates", json={"name": "Weekly reset", "project": "Reset"})
    assert owner.post("/api/templates/Weekly reset/share", json={"to": "sam"}).status_code == 403  # sam hasn't added me
    contact(sam, "me")
    topic(sam, "sam-topic")
    r = owner.post("/api/templates/Weekly reset/share", json={"to": "sam"}).json()
    assert r["name"] == "Weekly reset (from me)"
    assert owner.post("/api/templates/Weekly reset/share", json={"to": "sam"}).json()["name"] == "Weekly reset (from me) 2"
    assert "me shared a template: Weekly reset" in titles(ntfy_log, "sam-topic")
    names = [t["name"] for t in sam.get("/api/templates").json()]
    assert names == ["Weekly reset (from me)", "Weekly reset (from me) 2"]
    made = sam.post("/api/templates/Weekly reset (from me)/apply", json={}).json()["tasks"]
    assert [(t["title"], t["userId"]) for t in made] == [("Strip beds", uid(sam))]
    assert eve.get("/api/templates").json() == []


# --- the postponement signal ------------------------------------------------------------------------------------

def test_the_partner_hears_when_a_task_keeps_being_postponed(app, owner, sam, ntfy_log):
    pal = member(app, owner, "pal")
    sam.put("/api/partner", json={"partner": "pal"})
    pal.post("/api/partner/requests/sam/accept")
    topic(pal, "pal-topic")
    t = task(sam, "Dentist", 5, due=soon(1))
    hidden = task(sam, "Rehab", 5, due=soon(1), labels=["private"])
    for i in range(2, 5):
        sam.patch(f"/api/tasks/{t['id']}", json={"due": soon(i * 24)})
        sam.patch(f"/api/tasks/{hidden['id']}", json={"due": soon(i * 24)})
    assert titles(ntfy_log, "pal-topic").count("sam postponed Dentist 3 times") == 1
    assert not any("Rehab" in x for x in titles(ntfy_log, "pal-topic"))
    feed = pal.get("/api/partner/failures").json()["members"][0]["postponed"]
    assert [(x["title"], x["count"]) for x in feed] == [("Dentist", 3)]
    own = sam.get("/api/postponed").json()
    assert {(x["title"], x["private"]) for x in own} == {("Dentist", False), ("Rehab", True)}
    # moving it earlier isn't a postponement
    sam.patch(f"/api/tasks/{t['id']}", json={"due": soon(2)})
    assert pal.get("/api/partner/failures").json()["members"][0]["postponed"][0]["count"] == 3


def test_a_postponement_taken_straight_back_does_not_count(app, owner, sam, ntfy_log):
    pal = member(app, owner, "pal")
    sam.put("/api/partner", json={"partner": "pal"})
    pal.post("/api/partner/requests/sam/accept")
    topic(pal, "pal-topic")
    t = task(sam, "Dentist", 5, due=soon(1))
    sam.patch(f"/api/tasks/{t['id']}", json={"due": soon(48)})  # postponed once
    before = sam.get(f"/api/tasks/{t['id']}").json()["due"]
    sam.patch(f"/api/tasks/{t['id']}", json={"due": soon(72)})  # a second time, by mistake...
    sam.patch(f"/api/tasks/{t['id']}", json={"due": before})    # ...and Undo
    kinds = [e["kind"] for e in sam.get(f"/api/tasks/{t['id']}/activity").json()]
    assert kinds.count("postponed") == 2 and kinds.count("postpone_undone") == 1  # the log keeps both
    sam.patch(f"/api/tasks/{t['id']}", json={"due": soon(96)})  # really the second
    assert not any("postponed" in x for x in titles(ntfy_log, "pal-topic"))
    # moving it back somewhere else isn't an undo: this one counts, the third
    sam.patch(f"/api/tasks/{t['id']}", json={"due": soon(120)})
    sam.patch(f"/api/tasks/{t['id']}", json={"due": soon(30)})
    assert titles(ntfy_log, "pal-topic").count("sam postponed Dentist 3 times") == 1
    assert [x["count"] for x in sam.get("/api/postponed").json()] == [3]
