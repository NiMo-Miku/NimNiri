"""npac / npacu 共用的包管理 TUI 窗口。"""

from __future__ import annotations

import argparse
import curses
import sys
from dataclasses import replace
from concurrent.futures import Future, ThreadPoolExecutor
from time import monotonic
from threading import Event

from . import env, packages, tui
from .env import pad_display, truncate_display
from .packages import PackageEntry
from .state import State

MODE_INSTALL = "install"
MODE_UNINSTALL = "uninstall"
MODE_LABELS = {MODE_INSTALL: "安装模式", MODE_UNINSTALL: "卸载模式"}
MIN_SPLIT_WIDTH = 80
MIN_LIST_WIDTH = 41
LIST_WIDTH_PERCENT = 56


def list_pane_width(width: int) -> int:
    if width < MIN_SPLIT_WIDTH:
        return width - 8
    return max(MIN_LIST_WIDTH, (width - 10) * LIST_WIDTH_PERCENT // 100)


def entry_key(entry: PackageEntry) -> str:
    return f"{entry.source}:{entry.name}"


def fuzzy_score(needle: str, text: str) -> int | None:
    start = text.find(needle)
    if start >= 0:
        return start
    position = -1
    for char in needle:
        position = text.find(char, position + 1)
        if position < 0:
            return None
    return 100 + position + 1 - len(needle)


def package_columns(width: int) -> tuple[int, int, int, int]:
    if width < 50:
        usable = max(21, width - 8)
        source = min(22, max(6, usable // 4))
        version = min(20, max(7, usable * 3 // 10))
        return usable - source - version, source, version, 0
    usable = max(21, width - 16)
    source = min(22, max(7, usable // 4))
    version = min(20, max(7, usable * 3 // 10))
    status = 6
    return usable - source - version, source, version, status


def package_row(entry: PackageEntry | None, width: int, *, selected: bool = False) -> str:
    columns = package_columns(width)
    if entry is None:
        values = ("名称", "来源", "版本", "状态")
        mark = "    "
    else:
        values = (entry.name, "本机" if entry.repo == "installed" else entry.repo, entry.version, "已安装" if entry.installed else "可安装")
        mark = "[✓] " if selected else "[ ] "
    return mark + "  ".join(
        pad_display(truncate_display(value, cells), cells) for value, cells in zip(values, columns) if cells
    )


class PackageModel:
    """独立于 curses 的窗口状态模型，便于测试模式切换行为。"""

    def __init__(self, mode: str, entries_by_mode: dict[str, list[PackageEntry]]):
        self.mode = mode
        self.entries_by_mode = entries_by_mode
        self.query = ""
        self.selected: set[str] = set()
        self.cursor = 0
        self.scroll = 0
        self._filtered_cache: list[PackageEntry] | None = None

    @property
    def entries(self) -> list[PackageEntry]:
        return self.entries_by_mode.get(self.mode, [])

    def set_query(self, query: str) -> None:
        if query == self.query:
            return
        self.query = query
        self.cursor = 0
        self.scroll = 0
        self._filtered_cache = None

    def switch_mode(self, mode: str) -> None:
        if mode not in (MODE_INSTALL, MODE_UNINSTALL):
            raise ValueError(f"未知模式: {mode}")
        self.mode = mode
        self.selected.clear()
        self.cursor = 0
        self.scroll = 0
        self._filtered_cache = None

    def visible(self) -> list[PackageEntry]:
        if self._filtered_cache is not None:
            return self._filtered_cache
        if not self.query:
            self._filtered_cache = list(self.entries)
            return self._filtered_cache
        needle = self.query.casefold()
        tokens = [token for token in needle.split() if token]

        matches = []
        for entry in self.entries:
            name = entry.name.casefold()
            haystack = f"{entry.repo} {entry.version} {entry.description}".casefold()
            ranks = []
            for token in tokens:
                score = fuzzy_score(token, name)
                if score is None and token in haystack:
                    score = 1000
                if score is None:
                    break
                ranks.append(score)
            else:
                rank = 0 if name == needle else 1 if name.startswith(needle) else 2
                matches.append(((rank, sum(ranks), entry.is_aur, len(name), name), entry))
        matches.sort(key=lambda item: item[0])
        self._filtered_cache = [entry for _, entry in matches]
        return self._filtered_cache

    def merge_entries(self, entries: list[PackageEntry]) -> None:
        current = self.current()
        preferred = entry_key(current) if current else ""
        merged = {entry_key(entry): entry for entry in self.entries}
        official_names = {entry.name for entry in self.entries if entry.source == "repo"}
        for entry in entries:
            if entry.is_aur and entry.name in official_names:
                continue
            previous = merged.get(entry_key(entry))
            merged[entry_key(entry)] = replace(entry, installed=previous.installed if previous else entry.installed)
        self.entries_by_mode[self.mode] = list(merged.values())
        self._filtered_cache = None
        self.cursor = next((index for index, entry in enumerate(self.visible()) if entry_key(entry) == preferred), 0)

    def current(self) -> PackageEntry | None:
        visible = self.visible()
        if not visible:
            return None
        self.cursor = max(0, min(self.cursor, len(visible) - 1))
        return visible[self.cursor]

    def replace_entries(self, entries: list[PackageEntry]) -> None:
        self.entries_by_mode[self.mode] = entries
        self.selected.intersection_update(entry_key(entry) for entry in entries)
        self._filtered_cache = None
        self.cursor = self.scroll = 0

    def toggle_current(self) -> None:
        entry = self.current()
        if not entry:
            return
        key = entry_key(entry)
        if key in self.selected:
            self.selected.remove(key)
        else:
            self.selected.add(key)

    def selected_entries(self) -> list[PackageEntry]:
        return [entry for entry in self.entries if entry_key(entry) in self.selected]

    def select_all_visible(self) -> None:
        self.selected.update(entry_key(entry) for entry in self.visible())

    def clear_selection(self) -> None:
        self.selected.clear()

    def move(self, delta: int) -> None:
        visible = self.visible()
        if not visible:
            self.cursor = 0
            return
        self.cursor = max(0, min(len(visible) - 1, self.cursor + delta))

    def jump(self, start: bool) -> None:
        visible = self.visible()
        self.cursor = 0 if start or not visible else len(visible) - 1


def load_install_entries(*, refresh: bool = False, only: str | None = None) -> list[PackageEntry]:
    installed = {name for name, _ in packages.list_installed()}
    descriptions = packages.list_package_descriptions() if only != "aur" else {}
    entries: list[PackageEntry] = []
    official_names: set[str] = set()
    if only != "aur":
        official = packages.list_official()
        for repo, name, version in official:
            if name in official_names:
                continue
            official_names.add(name)
            entries.append(
                PackageEntry(
                    name=name,
                    repo=repo,
                    version=version,
                    installed=name in installed,
                    source="repo",
                    description=descriptions.get(name, ""),
                )
            )
    if only != "official":
        for name in packages.aur_list(force_refresh=refresh, cache_only=not refresh):
            if name in official_names:
                continue
            entries.append(
                PackageEntry(
                    name=name,
                    repo="aur",
                    version="-",
                    installed=name in installed,
                    source="aur",
                )
            )
    return sorted(entries, key=lambda entry: entry.name.casefold())


def load_uninstall_entries() -> list[PackageEntry]:
    descriptions = packages.list_package_descriptions(installed=True)
    origins: dict[str, str] = {}
    for repo, name, _ in packages.list_official():
        origins.setdefault(name, repo)
    return [
        PackageEntry(
            name=name,
            repo=origins.get(name, "AUR/本地"),
            version=version,
            installed=True,
            source="installed",
            description=descriptions.get(name, ""),
        )
        for name, version in sorted(packages.list_installed(), key=lambda item: item[0].casefold())
    ]


def _preview_text(entry: PackageEntry, mode: str, cancel_event: Event) -> str:
    if mode == MODE_INSTALL:
        return packages.package_info_text(entry.name, installed=entry.installed, source=entry.source, cancel_event=cancel_event)
    info = packages.package_info_text(entry.name, installed=True, cancel_event=cancel_event)
    chain = packages.preview_remove([entry.name], cancel_event=cancel_event)
    return info + "\n\n卸载依赖链（pacman -Rns）\n" + "\n".join(f"  - {name}" for name in chain)


def _run_curses_window(
    model: PackageModel,
    *,
    reload_callback,
    search_callback=None,
    notice: str = "",
) -> tuple[str, list[str]] | None:
    tui._init_locale()
    executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="nimniri-preview")
    pending: Future | None = None
    pending_key = ""
    preview_cache: dict[str, str] = {}
    active_key = ""
    active_since = monotonic()
    search_mode = False
    status = notice
    preview_offset = 0
    cancel_event = Event()
    search_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="nimniri-search")
    search_pending: Future | None = None
    search_cancel = Event()
    search_key = ("", "")
    requested_key = ("", "")
    completed_search = ("", "")
    search_since = monotonic()

    def draw(window):
        nonlocal pending, pending_key, active_key, active_since
        nonlocal search_mode, status, preview_offset
        nonlocal search_pending, search_key, requested_key, search_since
        nonlocal completed_search
        screen = tui.Screen(window)
        window.timeout(100)
        while True:
            height, width = window.getmaxyx()
            current_search = (model.mode, model.query.strip())
            if current_search != search_key:
                search_cancel.set()
                search_key = current_search
                search_since = monotonic()
                completed_search = ("", "")
            if search_pending is not None and search_pending.done():
                try:
                    results = search_pending.result()
                    if requested_key == search_key and not search_cancel.is_set():
                        model.merge_entries(results)
                        status = f"AUR 在线检索完成 · 返回 {len(results)} 项"
                        completed_search = requested_key
                except Exception as exc:
                    if requested_key == search_key and not search_cancel.is_set():
                        status = str(exc)
                        completed_search = requested_key
                search_pending = None
            if (
                search_callback is not None and model.mode == MODE_INSTALL and len(search_key[1]) >= 2
                and search_pending is None and completed_search != search_key and monotonic() - search_since >= 0.4
            ):
                search_cancel.clear()
                requested_key = search_key
                search_pending = search_executor.submit(search_callback, model.query, search_cancel)
                status = "正在检索 AUR · 本地模糊匹配可继续使用"
            visible = model.visible()
            entry = model.current()
            key = f"{model.mode}:{entry_key(entry)}" if entry else ""
            if key != active_key:
                cancel_event.set()
                active_key = key
                active_since = monotonic()
                preview_offset = 0
            if pending is not None and pending.done():
                try:
                    if not cancel_event.is_set():
                        preview_cache[pending_key] = pending.result()
                except Exception as exc:
                    preview_cache[pending_key] = f"详情读取失败\n{exc}"
                if len(preview_cache) > 128:
                    del preview_cache[next(iter(preview_cache))]
                pending = None
            if entry and pending is None and key not in preview_cache and monotonic() - active_since >= 0.18:
                pending_key = key
                cancel_event.clear()
                pending = executor.submit(_preview_text, entry, model.mode, cancel_event)
            split = width >= MIN_SPLIT_WIDTH
            available = max(2, height - 10)
            listed_rows = available if split else max(1, available // 2)
            list_width = list_pane_width(width)
            model.scroll = max(0, min(model.scroll, max(0, len(visible) - listed_rows)))
            if model.cursor < model.scroll:
                model.scroll = model.cursor
            elif model.cursor >= model.scroll + listed_rows:
                model.scroll = model.cursor - listed_rows + 1
            title = "npac · 安装软件包" if model.mode == MODE_INSTALL else "npacu · 卸载软件包"
            subtitle = f"匹配 {len(visible)} / {len(model.entries)} · 已选 {len(model.selected)} · M 切换模式"
            if model.query:
                subtitle += f" · {model.query}"
            hint = "↑↓ 移动 · / 搜索 · 空格 勾选 · A 全选 · D 清空 · Enter 确认 · Q 退出"
            if search_mode:
                hint = f"/ {model.query}▏  Enter 完成 · Esc 清空 · Ctrl+U 重输"
            summary = status or "模糊搜索 · 名称/描述/来源 · [ / ] 详情滚动 · R 刷新"
            ready = screen.frame(title, subtitle, summary, hint)
            if ready:
                screen.text(4, 3, package_row(None, list_width), screen.muted, list_width)
                for row, package in enumerate(visible[model.scroll : model.scroll + listed_rows]):
                    line = package_row(package, list_width, selected=entry_key(package) in model.selected)
                    attr = screen.selected if model.scroll + row == model.cursor else 0
                    screen.text(5 + row, 3, pad_display(truncate_display(line, list_width), list_width), attr)
                if split:
                    preview_column = list_width + 6
                    preview_top = 4
                    for row in range(4, height - 4):
                        screen.text(row, preview_column - 2, "│", screen.muted)
                else:
                    preview_column = 3
                    separator_row = 5 + listed_rows
                    screen.text(separator_row, 0, "├" + "─" * (width - 3) + "┤", screen.muted)
                    preview_top = separator_row + 1
                preview_width = max(1, width - preview_column - 4)
                preview_rows = max(0, height - preview_top - 5)
                screen.text(preview_top, preview_column, "软件包详情" if entry else "没有匹配的软件包", screen.accent, preview_width)
                preview = preview_cache.get(key, "正在读取详情…") if entry else "按 / 输入名称或描述关键词，支持模糊匹配"
                if entry and key not in preview_cache:
                    origin = "本机" if entry.repo == "installed" else entry.repo
                    preview = f"软件名称  {entry.name}\n软件来源  {origin}\n软件版本  {entry.version}\n\n" + preview
                lines = tui.wrap_text(preview, preview_width)
                preview_offset = min(preview_offset, max(0, len(lines) - preview_rows))
                for row, line in enumerate(lines[preview_offset : preview_offset + preview_rows]):
                    screen.text(preview_top + row + 1, preview_column, line, screen.muted, preview_width)
            window.refresh()
            pressed = tui.read_key(window)
            if pressed in (-1, curses.KEY_RESIZE):
                continue
            if not ready:
                if pressed in ("\x1b", "q", "Q"):
                    return None
                continue
            if search_mode:
                if pressed in ("\n", "\r"):
                    search_mode = False
                elif pressed in (curses.KEY_UP, curses.KEY_DOWN):
                    model.move(-1 if pressed == curses.KEY_UP else 1)
                elif pressed == "\x1b":
                    search_mode = False
                    model.set_query("")
                elif pressed in (curses.KEY_BACKSPACE, "\x7f", "\b"):
                    model.set_query(model.query[:-1])
                elif pressed == "\x15":
                    model.set_query("")
                elif isinstance(pressed, str) and pressed.isprintable():
                    model.set_query(model.query + pressed)
                continue
            if pressed in ("q", "Q", "\x1b"):
                return None
            if pressed == "/":
                search_mode = True
                status = ""
            elif pressed in ("m", "M"):
                other = MODE_UNINSTALL if model.mode == MODE_INSTALL else MODE_INSTALL
                if other not in model.entries_by_mode:
                    screen.text(height - 4, 3, "正在加载软件包列表…", screen.accent, width - 7)
                    window.refresh()
                    model.entries_by_mode[other] = reload_callback(other, False)
                model.switch_mode(other)
                status = f"已切换到{MODE_LABELS[other]} · 保留搜索词 · 已清空选择"
            elif pressed in ("r", "R"):
                screen.text(height - 4, 3, "正在刷新软件包列表…", screen.accent, width - 7)
                window.refresh()
                model.replace_entries(reload_callback(model.mode, True))
                search_cancel.set()
                completed_search = ("", "")
                preview_cache.clear()
                active_key = ""
                if pending is not None:
                    cancel_event.set()
                status = f"列表已刷新 · {len(model.entries)} 个包 · 已选 {len(model.selected)}"
            elif pressed in ("\n", "\r", curses.KEY_ENTER):
                chosen = model.selected_entries()
                if not chosen and entry:
                    chosen = [entry]
                if chosen:
                    return model.mode, [package.name for package in chosen]
            elif pressed in (curses.KEY_UP, "k"):
                model.move(-1)
                status = ""
            elif pressed in (curses.KEY_DOWN, "j"):
                model.move(1)
                status = ""
            elif pressed == curses.KEY_PPAGE:
                model.move(-listed_rows)
            elif pressed == curses.KEY_NPAGE:
                model.move(listed_rows)
            elif pressed in (curses.KEY_HOME, "g"):
                model.jump(True)
            elif pressed in (curses.KEY_END, "G"):
                model.jump(False)
            elif pressed in (" ", "\t", curses.KEY_BTAB):
                model.toggle_current()
                model.move(1)
            elif pressed in ("a", "A", "\x01"):
                model.select_all_visible()
            elif pressed in ("d", "D", "\x04"):
                model.clear_selection()
            elif pressed == "[":
                preview_offset = max(0, preview_offset - 1)
            elif pressed == "]":
                preview_offset += 1
            elif isinstance(pressed, str) and pressed.isprintable():
                model.set_query(model.query + pressed)
                search_mode = True
                status = ""

    try:
        return curses.wrapper(draw)
    except KeyboardInterrupt:
        return None
    finally:
        cancel_event.set()
        executor.shutdown(wait=True, cancel_futures=True)
        search_cancel.set()
        search_executor.shutdown(wait=True, cancel_futures=True)


def _print_entries(entries: list[PackageEntry]) -> None:
    for entry in entries:
        installed = "已安装" if entry.installed else ""
        print(f"{entry.source}\t{entry.name}\t{entry.version}\t{installed}")


def _confirm_and_install(
    names: list[str],
    *,
    assume_yes: bool,
    skip_review: bool,
    dry_run: bool,
) -> bool:
    print("\n将安装以下软件包：")
    for name in names:
        print(f"  - {name}")
    if dry_run:
        grouped = {"repo": [], "aur": []}
        for name in names:
            grouped[packages.package_source(name)].append(name)
        if grouped["repo"]:
            print("[计划] " + env.format_cmd(env.root_argv(["pacman", "-S", "--needed", "--", *grouped["repo"]])))
        if grouped["aur"]:
            helper = packages.aur_helper()
            if helper:
                print("[计划] " + env.format_cmd(packages._aur_command(helper, grouped["aur"], assume_yes=assume_yes, skip_review=skip_review)))
            else:
                env.warn("AUR 包需要 shelly / paru / yay：" + "、".join(grouped["aur"]))
        return True
    if not env.confirm("确认安装？", default=True, assume_yes=assume_yes):
        env.info("已取消。")
        return False
    outcome = packages.install_packages(names, assume_yes=assume_yes, skip_review=skip_review)
    state = State.load()
    for name in outcome.installed:
        state.record_package(name, source=outcome.sources.get(name, "repo"))
    if outcome.installed:
        state.save()
    if outcome.ok:
        env.ok("安装完成。")
    else:
        env.error("部分软件包安装失败：" + ", ".join(outcome.failed))
    return outcome.ok


def _confirm_and_remove(
    names: list[str],
    *,
    assume_yes: bool,
    dry_run: bool,
) -> bool:
    chain = packages.preview_remove(names)
    print("\n将卸载以下软件包及其依赖链（pacman -Rns）：")
    for name in chain:
        print(f"  - {name}")
    if dry_run:
        print("[计划] " + env.format_cmd(env.root_argv(["pacman", "-Rns", "--", *names])))
        return packages_cleanup(chain, dry_run=True)
    if not env.confirm(
        "确认卸载并清理已知残留（AUR 构建缓存与已知用户残留路径）？",
        default=False,
        assume_yes=assume_yes,
    ):
        env.info("已取消。")
        return False
    success = packages.remove_packages(names, assume_yes=True)
    state = State.load()
    if success:
        for name in chain:
            state.remove_package(name)
        state.save()
        env.ok("软件包已卸载。")
    else:
        env.error("软件包卸载失败。")
        return False
    remaining = [name for name in chain if packages.package_installed(name)]
    if remaining:
        env.warn("仍有软件包未成功卸载，跳过残留清理：" + ", ".join(remaining))
        return False
    cleanup = packages_cleanup(chain, dry_run=False)
    return cleanup


def packages_cleanup(names: list[str], *, dry_run: bool = False) -> bool:
    from . import uninstall

    report = uninstall.cleanup_package_residue(
        names,
        assume_yes=True,
        dry_run=dry_run,
    )
    if report.failed:
        env.warn("部分残留路径清理失败。")
        return False
    return True


def run_orphans(*, assume_yes: bool, use_tui: bool, dry_run: bool) -> int:
    orphans = packages.list_orphans()
    if not orphans:
        env.ok("没有发现孤儿包。")
        return 0
    if use_tui:
        choices = [tui.Choice(key=name, label=name, detail="孤儿包", checked=True) for name in orphans]
        selected = tui.select_items(
            "孤儿包清理",
            "以下软件包不再被任何已安装软件依赖",
            choices,
            searchable=True,
            confirm_text="卸载所选",
            cancel_text="取消",
        )
        if selected is None:
            env.info("已取消。")
            return 0
    else:
        if not assume_yes and not dry_run:
            env.error("非交互模式请加 --yes。")
            return 1
        selected = orphans
    if not selected:
        env.info("未选择任何孤儿包。")
        return 0
    return 0 if _confirm_and_remove(selected, assume_yes=assume_yes, dry_run=dry_run) else 1


def run_clean(*, keep: int, assume_yes: bool, dry_run: bool) -> int:
    if dry_run:
        print(f"[计划] 清理包缓存，每个包保留最近 {keep} 个版本")
        return 0
    if not env.confirm(
        f"清理包缓存，每个软件包保留最近 {keep} 个版本？",
        default=True,
        assume_yes=assume_yes,
    ):
        env.info("已取消。")
        return 0
    return 0 if packages.clean_package_cache(keep=keep, assume_yes=True) else 1


def load_entries_for_mode(mode: str, *, refresh: bool = False, only: str | None = None) -> list[PackageEntry]:
    if mode == MODE_UNINSTALL:
        return load_uninstall_entries()
    return load_install_entries(refresh=refresh, only=only)


def run_interactive(
    mode: str,
    *,
    initial_query: str = "",
    refresh: bool = False,
    only: str | None = None,
    assume_yes: bool = False,
    skip_review: bool = True,
    dry_run: bool = False,
) -> int:
    env.info("正在加载软件包列表，请稍候...")
    entries_by_mode = {mode: load_entries_for_mode(mode, refresh=refresh, only=only)}
    model = PackageModel(mode, entries_by_mode)
    if initial_query:
        model.set_query(initial_query)

    def reload_mode(current_mode: str, refresh_list: bool) -> list[PackageEntry]:
        return load_entries_for_mode(current_mode, refresh=refresh_list, only=only)

    installed_names = {name for name, _ in packages.list_installed()}

    def search_aur(query: str, cancel: Event) -> list[PackageEntry]:
        return [replace(entry, installed=entry.name in installed_names) for entry in packages.aur_search_entries(query, cancel_event=cancel)]

    result = _run_curses_window(
        model, reload_callback=reload_mode,
        search_callback=search_aur if only != "official" else None,
    )
    if result is None:
        env.info("已取消。")
        return 0
    action_mode, names = result
    if action_mode == MODE_INSTALL:
        return 0 if _confirm_and_install(
            names,
            assume_yes=assume_yes,
            skip_review=skip_review,
            dry_run=dry_run,
        ) else 1
    return 0 if _confirm_and_remove(names, assume_yes=assume_yes, dry_run=dry_run) else 1


def _build_parser(mode: str) -> argparse.ArgumentParser:
    title = "npac（安装软件包）" if mode == MODE_INSTALL else "npacu（卸载软件包）"
    parser = argparse.ArgumentParser(
        prog="npac" if mode == MODE_INSTALL else "npacu",
        description=title + "；交互窗口中按 M 可在安装/卸载模式间切换",
    )
    parser.add_argument("query", nargs="*", help="搜索关键字；非交互模式下配合 --yes 作为包名")
    parser.add_argument("-l", "--list", action="store_true", help="只输出匹配列表")
    parser.add_argument("-r", "--refresh", action="store_true", help="强制刷新 AUR 包列表缓存")
    parser.add_argument("-y", "--yes", action="store_true", help="跳过确认")
    parser.add_argument("--review", action="store_true", help="AUR 安装时保留 PKGBUILD 审阅")
    parser.add_argument(
        "--only",
        choices=("official", "aur"),
        help="只列出官方仓库或 AUR 软件包",
    )
    parser.add_argument("-n", "--dry-run", action="store_true", help="只显示计划")
    return parser


def _handle_uninstall_subcommands(argv: list[str]) -> int | None:
    if not argv:
        return None
    if argv[0] == "orphans":
        parser = argparse.ArgumentParser(prog="npacu orphans", description="列出并卸载孤儿包")
        parser.add_argument("-y", "--yes", action="store_true")
        parser.add_argument("-n", "--dry-run", action="store_true")
        args = parser.parse_args(argv[1:])
        use_tui = env.is_tty() and not args.yes
        return run_orphans(assume_yes=args.yes, use_tui=use_tui, dry_run=args.dry_run)
    if argv[0] == "clean":
        parser = argparse.ArgumentParser(prog="npacu clean", description="清理 pacman 包缓存")
        parser.add_argument("-k", "--keep", type=int, default=3)
        parser.add_argument("-y", "--yes", action="store_true")
        parser.add_argument("-n", "--dry-run", action="store_true")
        args = parser.parse_args(argv[1:])
        if args.keep < 0:
            parser.error("--keep 必须是非负整数")
        return run_clean(keep=args.keep, assume_yes=args.yes, dry_run=args.dry_run)
    return None


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or argv[0] not in (MODE_INSTALL, MODE_UNINSTALL):
        print("用法: python3 -m nimniri.pkg_window install|uninstall [选项]", file=sys.stderr)
        return 2
    mode = argv.pop(0)
    if mode == MODE_UNINSTALL:
        sub_result = _handle_uninstall_subcommands(argv)
        if sub_result is not None:
            return sub_result
    args = _build_parser(mode).parse_args(argv)
    use_tui = env.is_tty() and not args.dry_run and not args.yes
    query = " ".join(args.query)
    skip_review = not args.review

    if args.list:
        entries = load_entries_for_mode(mode, refresh=args.refresh, only=args.only)
        if query:
            model = PackageModel(mode, {mode: entries})
            model.set_query(query)
            if mode == MODE_INSTALL and args.only != "official" and len(query.strip()) >= 2:
                try:
                    installed = {name for name, _ in packages.list_installed()}
                    model.merge_entries([
                        replace(entry, installed=entry.name in installed)
                        for entry in packages.aur_search_entries(query)
                    ])
                except RuntimeError as exc:
                    env.warn(str(exc))
            entries = model.visible()
        _print_entries(entries)
        return 0

    if use_tui:
        return run_interactive(
            mode,
            initial_query=query,
            refresh=args.refresh,
            only=args.only,
            assume_yes=args.yes,
            skip_review=skip_review,
            dry_run=args.dry_run,
        )

    if not args.query:
        env.error("当前不是交互终端；请加 --list，或在 --yes 后提供软件包名。")
        return 2
    names = list(dict.fromkeys(args.query))
    if mode == MODE_INSTALL:
        return 0 if _confirm_and_install(
            names,
            assume_yes=args.yes,
            skip_review=skip_review,
            dry_run=args.dry_run,
        ) else 1
    return 0 if _confirm_and_remove(names, assume_yes=args.yes, dry_run=args.dry_run) else 1


if __name__ == "__main__":
    sys.exit(main())
