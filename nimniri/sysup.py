"""sysup：带流程选择与更新项勾选 TUI 的系统更新工具。"""

from __future__ import annotations

import argparse
import sys
from time import monotonic
from dataclasses import dataclass

from . import env, mirror, packages, tui
from .packages import UpdateItem


@dataclass(frozen=True)
class FlowPlan:
    mirror: bool = True
    repo: bool = True
    aur: bool = True
    flatpak: bool = True

    @property
    def any_enabled(self) -> bool:
        return self.mirror or self.repo or self.aur or self.flatpak


FLOW_DEFINITIONS = (
    ("mirror", "更新镜像源", "国内可信镜像测速并写入 mirrorlist（不保留备份）"),
    ("repo", "更新官方仓库", "检查更新列表，可自由勾选需要更新的软件包"),
    ("aur", "更新 AUR 软件包", "优先使用 paru，其次 yay / shelly"),
    ("flatpak", "更新 Flatpak 应用", "仅在已安装 Flatpak 且存在可靠更新列表时执行"),
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="sysup",
        description="选择流程并更新镜像源、官方仓库、AUR 与 Flatpak（不处理 GRUB）",
    )
    parser.add_argument("-m", "--mirror", action="store_true", help="只更新镜像源")
    parser.add_argument("-s", "--system", "--repo", dest="repo", action="store_true", help="只更新官方仓库")
    parser.add_argument(
        "-p",
        "--programs",
        action="store_true",
        help="只更新 AUR 与 Flatpak",
    )
    parser.add_argument("--aur", action="store_true", help="更新 AUR 软件包")
    parser.add_argument("--flatpak", action="store_true", help="更新 Flatpak")
    parser.add_argument("-a", "--all", action="store_true", help="执行全部流程")
    parser.add_argument("--skip-mirror", action="store_true", help="跳过镜像源更新")
    parser.add_argument("--skip-repo", "--skip-system", dest="skip_repo", action="store_true", help="跳过官方仓库更新")
    parser.add_argument("--skip-aur", action="store_true", help="跳过 AUR 更新")
    parser.add_argument("--skip-flatpak", action="store_true", help="跳过 Flatpak 更新")
    parser.add_argument("--review", action="store_true", help="AUR 更新时保留 PKGBUILD 审阅")
    parser.add_argument("-y", "--yes", action="store_true", help="跳过确认提示")
    parser.add_argument("-n", "--dry-run", action="store_true", help="只显示计划与命令，不实际执行")
    parser.add_argument("--no-tui", action="store_true", help="禁用交互式 TUI")
    return parser


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    return build_parser().parse_args(argv)


def _plan_from_args(args: argparse.Namespace) -> tuple[FlowPlan, bool]:
    positive = any(
        (
            args.mirror,
            args.repo,
            args.programs,
            args.aur,
            args.flatpak,
            args.all,
        )
    )
    explicit = positive or any(
        (args.skip_mirror, args.skip_repo, args.skip_aur, args.skip_flatpak)
    )
    if positive:
        plan = FlowPlan(
            mirror=bool(args.mirror or args.all),
            repo=bool(args.repo or args.all),
            aur=bool(args.aur or args.programs or args.all),
            flatpak=bool(args.flatpak or args.programs or args.all),
        )
    else:
        plan = FlowPlan()
    plan = FlowPlan(
        mirror=plan.mirror and not args.skip_mirror,
        repo=plan.repo and not args.skip_repo,
        aur=plan.aur and not args.skip_aur,
        flatpak=plan.flatpak and not args.skip_flatpak,
    )
    return plan, explicit


def choose_flows(plan: FlowPlan) -> FlowPlan | None:
    choices = [
        tui.Choice(
            key=key,
            label=label,
            detail=detail,
            checked=getattr(plan, key),
        )
        for key, label, detail in FLOW_DEFINITIONS
    ]
    selected = tui.select_items(
        "sysup 系统更新",
        "勾选本次要执行的流程；未勾选的流程会直接跳过",
        choices,
        searchable=False,
        confirm_text="开始",
        cancel_text="取消",
    )
    if selected is None:
        return None
    selected_set = set(selected)
    return FlowPlan(
        mirror="mirror" in selected_set,
        repo="repo" in selected_set,
        aur="aur" in selected_set,
        flatpak="flatpak" in selected_set,
    )


def pick_update_items(title: str, items: list[UpdateItem], *, use_tui: bool) -> list[UpdateItem] | None:
    if not items:
        return []
    if not use_tui:
        for item in items:
            print(f"  {item.display or item.name}")
        return list(items)
    choices = [
        tui.Choice(
            key=item.name,
            label=item.name,
            detail=f"{item.old or '当前版本'} → {item.new or '最新版本'}\n{item.display or item.name}",
            checked=True,
        )
        for item in items
    ]
    selected = tui.select_updates(title, choices)
    if selected is None:
        return None
    selected_set = set(selected)
    return [item for item in items if item.name in selected_set]


def _confirm(prompt: str, *, assume_yes: bool, default: bool = True) -> bool:
    return env.confirm(prompt, default=default, assume_yes=assume_yes)


def run_mirror_flow(plan: FlowPlan, *, dry_run: bool, assume_yes: bool) -> bool:
    if not plan.mirror:
        env.info("跳过流程：镜像源更新")
        return True
    env.section("更新镜像源")
    return mirror.update_mirrors(dry_run=dry_run) > 0


def run_repo_flow(
    plan: FlowPlan,
    *,
    dry_run: bool,
    assume_yes: bool,
    use_tui: bool,
) -> bool:
    if not plan.repo:
        env.info("跳过流程：官方仓库更新")
        return True
    env.section("更新官方仓库")
    items = packages.list_repo_updates(dry_run=dry_run, strict=True)
    if not items:
        if not env.have("checkupdates"):
            env.warn("本地数据库没有待更新项，需要同步仓库才能确认最新状态。")
            command = ["pacman", "-Syu"]
            if assume_yes:
                command.append("--noconfirm")
            if dry_run:
                print("[计划] " + env.format_cmd(env.root_argv(command)))
                return True
            if _confirm("同步仓库并执行完整系统更新？", assume_yes=assume_yes):
                return env.run_root(command).returncode == 0
            return True
        env.ok("官方仓库没有可用更新。")
        return True
    selected = pick_update_items("官方仓库可用更新", items, use_tui=use_tui)
    if selected is None:
        env.warn("已跳过官方仓库更新流程。")
        return True
    if not selected:
        env.info("未勾选任何官方仓库更新，跳过。")
        return True
    selected_names = [item.name for item in selected]
    all_names = [item.name for item in items]
    partial = len(selected_names) < len(all_names)
    if partial:
        env.warn("当前选择了部分官方仓库更新，Arch 不推荐部分升级，可能导致依赖不一致。")
        if not dry_run and not _confirm(
            "仍只更新选中的部分软件包？",
            assume_yes=assume_yes,
            default=False,
        ):
            env.info("已跳过官方仓库更新。")
            return True
    if not dry_run and not _confirm(
        f"确认更新选中的 {len(selected_names)} 个官方仓库软件包？",
        assume_yes=assume_yes,
    ):
        env.info("已跳过官方仓库更新。")
        return True
    if dry_run:
        if partial:
            print("[计划] " + env.format_cmd(env.root_argv(["pacman", "-Sy", "--noconfirm"])))
            print(
                "[计划] "
                + env.format_cmd(env.root_argv(["pacman", "-S", "--noconfirm", "--", *selected_names]))
            )
        else:
            print("[计划] " + env.format_cmd(env.root_argv(["pacman", "-Syu", "--noconfirm"])))
        return True
    return packages.update_repo_packages(selected_names, all_names, assume_yes=True)


def run_aur_flow(
    plan: FlowPlan,
    *,
    dry_run: bool,
    assume_yes: bool,
    use_tui: bool,
    skip_review: bool,
) -> bool:
    if not plan.aur:
        env.info("跳过流程：AUR 更新")
        return True
    env.section("更新 AUR 软件包")
    helper = packages.aur_helper()
    if not helper:
        env.warn("未找到 paru、yay 或 shelly，跳过 AUR 更新。")
        return True
    items = packages.list_aur_updates(helper, strict=True)
    if not items:
        env.ok("AUR 没有可用更新。")
        return True
    selected = pick_update_items("AUR 可用更新", items, use_tui=use_tui)
    if selected is None:
        env.warn("已跳过 AUR 更新流程。")
        return True
    if not selected:
        env.info("未勾选任何 AUR 更新，跳过。")
        return True
    names = [item.name for item in selected]
    if not dry_run and not _confirm(
        f"确认更新选中的 {len(names)} 个 AUR 软件包？",
        assume_yes=assume_yes,
    ):
        env.info("已跳过 AUR 更新。")
        return True
    if dry_run:
        command = packages._aur_command(
            helper,
            names,
            assume_yes=True,
            skip_review=skip_review,
        )
        print("[计划] " + env.format_cmd(command))
        return True
    return packages.update_aur_packages(
        names,
        helper=helper,
        assume_yes=True,
        skip_review=skip_review,
    )


def run_flatpak_flow(
    plan: FlowPlan,
    *,
    dry_run: bool,
    assume_yes: bool,
    use_tui: bool,
) -> bool:
    if not plan.flatpak:
        env.info("跳过流程：Flatpak 更新")
        return True
    env.section("更新 Flatpak 应用")
    if not env.have("flatpak"):
        env.warn("未安装 Flatpak，跳过。")
        return True
    items = packages.list_flatpak_updates(strict=True)
    if not items:
        env.ok("Flatpak 没有可用更新。")
        return True
    selected = pick_update_items("Flatpak 可用更新", items, use_tui=use_tui)
    if selected is None:
        env.warn("已跳过 Flatpak 更新流程。")
        return True
    if not selected:
        env.info("未勾选任何 Flatpak 更新，跳过。")
        return True
    names = [item.name for item in selected]
    if not dry_run and not _confirm(
        f"确认更新选中的 {len(names)} 个 Flatpak 应用？",
        assume_yes=assume_yes,
    ):
        env.info("已跳过 Flatpak 更新。")
        return True
    if dry_run:
        print("[计划] " + env.format_cmd(["flatpak", "update", "-y", *names]))
        return True
    return packages.update_flatpak_packages(names, assume_yes=True)


def execute(
    plan: FlowPlan,
    *,
    dry_run: bool = False,
    assume_yes: bool = False,
    use_tui: bool = True,
    skip_review: bool = True,
) -> int:
    if not plan.any_enabled:
        env.warn("未选择任何执行流程，已退出。")
        return 0
    if not dry_run and not _confirm(
        "即将按所选流程执行更新，是否开始？",
        assume_yes=assume_yes,
    ):
        env.info("已取消。")
        return 0
    results: list[tuple[str, bool]] = []
    summary: list[str] = []
    enabled_count = sum(getattr(plan, key) for key, _, _ in FLOW_DEFINITIONS)
    completed = 0
    flow_runners = (
        ("镜像源", lambda: run_mirror_flow(plan, dry_run=dry_run, assume_yes=assume_yes)),
        ("官方仓库", lambda: run_repo_flow(plan, dry_run=dry_run, assume_yes=assume_yes, use_tui=use_tui)),
        ("AUR", lambda: run_aur_flow(
            plan,
            dry_run=dry_run,
            assume_yes=assume_yes,
            use_tui=use_tui,
            skip_review=skip_review,
        )),
        ("Flatpak", lambda: run_flatpak_flow(plan, dry_run=dry_run, assume_yes=assume_yes, use_tui=use_tui)),
    )
    for (key, _, _), (label, runner) in zip(FLOW_DEFINITIONS, flow_runners):
        if not getattr(plan, key):
            summary.append(f"— {label} · 未启用")
            continue
        completed += 1
        env.section(f"sysup · {completed} / {enabled_count}", label)
        started = monotonic()
        try:
            ok = bool(runner())
        except KeyboardInterrupt:
            env.warn("更新已中断。")
            return 130
        except Exception as exc:
            env.error(f"{label} 流程异常：{exc}")
            ok = False
        results.append((label, ok))
        summary.append(f"{'✓' if ok else '✗'} {label} · {'流程结束' if ok else '失败'} · {monotonic() - started:.1f}s")
    env.section("sysup 执行汇总", "预演模式" if dry_run else "本次流程结果")
    for line in summary:
        print("  " + line)
    if use_tui:
        tui.show_report("sysup · 执行汇总", summary)
    failed = [label for label, ok in results if not ok]
    if failed:
        env.warn("以下流程未完全成功：" + "、".join(failed))
        return 1
    env.ok("sysup 已完成。")
    return 0


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    plan, explicit = _plan_from_args(args)
    use_tui = env.is_tty() and not args.no_tui and not args.yes
    if not explicit and use_tui:
        chosen = choose_flows(plan)
        if chosen is None:
            env.info("已取消。")
            return 0
        plan = chosen
    elif not explicit and args.dry_run:
        env.info("dry-run：默认选择全部流程；使用 --skip-* 可裁剪流程。")
    return execute(
        plan,
        dry_run=args.dry_run,
        assume_yes=args.yes,
        use_tui=use_tui,
        skip_review=not args.review,
    )


if __name__ == "__main__":
    sys.exit(main())
