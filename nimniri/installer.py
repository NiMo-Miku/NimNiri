"""应用与工具包安装编排，包括 DMS/DMS Greeter 的原生安装流程。"""

from __future__ import annotations

import os
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from . import deploy, dms, env, packages
from .manifest import (
    AppManifest,
    Hook,
    PackItem,
    PackManifest,
    load_apps,
    load_packs,
    resolve_pack_item_ids,
)
from .state import State

APP_PRIORITY = {
    "niri": 10,
    "dms": 20,
    "dms-greeter": 30,
}


@dataclass
class AppInstallStatus:
    app_id: str
    packages_ok: bool = False
    config_ok: bool = True
    hooks_ok: bool = True
    deployed: deploy.DeployResult | None = None
    installed_packages: list[str] = field(default_factory=list)
    failed_packages: list[str] = field(default_factory=list)
    canceled: bool = False

    @property
    def ok(self) -> bool:
        return self.packages_ok and self.config_ok and self.hooks_ok and not self.canceled


def _sorted_apps(app_ids: list[str], apps: dict[str, AppManifest]) -> list[AppManifest]:
    unique = list(dict.fromkeys(app_ids))
    return [
        apps[app_id]
        for app_id in sorted(unique, key=lambda item: (APP_PRIORITY.get(item, 100), item))
    ]


def ensure_sudo() -> bool:
    if os.geteuid() == 0:
        return True
    if not env.have("sudo"):
        env.warn("需要 root 权限，但未找到 sudo。")
        return False
    result = env.run(["sudo", "-v"])
    if result.returncode != 0:
        env.error("sudo 身份验证失败。")
        return False
    return True


def _print_download_notice(app: AppManifest) -> None:
    destination = "~/.local/bin/" + (app.external or app.command or app.id)
    print("下载源：" + (app.external_url or "未提供"))
    print("目的：" + destination)
    print(f"下载预估大小：约 {app.external_size_mb or '未知'} MB")
    if app.external_hint:
        print("说明：" + app.external_hint)


def _install_external(app: AppManifest, *, assume_yes: bool = False) -> tuple[bool, bool]:
    command = app.external or app.command or app.id
    if env.app_command_exists(command):
        env.ok(f"{app.label} 已安装")
        return True, False
    _print_download_notice(app)
    if not app.external_url:
        env.error(f"{app.label} 未配置下载源")
        return False, False
    if not env.confirm(f"确认下载并安装 {app.label}？", default=False, assume_yes=assume_yes):
        env.warn(f"已取消安装 {app.label}")
        return False, True
    if not env.have("curl"):
        env.error("缺少 curl，无法下载安装脚本。")
        return False, False
    env.ensure_dir(env.cache_dir())
    fd, script_name = tempfile.mkstemp(prefix=f"{app.id}-install.", suffix=".sh", dir=str(env.cache_dir()))
    os.close(fd)
    script = Path(script_name)
    try:
        env.info(f"正在下载 {app.label} 安装脚本...")
        downloaded = env.run(
            ["curl", "-fsSL", "--retry", "3", "--retry-delay", "2", "-o", str(script), app.external_url],
            capture=True,
            timeout=120,
        )
        if downloaded.returncode != 0:
            env.error("下载失败：" + (downloaded.stderr or downloaded.stdout).strip())
            return False, False
        env.info(f"正在执行 {app.label} 安装脚本...")
        installed = env.run(["sh", str(script)])
        if installed.returncode != 0:
            env.error(f"{app.label} 安装脚本执行失败")
            return False, False
    finally:
        try:
            script.unlink()
        except OSError:
            pass
    if not env.app_command_exists(command):
        env.warn(f"安装脚本已结束，但尚未在 PATH 中找到 {command}。")
        return False, False
    else:
        env.ok(f"{app.label} 安装完成")
    return True, False


def _record_installed(state: State, app_id: str, installed: list[str], sources: dict[str, str]) -> None:
    for name in installed:
        state.record_package(name, source=sources.get(name, "repo"), app=app_id)


def run_hook(
    app_id: str,
    hook: Hook,
    *,
    assume_yes: bool = False,
    dry_run: bool = False,
) -> bool:
    if dry_run:
        env.info(f"[计划] {hook.label}: {env.format_cmd(hook.cmd)}")
        return True

    env.info(hook.label)
    if hook.capture:
        result = env.run(hook.cmd, capture=True, timeout=900)
        output = "\n".join(
            part.strip() for part in (result.stdout, result.stderr) if part and part.strip()
        )
        if output:
            print(output)
        if result.returncode != 0:
            env.error(f"{hook.label} 失败（退出码 {result.returncode}）")
            if hook.required:
                return False
            env.warn("该步骤非必需，继续执行。")
            return True
    else:
        result = env.run(hook.cmd)
        if result.returncode != 0:
            env.error(f"{hook.label} 失败（退出码 {result.returncode}）")
            if hook.required:
                return False
            env.warn("该步骤非必需，继续执行。")
            return True
    env.ok(hook.label)
    return True


def run_hooks(
    app_id: str,
    hooks: list[Hook],
    *,
    assume_yes: bool = False,
    dry_run: bool = False,
) -> bool:
    ok = True
    for hook in hooks:
        if not run_hook(app_id, hook, assume_yes=assume_yes, dry_run=dry_run):
            ok = False
    return ok


def _run_native_install(
    app_id: str,
    *,
    state: State,
    skip_config: bool,
    dry_run: bool,
) -> bool:
    if app_id == "dms":
        return dms.install_dms(
            state=state,
            dry_run=dry_run,
            generate_colors=not skip_config,
        )
    if app_id == "dms-greeter":
        return dms.install_dms_greeter(dry_run=dry_run)
    return True


def install_apps(
    app_ids: list[str],
    *,
    apps: dict[str, AppManifest] | None = None,
    force: bool = False,
    assume_yes: bool = False,
    dry_run: bool = False,
    skip_review: bool = True,
    skip_config: bool = False,
    state: State | None = None,
) -> dict[str, AppInstallStatus]:
    apps = apps or load_apps()
    selected = _sorted_apps(app_ids, apps)
    state = state or State.load()
    statuses = {app.id: AppInstallStatus(app_id=app.id) for app in selected}

    for app in selected:
        status = statuses[app.id]
        if dry_run:
            env.info(f"计划安装应用: {app.label}（{app.id}）")
            if app.external:
                _print_download_notice(app)
            elif app.packages:
                env.info("  软件包: " + ", ".join(app.packages))
            for mapping in app.mappings:
                env.info(f"  配置: {mapping.source} -> {mapping.target}")
            for hook in app.post_install:
                env.info(f"  后续: {hook.label}（{env.format_cmd(hook.cmd)}）")
            for step in dms.native_install_steps(app.id):
                env.info(f"  内置流程: {step}")
            status.packages_ok = True
            continue

        if app.external:
            ok, canceled = _install_external(app, assume_yes=assume_yes)
            status.packages_ok = ok and not canceled
            status.canceled = canceled
        elif app.packages:
            env.info(f"安装 {app.label} 所需软件包: {', '.join(app.packages)}")
            outcome = packages.install_packages(
                app.packages,
                assume_yes=assume_yes,
                skip_review=skip_review,
            )
            status.installed_packages = outcome.installed
            status.failed_packages = outcome.failed
            _record_installed(state, app.id, outcome.installed, outcome.sources)
            status.packages_ok = outcome.ok
            if outcome.ok:
                env.ok(f"{app.label} 软件包已就绪")
            else:
                env.error(f"{app.label} 软件包安装未全部完成")
        else:
            status.packages_ok = True

    if not dry_run:
        state.save()

    for app in selected:
        status = statuses[app.id]
        if not status.packages_ok or skip_config or not app.mappings:
            continue
        result = deploy.deploy_app(app, state=state, force=force, dry_run=dry_run, save=False)
        status.deployed = result
        env.info(f"{app.label} 配置: {deploy.summarize_deploy(result)}")
        if result.skipped and not force:
            status.config_ok = False
            env.warn("部分配置未写入；请检查备份与冲突提示。")

    if not dry_run:
        state.save()

    for app in selected:
        status = statuses[app.id]
        if not status.packages_ok:
            continue
        if app.id in ("dms", "dms-greeter"):
            status.hooks_ok = _run_native_install(
                app.id,
                state=state,
                skip_config=skip_config,
                dry_run=dry_run,
            )
            if not status.hooks_ok:
                env.error(f"{app.label} 原生安装流程未完全完成")
        if app.post_install:
            hooks_ok = run_hooks(
                app.id,
                app.post_install,
                assume_yes=assume_yes,
                dry_run=dry_run,
            )
            status.hooks_ok = status.hooks_ok and hooks_ok

    return statuses


def plan_apps(app_ids: list[str], *, apps: dict[str, AppManifest] | None = None) -> None:
    apps = apps or load_apps()
    selected = _sorted_apps(app_ids, apps)
    print("即将执行以下计划：")
    for app in selected:
        print(f"\n[{app.id}] {app.label}")
        if app.description:
            print(f"  说明: {app.description}")
        if app.external:
            print(f"  外部安装: {app.external_url}")
            destination = "~/.local/bin/" + (app.external or app.command or app.id)
            print(f"  目的: {destination}")
            print(f"  下载预估大小: 约 {app.external_size_mb or '未知'} MB")
        if app.packages:
            print("  软件包: " + ", ".join(app.packages))
        for mapping in app.mappings:
            print(f"  配置: {mapping.source} -> {mapping.target}")
        for hook in app.post_install:
            print(f"  后续: {hook.label} -> {env.format_cmd(hook.cmd)}")
        for step in dms.native_install_steps(app.id):
            print(f"  内置流程: {step}")


def install_pack(
    pack_id: str,
    *,
    packs: dict[str, PackManifest] | None = None,
    apps: dict[str, AppManifest] | None = None,
    items: list[str] | None = None,
    force: bool = False,
    assume_yes: bool = False,
    dry_run: bool = False,
    skip_review: bool = True,
    state: State | None = None,
) -> bool:
    packs = packs or load_packs()
    apps = apps or load_apps()
    pack = packs[pack_id]
    state = state or State.load()

    selected_items: list[PackItem] | None = None
    if items is None:
        packages_list = list(pack.packages)
        app_ids = list(pack.apps)
        hooks = list(pack.post_install)
        if pack.items:
            hooks.extend(hook for item in pack.items for hook in item.post_install)
    else:
        selected_items = resolve_pack_item_ids(pack, items)
        if not selected_items:
            env.error(f"未选择工具包 {pack.label} 的任何内容。")
            return False
        packages_list = list(dict.fromkeys(pkg for item in selected_items for pkg in item.packages))
        app_ids = list(dict.fromkeys(app_id for item in selected_items for app_id in item.apps))
        hooks = [hook for item in selected_items for hook in item.post_install]

    if dry_run:
        env.info(f"计划启用工具包: {pack.label}（{pack.id}）")
        if selected_items is not None:
            env.info("  内容: " + "、".join(item.label for item in selected_items))
        if packages_list:
            env.info("  软件包: " + ", ".join(packages_list))
        if app_ids:
            env.info("  关联应用: " + ", ".join(app_ids))
        for hook in hooks:
            env.info(f"  后续: {hook.label}（{env.format_cmd(hook.cmd)}）")
        return True

    installed_packages: list[str] = []
    if packages_list:
        env.info(f"安装工具包 {pack.label} 的软件包: {', '.join(packages_list)}")
        outcome = packages.install_packages(
            packages_list,
            assume_yes=assume_yes,
            skip_review=skip_review,
        )
        installed_packages.extend(outcome.installed)
        for name in outcome.installed:
            state.record_package(name, source=outcome.sources.get(name, "repo"), app=f"pack:{pack.id}")
        if not outcome.ok:
            env.error(f"工具包 {pack.label} 的软件包未全部安装成功")
            state.save()
            return False

    if app_ids:
        statuses = install_apps(
            app_ids,
            apps=apps,
            force=force,
            assume_yes=assume_yes,
            dry_run=False,
            skip_review=skip_review,
            state=state,
        )
        for status in statuses.values():
            installed_packages.extend(status.installed_packages)
    else:
        statuses = {}

    hooks_ok = run_hooks(
        f"pack:{pack.id}",
        hooks,
        assume_yes=assume_yes,
        dry_run=False,
    )
    state.record_pack(
        pack.id,
        list(dict.fromkeys(installed_packages)),
        app_ids,
        items=[item.id for item in selected_items] if selected_items is not None else None,
    )
    state.save()
    if all(status.ok for status in statuses.values()) and hooks_ok:
        env.ok(f"工具包已启用: {pack.label}")
        return True
    env.warn(f"工具包已处理，但存在未完成步骤: {pack.label}")
    return False
