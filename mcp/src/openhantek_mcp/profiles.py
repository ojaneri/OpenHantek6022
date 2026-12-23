"""Named configuration profiles, persisted as JSON next to the captures."""
from __future__ import annotations

import json
import re
from pathlib import Path

_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")


class ProfileStore:
    def __init__(self, path: str | Path):
        self.path = Path(path)

    def _load_all(self) -> dict:
        if not self.path.exists():
            return {}
        try:
            data = json.loads(self.path.read_text())
            return data if isinstance(data, dict) else {}
        except ValueError:
            return {}

    def _save_all(self, data: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(data, indent=2, sort_keys=True))

    @staticmethod
    def _check(name: str) -> None:
        if not _NAME.match(name):
            raise ValueError("profile name must be 1-64 chars of [A-Za-z0-9_.-]")

    def save(self, name: str, config: dict) -> dict:
        self._check(name)
        data = self._load_all()
        data[name] = config
        self._save_all(data)
        return {"name": name, "profiles": sorted(data)}

    def load(self, name: str) -> dict:
        self._check(name)
        data = self._load_all()
        if name not in data:
            raise ValueError(f"profile {name!r} not found; have {sorted(data)}")
        return data[name]

    def list(self) -> list[str]:
        return sorted(self._load_all())

    def delete(self, name: str) -> dict:
        self._check(name)
        data = self._load_all()
        data.pop(name, None)
        self._save_all(data)
        return {"deleted": name, "profiles": sorted(data)}
