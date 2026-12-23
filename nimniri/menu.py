"""NimNiri 的 TTY 主菜单。"""

from __future__ import annotations

from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path

from . import env, installer, packages, pkg_window, sysup, tui, uninstall
from .manifest import load_apps, load_packs, pack_items
from .state import State

CORE_APPS = ("niri", "dms", "dms-greeter")


def _app_choices(apps, app_ids: list[str], *, checked: bool = True) -> list[tui.Choice]:
    return [
        tui.Choice(
            key=app_id,
            label=apps[app_id].label,
            detail=(
                f"{app_id} · {apps[app_id].description}\n"
                f"软件包　{'、'.join(apps[app_id].packages) or '外部安装'}\n"
                + "\n".join(f"配置　{mapping.target}" for mapping in apps[app_id].mappings)
            ),
            checked=checked,
        )
        for app_id in app_ids
        if app_id in apps
    ]


def _pack_item_detail(pack, item) -> str:
    lines = [f"[{item.category}] {item.label}"]
    if item.description:
        lines.append(item.description)
    if item.packages:
        lines.append("软件包　" + "、".join(item.packages))
    if item.apps:
        lines.append("配置　" + "、".join(item.apps))
    return "\n".join(lines)


def _grouped_pack_choices(pack, *, prefix: str = "") -> list[tui.Choice]:
    choices: list[tui.Choice] = []
    current = ""
    for item in pack_items(pack):
        if item.category != current:
            current = item.category
            choices.append(tui.Choice(
                key=f"{prefix}group:{current}",
                label=f"── {current} ──",
                detail=f"{current} 工具",
                checked=False,
                group=True,
            ))
        choices.append(tui.Choice(
            key=f"{prefix}{item.id}",
            label=item.label,
            detail=_pack_item_detail(pack, item),
            checked=item.default,
        ))
    return choices


def setup_wizard() -> bool:
    apps = load_apps()
    packs = load_packs()
    state = State.load()

    core_ids = [app_id for app_id in CORE_APPS if app_id in apps]
    if core_ids:
        selected = tui.select_items(
            "安装向导 · 核心组件",
            "第一步：Niri → DMS → DMS Greeter（默认全部安装）",
            _app_choices(apps, core_ids),
            confirm_text="下一步",
            cancel_text="取消",
        )
        if selected is None:
            return False
        core_selected = selected
    else:
        core_selected = []

    shell_ids = [app.id for app in apps.values() if app.category == "shell"]
    if shell_ids:
        selected = tui.select_items(
            "安装向导 · Shell",
            "第二步：选择要安装的 Shell（默认全选）",
            _app_choices(apps, shell_ids),
            confirm_text="下一步",
            cancel_text="取消",
        )
        if selected is None:
            return False
        shell_selected = selected
    else:
        shell_selected = []

    terminal_ids = [app.id for app in apps.values() if app.category == "terminal"]
    if terminal_ids:
        selected = tui.select_items(
            "安装向导 · 终端",
            "第三步：选择要安装的终端（默认全选）",
            _app_choices(apps, terminal_ids),
            confirm_text="下一步",
            cancel_text="取消",
        )
        if selected is None:
            return False
        terminal_selected = selected
    else:
        terminal_selected = []

    already_selected = set(core_selected) | set(shell_selected) | set(terminal_selected)
    covered_packages = {
        package
        for app_id in already_selected
        for package in apps[app_id].packages
    }
    tool_choices: list[tui.Choice] = []
    current_group = ""
    for pack in sorted(packs.values(), key=lambda candidate: (not candidate.default, candidate.id)):
        for item in pack_items(pack):
            if (
                item.apps
                and all(app_id in already_selected for app_id in item.apps)
                and all(package in covered_packages for package in item.packages)
            ):
                continue
            group = f"{pack.label} · {item.category}"
            if group != current_group:
                current_group = group
                tool_choices.append(tui.Choice(
                    key=f"group:{pack.id}:{item.category}",
                    label=f"── {group} ──",
                    detail=f"{group} 工具",
                    checked=False,
                    group=True,
                ))
            tool_choices.append(
                tui.Choice(
                    key=f"{pack.id}:{item.id}",
                    label=f"{pack.label} · {item.label}",
                    detail=_pack_item_detail(pack, item),
                    checked=pack.default and item.default,
                )
            )
    if tool_choices:
        selected = tui.select_items(
            "安装向导 · 工具包内容",
            "最后一步：逐项选择要安装的工具包内容",
            tool_choices,
            confirm_text="下一步",
            cancel_text="取消",
        )
        if selected is None:
            return False
        tool_selected = selected
    else:
        tool_selected = []

    env.section("安装向导计划", "按顺序执行：核心组件 → Shell / 终端 → 工具包内容")
    print("  核心组件　" + ("、".join(apps[item].label for item in core_selected) or "无"))
    print("  Shell　" + ("、".join(apps[item].label for item in shell_selected) or "无"))
    print("  终端　" + ("、".join(apps[item].label for item in terminal_selected) or "无"))
    tool_names = [key.split(":", 1)[1] for key in tool_selected]
    print("  工具包内容　" + ("、".join(tool_names) or "无"))
    if not env.confirm("确认按以上流程开始安装？", default=True):
        return False

    results: list[str] = []
    failed = False

    if core_selected:
        statuses = installer.install_apps(core_selected, apps=apps, state=state)
        for app_id, status in statuses.items():
            results.append(f"{'✓' if status.ok else '✗'} 核心 · {apps[app_id].label}")
            failed = failed or not status.ok
        if failed and not env.confirm("核心组件未完全成功，是否继续后续步骤？", default=False):
            tui.show_report("安装向导结果", results)
            return False

    runtime_ids = list(dict.fromkeys([*shell_selected, *terminal_selected]))
    if runtime_ids:
        statuses = installer.install_apps(runtime_ids, apps=apps, state=state)
        for app_id, status in statuses.items():
            results.append(f"{'✓' if status.ok else '✗'} 运行环境 · {apps[app_id].label}")
            failed = failed or not status.ok

    by_pack: dict[str, list[str]] = {}
    for key in tool_selected:
        if key.startswith("group:"):
            continue
        pack_id, item_id = key.split(":", 1)
        by_pack.setdefault(pack_id, []).append(item_id)
    for pack_id, item_ids in by_pack.items():
        success = installer.install_pack(
            pack_id,
            packs=packs,
            apps=apps,
            items=item_ids,
            state=state,
        )
        pack = packs[pack_id]
        by_id = {item.id: item.label for item in pack_items(pack)}
        labels = [by_id.get(item_id, item_id) for item_id in item_ids]
        results.append(f"{'✓' if success else '✗'} 工具包 · {pack.label}：" + "、".join(labels))
        failed = failed or not success

    if not results:
        env.warn("未选择任何安装内容。")
        return False
    tui.show_report("安装向导结果", results)
    return not failed


def app_menu() -> None:
    while True:
        apps = load_apps()
        installed = {name for name, _ in packages.list_installed()}
        choices = [
            tui.Choice(
                key=app.id,
                label=app.label,
                detail=(
                    f"{app.id} · {sum(name in installed for name in app.packages)}/{len(app.packages)} 包就绪\n"
                    f"{app.description}\n软件包　{'、'.join(app.packages) or '外部安装'}\n"
                    + "\n".join(f"配置　{mapping.target}" for mapping in app.mappings)
                ),
                checked=False,
            )
            for app in apps.values()
        ]
        selected = tui.select_items(
            "安装并配置应用",
            "选择要安装的应用；安装成功后自动部署工作区配置",
            choices,
            searchable=True,
            confirm_text="安装所选",
            cancel_text="返回",
        )
        if selected is None:
            return
        if not selected:
            env.warn("未选择任何应用。")
            continue
        installer.plan_apps(selected, apps=apps)
        if not env.confirm(
            f"确认安装并配置选中的 {len(selected)} 个应用？",
            default=True,
        ):
            continue
        statuses = installer.install_apps(selected, apps=apps)
        tui.show_report("应用安装结果", [
            f"{'✓' if status.ok else '✗'} {apps[app_id].label} · {'完成' if status.ok else '未完全成功，请查看控制台输出'}"
            for app_id, status in statuses.items()
        ])


def tools_menu() -> None:
    while True:
        packs = load_packs()
        state = State.load()
        choices = [
            tui.Choice(
                key=pack.id,
                label=pack.label,
                detail=(
                    f"[{pack.id}] {'默认' if pack.default else '可选'}"
                    + (" · 已启用" if pack.id in state.packs else "")
                ),
                checked=pack.default,
            )
            for pack in packs.values()
        ]
        selected = tui.select_items(
            "启用工具包",
            "默认包可直接安装；Node.js 为可选包，启用后会执行 nvm install latest",
            choices,
            searchable=False,
            confirm_text="启用所选",
            cancel_text="返回",
        )
        if selected is None:
            return
        if not selected:
            continue
        plans: list[tuple[str, list[str] | None]] = []
        for pack_id in selected:
            pack = packs[pack_id]
            item_ids: list[str] | None = None
            if pack.items:
                chosen = tui.select_items(
                    f"选择内容 · {pack.label}",
                    "勾选要安装的工具包内容；未勾选的不会安装",
                    _grouped_pack_choices(pack),
                    confirm_text="确定",
                )
                if chosen is None:
                    continue
                if not chosen:
                    env.warn(f"未选择 {pack.label} 的任何内容，已跳过。")
                    continue
                item_ids = chosen
            plans.append((pack_id, item_ids))
        if not plans:
            continue
        if not env.confirm(f"确认启用选中的 {len(plans)} 个工具包？", default=True):
            continue
        results = []
        for pack_id, item_ids in plans:
            success = installer.install_pack(
                pack_id,
                packs=packs,
                items=item_ids,
                state=state,
            )
            results.append(f"{'✓' if success else '✗'} {packs[pack_id].label}")
        tui.show_report("工具包安装结果", results)


def uninstall_menu(*, prefix_bin: Path | None = None) -> int | None:
    scope = tui.select_one(
        "NimNiri · 一键卸载",
        "选择清理范围后查看最终确认",
        [
            tui.Choice("cancel", "返回"),
            tui.Choice("tools", "卸载 NimNiri 工具", "清理工具入口、标记的镜像配置、状态与缓存\n应用配置和已安装软件继续保留"),
            tui.Choice("purge", "彻底卸载并清理应用", "同时删除托管应用配置、记录安装的软件包及已知残留\n应用的个人配置也可能被删除，请确认清理范围"),
        ],
    )
    if scope in (None, "cancel"):
        return None
    state = State.load()
    lines = ["移除 NimNiri 命令入口与标记镜像配置", f"状态目录　{env.state_dir()}", f"缓存目录　{env.cache_dir()}"]
    if scope == "purge":
        lines.append(f"清理 {len(state.managed_files)} 个托管配置文件")
        lines.append("记录软件包　" + ("、".join(state.installed_packages) or "无"))
    if tui.select_one(
        "NimNiri · 确认卸载", "彻底清理" if scope == "purge" else "卸载工具",
        [tui.Choice("cancel", "取消卸载"), tui.Choice("confirm", "确认一键卸载", "\n".join(lines))],
    ) != "confirm":
        return None
    report = uninstall.self_uninstall(purge=scope == "purge", assume_yes=True, prefix_bin=prefix_bin, state=state)
    summary = [f"{label}　{len(report.get(key, []))} 项" for key, label in (
        ("wrappers", "移除入口"),
        ("roots", "清理安装内容"),
        ("configs", "清理配置"),
        ("apps", "清理应用"),
        ("packages", "卸载软件包"),
        ("backups", "清理配置备份"),
    )]
    summary.extend("清理失败　" + item for item in report.get("failed", []))
    tui.show_report("NimNiri · 卸载结果", summary)
    return 1 if report.get("failed") else 0


def main_menu() -> int:
    while True:
        choice = tui.select_one(
            "NimNiri 配置与安装管理",
            "Niri / DMS / Fcitx5 / 工具包 / 系统更新 / 包管理",
            [
                tui.Choice("wizard", "安装向导", "按流程安装 Niri / DMS / Greeter → Shell / 终端 → 工具包内容"),
                tui.Choice("apps", "安装与配置应用", "niri、dms、dms-greeter、fcitx5 等"),
                tui.Choice("tools", "管理工具包", "git、fish、kitty、btop、yazi、node"),
                tui.Choice("sysup", "系统更新", "流程选择与更新项勾选 TUI"),
                tui.Choice("npac", "安装软件包", "打开 npac 安装模式窗口"),
                tui.Choice("npacu", "卸载软件包", "打开 npacu 卸载模式窗口"),
                tui.Choice("doctor", "诊断检查", "检查清单、命令与 DMS 状态"),
                tui.Choice("uninstall", "一键卸载 NimNiri", "卸载工具，或清理托管配置、记录软件包及残留"),
                tui.Choice("quit", "退出", ""),
            ],
        )
        if choice is None or choice == "quit":
            return 0
        if choice == "wizard":
            setup_wizard()
        elif choice == "apps":
            app_menu()
        elif choice == "tools":
            tools_menu()
        elif choice == "sysup":
            sysup.main([])
        elif choice == "npac":
            result = pkg_window.main(["install"])
            tui.show_report("包管理结果", ["操作结束" if result == 0 else "操作未完成，请查看控制台输出"])
        elif choice == "npacu":
            result = pkg_window.main(["uninstall"])
            tui.show_report("包管理结果", ["操作结束" if result == 0 else "操作未完成，请查看控制台输出"])
        elif choice == "doctor":
            from .cli import cmd_doctor

            output = StringIO()
            with redirect_stdout(output), redirect_stderr(output):
                cmd_doctor()
            tui.show_report("NimNiri · 诊断结果", packages.strip_ansi(output.getvalue()).splitlines())
        elif choice == "uninstall":
            result = uninstall_menu()
            if result == 0:
                return 0
