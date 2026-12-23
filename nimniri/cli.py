"""NimNiri 配置管理、应用安装与工具包 CLI。"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import __version__, deploy, dms, env, installer, packages, uninstall
from .manifest import (
    app_alias_map,
    load_apps,
    load_packs,
    pack_items,
    resolve_app_ids,
    validate_manifest_sources,
)
from .state import State


def _load_and_resolve(names: list[str]):
    apps = load_apps()
    return apps, resolve_app_ids(names, apps)


def cmd_list(_args: argparse.Namespace) -> int:
    apps = load_apps()
    state = State.load()
    print(f"{'ID':<18} {'名称':<24} {'软件包':<20} {'托管配置':<10} 说明")
    print("-" * 100)
    for app in apps.values():
        if app.packages:
            installed = sum(1 for pkg in app.packages if packages.package_installed(pkg))
            pkg_text = f"{installed}/{len(app.packages)} 已安装"
        elif app.external:
            pkg_text = "已安装" if env.app_command_exists(app.external) else "未安装"
        else:
            pkg_text = "-"
        config_count = len(state.managed_for_app(app.id))
        print(
            f"{app.id:<18} {app.label:<24} {pkg_text:<20} {config_count:<10} {app.description}"
        )
    return 0


def cmd_plan(args: argparse.Namespace) -> int:
    _apps, app_ids = _load_and_resolve(args.apps)
    installer.plan_apps(app_ids)
    return 0


def cmd_install(args: argparse.Namespace) -> int:
    apps, app_ids = _load_and_resolve(args.apps)
    if args.dry_run:
        installer.plan_apps(app_ids, apps=apps)
        return 0
    if not args.yes:
        installer.plan_apps(app_ids, apps=apps)
        if not env.confirm("确认按以上计划安装并部署配置？", default=True):
            env.info("已取消。")
            return 0
    statuses = installer.install_apps(
        app_ids,
        apps=apps,
        force=args.force,
        assume_yes=args.yes,
        skip_review=not args.review,
        skip_config=args.skip_config,
    )
    failed = [app_id for app_id, status in statuses.items() if not status.ok]
    if failed:
        env.error("以下应用未完全成功：" + ", ".join(failed))
        return 1
    env.ok("所选应用已安装并配置完成。")
    return 0


def cmd_deploy(args: argparse.Namespace) -> int:
    apps, app_ids = _load_and_resolve(args.apps)
    state = State.load()
    for app_id in app_ids:
        app = apps[app_id]
        result = deploy.deploy_app(
            app,
            state=state,
            force=args.force,
            dry_run=args.dry_run,
            save=False,
        )
        env.info(f"{app.label}: {deploy.summarize_deploy(result)}")
    if not args.dry_run:
        state.save()
    return 0


def cmd_off(args: argparse.Namespace) -> int:
    apps, app_ids = _load_and_resolve(args.apps)
    state = State.load()
    for app_id in app_ids:
        app = apps[app_id]
        result = deploy.off_app(
            app,
            state=state,
            purge=args.purge,
            dry_run=args.dry_run,
            save=False,
        )
        env.info(f"{app.label}: {deploy.summarize_deploy(result)}")
    if not args.dry_run:
        state.save()
    return 0


def cmd_remove(args: argparse.Namespace) -> int:
    apps, app_ids = _load_and_resolve(args.apps)
    state = State.load()
    success = True
    for app_id in app_ids:
        app = apps[app_id]
        assume_yes = args.yes
        if args.packages and not args.dry_run and not args.yes:
            installed = [pkg for pkg in app.packages if packages.package_installed(pkg)]
            print(f"\n[{app.label}] 将卸载以下软件包：")
            if installed:
                for name in packages.preview_remove(installed):
                    print(f"  - {name}")
            else:
                print("  （没有已安装的清单软件包）")
            if not env.confirm(
                "确认卸载软件包并清理已知残留路径？",
                default=False,
            ):
                env.info("已取消。")
                return 0
            assume_yes = True
        removed = uninstall.uninstall_app(
            app,
            remove_packages=args.packages,
            purge=args.purge,
            assume_yes=assume_yes,
            dry_run=args.dry_run,
            state=state,
        )
        success = removed and success
    if not args.dry_run:
        state.save()
    return 0 if success else 1


def _resolve_pack_ids(names: list[str], packs) -> list[str]:
    if not names:
        return [pack_id for pack_id, pack in packs.items() if pack.default]
    if any(name.lower() == "all" for name in names):
        return list(packs)
    aliases = {}
    for pack in packs.values():
        aliases[pack.id.lower()] = pack.id
        aliases[pack.label.lower()] = pack.id
    result: list[str] = []
    unknown: list[str] = []
    for name in names:
        key = aliases.get(name.lower())
        if not key:
            unknown.append(name)
        elif key not in result:
            result.append(key)
    if unknown:
        raise ValueError("未知工具包: " + ", ".join(unknown))
    return result


def cmd_tools_list(_args: argparse.Namespace) -> int:
    packs = load_packs()
    state = State.load()
    for pack in packs.values():
        kind = "默认" if pack.default else "可选"
        status = "已启用" if pack.id in state.packs else "未启用"
        print(f"{pack.id:<12} [{kind}] {status:<6} {pack.label}")
        print(f"  软件包: {', '.join(pack.packages) or '无'}")
        print(f"  关联应用: {', '.join(pack.apps) or '无'}")
        if pack.description:
            print(f"  说明: {pack.description}")
        for item in pack_items(pack):
            package_text = ", ".join(item.packages) or "无"
            print(f"  - [{item.category}] {item.label}")
            if item.description:
                print(f"    {item.description}")
            print(f"    软件包: {package_text}")
    return 0


def cmd_tools_install(args: argparse.Namespace) -> int:
    packs = load_packs()
    app_map = load_apps()
    try:
        pack_ids = _resolve_pack_ids(args.packs, packs)
    except ValueError as exc:
        env.error(str(exc))
        return 2
    if not pack_ids:
        env.warn("没有可安装的工具包。")
        return 0
    item_ids: list[str] | None = None
    if getattr(args, "items", None):
        if len(pack_ids) != 1:
            env.error("--items 只能在指定单个工具包时使用。")
            return 2
        item_ids = [item.strip() for item in args.items.split(",") if item.strip()]
    if args.dry_run:
        for pack_id in pack_ids:
            installer.install_pack(pack_id, packs=packs, apps=app_map, items=item_ids, dry_run=True)
        return 0
    if not args.yes and not env.confirm(
        "确认启用以下工具包：" + "、".join(packs[pack_id].label for pack_id in pack_ids) + "？",
        default=True,
    ):
        env.info("已取消。")
        return 0
    state = State.load()
    ok = True
    for pack_id in pack_ids:
        if not installer.install_pack(
            pack_id,
            packs=packs,
            apps=app_map,
            items=item_ids,
            force=args.force,
            assume_yes=args.yes,
            state=state,
        ):
            ok = False
    return 0 if ok else 1


def cmd_tools_remove(args: argparse.Namespace) -> int:
    packs = load_packs()
    apps = load_apps()
    state = State.load()
    if args.packs:
        try:
            pack_ids = _resolve_pack_ids(args.packs, packs)
        except ValueError as exc:
            env.error(str(exc))
            return 2
    else:
        pack_ids = [pack_id for pack_id in state.packs if pack_id in packs]
    if not pack_ids:
        env.info("没有已启用的工具包。")
        return 0
    if not args.dry_run and not args.yes and not env.confirm(
        "确认停用以下工具包：" + "、".join(packs[pack_id].label for pack_id in pack_ids) + "？",
        default=False,
    ):
        env.info("已取消。")
        return 0
    success = True
    for pack_id in pack_ids:
        removed = uninstall.uninstall_pack(
            packs[pack_id],
            packs=packs,
            apps=apps,
            assume_yes=args.yes,
            dry_run=args.dry_run,
            state=state,
        )
        success = removed and success
    if not args.dry_run:
        state.save()
    return 0 if success else 1


def cmd_doctor() -> int:
    apps = load_apps()
    packs = load_packs()
    state = State.load()
    errors = validate_manifest_sources(apps)
    print("== NimNiri 诊断 ==")
    for error_text in errors:
        env.error(error_text)
    if not errors:
        env.ok(f"清单完整：{len(apps)} 个应用，{len(packs)} 个工具包")
    print(f"状态文件: {env.state_file()}（托管配置 {len(state.managed_files)}，记录软件包 {len(state.installed_packages)}）")
    tools = [
        ("pacman", True),
        ("sudo", False),
        ("paru / shelly / yay", False),
        ("niri", False),
        ("dms", False),
        ("dms-greeter", False),
        ("fcitx5", False),
        ("fish", False),
    ]
    for label, required in tools:
        if label.startswith("paru"):
            available = any(env.have(name) for name in ("paru", "shelly", "yay"))
        else:
            available = env.have(label) or env.app_command_exists(label)
        prefix = "[必需]" if required else "[可选]"
        print(f"  {prefix} {label}: {'可用' if available else '未找到'}")
    print()
    dms.greeter_status()
    return 0 if not errors else 1


def cmd_self_uninstall(args: argparse.Namespace) -> int:
    report = uninstall.self_uninstall(purge=args.purge, assume_yes=args.yes)
    if report["wrappers"]:
        env.ok("已移除命令入口：" + ", ".join(report["wrappers"]))
    if report.get("roots"):
        env.ok("已清理安装内容：" + ", ".join(report["roots"]))
    if report["configs"]:
        env.ok("已移除 NimNiri 标记的 makepkg 配置：" + ", ".join(report["configs"]))
    if report["apps"]:
        env.info("已清理应用配置：" + ", ".join(report["apps"]))
    if report["packages"]:
        env.info("已卸载记录软件包：" + ", ".join(report["packages"]))
    if report.get("backups"):
        env.info("已清理配置备份：" + ", ".join(report["backups"]))
    if report.get("failed"):
        env.error("以下项目清理失败，状态记录已保留：" + ", ".join(report["failed"]))
        return 1
    env.ok("NimNiri 工具文件已清理；项目源码目录未删除。")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="nimniri",
        description="NimNiri 配置管理、应用安装、工具包与系统维护",
    )
    parser.add_argument("--version", action="version", version=f"NimNiri {__version__}")
    sub = parser.add_subparsers(dest="command")

    p_list = sub.add_parser("list", help="列出应用、安装与配置托管状态")
    p_list.set_defaults(func=cmd_list)

    p_plan = sub.add_parser("plan", help="只展示安装与配置计划")
    p_plan.add_argument("apps", nargs="+", help="应用 ID 或 all")
    p_plan.set_defaults(func=cmd_plan)

    p_install = sub.add_parser("install", help="安装应用并部署配置")
    p_install.add_argument("apps", nargs="+", help="应用 ID 或 all")
    p_install.add_argument("--force", action="store_true", help="兼容旧参数；冲突配置默认先备份再覆盖")
    p_install.add_argument("--yes", action="store_true", help="跳过确认")
    p_install.add_argument("--dry-run", action="store_true", help="只展示计划")
    p_install.add_argument("--skip-config", action="store_true", help="只安装应用，不部署配置")
    p_install.add_argument("--review", action="store_true", help="AUR 安装时保留审阅")
    p_install.set_defaults(func=cmd_install)

    p_deploy = sub.add_parser("deploy", help="只部署工作区配置")
    p_deploy.add_argument("apps", nargs="+", help="应用 ID 或 all")
    p_deploy.add_argument("--force", action="store_true", help="兼容旧参数；冲突配置默认先备份再覆盖")
    p_deploy.add_argument("--dry-run", action="store_true", help="只展示计划")
    p_deploy.set_defaults(func=cmd_deploy)

    p_off = sub.add_parser("off", help="撤回 NimNiri 托管的配置")
    p_off.add_argument("apps", nargs="+", help="应用 ID 或 all")
    p_off.add_argument("--purge", action="store_true", help="连用户修改过的托管文件也删除")
    p_off.add_argument("--dry-run", action="store_true", help="只展示计划")
    p_off.set_defaults(func=cmd_off)

    p_remove = sub.add_parser("remove", help="卸载应用配置；加 --packages 同时卸载软件包")
    p_remove.add_argument("apps", nargs="+", help="应用 ID 或 all")
    p_remove.add_argument("--packages", action="store_true", help="同时卸载清单中的软件包")
    p_remove.add_argument("--purge", action="store_true", help="强制清理配置与已知残留")
    p_remove.add_argument("--yes", action="store_true", help="跳过确认")
    p_remove.add_argument("--dry-run", action="store_true", help="只展示计划")
    p_remove.set_defaults(func=cmd_remove)

    p_tools = sub.add_parser("tools", help="工具包管理")
    tools_sub = p_tools.add_subparsers(dest="tools_command")
    p_tools_list = tools_sub.add_parser("list", help="列出工具包")
    p_tools_list.set_defaults(func=cmd_tools_list)
    p_tools_install = tools_sub.add_parser("install", help="启用工具包（不指定时启用默认包）")
    p_tools_install.add_argument("packs", nargs="*", help="工具包 ID、all 或省略")
    p_tools_install.add_argument("--items", help="仅安装工具包中的指定内容（逗号分隔，需指定单个工具包）")
    p_tools_install.add_argument("--yes", action="store_true")
    p_tools_install.add_argument("--force", action="store_true")
    p_tools_install.add_argument("--dry-run", action="store_true")
    p_tools_install.set_defaults(func=cmd_tools_install)
    p_tools_remove = tools_sub.add_parser("remove", help="停用工具包（不指定时为全部已启用包）")
    p_tools_remove.add_argument("packs", nargs="*", help="工具包 ID 或 all")
    p_tools_remove.add_argument("--yes", action="store_true")
    p_tools_remove.add_argument("--dry-run", action="store_true")
    p_tools_remove.set_defaults(func=cmd_tools_remove)
    p_tools.set_defaults(func=lambda _args: cmd_tools_list(_args), tools_command="list")

    p_doctor = sub.add_parser("doctor", help="诊断清单、命令与 DMS 状态")
    p_doctor.set_defaults(func=lambda _args: cmd_doctor())

    p_self = sub.add_parser("self-uninstall", help="卸载 NimNiri 工具入口、状态与标记配置")
    p_self.add_argument("--purge", action="store_true", help="同时清理应用配置与记录软件包")
    p_self.add_argument("--yes", action="store_true", help="跳过确认")
    p_self.set_defaults(func=cmd_self_uninstall)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "command", None):
        if env.is_tty():
            from .menu import main_menu

            return main_menu()
        parser.print_help()
        return 0
    if getattr(args, "command", None) == "tools" and not getattr(args, "tools_command", None):
        args.tools_command = "list"
    try:
        return int(args.func(args))
    except ValueError as exc:
        env.error(str(exc))
        return 2
    except KeyboardInterrupt:
        env.warn("已中断。")
        return 130


if __name__ == "__main__":
    sys.exit(main())
