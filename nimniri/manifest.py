"""Application and tool-pack manifests."""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from .env import PROJECT_ROOT, error


@dataclass(frozen=True)
class Mapping:
    source: str
    target: str


@dataclass(frozen=True)
class Hook:
    label: str
    cmd: list[str]
    capture: bool = True
    required: bool = True


@dataclass(frozen=True)
class AppManifest:
    id: str
    label: str
    description: str = ""
    category: str = ""
    packages: list[str] = field(default_factory=list)
    command: str | None = None
    mappings: list[Mapping] = field(default_factory=list)
    external: str | None = None
    external_url: str | None = None
    external_size_mb: int | None = None
    external_hint: str = ""
    aliases: list[str] = field(default_factory=list)
    post_install: list[Hook] = field(default_factory=list)
    post_remove: list[Hook] = field(default_factory=list)

    @property
    def has_config(self) -> bool:
        return bool(self.mappings)


@dataclass(frozen=True)
class PackItem:
    id: str
    label: str
    description: str = ""
    packages: list[str] = field(default_factory=list)
    apps: list[str] = field(default_factory=list)
    default: bool = True
    category: str = "其他"
    post_install: list[Hook] = field(default_factory=list)
    post_remove: list[Hook] = field(default_factory=list)


@dataclass(frozen=True)
class PackManifest:
    id: str
    label: str
    description: str = ""
    packages: list[str] = field(default_factory=list)
    apps: list[str] = field(default_factory=list)
    default: bool = True
    items: list[PackItem] = field(default_factory=list)
    post_install: list[Hook] = field(default_factory=list)
    post_remove: list[Hook] = field(default_factory=list)


def _read_toml(path: Path) -> dict:
    with path.open("rb") as handle:
        return tomllib.load(handle)


def _parse_hooks(data: dict, key: str) -> list[Hook]:
    hooks: list[Hook] = []
    raw = data.get(key, [])
    if not isinstance(raw, list):
        raise ValueError(f"{key} 必须是数组")
    for item in raw:
        if not isinstance(item, dict):
            raise ValueError(f"{key} 的每一项必须是表")
        cmd = item.get("cmd")
        if not isinstance(cmd, list) or not cmd or not all(isinstance(x, str) for x in cmd):
            raise ValueError(f"{key}.cmd 必须是非空字符串数组")
        hooks.append(
            Hook(
                label=str(item.get("label") or " ".join(cmd)),
                cmd=list(cmd),
                capture=bool(item.get("capture", True)),
                required=bool(item.get("required", True)),
            )
        )
    return hooks


def _parse_mappings(data: dict) -> list[Mapping]:
    mappings: list[Mapping] = []
    raw = data.get("mappings", [])
    if not isinstance(raw, list):
        raise ValueError("mappings 必须是数组")
    for item in raw:
        if not isinstance(item, dict):
            raise ValueError("mappings 的每一项必须是表")
        source = item.get("source")
        target = item.get("target")
        if not isinstance(source, str) or not isinstance(target, str):
            raise ValueError("mapping 需要 source 和 target 字符串")
        mappings.append(Mapping(source=source, target=target))
    return mappings


def load_apps(root: Path | None = None) -> dict[str, AppManifest]:
    root = root or PROJECT_ROOT
    app_dir = root / "manifests" / "apps"
    apps: dict[str, AppManifest] = {}
    if not app_dir.is_dir():
        return apps
    for path in sorted(app_dir.glob("*.toml")):
        data = _read_toml(path)
        app_id = str(data.get("id") or path.stem)
        if app_id in apps:
            raise ValueError(f"重复的应用 id: {app_id}")
        packages = data.get("packages", [])
        if not isinstance(packages, list) or not all(isinstance(x, str) for x in packages):
            raise ValueError(f"{path.name}: packages 必须是字符串数组")
        aliases = data.get("aliases", [])
        if not isinstance(aliases, list) or not all(isinstance(x, str) for x in aliases):
            aliases = []
        apps[app_id] = AppManifest(
            id=app_id,
            label=str(data.get("label") or app_id),
            description=str(data.get("description") or ""),
            category=str(data.get("category") or ""),
            packages=list(packages),
            command=data.get("command") or None,
            mappings=_parse_mappings(data),
            external=data.get("external") or None,
            external_url=data.get("external_url") or None,
            external_size_mb=data.get("external_size_mb"),
            external_hint=str(data.get("external_hint") or ""),
            aliases=list(aliases),
            post_install=_parse_hooks(data, "post_install"),
            post_remove=_parse_hooks(data, "post_remove"),
        )
    return apps


def _parse_pack_items(data: dict, path: Path) -> list[PackItem]:
    raw = data.get("items", [])
    if not isinstance(raw, list):
        raise ValueError(f"{path.name}: items 必须是数组")
    items: list[PackItem] = []
    seen: set[str] = set()
    for index, entry in enumerate(raw):
        if not isinstance(entry, dict):
            raise ValueError(f"{path.name}: items 的每一项必须是表")
        item_id = str(entry.get("id") or index)
        if item_id in seen:
            raise ValueError(f"{path.name}: 重复的工具包内容 id: {item_id}")
        seen.add(item_id)
        item_packages = entry.get("packages", [])
        item_apps = entry.get("apps", [])
        if not isinstance(item_packages, list) or not all(isinstance(x, str) for x in item_packages):
            raise ValueError(f"{path.name}: {item_id}.packages 必须是字符串数组")
        if not isinstance(item_apps, list) or not all(isinstance(x, str) for x in item_apps):
            raise ValueError(f"{path.name}: {item_id}.apps 必须是字符串数组")
        items.append(
            PackItem(
                id=item_id,
                label=str(entry.get("label") or item_id),
                description=str(entry.get("description") or ""),
                packages=list(item_packages),
                apps=list(item_apps),
                default=bool(entry.get("default", True)),
                category=str(entry.get("category") or "其他"),
                post_install=_parse_hooks(entry, "post_install"),
                post_remove=_parse_hooks(entry, "post_remove"),
            )
        )
    return items


def load_packs(root: Path | None = None) -> dict[str, PackManifest]:
    root = root or PROJECT_ROOT
    pack_dir = root / "manifests" / "packs"
    packs: dict[str, PackManifest] = {}
    if not pack_dir.is_dir():
        return packs
    for path in sorted(pack_dir.glob("*.toml")):
        data = _read_toml(path)
        pack_id = str(data.get("id") or path.stem)
        packages = data.get("packages", [])
        apps = data.get("apps", [])
        if not isinstance(packages, list) or not all(isinstance(x, str) for x in packages):
            raise ValueError(f"{path.name}: packages 必须是字符串数组")
        if not isinstance(apps, list) or not all(isinstance(x, str) for x in apps):
            raise ValueError(f"{path.name}: apps 必须是字符串数组")
        packs[pack_id] = PackManifest(
            id=pack_id,
            label=str(data.get("label") or pack_id),
            description=str(data.get("description") or ""),
            packages=list(packages),
            apps=list(apps),
            default=bool(data.get("default", True)),
            items=_parse_pack_items(data, path),
            post_install=_parse_hooks(data, "post_install"),
            post_remove=_parse_hooks(data, "post_remove"),
        )
    return packs


def pack_items(pack: PackManifest) -> list[PackItem]:
    if pack.items:
        return list(pack.items)
    synthesized: list[PackItem] = []
    for name in pack.packages:
        synthesized.append(PackItem(id=f"pkg:{name}", label=name, packages=[name]))
    for app_id in pack.apps:
        synthesized.append(PackItem(id=f"app:{app_id}", label=app_id, apps=[app_id]))
    return synthesized


def resolve_pack_item_ids(pack: PackManifest, names: list[str]) -> list[PackItem]:
    items = pack_items(pack)
    by_id = {item.id.lower(): item for item in items}
    aliases: dict[str, PackItem] = dict(by_id)
    for item in items:
        aliases[item.label.lower()] = item
        for name in [*item.packages, *item.apps]:
            aliases.setdefault(name.lower(), item)
    selected: list[PackItem] = []
    unknown: list[str] = []
    for name in names:
        item = aliases.get(name.lower())
        if item is None:
            unknown.append(name)
        elif item not in selected:
            selected.append(item)
    if unknown:
        raise ValueError("未知工具包内容: " + ", ".join(unknown))
    return selected


def app_alias_map(apps: dict[str, AppManifest]) -> dict[str, str]:
    mapping: dict[str, str] = {}
    for app in apps.values():
        mapping[app.id.lower()] = app.id
        for alias in app.aliases:
            mapping[alias.lower()] = app.id
    return mapping


def resolve_app_ids(names: list[str], apps: dict[str, AppManifest]) -> list[str]:
    if not names:
        return []
    lowered = [n.lower() for n in names]
    if "all" in lowered:
        return list(apps)
    aliases = app_alias_map(apps)
    result: list[str] = []
    unknown: list[str] = []
    for name in names:
        key = aliases.get(name.lower())
        if not key:
            unknown.append(name)
        elif key not in result:
            result.append(key)
    if unknown:
        raise ValueError("未知应用: " + ", ".join(unknown))
    return result


def validate_manifest_sources(apps: dict[str, AppManifest], root: Path | None = None) -> list[str]:
    root = root or PROJECT_ROOT
    errors: list[str] = []
    for app in apps.values():
        for mapping in app.mappings:
            src = root / mapping.source
            if not src.exists():
                errors.append(f"{app.id}: 配置源不存在: {mapping.source}")
    return errors
