"""Runs the offline-capture queue's tests (node --test) as part of pytest. Skipped without node."""

import shutil
import subprocess
from pathlib import Path

import pytest


@pytest.mark.skipif(shutil.which("node") is None, reason="node isn't installed")
def test_capture_queue_js():
    r = subprocess.run(["node", "--test", str(Path(__file__).with_name("capture_queue.test.mjs"))],
                       capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stdout + r.stderr
