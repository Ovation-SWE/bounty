"""Where the SDK keeps the cached wallet and the queue of unsent spends between runs."""

import json
import os
import threading
from pathlib import Path
from typing import Protocol


class Store(Protocol):
    def load(self) -> dict: ...
    def save(self, state: dict) -> None: ...


class MemoryStore:
    def __init__(self, state: dict | None = None):
        self.state = state or {}

    def load(self) -> dict:
        return json.loads(json.dumps(self.state))

    def save(self, state: dict) -> None:
        self.state = json.loads(json.dumps(state))


class FileStore:
    """A JSON file, written atomically."""

    def __init__(self, path: str | os.PathLike):
        self.path = Path(path).expanduser()
        self._lock = threading.Lock()

    def load(self) -> dict:
        try:
            return json.loads(self.path.read_text())
        except (OSError, ValueError):
            return {}

    def save(self, state: dict) -> None:
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(self.path.suffix + ".tmp")
            tmp.write_text(json.dumps(state))
            os.replace(tmp, self.path)
