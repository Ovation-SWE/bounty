"""Checks on the web app's files that need no browser."""

import re
from pathlib import Path

STATIC = Path(__file__).parent.parent / "src" / "bounty" / "static"
MODULES = sorted(p for p in STATIC.rglob("*.js") if p.name != "sw.js")


def test_the_service_worker_precaches_every_module():
    shell = set(re.findall(r'"(/[^"]+)"', (STATIC / "sw.js").read_text().split("];")[0]))
    missing = {"/" + p.relative_to(STATIC).as_posix() for p in MODULES} - shell
    assert not missing, f"add to SHELL in sw.js: {sorted(missing)}"


def _imports(p: Path, pattern: str) -> list[Path]:
    return [STATIC / spec.lstrip("/") if spec.startswith("/") else (p.parent / spec).resolve()
            for spec in re.findall(pattern, p.read_text(), re.M)]


ALWAYS = r'^(?:import|export) (?:[^;]*? from )?"([^"]+)";'  # loaded along with the module
LATER = r'\bimport\("([^"]+)"\)'  # loaded when asked for


def test_every_import_resolves():
    for p in MODULES:
        for target in _imports(p, ALWAYS) + _imports(p, LATER):
            assert target.is_file(), f"{p.relative_to(STATIC)} imports missing {target}"


def test_the_page_preloads_exactly_what_the_app_starts_with():
    """Without these the browser finds the modules one import at a time, a round trip per level."""
    todo, need = [STATIC / "app.js"], set()
    while todo:
        p = todo.pop()
        if p not in need:
            need.add(p)
            todo += _imports(p, ALWAYS)
    have = re.findall(r'rel="modulepreload" href="([^"]+)"', (STATIC / "index.html").read_text())
    assert sorted(have) == sorted("/" + p.relative_to(STATIC).as_posix() for p in need)


def test_screens_that_load_later_stay_out_of_the_start():
    """A static import of one of these from anywhere in the start pulls the whole screen back in."""
    first = set(re.findall(r'rel="modulepreload" href="([^"]+)"', (STATIC / "index.html").read_text()))
    later = {"/" + p.relative_to(STATIC).as_posix() for p in _imports(STATIC / "app.js", LATER)}
    assert len(later) > 5 and not later & first


def test_the_service_worker_is_named_after_the_files(client):
    text = client.get("/sw.js").text
    assert "__VERSION__" not in text and re.search(r'CACHE = "bounty-[0-9a-f]{8,}"', text)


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
