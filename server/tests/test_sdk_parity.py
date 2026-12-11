"""SDK parity: sdk/openapi.yaml matches the server's /api/v1 routes, and the JS and Python SDKs call the same ones.

Read as text (no YAML dependency): paths are the contract's two-space keys, methods its four-space keys.
"""

import re
from pathlib import Path

from bounty.app import create_app

ROOT = Path(__file__).resolve().parents[2]
SDK = ROOT / "sdk"


def _norm(path: str) -> str:
    return re.sub(r"\{[^}]+\}", "{}", path)


def _contract() -> set[tuple[str, str]]:
    ops, path = set(), None
    for line in (SDK / "openapi.yaml").read_text().splitlines():
        if m := re.match(r"^  (/api/v1/\S+):\s*$", line):
            path = _norm(m.group(1))
        elif path and (m := re.match(r"^    (get|post|put|patch|delete):", line)):
            ops.add((m.group(1).upper(), path))
        elif re.match(r"^\S", line):
            path = None
    return ops


def _server(tmp_path) -> set[tuple[str, str]]:
    paths = create_app(tmp_path / "b.db", run_scheduler=False).openapi()["paths"]
    return {(m.upper(), _norm(p)) for p, ms in paths.items() if p.startswith("/api/v1/") for m in ms}


def _calls(text: str) -> set[tuple[str, str]]:
    """Each `_req("METHOD", <prefix>/path...)` call, with interpolated segments as {}."""
    out = set()
    for method, rest in re.findall(r'_req\(\s*"(GET|POST|PUT|PATCH|DELETE)",\s*[`f]?"?\$?\{[^}]*prefix\}([^`"]*)', text):
        out.add((method, "/api/v1" + _norm(re.sub(r"\$\{[^}]*\}", "{x}", rest))))
    return out


def test_contract_matches_the_server(tmp_path):
    assert _contract() == _server(tmp_path)


def test_both_sdks_call_the_same_endpoints_all_in_the_contract():
    js = _calls((SDK / "js/src/bounty.js").read_text())
    py = _calls("\n".join(p.read_text() for p in (SDK / "python/src/bounty_sdk").glob("*.py")))
    assert js and js == py, f"JS only: {js - py}; Python only: {py - js}"
    assert js <= _contract()
