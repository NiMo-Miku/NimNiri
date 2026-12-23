"""按清单部署配置，并记录可安全撤回的托管文件。"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from . import env
from .env import PROJECT_ROOT, sha256_file, write_atomic
from .manifest import AppManifest, Mapping
from .state import State


@dataclass
class DeployResult:
    deployed: list[Path] = field(default_factory=list)
    synced: list[Path] = field(default_factory=list)
    skipped: list[Path] = field(default_factory=list)
    backed_up: list[Path] = field(default_factory=list)
    removed: list[Path] = field(default_factory=list)
    kept: list[Path] = field(default_factory=list)

    @property
    def changed(self) -> bool:
        return bool(self.deployed or self.removed)


def _source_files(mapping: Mapping, root: Path) -> list[tuple[Path, Path]]:
    source = root / mapping.source
    target = env.expand_target(mapping.target)
    if not source.exists():
        raise FileNotFoundError(f"配置源不存在: {mapping.source}")
    if source.is_dir():
        pairs: list[tuple[Path, Path]] = []
        for path in sorted(source.rglob("*")):
            if path.is_symlink():
                relative = path.relative_to(source)
                pairs.append((path, target / relative))
            elif path.is_file():
                relative = path.relative_to(source)
                pairs.append((path, target / relative))
        return pairs
    return [(source, target)]


def _deploy_file(
    source: Path,
    target: Path,
    *,
    app_id: str,
    state: State,
    force: bool,
    dry_run: bool,
    result: DeployResult,
) -> None:
    source_bytes = source.read_bytes()
    source_hash = env.sha256_bytes(source_bytes)
    mode = source.stat().st_mode & 0o777

    if target.exists() or target.is_symlink():
        try:
            target_hash = sha256_file(target) if target.is_file() else ""
        except OSError:
            target_hash = ""
        if target_hash == source_hash:
            result.synced.append(target)
            if not dry_run:
                state.record_managed_file(
                    target,
                    source=str(source),
                    app=app_id,
                    sha256=source_hash,
                    mode=mode,
                )
            return
        if not (target.is_file() or target.is_symlink()):
            result.skipped.append(target)
            env.warn(f"目标不是普通文件，已跳过: {target}")
            return
        if dry_run:
            result.deployed.append(target)
            return
        try:
            backup, _created = env.backup_file(target)
        except OSError as exc:
            result.skipped.append(target)
            env.warn(f"原配置备份失败，已跳过: {target}: {exc}")
            return
        result.backed_up.append(backup)
        env.info(f"已备份原配置: {target} -> {backup}")

    if dry_run:
        result.deployed.append(target)
        return

    if source.is_symlink():
        if target.is_symlink() or target.exists():
            target.unlink()
        target.parent.mkdir(parents=True, exist_ok=True)
        os.symlink(os.readlink(source), target)
        deployed_hash = env.sha256_bytes(target.read_bytes())
    else:
        write_atomic(target, source_bytes, mode=mode)
        deployed_hash = source_hash
    state.record_managed_file(
        target,
        source=str(source),
        app=app_id,
        sha256=deployed_hash,
        mode=mode,
    )
    result.deployed.append(target)


def deploy_app(
    app: AppManifest,
    *,
    state: State | None = None,
    force: bool = False,
    dry_run: bool = False,
    root: Path | None = None,
    save: bool = True,
) -> DeployResult:
    root = root or PROJECT_ROOT
    state = state or State.load()
    result = DeployResult()
    for mapping in app.mappings:
        for source, target in _source_files(mapping, root):
            _deploy_file(
                source,
                target,
                app_id=app.id,
                state=state,
                force=force,
                dry_run=dry_run,
                result=result,
            )
    if save and not dry_run:
        state.save()
    return result


def _managed_roots(app: AppManifest) -> list[Path]:
    roots: list[Path] = []
    for mapping in app.mappings:
        target = env.expand_target(mapping.target)
        source = PROJECT_ROOT / mapping.source
        if source.is_dir():
            roots.append(target)
        else:
            roots.append(target.parent)
    return roots


def _remove_empty_parents(path: Path, roots: list[Path]) -> None:
    home = env.home_dir()
    parent = path.parent
    while parent != home and parent.parent != parent:
        if roots and not any(parent == root or root in parent.parents for root in roots):
            break
        try:
            parent.rmdir()
        except OSError:
            break
        parent = parent.parent


def off_app(
    app: AppManifest,
    *,
    state: State | None = None,
    purge: bool = False,
    dry_run: bool = False,
    save: bool = True,
) -> DeployResult:
    state = state or State.load()
    result = DeployResult()
    managed = state.managed_for_app(app.id)
    roots = _managed_roots(app)
    for path_text, record in list(managed.items()):
        path = Path(path_text)
        if not path.exists() and not path.is_symlink():
            if not dry_run:
                state.remove_managed_file(path)
            continue
        try:
            current_hash = sha256_file(path) if path.is_file() else ""
        except OSError:
            current_hash = ""
        modified = current_hash != record.get("sha256")
        if modified and not purge:
            result.kept.append(path)
            env.warn(f"文件已被用户修改，保留不删除: {path}")
            continue
        if dry_run:
            result.removed.append(path)
            continue
        try:
            path.unlink()
        except OSError as exc:
            env.warn(f"删除失败: {path}: {exc}")
            continue
        state.remove_managed_file(path)
        result.removed.append(path)
        _remove_empty_parents(path, roots)
    if save and not dry_run:
        state.save()
    return result


def summarize_deploy(result: DeployResult) -> str:
    parts = []
    if result.deployed:
        parts.append(f"写入 {len(result.deployed)}")
    if result.backed_up:
        parts.append(f"备份 {len(result.backed_up)}")
    if result.synced:
        parts.append(f"一致 {len(result.synced)}")
    if result.skipped:
        parts.append(f"跳过 {len(result.skipped)}")
    if result.removed:
        parts.append(f"删除 {len(result.removed)}")
    if result.kept:
        parts.append(f"保留用户修改 {len(result.kept)}")
    return "，".join(parts) if parts else "无文件变更"
