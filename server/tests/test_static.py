"""Checks on the web app's files that need no browser."""

import re
from pathlib import Path

STATIC = Path(__file__).parent.parent / "src" / "bounty" / "static"
MODULES = sorted(p for p in STATIC.rglob("*.js") if p.name != "sw.js")


def test_the_service_worker_precaches_every_module():
    shell = set(re.findall(r'"(/[^"]+)"', (STATIC / "sw.js").read_text().split("];")[0]))
    missing = {"/" + p.relative_to(STATIC).as_posix() for p in MODULES} - shell
    assert not missing, f"add to SHELL in sw.js: {sorted(missing)}"


def test_every_import_resolves():
    for p in MODULES:
        for spec in re.findall(r'^import .*? from "([^"]+)";', p.read_text(), re.M):
            target = STATIC / spec.lstrip("/") if spec.startswith("/") else (p.parent / spec).resolve()
            assert target.is_file(), f"{p.relative_to(STATIC)} imports missing {spec}"


def test_no_html_from_strings():
    """User text goes through textContent (the h() helper), never innerHTML."""
    for p in MODULES:
        text = p.read_text()
        for bad in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write"):
            assert bad not in text, f"{p.relative_to(STATIC)} uses {bad}"


def test_static_files_are_revalidated(client):
    r = client.get("/app.js")
    assert r.status_code == 200 and r.headers["cache-control"] == "no-cache" and r.headers.get("etag")
    assert client.get("/app.js", headers={"If-None-Match": r.headers["etag"]}).status_code == 304
