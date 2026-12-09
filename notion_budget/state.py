"""Non-secret local state: per-Item sync cursors, institution and account names.

Access tokens are secrets and live in .env (see config.Settings).
"""

from __future__ import annotations

import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


class State:
    def __init__(self, path: Path):
        self.path = path
        self._removed: set[str] = set()
        self.data: dict[str, Any] = {"items": {}}
        if path.exists():
            self.data = json.loads(path.read_text() or "{}")
            self.data.setdefault("items", {})

    @property
    def items(self) -> dict[str, dict[str, Any]]:
        return self.data["items"]

    def item(self, item_id: str) -> dict[str, Any]:
        return self.items.setdefault(item_id, {"cursor": "", "institution": None, "accounts": {}})

    def add_item(self, item_id: str, institution: str | None) -> None:
        item = self.item(item_id)
        item["institution"] = institution
        item.setdefault("linked_at", datetime.now(timezone.utc).isoformat(timespec="seconds"))

    def remove_item(self, item_id: str) -> None:
        self.items.pop(item_id, None)
        self._removed.add(item_id)

    def cursor(self, item_id: str) -> str:
        return self.item(item_id).get("cursor") or ""

    def set_cursor(self, item_id: str, cursor: str) -> None:
        item = self.item(item_id)
        item["cursor"] = cursor
        item["last_synced_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")

    def save(self) -> None:
        # Another process (e.g. `link` while a sync runs) may have added an item
        # since we loaded: keep those instead of overwriting them.
        if self.path.exists():
            try:
                on_disk = json.loads(self.path.read_text() or "{}").get("items", {})
            except ValueError:
                on_disk = {}
            for item_id, item in on_disk.items():
                if item_id not in self.items and item_id not in self._removed:
                    self.items[item_id] = item
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=self.path.parent, prefix=".state-", suffix=".json")
        with os.fdopen(fd, "w") as f:
            json.dump(self.data, f, indent=2, sort_keys=True)
        os.replace(tmp, self.path)
