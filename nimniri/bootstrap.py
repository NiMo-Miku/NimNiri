"""命令入口安装向导与可回滚的本地部署。"""

from __future__ import annotations

import argparse
import os
import shlex
import shutil
import sys
import tempfile
from pathlib import Path

from . import env, tui, uninstall
from .state import State

COMMANDS = ("nimniri", "npac", "npacu", "sysup", "pac-gh-dl")
INSTALL_DIRS = ("nimniri", "config", "manifests", "lib")
MARKER = "# nimniri"


def install_root(prefix: Path) -> Path:
    return prefix.expanduser().absolute() / "share" / "nimniri"


def _is_our_command(path: Path) -> bool:
    try:
        head = path.read_text(encoding="utf-8", errors="replace").splitlines()[:3]
    except OSError:
        return False
    return any(line.strip().lower().startswith(MARKER) for line in head)


def build_plan(prefix: Path) -> tuple[dict[Path, tuple[str, str]], list[Path]]:
    prefix = prefix.expanduser().absolute()
    root_target = install_root(prefix)
    source_root = env.PROJECT_ROOT.resolve()
    target_root = root_target.resolve()
    if (
        source_root == target_root
        or source_root in target_root.parents
        or target_root in source_root.parents
    ):
        raise ValueError(f"源码目录不能与安装目录重叠: {source_root} / {target_root}")
    bin_dir = prefix / "bin"
    files: dict[Path, tuple[str, str]] = {}
    for name in COMMANDS:
        source = env.PROJECT_ROOT / "bin" / name
        target = bin_dir / name
        if not source.is_file():
            raise ValueError(f"缺少命令源文件 {source}")
        if target.exists() or target.is_symlink():
            if target.is_symlink():
                if target.resolve() != source.resolve():
                    raise ValueError(f"命令路径已被占用 {target}")
            elif not target.is_file() or not _is_our_command(target):
                raise ValueError(f"命令路径已被占用 {target}")
        files[target] = ("copy", str(source))

    files[root_target] = ("tree", str(env.PROJECT_ROOT))

    config_dir = env.xdg_config_home() / "pacman"
    mirror = os.environ.get("PAC_GITHUB_MIRROR", "https://gh-proxy.com/").rstrip("/") + "/"
    if any(char in mirror for char in ('"', "\n", "\r", "\\")) or not mirror.startswith(("https://", "http://")):
        raise ValueError("PAC_GITHUB_MIRROR 必须是有效的 HTTP(S) 镜像前缀")
    skipped: list[Path] = []
    for source_name, target_name in (
        ("makepkg-gh-mirror.conf", "makepkg.conf"),
        ("makepkg-git-mirror.conf", "makepkg-gitconfig"),
    ):
        target = config_dir / target_name
        if (target.exists() or target.is_symlink()) and not (target.is_file() or target.is_symlink()):
            skipped.append(target)
            continue
        content = (env.PROJECT_ROOT / "lib" / source_name).read_text(encoding="utf-8")
        command = shlex.quote(str(bin_dir / "pac-gh-dl"))
        command = command.replace("'", "'\"'\"'")
        content = content.replace("@PAC_GH_DL@", command).replace("https://gh-proxy.com/", mirror)
        files[target] = ("file", content)
    return files, skipped


def _remove_target(target: Path) -> None:
    if target.is_symlink() or target.is_file():
        target.unlink()
    elif target.is_dir():
        shutil.rmtree(target)


def _snapshot_target(target: Path) -> tuple[str, object, int]:
    if target.is_symlink():
        return ("link", os.readlink(target), 0)
    if target.is_dir():
        rollback_root = Path(tempfile.mkdtemp(prefix=".nimniri-rollback-", dir=str(target.parent)))
        shutil.copytree(target, rollback_root / "tree", symlinks=True)
        return ("dir", rollback_root, 0)
    if target.is_file():
        return ("file", target.read_bytes(), target.stat().st_mode & 0o777)
    if target.exists():
        raise ValueError(f"目标不是普通文件 {target}")
    return ("absent", b"", 0)


def _restore_target(target: Path, snapshot: tuple[str, object, int]) -> None:
    kind, content, mode = snapshot
    _remove_target(target)
    if kind == "link":
        target.parent.mkdir(parents=True, exist_ok=True)
        target.symlink_to(content)
    elif kind == "file":
        env.write_atomic(target, content, mode=mode)
    elif kind == "dir":
        shutil.copytree(content / "tree", target, symlinks=True)


def _prune_empty_dirs(path: Path, stop: Path) -> None:
    current = path
    while current == stop or stop in current.parents:
        try:
            current.rmdir()
        except OSError:
            break
        if current == stop:
            break
        current = current.parent


def install_files(files: dict[Path, tuple[str, str]]) -> None:
    snapshots: dict[Path, tuple[str, object, int]] = {}
    created_directories: list[Path] = []
    created_backups: list[Path] = []
    state_path = env.state_file()
    targets = [*files, state_path]
    for target in targets:
        snapshots[target] = _snapshot_target(target)
    changed: list[Path] = []
    try:
        for target in targets:
            missing: list[Path] = []
            parent = target.parent
            while not parent.exists():
                missing.append(parent)
                parent = parent.parent
            for directory in reversed(missing):
                try:
                    directory.mkdir()
                    created_directories.append(directory)
                except FileExistsError:
                    if not directory.is_dir():
                        raise
            changed.append(target)
            if target == state_path:
                state = State.load()
                known_bins = set(state.data.get("tool_bins", []))
                known_bins.update(str(path.parent) for path in files if files[path][0] == "copy")
                state.data["tool_bins"] = sorted(known_bins)
                known_roots = set(state.data.get("install_roots", []))
                known_roots.update(str(path) for path in files if files[path][0] == "tree")
                state.data["install_roots"] = sorted(known_roots)
                state.save()
                continue
            kind, content = files[target]
            if kind == "copy":
                source = Path(content)
                data = source.read_bytes()
                mode = source.stat().st_mode & 0o777
                if mode & 0o111 == 0:
                    mode = 0o755
                _remove_target(target)
                env.write_atomic(target, data, mode=mode)
            elif kind == "tree":
                source_root = Path(content)
                _remove_target(target)
                target.mkdir(parents=True, exist_ok=True)
                for name in INSTALL_DIRS:
                    source = source_root / name
                    if not source.is_dir():
                        raise ValueError(f"缺少安装内容 {source}")
                    shutil.copytree(
                        source,
                        target / name,
                        symlinks=True,
                        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
                    )
            else:
                payload = content.encode("utf-8")
                if target.is_file() and not target.is_symlink() and target.read_bytes() == payload:
                    env.ok(str(target))
                    continue
                if target.exists() or target.is_symlink():
                    backup, created = env.backup_file(target)
                    if created:
                        created_backups.append(backup)
                    env.info(f"已备份原配置: {target} -> {backup}")
                    _remove_target(target)
                env.write_atomic(target, payload, mode=0o644)
            env.ok(str(target))
    except BaseException:
        for target in reversed(changed):
            try:
                _restore_target(target, snapshots[target])
            except OSError:
                pass
        for backup in created_backups:
            try:
                backup.unlink()
            except OSError:
                pass
            _prune_empty_dirs(backup.parent, env.xdg_config_home() / "NimNiri")
        for directory in reversed(created_directories):
            try:
                directory.rmdir()
            except OSError:
                pass
        for kind, content, _ in snapshots.values():
            if kind == "dir":
                shutil.rmtree(content, ignore_errors=True)
        raise
    for kind, content, _ in snapshots.values():
        if kind == "dir":
            shutil.rmtree(content, ignore_errors=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="install.sh", description="NimNiri 安装向导")
    parser.add_argument("--prefix", type=Path, default=Path(os.environ.get("PREFIX", str(env.home_dir() / ".local"))))
    parser.add_argument("--system", action="store_true", help="安装到 /usr/local")
    parser.add_argument("--uninstall", action="store_true", help="卸载工具")
    parser.add_argument("--purge", action="store_true", help="卸载时同时清理应用配置与记录软件包")
    parser.add_argument("--no-tui", action="store_true", help="使用文本界面")
    parser.add_argument("-y", "--yes", action="store_true", help="确认操作")
    parser.add_argument("-n", "--dry-run", action="store_true", help="预览安装或卸载计划")
    args = parser.parse_args(argv)
    if args.purge and not args.uninstall:
        parser.error("--purge 需要配合 --uninstall")
    prefix = (Path("/usr/local") if args.system else args.prefix).expanduser().absolute()
    use_tui = env.is_tty() and not args.no_tui and not args.yes and not args.dry_run
    try:
        if use_tui and args.uninstall:
            from .menu import uninstall_menu

            if not args.purge:
                result = uninstall_menu(prefix_bin=prefix / "bin")
                return result if result is not None else 0
        if args.uninstall:
            env.section("卸载 NimNiri", f"命令目录 {prefix / 'bin'}")
            if args.dry_run:
                env.info("将移除工具入口、复制内容、标记配置、状态与缓存" + ("，并清理应用配置与记录软件包" if args.purge else ""))
                return 0
            if not env.confirm("确认卸载 NimNiri？", assume_yes=args.yes):
                return 0
            report = uninstall.self_uninstall(purge=args.purge, assume_yes=True, prefix_bin=prefix / "bin")
            if report.get("failed"):
                env.error("卸载未完成：" + "、".join(report["failed"]))
                return 1
            env.ok("NimNiri 卸载完成。")
            return 0
        if use_tui:
            chosen = tui.select_one(
                "NimNiri · 安装向导", "复制管理命令与 GitHub 镜像配置，并按流程安装桌面",
                [
                    tui.Choice(
                        "install",
                        "安装 NimNiri",
                        f"命令目录　{prefix / 'bin'}\n安装内容　{install_root(prefix)}\n流程　Niri / DMS / Greeter → Shell / 终端 → 工具包内容",
                    ),
                    tui.Choice(
                        "wizard",
                        "开始安装向导",
                        "按流程安装桌面：Niri / DMS / Greeter → Shell / 终端 → 工具包内容",
                    ),
                    tui.Choice("uninstall", "一键卸载 NimNiri", "清理工具入口、安装内容、状态、缓存，支持彻底清理应用"),
                    tui.Choice("cancel", "退出"),
                ],
            )
            if chosen == "wizard":
                from .menu import setup_wizard

                setup_wizard()
                return 0
            if chosen == "uninstall":
                from .menu import uninstall_menu

                result = uninstall_menu(prefix_bin=prefix / "bin")
                return result if result is not None else 0
            if chosen != "install":
                return 0
        files, skipped = build_plan(prefix)
        lines = [f"命令目录　{prefix / 'bin'}", f"安装内容　{install_root(prefix)}"]
        labels = {"copy": "命令", "tree": "内容", "file": "配置"}
        lines.extend(f"{labels.get(kind, kind)}　{path}" for path, (kind, _) in files.items())
        lines.extend(f"非文件目标，跳过　{path}" for path in skipped)
        if use_tui:
            if tui.select_one(
                "NimNiri · 确认安装", f"写入 {len(files)} 个入口、内容与配置文件",
                [tui.Choice("cancel", "取消安装"), tui.Choice("confirm", "确认并安装", "\n".join(lines))],
            ) != "confirm":
                return 0
        env.section("NimNiri 安装计划")
        for line in lines:
            print("  " + line)
        if args.dry_run:
            return 0
        if not use_tui and sys.stdin.isatty() and not env.confirm("确认按计划安装？", default=True, assume_yes=args.yes):
            return 0
        install_files(files)
        env.section("NimNiri 已安装", "运行 nimniri 打开控制台，npac 管理软件包，sysup 更新系统")
        if str(prefix / "bin") not in os.environ.get("PATH", "").split(os.pathsep):
            env.info(f"请将 {prefix / 'bin'} 加入 PATH。")
        env.info(f"安装内容已复制到 {install_root(prefix)}，源码目录可删除或移动。")
        env.info("配置冲突时，原文件会备份到 ~/.config/NimNiri/bak。")
        if use_tui:
            tui.show_report("NimNiri · 安装完成", ["✓ 命令入口、安装内容与镜像配置已部署", *lines])
            if tui.select_one(
                "NimNiri · 继续配置",
                "工具已安装，是否按向导继续安装桌面配置？",
                [
                    tui.Choice("skip", "稍后配置", "可随时运行 nimniri 进入安装向导"),
                    tui.Choice("confirm", "开始安装向导", "Niri / DMS / Greeter → Shell / 终端 → 工具包内容"),
                ],
            ) == "confirm":
                from .menu import setup_wizard

                setup_wizard()
        return 0
    except KeyboardInterrupt:
        env.warn("安装已中断。")
        return 130
    except (OSError, ValueError) as exc:
        env.error(str(exc))
        return 1


if __name__ == "__main__":
    sys.exit(main())
