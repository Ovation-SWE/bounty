"""Version numbers.

API_VERSION covers the app-facing API under /api/v1 (see sdk/openapi.yaml). Keep it additive:
add fields and endpoints, and raise API_VERSION only for a change older SDKs can't read.
"""

import os
import subprocess
from pathlib import Path

API_VERSION = 1


def build() -> str:
    if sha := os.environ.get("GIT_SHA"):
        return sha[:7]
    try:
        root = Path(__file__).resolve().parents[3]
        sha = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=root, capture_output=True,
                             text=True, timeout=2).stdout.strip()
        return sha or "dev"
    except (OSError, subprocess.SubprocessError):
        return "dev"
