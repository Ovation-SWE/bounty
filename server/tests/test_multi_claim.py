"""Bounties more than one person can claim, or one person more than once (board.py: `slots`, `perPerson`)."""

import pytest

from conftest import contact, member


@pytest.fixture
def sam(app, owner):
    c = member(app, owner, "sam")
    contact(c, "me")
    return c


@pytest.fixture
def pat(app, owner):
    c = member(app, owner, "pat")
    contact(c, "me")
    return c


def post(owner, **kw):
    r = owner.post("/api/board", json={"title": "Wash a car", "points": 10, **kw})
    assert r.status_code == 200, r.text
    return r.json()


def claim(c, pid):
    return c.post(f"/api/board/{pid}/claim")


def test_a_post_with_slots_takes_that_many_claims(owner, sam, pat, ntfy_log):
    p = post(owner, slots=2)
    assert (p["slots"], p["perPerson"], p["claimCount"], p["status"]) == (2, 1, 0, "open")
    assert claim(sam, p["id"]).status_code == 200
    again = claim(sam, p["id"])
    assert again.status_code == 409 and "already claimed" in again.json()["detail"]
    seen = pat.get("/api/board").json()["open"][0]
    assert seen["canClaim"] and seen["claimCount"] == 1 and seen["claimers"] == ["sam"]
    r = claim(pat, p["id"]).json()
    assert r["post"]["status"] == "claimed" and r["post"]["claimCount"] == 2 and r["task"]["offeredBy"] == "me"
    mine = owner.get("/api/board").json()["mine"][0]
    assert sorted(mine["claimers"]) == ["pat", "sam"]
    assert [t["title"] for t in sam.get("/api/tasks").json()] == ["Wash a car"]


def test_claiming_again_after_finishing_the_last_one(owner, sam):
    p = post(owner, slots=0, perPerson=0)  # as often as anyone likes
    t = claim(sam, p["id"]).json()["task"]
    r = claim(sam, p["id"])
    assert r.status_code == 409 and "Finish the one" in r.json()["detail"]
    assert not sam.get("/api/board").json()["open"][0]["canClaim"]
    assert sam.get("/api/summary").json()["counts"]["board"] == 0
    assert sam.post(f"/api/tasks/{t['id']}/done").status_code == 200
    assert sam.get("/api/summary").json()["counts"]["board"] == 1
    r = claim(sam, p["id"]).json()
    assert r["post"]["status"] == "open" and r["post"]["claimCount"] == 2 and r["post"]["myClaims"] == 2


def test_per_person_limits_one_member(owner, sam):
    p = post(owner, slots=10, perPerson=2)
    for _ in range(2):
        t = claim(sam, p["id"]).json()["task"]
        sam.post(f"/api/tasks/{t['id']}/done")
    r = claim(sam, p["id"])
    assert r.status_code == 409 and "as many times" in r.json()["detail"]


def test_withdrawing_keeps_the_claims_made(owner, sam, pat):
    p = post(owner, slots=3)
    claim(sam, p["id"])
    assert owner.post(f"/api/board/{p['id']}/withdraw").json()["status"] == "withdrawn"
    assert claim(pat, p["id"]).status_code == 409
    assert len(sam.get("/api/tasks").json()) == 1


@pytest.mark.parametrize("bad", [{"slots": -1}, {"slots": 1001}, {"perPerson": "x"}, {"slots": True}])
def test_bad_counts_are_refused(owner, bad):
    assert owner.post("/api/board", json={"title": "x", "points": 1, **bad}).status_code == 400


def test_a_given_task_is_claimed_once(owner, sam):
    t = owner.post("/api/tasks", json={"title": "Fix bike", "points": 5}).json()
    p = owner.post(f"/api/tasks/{t['id']}/give", json={"to": "anyone"}).json()["post"]
    assert (p["slots"], p["perPerson"]) == (1, 1)


def test_a_shared_projects_posts_say_who_may_claim_them(owner, sam):
    p = owner.post("/api/projects", json={"name": "House"}).json()
    assert owner.post(f"/api/projects/{p['id']}/members", json={"member": "sam"}).status_code == 200
    post(owner, projectId=p["id"], slots=2)
    seen = sam.get(f"/api/projects/{p['id']}/shared").json()["posts"][0]
    assert seen["canClaim"] and seen["myClaims"] == 0 and seen["slots"] == 2
    assert claim(sam, seen["id"]).status_code == 200
    seen = sam.get(f"/api/projects/{p['id']}/shared").json()["posts"][0]
    assert not seen["canClaim"] and seen["why"] == "You already claimed this." and seen["claimCount"] == 1
