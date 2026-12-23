"""Shared paths, terminal helpers, and subprocess utilities."""

from __future__ import annotations

import hashlib
import os
import re
import signal
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Iterable, Sequence
from threading import Event

PROJECT_ROOT = Path(__file__).resolve().parent.parent
PROJECT_NAME = "nimniri"


def home_dir() -> Path:
    return Path(os.environ.get("HOME") or str(Path.home()))


def xdg_config_home() -> Path:
    return Path(os.environ.get("XDG_CONFIG_HOME") or str(home_dir() / ".config"))


def xdg_data_home() -> Path:
    return Path(os.environ.get("XDG_DATA_HOME") or str(home_dir() / ".local/share"))


def xdg_state_home() -> Path:
    return Path(os.environ.get("XDG_STATE_HOME") or str(home_dir() / ".local/state"))


def xdg_cache_home() -> Path:
    return Path(os.environ.get("XDG_CACHE_HOME") or str(home_dir() / ".cache"))


def state_dir() -> Path:
    return xdg_state_home() / PROJECT_NAME


def cache_dir() -> Path:
    return xdg_cache_home() / PROJECT_NAME


def state_file() -> Path:
    return state_dir() / "state.json"


def backup_dir() -> Path:
    return xdg_config_home() / "NimNiri" / "bak"


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def machine_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    env = os.environ.copy()
    env["LC_ALL"] = "C"
    env["LANG"] = "C"
    if extra:
        env.update(extra)
    return env


def run(
    argv: Sequence[str],
    *,
    capture: bool = False,
    text: bool = True,
    cwd: str | Path | None = None,
    env: dict[str, str] | None = None,
    timeout: float | None = None,
    input_text: str | None = None,
    cancel_event: Event | None = None,
) -> subprocess.CompletedProcess:
    args = [str(a) for a in argv]
    try:
        if cancel_event is not None:
            with subprocess.Popen(
                args, cwd=str(cwd) if cwd else None, env=env, text=text,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True,
            ) as process:
                from time import monotonic

                deadline = monotonic() + (timeout if timeout is not None else 30)
                while True:
                    if cancel_event.is_set() or monotonic() >= deadline:
                        try:
                            os.killpg(process.pid, signal.SIGKILL)
                        except ProcessLookupError:
                            pass
                        stdout, stderr = process.communicate()
                        return subprocess.CompletedProcess(args, 124, stdout, stderr)
                    try:
                        stdout, stderr = process.communicate(timeout=0.1)
                        return subprocess.CompletedProcess(args, process.returncode, stdout, stderr)
                    except subprocess.TimeoutExpired:
                        continue
        if capture:
            return subprocess.run(
                args,
                cwd=str(cwd) if cwd else None,
                env=env,
                input=input_text,
                text=text,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                timeout=timeout,
                check=False,
            )
        return subprocess.run(
            args,
            cwd=str(cwd) if cwd else None,
            env=env,
            input=input_text,
            text=text,
            timeout=timeout,
            check=False,
        )
    except FileNotFoundError as exc:
        return subprocess.CompletedProcess(args, 127, "", str(exc))
    except subprocess.TimeoutExpired as exc:
        return subprocess.CompletedProcess(args, 124, "", f"命令超时: {argv[0]} ({exc.timeout}s)")
    except OSError as exc:
        return subprocess.CompletedProcess(args, 126, "", str(exc))


def root_argv(argv: Sequence[str]) -> list[str]:
    args = [str(a) for a in argv]
    if os.geteuid() == 0:
        return args
    return ["sudo", "--", *args]


def run_root(
    argv: Sequence[str],
    *,
    capture: bool = False,
    text: bool = True,
    env: dict[str, str] | None = None,
    timeout: float | None = None,
) -> subprocess.CompletedProcess:
    return run(root_argv(argv), capture=capture, text=text, env=env, timeout=timeout)


def have(cmd: str) -> bool:
    return shutil.which(cmd) is not None


def app_command_exists(command: str) -> bool:
    if not command:
        return False
    if shutil.which(command):
        return True
    local = home_dir() / ".local" / "bin" / command
    return local.is_file() and os.access(local, os.X_OK)


def expand_target(value: str) -> Path:
    text = os.path.expandvars(value)
    if text == "~":
        return home_dir()
    if text.startswith("~/"):
        return home_dir() / text[2:]
    return Path(text)


def ensure_dir(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def write_atomic(path: Path, data: bytes, mode: int | None = None) -> None:
    ensure_dir(path.parent)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=str(path.parent))
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        if mode is not None:
            os.chmod(tmp, mode)
        os.replace(tmp, path)
    except Exception:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise


def backup_file(path: Path) -> tuple[Path, bool]:
    path = Path(path)
    if not (path.exists() or path.is_symlink()):
        raise FileNotFoundError(path)
    absolute = path.absolute()
    home = home_dir().absolute()
    try:
        relative = absolute.relative_to(home)
    except ValueError:
        relative = Path("_root") / str(absolute).lstrip("/")
    destination = backup_dir() / relative
    candidate = destination
    if candidate.exists() or candidate.is_symlink():
        if (
            candidate.is_file()
            and not candidate.is_symlink()
            and not path.is_symlink()
            and candidate.read_bytes() == path.read_bytes()
        ):
            return candidate, False
        index = 1
        while True:
            candidate = destination.with_name(f"{destination.name}.{index}")
            if not candidate.exists() and not candidate.is_symlink():
                break
            if (
                candidate.is_file()
                and not candidate.is_symlink()
                and not path.is_symlink()
                and candidate.read_bytes() == path.read_bytes()
            ):
                return candidate, False
            index += 1
    ensure_dir(candidate.parent)
    if path.is_symlink():
        os.symlink(os.readlink(path), candidate)
    else:
        write_atomic(candidate, path.read_bytes(), mode=path.stat().st_mode & 0o777)
    return candidate, True


def size_bytes(text: str) -> int:
    match = re.search(r"([0-9]+(?:\.[0-9]+)?)\s*([KMGT]?i?B)", text.strip(), re.IGNORECASE)
    if not match:
        return 0
    value = float(match.group(1))
    unit = match.group(2).lower()
    factors = {
        "b": 1,
        "kb": 1000,
        "kib": 1024,
        "mb": 1000**2,
        "mib": 1024**2,
        "gb": 1000**3,
        "gib": 1024**3,
        "tb": 1000**4,
        "tib": 1024**4,
    }
    return int(value * factors.get(unit, 1))


def human_size(num: int) -> str:
    if num <= 0:
        return "未知"
    value = float(num)
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if value < 1024 or unit == "TiB":
            if unit == "B":
                return f"{int(value)} B"
            return f"{value:.2f} {unit}"
        value /= 1024
    return f"{num} B"


def display_width(text: str) -> int:
    import unicodedata

    width = 0
    for char in text:
        if unicodedata.combining(char) or unicodedata.category(char) in ("Cc", "Cf"):
            continue
        width += 2 if unicodedata.east_asian_width(char) in ("W", "F") else 1
    return width


def pad_display(text: str, width: int) -> str:
    if display_width(text) >= width:
        return text
    return text + " " * (width - display_width(text))


def truncate_display(text: str, width: int) -> str:
    if width <= 0:
        return ""
    if display_width(text) <= width:
        return text
    if width == 1:
        return "…"
    result = []
    used = 0
    import unicodedata

    for char in text:
        char_width = 0 if unicodedata.combining(char) or unicodedata.category(char) in ("Cc", "Cf") else (
            2 if unicodedata.east_asian_width(char) in ("W", "F") else 1
        )
        if used + char_width > width - 1:
            break
        result.append(char)
        used += char_width
    return "".join(result) + "…"


def use_color(stream=None) -> bool:
    stream = stream or sys.stdout
    return bool(getattr(stream, "isatty", lambda: False)()) and "NO_COLOR" not in os.environ


class Colors:
    def __init__(self, enabled: bool | None = None):
        self.enabled = use_color() if enabled is None else enabled
        self.reset = "\033[0m" if self.enabled else ""
        self.bold = "\033[1m" if self.enabled else ""
        self.dim = "\033[2m" if self.enabled else ""
        self.red = "\033[31m" if self.enabled else ""
        self.green = "\033[32m" if self.enabled else ""
        self.yellow = "\033[33m" if self.enabled else ""
        self.blue = "\033[34m" if self.enabled else ""
        self.cyan = "\033[36m" if self.enabled else ""


COLORS = Colors()


def info(message: str) -> None:
    print(f"{COLORS.cyan}[信息]{COLORS.reset} {message}")


def ok(message: str) -> None:
    print(f"{COLORS.green}[完成]{COLORS.reset} {message}")


def warn(message: str) -> None:
    print(f"{COLORS.yellow}[注意]{COLORS.reset} {message}", file=sys.stderr)


def error(message: str) -> None:
    print(f"{COLORS.red}[错误]{COLORS.reset} {message}", file=sys.stderr)


def section(title: str, detail: str = "") -> None:
    width = min(88, shutil.get_terminal_size((80, 24)).columns)
    rule = "─" * max(0, width - display_width(title) - 5)
    print(f"\n{COLORS.cyan}{COLORS.bold}── {title} {rule}{COLORS.reset}")
    if detail:
        print(f"{COLORS.dim}{detail}{COLORS.reset}")


def is_tty() -> bool:
    if os.environ.get("NIMNIRI_NO_TUI") == "1":
        return False
    return (
        sys.stdin.isatty()
        and sys.stdout.isatty()
        and os.environ.get("TERM", "") not in ("", "dumb")
    )


def confirm(prompt: str, default: bool = False, assume_yes: bool = False) -> bool:
    if assume_yes:
        return True
    if not sys.stdin.isatty():
        return False
    suffix = "[Y/n]" if default else "[y/N]"
    try:
        answer = input(f"{prompt} {suffix} ").strip().lower()
    except EOFError:
        return False
    if not answer:
        return default
    return answer in ("y", "yes", "是")


def format_cmd(argv: Iterable[str]) -> str:
    import shlex

    return " ".join(shlex.quote(str(a)) for a in argv)
