"""无残留卸载：配置撤回、残留路径清理、AUR 缓存清理与工具自卸载。"""

from __future__ import annotations

import shutil
from dataclasses import dataclass, field
from pathlib import Path

from . import deploy, dms, env, installer, packages
from .env import PROJECT_ROOT
from .manifest import AppManifest, PackManifest, load_apps, load_packs, pack_items
from .state import State

RESIDUE_PATHS: dict[str, list[str]] = {
    "niri": ["~/.config/niri", "~/.cache/niri"],
    "dms": [
        "~/.config/dms",
        "~/.cache/dms",
        "~/.cache/quickshell",
        "~/.local/state/dms",
        "~/.config/niri/dms",
        "~/.config/systemd/user/niri.service.wants/dms.service",
    ],
    "fcitx5": ["~/.config/fcitx5", "~/.local/share/fcitx5", "~/.cache/fcitx5"],
    "flclash": [
        "~/.local/share/com.follow.clash",
        "~/.config/flclash",
        "~/.cache/flclash",
    ],
    "magpie": [
        "~/.local/bin/magpie",
        "~/.config/magpie",
        "~/.local/share/magpie",
        "~/.local/state/magpie",
        "~/.cache/magpie",
        "~/.local/share/applications/magpie.desktop",
        "~/.config/autostart/magpie.desktop",
    ],
    "luciole": ["~/.config/luciole", "~/.cache/luciole", "~/.local/state/luciole"],
    "matugen": ["~/.config/matugen", "~/.cache/matugen"],
}

PACKAGE_TO_APP: dict[str, str] = {
    "niri": "niri",
    "niri-git": "niri",
    "dux-shell": "dms",
    "dux-greeter-bin": "dms-greeter",
    "dux-qt-runtime": "dms-greeter",
    "greetd": "dms-greeter",
    "fcitx5": "fcitx5",
    "fcitx5-rime": "fcitx5",
    "rime-ice-git": "fcitx5",
    "flclash": "flclash",
    "flclash-bin": "flclash",
    "luciole": "luciole",
    "luciole-git": "luciole",
    "matugen": "matugen",
    "magpie": "magpie",
}


@dataclass
class CleanupReport:
    removed: list[Path] = field(default_factory=list)
    unknown: list[Path] = field(default_factory=list)
    failed: list[Path] = field(default_factory=list)


def _package_aliases(packages_list: list[str]) -> set[str]:
    aliases: set[str] = set()
    for name in packages_list:
        aliases.add(name)
        if name in PACKAGE_TO_APP:
            aliases.add(PACKAGE_TO_APP[name])
        for suffix in ("-bin", "-git", "-wayland-fix"):
            if name.endswith(suffix):
                alias = name[: -len(suffix)]
                aliases.add(alias)
                if alias in PACKAGE_TO_APP:
                    aliases.add(PACKAGE_TO_APP[alias])
    return aliases


def _known_residue_paths(packages_list: list[str]) -> list[Path]:
    paths: list[Path] = []
    seen: set[Path] = set()
    for alias in _package_aliases(packages_list):
        for raw in RESIDUE_PATHS.get(alias, []):
            path = env.expand_target(raw)
            if path not in seen:
                seen.add(path)
                paths.append(path)
    return paths


def _aur_cache_paths(packages_list: list[str]) -> list[Path]:
    cache = env.xdg_cache_home()
    paths: list[Path] = []
    for package in packages_list:
        paths.append(cache / "paru" / "clone" / package)
        paths.append(cache / "yay" / package)
    return paths


def _scan_unknown_residue(packages_list: list[str]) -> list[Path]:
    known = set(_known_residue_paths(packages_list))
    known_names = _package_aliases(packages_list)
    roots = [
        env.xdg_config_home(),
        env.xdg_cache_home(),
        env.xdg_data_home(),
        env.xdg_state_home(),
    ]
    found: list[Path] = []
    seen: set[Path] = set()
    for root in roots:
        if not root.is_dir():
            continue
        try:
            children = list(root.iterdir())
        except OSError:
            continue
        for child in children:
            name = child.name
            if name in known_names or any(
                alias and (name.startswith(alias + ".") or name.startswith(alias + "-"))
                for alias in known_names
            ):
                if child not in known and child not in seen:
                    seen.add(child)
                    found.append(child)
    return found


def preview_residue(packages_list: list[str]) -> CleanupReport:
    report = CleanupReport()
    candidates = _known_residue_paths(packages_list) + _aur_cache_paths(packages_list)
    seen: set[Path] = set()
    for path in candidates:
        if path in seen:
            continue
        seen.add(path)
        if path.exists() or path.is_symlink():
            report.removed.append(path)
    report.unknown = _scan_unknown_residue(packages_list)
    return report


def _remove_path(path: Path) -> bool:
    try:
        if path.is_symlink() or path.is_file():
            path.unlink()
        elif path.is_dir():
            shutil.rmtree(path)
        else:
            return False
        return True
    except OSError:
        return False


def cleanup_package_residue(
    packages_list: list[str],
    *,
    assume_yes: bool = False,
    dry_run: bool = False,
) -> CleanupReport:
    report = preview_residue(packages_list)
    if report.unknown:
        env.warn("发现未识别的疑似残留路径（不会自动删除）：")
        for path in report.unknown:
            print(f"  - {path}")
    if not report.removed:
        return report
    print("将清理以下残留路径：")
    for path in report.removed:
        print(f"  - {path}")
    if not dry_run and not env.confirm("确认清理这些残留路径？", default=True, assume_yes=assume_yes):
        report.removed = []
        return report
    if dry_run:
        return report
    removed: list[Path] = []
    for path in list(report.removed):
        if _remove_path(path):
            removed.append(path)
        else:
            report.failed.append(path)
    report.removed = removed
    return report


def uninstall_app(
    app: AppManifest,
    *,
    remove_packages: bool = False,
    purge: bool = False,
    assume_yes: bool = False,
    dry_run: bool = False,
    state: State | None = None,
) -> bool:
    state = state or State.load()
    if dry_run:
        env.info(f"[计划] 撤回 {app.label} 的托管配置")
        if app.id == "dms":
            dms.uninstall_dms(dry_run=True)
        elif app.id == "dms-greeter":
            dms.uninstall_dms_greeter(dry_run=True)
        for hook in app.post_remove:
            env.info(f"[计划] {hook.label}: {env.format_cmd(hook.cmd)}")
        if remove_packages:
            env.info("[计划] 卸载软件包: " + ", ".join(app.packages))
        if purge:
            env.info("[计划] 强制清理全部配置与残留")
        return True

    if app.id == "dms":
        if not dms.uninstall_dms():
            env.warn("DMS 会话自启链接清理未完全成功")
    elif app.id == "dms-greeter":
        dms.uninstall_dms_greeter(purge=purge or remove_packages)

    if app.post_remove:
        installer.run_hooks(app.id, app.post_remove, assume_yes=assume_yes)

    deploy_result = deploy.off_app(app, state=state, purge=purge, save=False)
    if deploy_result.removed:
        env.ok(f"已撤回 {len(deploy_result.removed)} 个托管配置文件")
    if deploy_result.kept:
        env.warn(f"保留了 {len(deploy_result.kept)} 个用户修改过的文件（--purge 可强制清理）")

    if remove_packages:
        installed = [pkg for pkg in app.packages if packages.package_installed(pkg)]
        if installed:
            chain = packages.preview_remove(installed)
            print("将卸载以下软件包及其依赖链：")
            for name in chain:
                print(f"  - {name}")
            if not env.confirm("确认卸载？", default=False, assume_yes=assume_yes):
                state.save()
                return False
            success = packages.remove_packages(installed, assume_yes=True)
            if success:
                env.ok("软件包已卸载")
                for pkg in installed:
                    state.remove_package(pkg)
            else:
                env.error("软件包卸载失败")
                state.save()
                return False
        cleanup_package_residue(
            [*installed, app.id],
            assume_yes=True,
            dry_run=False,
        )
    elif purge:
        cleanup_package_residue([app.id], assume_yes=True, dry_run=False)

    state.save()
    return True


def _protected_packages(remaining_packs: list[PackManifest], apps: dict[str, AppManifest]) -> set[str]:
    protected: set[str] = set()
    for pack in remaining_packs:
        protected.update(pack.packages)
        for app_id in pack.apps:
            app = apps.get(app_id)
            if app:
                protected.update(app.packages)
    return protected


def uninstall_pack(
    pack: PackManifest,
    *,
    packs: dict[str, PackManifest] | None = None,
    apps: dict[str, AppManifest] | None = None,
    assume_yes: bool = False,
    dry_run: bool = False,
    state: State | None = None,
) -> bool:
    packs = packs or load_packs()
    apps = apps or load_apps()
    state = state or State.load()
    if dry_run:
        env.info(f"[计划] 停用工具包 {pack.label}")
        for hook in pack.post_remove:
            env.info(f"[计划] {hook.label}: {env.format_cmd(hook.cmd)}")
        return True

    record = state.packs.get(pack.id, {})
    recorded_items = list(record.get("items", []))
    item_by_id = {item.id: item for item in pack_items(pack)}
    selected_items = [item_by_id[item_id] for item_id in recorded_items if item_id in item_by_id]
    if recorded_items:
        hooks = list(pack.post_remove) + [hook for item in selected_items for hook in item.post_remove]
        recorded_apps = list(record.get("apps", []))
    else:
        hooks = list(pack.post_remove) + [hook for item in pack.items for hook in item.post_remove]
        recorded_apps = list(pack.apps)
    installer.run_hooks(f"pack:{pack.id}", hooks, assume_yes=assume_yes)
    other_ids = [pack_id for pack_id in state.packs if pack_id != pack.id]
    remaining_packs = [packs[pack_id] for pack_id in other_ids if pack_id in packs]
    protected = _protected_packages(remaining_packs, apps)

    for app_id in recorded_apps:
        app = apps.get(app_id)
        if not app:
            continue
        if app_id not in {
            candidate
            for remaining in remaining_packs
            for candidate in remaining.apps
        }:
            deploy.off_app(app, state=state, purge=False, save=False)
            installed = [pkg for pkg in app.packages if packages.package_installed(pkg)]
            removable = [pkg for pkg in installed if pkg not in protected]
            if removable and env.confirm(
                f"卸载不再被其他工具包使用的软件包: {', '.join(removable)}？",
                default=False,
                assume_yes=assume_yes,
            ):
                if not packages.remove_packages(removable, assume_yes=True):
                    state.save()
                    return False
                for pkg in removable:
                    state.remove_package(pkg)
                cleanup_package_residue(removable, assume_yes=True)

    recorded = record.get("packages", [])
    removable = [
        pkg
        for pkg in recorded
        if pkg not in protected and packages.package_installed(pkg)
    ]
    if removable and env.confirm(
        f"卸载工具包记录的软件包: {', '.join(removable)}？",
        default=False,
        assume_yes=assume_yes,
    ):
        if not packages.remove_packages(removable, assume_yes=True):
            state.save()
            return False
        for pkg in removable:
            state.remove_package(pkg)
        cleanup_package_residue(removable, assume_yes=True)

    state.remove_pack(pack.id)
    state.save()
    return True


def _remove_wrapper(path: Path) -> bool:
    if not path.exists() and not path.is_symlink():
        return False
    if path.is_symlink():
        target = path.resolve(strict=False)
        if PROJECT_ROOT not in target.parents and target != PROJECT_ROOT:
            return False
        try:
            path.unlink()
            return True
        except OSError:
            return False
    try:
        head = path.read_text(encoding="utf-8", errors="replace").splitlines()[:5]
    except OSError:
        return False
    if any("# nimniri" in line.lower() for line in head):
        try:
            path.unlink()
            return True
        except OSError:
            return False
    return False


def _remove_install_root(path: Path) -> bool:
    if path.is_symlink() or not path.is_dir():
        return False
    if not (path / "nimniri" / "__init__.py").is_file():
        return False
    try:
        shutil.rmtree(path)
    except OSError:
        return False
    try:
        path.parent.rmdir()
    except OSError:
        pass
    return True


def remove_marked_pacman_configs() -> list[Path]:
    removed: list[Path] = []
    pacman_dir = env.xdg_config_home() / "pacman"
    for name in ("makepkg.conf", "makepkg-gitconfig"):
        path = pacman_dir / name
        if path.is_symlink() or not path.is_file():
            continue
        try:
            content = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if "# nimniri" in content.lower():
            try:
                path.unlink()
                removed.append(path)
            except OSError:
                pass
    try:
        pacman_dir.rmdir()
    except OSError:
        pass
    return removed


def self_uninstall(
    *,
    purge: bool = False,
    assume_yes: bool = False,
    prefix_bin: Path | None = None,
    state: State | None = None,
) -> dict[str, list[str]]:
    state = state or State.load()
    apps = load_apps()
    packs = load_packs()
    report: dict[str, list[str]] = {
        "wrappers": [],
        "roots": [],
        "configs": [],
        "apps": [],
        "packages": [],
        "backups": [],
        "unknown_residue": [],
        "failed": [],
    }
    bin_dirs = {prefix_bin or (env.home_dir() / ".local" / "bin")}
    bin_dirs.update(Path(path) for path in state.data.get("tool_bins", []) if isinstance(path, str))
    for bin_dir in sorted(bin_dirs):
        for name in ("nimniri", "npac", "npacu", "sysup", "pac-gh-dl"):
            if _remove_wrapper(bin_dir / name):
                report["wrappers"].append(str(bin_dir / name))
    for path in remove_marked_pacman_configs():
        report["configs"].append(str(path))

    cleanup_apps = purge
    cleanup_packages = purge
    if not purge and not assume_yes and env.is_tty():
        cleanup_apps = env.confirm(
            "是否同时清理 NimNiri 部署的应用配置？（用户修改过的文件会保留）",
            default=False,
        )
        cleanup_packages = env.confirm(
            "是否卸载由 NimNiri 记录安装的软件包？",
            default=False,
        )

    affected_apps = {
        str(record.get("app"))
        for record in state.managed_files.values()
        if record.get("app")
    }
    affected_apps.update(
        str(record.get("app"))
        for record in state.installed_packages.values()
        if record.get("app") and not str(record.get("app")).startswith("pack:")
    )
    if purge:
        for pack_id in list(state.packs):
            pack = packs.get(pack_id)
            if pack and pack.post_remove:
                installer.run_hooks(
                    f"pack:{pack_id}",
                    pack.post_remove,
                    assume_yes=True,
                )
        for app_id in sorted(affected_apps):
            app = apps.get(app_id)
            if app and app.post_remove:
                installer.run_hooks(app_id, app.post_remove, assume_yes=True)

    if cleanup_apps:
        for app_id in list({record.get("app") for record in state.managed_files.values()}):
            app = apps.get(str(app_id))
            if not app:
                continue
            result = deploy.off_app(app, state=state, purge=purge, save=False)
            if result.removed or result.kept:
                report["apps"].append(app_id)
    if cleanup_packages:
        installed = [pkg for pkg in state.installed_packages if packages.package_installed(pkg)]
        if installed:
            if not packages.remove_packages(installed, assume_yes=True):
                report["failed"].extend(installed)
                state.save()
                return report
            remaining = [pkg for pkg in installed if packages.package_installed(pkg)]
            if remaining:
                report["failed"].extend(remaining)
                state.save()
                return report
            report["packages"].extend(installed)
            for pkg in installed:
                state.remove_package(pkg)
            cleanup_package_residue(
                [*installed, *sorted(affected_apps)],
                assume_yes=True,
            )

    install_roots = [
        Path(path)
        for path in state.data.get("install_roots", [])
        if isinstance(path, str)
    ]
    for root in sorted(install_roots):
        if _remove_install_root(root):
            report["roots"].append(str(root))
        elif (root / "nimniri" / "__init__.py").is_file():
            report["failed"].append(str(root))

    if purge:
        backup_root = env.xdg_config_home() / "NimNiri"
        if backup_root.is_symlink():
            try:
                backup_root.unlink()
                report["backups"].append(str(backup_root))
            except OSError:
                report["failed"].append(str(backup_root))
        elif backup_root.is_dir():
            try:
                shutil.rmtree(backup_root)
                report["backups"].append(str(backup_root))
            except OSError:
                report["failed"].append(str(backup_root))

    if report["failed"]:
        state.save()
    else:
        for directory in (env.state_dir(), env.cache_dir()):
            if directory.exists():
                try:
                    shutil.rmtree(directory)
                except OSError:
                    report["failed"].append(str(directory))
    return report


def all_managed_apps(state: State, apps: dict[str, AppManifest] | None = None) -> list[AppManifest]:
    apps = apps or load_apps()
    app_ids = {str(record.get("app")) for record in state.managed_files.values()}
    return [apps[app_id] for app_id in sorted(app_ids) if app_id in apps]
