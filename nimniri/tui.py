"""标准库 curses 界面、布局与选择器。"""

from __future__ import annotations

import curses
import locale
import os
from dataclasses import dataclass

from .env import display_width, pad_display, truncate_display


@dataclass
class Choice:
    key: str
    label: str
    detail: str = ""
    checked: bool = True
    group: bool = False


def _safe_addstr(win, y: int, x: int, text: str, attr: int = 0) -> None:
    height, width = win.getmaxyx()
    if y < 0 or y >= height or x < 0 or x >= width - 1:
        return
    clean = "".join(char if char.isprintable() else " " for char in text)
    try:
        win.addstr(y, x, truncate_display(clean, width - x - 1), attr)
    except curses.error:
        pass


def _init_locale() -> None:
    try:
        locale.setlocale(locale.LC_ALL, "")
    except locale.Error:
        pass


class Screen:
    def __init__(self, window):
        self.window = window
        self.accent = curses.A_BOLD
        self.muted = curses.A_DIM
        self.selected = curses.A_REVERSE | curses.A_BOLD
        self.success = curses.A_BOLD
        try:
            curses.curs_set(0)
        except curses.error:
            pass
        window.keypad(True)
        if "NO_COLOR" not in os.environ and curses.has_colors():
            try:
                curses.start_color()
                background = curses.COLOR_BLACK
                try:
                    curses.use_default_colors()
                    background = -1
                except curses.error:
                    pass
                curses.init_pair(1, curses.COLOR_CYAN, background)
                curses.init_pair(2, curses.COLOR_WHITE, curses.COLOR_BLUE)
                curses.init_pair(3, curses.COLOR_GREEN, background)
                self.accent = curses.color_pair(1) | curses.A_BOLD
                self.selected = curses.color_pair(2) | curses.A_BOLD
                self.success = curses.color_pair(3) | curses.A_BOLD
            except curses.error:
                pass

    def text(self, row: int, column: int, text: str, attr: int = 0, width: int | None = None) -> None:
        if width is not None:
            text = truncate_display(text, width)
        _safe_addstr(self.window, row, column, text, attr)

    def frame(self, title: str, subtitle: str, summary: str, hint: str) -> bool:
        self.window.erase()
        height, width = self.window.getmaxyx()
        if height < 12 or width < 40:
            self.text(0, 0, title, self.accent)
            self.text(2, 0, "终端过小，请调整至至少 40 列 × 12 行")
            self.text(height - 1, 0, "Esc / Q 返回", self.muted)
            return False
        self.text(0, 0, "╭" + "─" * (width - 3) + "╮", self.accent)
        self.text(height - 1, 0, "╰" + "─" * (width - 3) + "╯", self.accent)
        for row in range(1, height - 1):
            self.text(row, 0, "│", self.accent)
            self.text(row, width - 2, "│", self.accent)
        self.text(1, 3, title, self.accent, width - 7)
        self.text(2, 3, subtitle, self.muted, width - 7)
        self.text(3, 1, "─" * (width - 3), self.muted)
        self.text(height - 4, 3, summary, self.accent, width - 7)
        self.text(height - 3, 1, "─" * (width - 3), self.muted)
        self.text(height - 2, 3, hint, self.muted, width - 7)
        return True


def read_key(window) -> str | int:
    try:
        return window.get_wch()
    except curses.error:
        return -1


def wrap_text(text: str, width: int) -> list[str]:
    lines: list[str] = []
    for paragraph in text.splitlines():
        line = ""
        used = 0
        for char in paragraph.expandtabs(4):
            if not char.isprintable():
                continue
            char_width = display_width(char)
            if used + char_width > max(1, width):
                lines.append(line)
                line = ""
                used = 0
            line += char
            used += char_width
        lines.append(line)
    return lines


def _select(
    title: str,
    subtitle: str,
    items: list[Choice],
    *,
    multiple: bool,
    searchable: bool = False,
    confirm_text: str = "确认",
    cancel_text: str = "返回",
) -> list[str] | None:
    _init_locale()
    all_items = list(items)
    selected = {item.key for item in all_items if item.checked and not item.group}
    query = ""
    search_mode = False
    cursor = 0
    offset = 0
    visible = all_items
    detail_offset = 0
    detail_key = ""

    def seek(index: int, step: int) -> int:
        if not visible:
            return 0
        index = max(0, min(index, len(visible) - 1))
        while 0 <= index < len(visible) and visible[index].group:
            index += step
        return max(0, min(index, len(visible) - 1))

    def draw(window):
        nonlocal query, search_mode, cursor, offset, visible, detail_offset, detail_key
        screen = Screen(window)
        while True:
            height, width = window.getmaxyx()
            cursor = seek(cursor, 1)
            split = width >= 100
            body_rows = max(1, height - 9)
            rows = body_rows if split else max(1, body_rows // 2)
            offset = max(0, min(offset, max(0, len(visible) - rows)))
            if cursor < offset:
                offset = cursor
            elif cursor >= offset + rows:
                offset = cursor - rows + 1
            if multiple:
                summary = f"已选 {len(selected)} / {len(all_items)} · 匹配 {len(visible)}"
            else:
                summary = f"{cursor + 1 if visible else 0} / {len(visible)}"
            if query:
                summary += f" · 搜索 {query}"
            hint = f"↑↓ 移动 · Enter {confirm_text} · Esc {cancel_text}"
            if multiple:
                hint = f"空格 勾选 · A 全选 · N 清空 · Enter {confirm_text} · Esc {cancel_text}"
            if searchable:
                hint += " · / 搜索"
            if not multiple:
                hint += " · [/] 详情滚动"
            if search_mode:
                hint = f"/ {query}▏  Enter 完成 · Esc 清空 · Ctrl+U 重输"
            ready = screen.frame(title, subtitle, summary, hint)
            if ready:
                list_width = (width - 8) // 2 if split else width - 8
                screen.text(4, 3, "选择项目" if multiple else "操作", screen.muted)
                for row, item in enumerate(visible[offset : offset + rows]):
                    index = offset + row
                    mark = "    " if item.group else (("[✓] " if item.key in selected else "[ ] ") if multiple else "› ")
                    line = mark + item.label
                    attr = screen.accent if item.group else (screen.selected if index == cursor else 0)
                    if index != cursor and multiple and not item.group and item.key in selected:
                        attr = screen.success
                    screen.text(5 + row, 3, pad_display(truncate_display(line, list_width), list_width), attr)
                if not visible:
                    screen.text(5, 3, "没有匹配项，按 / 修改搜索条件", screen.muted, list_width)
                if visible:
                    column = list_width + 6 if split else 3
                    detail_top = 4 if split else 6 + rows
                    if split:
                        for row in range(4, height - 4):
                            screen.text(row, column - 2, "│", screen.muted)
                    detail_width = width - column - 4
                    detail_rows = max(0, height - 5 - detail_top)
                    if detail_rows:
                        if detail_key != visible[cursor].key:
                            detail_key = visible[cursor].key
                            detail_offset = 0
                        detail_lines = wrap_text(visible[cursor].detail, detail_width)
                        detail_offset = min(detail_offset, max(0, len(detail_lines) - detail_rows))
                        screen.text(detail_top, column, visible[cursor].label, screen.accent, detail_width)
                        for row, line in enumerate(detail_lines[detail_offset : detail_offset + detail_rows]):
                            screen.text(detail_top + 1 + row, column, line, screen.muted)
            window.refresh()
            key = read_key(window)
            if key == curses.KEY_RESIZE:
                continue
            if not ready:
                if key in ("\x1b", "q", "Q"):
                    return None
                continue
            if search_mode:
                if key in ("\n", "\r", "\x1b"):
                    search_mode = False
                    if key == "\x1b":
                        query = ""
                elif key in (curses.KEY_BACKSPACE, "\x7f", "\b"):
                    query = query[:-1]
                elif key == "\x15":
                    query = ""
                elif isinstance(key, str) and key.isprintable():
                    query += key
                tokens = query.casefold().split()
                visible = [
                    item for item in all_items
                    if all(token in f"{item.key} {item.label} {item.detail}".casefold() for token in tokens)
                ]
                cursor = offset = 0
                continue
            if key in ("\x1b", "q", "Q"):
                return None
            if key in ("\n", "\r", curses.KEY_ENTER):
                if multiple:
                    return [item.key for item in all_items if item.key in selected]
                return [visible[cursor].key] if visible and not visible[cursor].group else None
            if key in (curses.KEY_UP, "k"):
                cursor = seek(cursor - 1, -1)
            elif key in (curses.KEY_DOWN, "j"):
                cursor = seek(cursor + 1, 1)
            elif key == curses.KEY_PPAGE:
                cursor = seek(cursor - rows, -1)
            elif key == curses.KEY_NPAGE:
                cursor = seek(cursor + rows, 1)
            elif key in (curses.KEY_HOME, "g"):
                cursor = seek(0, 1)
            elif key in (curses.KEY_END, "G"):
                cursor = seek(len(visible) - 1, -1)
            elif multiple and key in (" ", "\t") and visible:
                if not visible[cursor].group:
                    selected.symmetric_difference_update({visible[cursor].key})
            elif multiple and key in ("a", "A"):
                selected.update(item.key for item in visible)
                selected.difference_update(item.key for item in visible if item.group)
            elif multiple and key in ("n", "N", "d", "D"):
                selected.difference_update(item.key for item in visible)
            elif key == "/" and searchable:
                search_mode = True
            elif key == "[":
                detail_offset = max(0, detail_offset - 1)
            elif key == "]":
                detail_offset += 1

    try:
        return curses.wrapper(draw)
    except KeyboardInterrupt:
        return None


def select_items(
    title: str,
    subtitle: str,
    items: list[Choice],
    *,
    searchable: bool = False,
    confirm_text: str = "确认",
    cancel_text: str = "取消",
) -> list[str] | None:
    return _select(
        title, subtitle, items, multiple=True, searchable=searchable,
        confirm_text=confirm_text, cancel_text=cancel_text,
    )


def select_one(title: str, subtitle: str, items: list[Choice]) -> str | None:
    result = _select(title, subtitle, items, multiple=False)
    return result[0] if result else None


def show_report(title: str, lines: list[str]) -> None:
    _select(
        title, "查看执行结果，Enter / Esc 返回",
        [Choice(str(index), line, line) for index, line in enumerate(lines)],
        multiple=False, confirm_text="返回",
    )


def select_updates(title: str, items: list[Choice]) -> list[str] | None:
    return select_items(
        title,
        "默认勾选全部更新，可搜索、逐项取消或跳过本流程",
        items,
        searchable=True,
        confirm_text="更新所选",
        cancel_text="跳过",
    )
