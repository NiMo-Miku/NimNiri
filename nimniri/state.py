"""Persistent state for deployed files and packages installed by NimNiri."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .env import now_iso, state_dir, state_file, write_atomic


def default_state() -> dict[str, Any]:
    return {
        "version": 1,
        "managed_files": {},
        "installed_packages": {},
        "packs": {},
        "tool_bins": [],
        "install_roots": [],
    }


class State:
    def __init__(self, data: dict[str, Any] | None = None):
        self.data = data if data is not None else default_state()
        self.data.setdefault("version", 1)
        self.data.setdefault("managed_files", {})
        self.data.setdefault("installed_packages", {})
        self.data.setdefault("packs", {})
        self.data.setdefault("tool_bins", [])
        self.data.setdefault("install_roots", [])

    @classmethod
    def load(cls) -> "State":
        path = state_file()
        if not path.is_file():
            return cls()
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                raise ValueError("状态文件格式错误")
            return cls(data)
        except Exception:
            return cls()

    def save(self) -> None:
        path = state_file()
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(self.data, ensure_ascii=False, indent=2)
        write_atomic(path, (payload + "\n").encode("utf-8"), mode=0o600)

    @property
    def managed_files(self) -> dict[str, dict[str, Any]]:
        return self.data["managed_files"]

    @property
    def installed_packages(self) -> dict[str, dict[str, Any]]:
        return self.data["installed_packages"]

    @property
    def packs(self) -> dict[str, dict[str, Any]]:
        return self.data["packs"]

    def record_managed_file(
        self,
        path: str | Path,
        *,
        source: str,
        app: str,
        sha256: str,
        mode: int | None = None,
    ) -> None:
        record: dict[str, Any] = {
            "source": source,
            "app": app,
            "sha256": sha256,
            "deployed_at": now_iso(),
        }
        if mode is not None:
            record["mode"] = mode
        self.managed_files[str(path)] = record

    def remove_managed_file(self, path: str | Path) -> None:
        self.managed_files.pop(str(path), None)

    def managed_for_app(self, app_id: str) -> dict[str, dict[str, Any]]:
        return {
            path: record
            for path, record in self.managed_files.items()
            if record.get("app") == app_id
        }

    def record_package(self, package: str, *, source: str, app: str | None = None) -> None:
        self.installed_packages[package] = {
            "source": source,
            "app": app or "",
            "installed_at": now_iso(),
        }

    def remove_package(self, package: str) -> None:
        self.installed_packages.pop(package, None)

    def record_pack(
        self,
        pack_id: str,
        packages: list[str],
        apps: list[str],
        items: list[str] | None = None,
    ) -> None:
        record: dict[str, Any] = {
            "packages": list(packages),
            "apps": list(apps),
            "installed_at": now_iso(),
        }
        if items is not None:
            record["items"] = list(items)
        self.packs[pack_id] = record

    def remove_pack(self, pack_id: str) -> None:
        self.packs.pop(pack_id, None)
