"""Arch package backend shared by nimniri, npac, npacu and sysup."""

from __future__ import annotations

import json
import re
import time
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from threading import Event
from typing import Iterable, Sequence

from . import env
from .package_text import localize_info
from .env import (
    cache_dir,
    error,
    format_cmd,
    have,
    human_size,
    info,
    machine_env,
    run,
    run_root,
    size_bytes,
    warn,
    write_atomic,
)

UPDATE_CACHE_TTL = 24 * 60 * 60
ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")


class UpdateQueryError(RuntimeError):
    pass


@dataclass(frozen=True)
class PackageEntry:
    name: str
    repo: str
    version: str
    installed: bool
    source: str  # "repo" or "aur"
    description: str = ""

    @property
    def is_aur(self) -> bool:
        return self.source == "aur"


@dataclass(frozen=True)
class UpdateItem:
    category: str  # "repo", "aur" or "flatpak"
    name: str
    old: str = ""
    new: str = ""
    display: str = ""

    def label(self) -> str:
        prefix = {
            "repo": "官方",
            "aur": "AUR",
            "flatpak": "Flatpak",
        }.get(self.category, self.category)
        return f"[{prefix}] {self.display or self.name}"


@dataclass(frozen=True)
class InstallOutcome:
    ok: bool
    installed: list[str]
    failed: list[str]
    sources: dict[str, str] = field(default_factory=dict)


def strip_ansi(text: str) -> str:
    return ANSI_RE.sub("", text)


def pacman_ready() -> bool:
    return have("pacman")


def package_installed(pkg: str) -> bool:
    if not pkg or pkg.startswith("-") or not have("pacman"):
        return False
    probe = run(["pacman", "-T", "--", pkg], capture=True, env=machine_env(), timeout=15)
    if probe.returncode == 0:
        return True
    query = run(["pacman", "-Q", "--", pkg], capture=True, env=machine_env(), timeout=15)
    return query.returncode == 0


def package_source(pkg: str) -> str:
    if have("pacman"):
        probe = run(["pacman", "-Si", "--", pkg], capture=True, env=machine_env(), timeout=20)
        if probe.returncode == 0:
            return "repo"
    return "aur"


def package_info_text(pkg: str, *, installed: bool = False, source: str | None = None, cancel_event: Event | None = None) -> str:
    if installed:
        result = run(["pacman", "-Qi", "--", pkg], capture=True, env=machine_env(), timeout=20, cancel_event=cancel_event)
        return localize_info(result.stdout.strip()) if result.returncode == 0 else f"未找到 {pkg} 的本地信息"
    if source == "aur":
        helper = aur_helper()
        if helper in ("paru", "yay"):
            result = run([helper, "-Si", "--", pkg], capture=True, env=machine_env(), timeout=30, cancel_event=cancel_event)
            if result.returncode == 0 and result.stdout.strip():
                return localize_info(result.stdout.strip())
        if helper == "shelly":
            result = run(
                ["shelly", "search", "aur", pkg, "--json"],
                capture=True,
                env=machine_env(),
                timeout=30,
                cancel_event=cancel_event,
            )
            if result.returncode == 0 and result.stdout.strip():
                try:
                    payload = json.loads(result.stdout)
                    candidates = payload if isinstance(payload, list) else payload.get("results", [])
                    for item in candidates:
                        if isinstance(item, dict) and (item.get("Name") or item.get("name")) == pkg:
                            fields = {"Repository": "AUR", **item}
                            rendered = "\n".join(f"{key if key in ('URL', 'ID') else key[:1].upper() + key[1:]} : {value}" for key, value in fields.items())
                            return localize_info(rendered)
                except (ValueError, TypeError, AttributeError):
                    pass
        details = aur_rpc_info(pkg, cancel_event=cancel_event)
        if details:
            return localize_info(details)
        return f"AUR 软件包: {pkg}\n（当前助手不提供离线详情）"
    result = run(["pacman", "-Si", "--", pkg], capture=True, env=machine_env(), timeout=20, cancel_event=cancel_event)
    return localize_info(result.stdout.strip()) if result.returncode == 0 else f"未找到 {pkg} 的仓库信息"


def package_download_size(pkg: str, source: str = "repo") -> int:
    if source != "repo":
        return 0
    result = run(["pacman", "-Si", "--", pkg], capture=True, env=machine_env(), timeout=20)
    if result.returncode != 0:
        return 0
    for line in result.stdout.splitlines():
        if line.strip().lower().startswith("download size"):
            match = re.search(r":\s*(.+)$", line)
            if match:
                return size_bytes(match.group(1))
    return 0


def estimate_download_size(packages: Iterable[tuple[str, str]]) -> int:
    total = 0
    for pkg, source in packages:
        if package_installed(pkg):
            continue
        total += package_download_size(pkg, source)
    return total


def aur_helper() -> str | None:
    for name in ("paru", "yay", "shelly"):
        if have(name):
            return name
    return None


def aur_list_helper() -> str | None:
    for name in ("paru", "yay"):
        if have(name):
            return name
    return None


def list_installed() -> list[tuple[str, str]]:
    if not have("pacman"):
        return []
    result = run(["pacman", "-Q"], capture=True, env=machine_env(), timeout=30)
    items: list[tuple[str, str]] = []
    if result.returncode != 0:
        return items
    for line in result.stdout.splitlines():
        parts = line.split()
        if len(parts) >= 2:
            items.append((parts[0], parts[1]))
    return items


def list_official() -> list[tuple[str, str, str]]:
    if not have("pacman"):
        return []
    result = run(["pacman", "-Sl"], capture=True, env=machine_env(), timeout=60)
    items: list[tuple[str, str, str]] = []
    if result.returncode != 0:
        return items
    for line in result.stdout.splitlines():
        parts = line.split()
        if len(parts) >= 3:
            items.append((parts[0], parts[1], parts[2]))
    return items


def list_package_descriptions(*, installed: bool = False) -> dict[str, str]:
    if not have("pacman"):
        return {}
    result = run(["pacman", "-Qs" if installed else "-Ss", "."], capture=True, env=machine_env(), timeout=30)
    descriptions: dict[str, str] = {}
    current = ""
    for line in (result.stdout or "").splitlines():
        if line and not line[0].isspace():
            match = re.match(r"^[^/\s]+/([^\s]+)\s", line)
            current = match[1] if match else ""
        elif current and current not in descriptions:
            descriptions[current] = line.strip()
    return descriptions


def aur_list(force_refresh: bool = False, *, cache_only: bool = False) -> list[str]:
    helper = aur_list_helper()
    cache_path = cache_dir() / "aur-list.txt"
    if cache_only:
        if cache_path.is_file():
            return [line.strip() for line in cache_path.read_text(encoding="utf-8").splitlines() if line.strip()]
        return []
    if not force_refresh and cache_path.is_file():
        age = time.time() - cache_path.stat().st_mtime
        if age < UPDATE_CACHE_TTL:
            return [line.strip() for line in cache_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if not helper:
        if cache_path.is_file():
            return [line.strip() for line in cache_path.read_text(encoding="utf-8").splitlines() if line.strip()]
        return []

    commands = [[helper, "-Slq", "--aur"]]
    if helper == "yay":
        commands.append([helper, "-Slqa"])
    result = None
    for command in commands:
        candidate = run(command, capture=True, env=machine_env(), timeout=90)
        if candidate.returncode == 0 and candidate.stdout.strip():
            result = candidate
            break
    if result is None:
        if cache_path.is_file():
            warn("AUR 列表刷新失败，继续使用旧缓存")
            return [line.strip() for line in cache_path.read_text(encoding="utf-8").splitlines() if line.strip()]
        return []
    names = sorted({line.strip() for line in result.stdout.splitlines() if line.strip()})
    try:
        write_atomic(cache_path, ("\n".join(names) + "\n").encode("utf-8"), mode=0o644)
    except OSError:
        pass
    return names


def _aur_rpc(path: str, *, cancel_event: Event | None = None) -> dict:
    result = run(
        ["curl", "-q", "-fsSL", "--connect-timeout", "3", "--max-time", "8", "https://aur.archlinux.org/rpc/v5/" + path],
        capture=True, env=machine_env(), timeout=9, cancel_event=cancel_event,
    )
    if result.returncode != 0:
        raise RuntimeError("AUR 查询失败，请检查网络后重试")
    try:
        payload = json.loads(result.stdout)
    except (ValueError, TypeError) as exc:
        raise RuntimeError("AUR 返回了无效数据") from exc
    if not isinstance(payload, dict) or payload.get("type") == "error":
        raise RuntimeError("AUR 查询失败，请缩小搜索范围")
    return payload


def aur_search_entries(query: str, *, cancel_event: Event | None = None) -> list[PackageEntry]:
    terms = query.split()
    if not terms:
        return []
    term = max(terms, key=len)
    if len(term) < 2:
        return []
    payload = _aur_rpc("search/" + urllib.parse.quote(term, safe="") + "?by=name-desc", cancel_event=cancel_event)
    results = payload.get("results", [])
    if not isinstance(results, list):
        raise RuntimeError("AUR 返回了无效搜索列表")
    return [
        PackageEntry(str(item["Name"]), "aur", str(item.get("Version") or "-"), False, "aur", str(item.get("Description") or ""))
        for item in results if isinstance(item, dict) and item.get("Name")
    ]


def aur_rpc_info(pkg: str, *, cancel_event: Event | None = None) -> str:
    try:
        payload = _aur_rpc("info?" + urllib.parse.urlencode({"arg[]": pkg}), cancel_event=cancel_event)
    except RuntimeError:
        return ""
    results = payload.get("results", [])
    if not isinstance(results, list):
        return ""
    for item in results:
        if isinstance(item, dict) and item.get("Name") == pkg:
            fields = {"Repository": "AUR", **item}
            return "\n".join(
                f"{key} : {'  '.join(str(part) for part in value) if isinstance(value, list) else value if value is not None else 'None'}"
                for key, value in fields.items()
            )
    return ""


def aur_rpc_search(query: str, limit: int = 200) -> list[tuple[str, str]]:
    if not query:
        return []
    url = (
        "https://aur.archlinux.org/rpc/v5/search/"
        + urllib.parse.quote(query)
        + "?by=name-desc"
    )
    try:
        request = urllib.request.Request(url, headers={"User-Agent": "nimniri/0.1"})
        with urllib.request.urlopen(request, timeout=10) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except Exception:
        return []
    results = payload.get("results", [])
    if not isinstance(results, list):
        return []
    pairs: list[tuple[str, str]] = []
    for item in results[:limit]:
        if isinstance(item, dict) and item.get("Name"):
            pairs.append((str(item["Name"]), str(item.get("Version") or "-")))
    return pairs


def parse_update_lines(text: str, category: str) -> list[UpdateItem]:
    items: list[UpdateItem] = []
    seen: set[str] = set()
    for raw_line in strip_ansi(text).splitlines():
        line = raw_line.strip()
        if not line:
            continue
        match = re.match(r"^(\S+)\s+(\S+)\s*->\s*(\S+)", line)
        if match:
            name, old, new = match.group(1), match.group(2), match.group(3)
            display = f"{name}  {old} -> {new}"
        else:
            continue
        if name in seen:
            continue
        seen.add(name)
        items.append(UpdateItem(category=category, name=name, old=old, new=new, display=display))
    return items


def list_repo_updates(*, dry_run: bool = False, refresh_db: bool = False, strict: bool = False) -> list[UpdateItem]:
    if have("checkupdates"):
        result = run(["checkupdates"], capture=True, env=machine_env(), timeout=180)
        if result.returncode in (0, 2):
            return parse_update_lines(result.stdout, "repo")
        if strict:
            raise UpdateQueryError("官方更新查询失败：" + (result.stderr.strip() or f"退出码 {result.returncode}"))
    if refresh_db and not dry_run:
        sync = run_root(["pacman", "-Sy", "--noconfirm"], capture=True, env=machine_env(), timeout=300)
        if sync.returncode != 0:
            warn("刷新仓库数据库失败，将使用现有数据库检查更新")
    warn("以下更新来自本地仓库数据库，完整更新时会再次同步仓库；安装 pacman-contrib 可使用 checkupdates。")
    result = run(["pacman", "-Qu"], capture=True, env=machine_env(), timeout=60)
    if result.returncode != 0:
        if strict and (result.returncode != 1 or result.stderr.strip()):
            raise UpdateQueryError("本地更新查询失败：" + (result.stderr.strip() or f"退出码 {result.returncode}"))
        return []
    return parse_update_lines(result.stdout, "repo")


def list_aur_updates(helper: str | None = None, *, strict: bool = False) -> list[UpdateItem]:
    helper = helper or aur_helper()
    if not helper:
        return []
    if helper in ("paru", "yay"):
        result = run([helper, "-Qua"], capture=True, env=machine_env(), timeout=120)
        if result.returncode == 0:
            return parse_update_lines(result.stdout, "aur")
        if strict and (result.returncode != 1 or result.stderr.strip()):
            raise UpdateQueryError("AUR 更新查询失败：" + (result.stderr.strip() or f"退出码 {result.returncode}"))
        return []
    # shelly
    result = run(
        ["shelly", "list-updates", "aur", "--json"],
        capture=True,
        env=machine_env(),
        timeout=120,
    )
    if result.returncode == 0 and result.stdout.strip():
        try:
            payload = json.loads(result.stdout)
        except json.JSONDecodeError:
            payload = None
        if isinstance(payload, list):
            items: list[UpdateItem] = []
            for item in payload:
                if not isinstance(item, dict):
                    continue
                name = item.get("name") or item.get("pkgname") or item.get("package")
                if not name:
                    continue
                old = str(item.get("old") or item.get("installed") or item.get("current") or "")
                new = str(item.get("new") or item.get("available") or item.get("version") or "")
                display = f"{name}  {old} -> {new}".strip()
                items.append(UpdateItem(category="aur", name=str(name), old=old, new=new, display=display))
            return items
    result = run(["shelly", "list-updates", "aur"], capture=True, env=machine_env(), timeout=120)
    if result.returncode == 0:
        return parse_update_lines(result.stdout, "aur")
    if strict:
        raise UpdateQueryError("AUR 更新查询失败：" + (result.stderr.strip() or f"退出码 {result.returncode}"))
    return []


def list_flatpak_updates(*, strict: bool = False) -> list[UpdateItem]:
    if not have("flatpak"):
        return []
    commands = [
        ["flatpak", "remote-ls", "--updates", "--columns=application,version"],
        ["flatpak", "remote-ls", "--updates", "--columns=application"],
        ["flatpak", "list", "--updates", "--columns=application,version"],
    ]
    result = None
    for command in commands:
        candidate = run(command, capture=True, env=machine_env(), timeout=60)
        if candidate.returncode == 0:
            result = candidate
            break
    if result is None:
        if strict:
            raise UpdateQueryError("Flatpak 更新查询失败：" + (candidate.stderr.strip() or f"退出码 {candidate.returncode}"))
        return []
    items: list[UpdateItem] = []
    seen: set[str] = set()
    for line in strip_ansi(result.stdout).splitlines():
        parts = line.split()
        if not parts:
            continue
        app_id = parts[0]
        version = parts[1] if len(parts) > 1 else ""
        if app_id in seen:
            continue
        seen.add(app_id)
        display = f"{app_id} ({version})" if version else app_id
        items.append(UpdateItem(category="flatpak", name=app_id, old="", new=version, display=display))
    return items


def _aur_command(
    helper: str,
    packages: Sequence[str],
    *,
    assume_yes: bool,
    skip_review: bool,
) -> list[str]:
    if helper == "shelly":
        command = ["shelly", "install", "aur", "--needed"]
        if assume_yes:
            command.append("--no-confirm")
        command.extend(packages)
        return command
    command = [helper, "-S", "--needed"]
    if assume_yes:
        command.append("--noconfirm")
    if skip_review and helper == "paru":
        command.append("--skipreview")
    command.append("--")
    command.extend(packages)
    return command


def install_aur_packages(
    packages: Sequence[str],
    *,
    helper: str | None = None,
    assume_yes: bool = False,
    skip_review: bool = True,
    only_missing: bool = True,
) -> InstallOutcome:
    packages = [
        p
        for p in dict.fromkeys(packages)
        if not only_missing or not package_installed(p)
    ]
    if not packages:
        return InstallOutcome(ok=True, installed=[], failed=[], sources={})
    helper = helper or aur_helper()
    if not helper:
        error("安装 AUR 软件需要 shelly、paru 或 yay，请先安装其中一个。")
        return InstallOutcome(
            ok=False,
            installed=[],
            failed=list(packages),
            sources={p: "aur" for p in packages},
        )
    command = _aur_command(helper, packages, assume_yes=assume_yes, skip_review=skip_review)
    info("执行: " + format_cmd(command))
    result = run(command)
    installed = [p for p in packages if package_installed(p)]
    failed = [p for p in packages if p not in installed]
    sources = {p: "aur" for p in packages}
    if result.returncode != 0:
        error("AUR 软件安装失败" + (f": {', '.join(failed)}" if failed else ""))
        return InstallOutcome(ok=False, installed=installed, failed=failed or list(packages), sources=sources)
    return InstallOutcome(ok=not failed, installed=installed, failed=failed, sources=sources)


def install_repo_packages(
    packages: Sequence[str],
    *,
    assume_yes: bool = False,
) -> InstallOutcome:
    packages = [p for p in dict.fromkeys(packages) if not package_installed(p)]
    if not packages:
        return InstallOutcome(ok=True, installed=[], failed=[], sources={})
    command = ["pacman", "-S", "--needed"]
    if assume_yes:
        command.append("--noconfirm")
    command.extend(["--", *packages])
    info("执行: " + format_cmd(env.root_argv(command)))
    result = run_root(command)
    installed = [p for p in packages if package_installed(p)]
    failed = [p for p in packages if p not in installed]
    sources = {p: "repo" for p in packages}
    if result.returncode != 0:
        error("官方仓库软件安装失败" + (f": {', '.join(failed)}" if failed else ""))
        return InstallOutcome(ok=False, installed=installed, failed=failed or list(packages), sources=sources)
    return InstallOutcome(ok=not failed, installed=installed, failed=failed, sources=sources)


def install_packages(
    packages: Sequence[str],
    *,
    assume_yes: bool = False,
    skip_review: bool = True,
) -> InstallOutcome:
    unique = [p for p in dict.fromkeys(packages) if p]
    repo_packages: list[str] = []
    aur_packages: list[str] = []
    for pkg in unique:
        if package_installed(pkg):
            continue
        if package_source(pkg) == "repo":
            repo_packages.append(pkg)
        else:
            aur_packages.append(pkg)
    installed: list[str] = []
    failed: list[str] = []
    sources: dict[str, str] = {}
    if repo_packages:
        outcome = install_repo_packages(repo_packages, assume_yes=assume_yes)
        installed.extend(outcome.installed)
        failed.extend(outcome.failed)
        sources.update(outcome.sources)
    if aur_packages:
        outcome = install_aur_packages(
            aur_packages,
            assume_yes=assume_yes,
            skip_review=skip_review,
        )
        installed.extend(outcome.installed)
        failed.extend(outcome.failed)
        sources.update(outcome.sources)
    return InstallOutcome(ok=not failed, installed=installed, failed=failed, sources=sources)


def preview_remove(packages: Sequence[str], *, cancel_event: Event | None = None) -> list[str]:
    packages = [p for p in dict.fromkeys(packages) if p]
    if not packages or not have("pacman"):
        return packages
    result = run(["pacman", "-Rps", "--print", "--", *packages], capture=True, env=machine_env(), timeout=30, cancel_event=cancel_event)
    if result.returncode != 0:
        return packages
    lines = [line.strip() for line in result.stdout.splitlines() if line.strip()]
    return lines or list(packages)


def remove_packages(
    packages: Sequence[str],
    *,
    assume_yes: bool = True,
) -> bool:
    packages = [p for p in dict.fromkeys(packages) if p]
    if not packages:
        return True
    command = ["pacman", "-Rns"]
    if assume_yes:
        command.append("--noconfirm")
    command.extend(["--", *packages])
    info("执行: " + format_cmd(env.root_argv(command)))
    result = run_root(command)
    return result.returncode == 0


def list_orphans() -> list[str]:
    if not have("pacman"):
        return []
    result = run(["pacman", "-Qdtq"], capture=True, env=machine_env(), timeout=30)
    if result.returncode != 0:
        return []
    return sorted({line.strip() for line in result.stdout.splitlines() if line.strip()})


def clean_package_cache(keep: int = 3, *, assume_yes: bool = True) -> bool:
    if keep < 0:
        raise ValueError("保留版本数必须是非负整数")
    if have("paccache"):
        command = ["paccache", "-r", "-k", str(keep)]
    else:
        error("未找到 paccache，无法按指定版本数清理缓存（由 pacman-contrib 提供）。")
        return False
    info("执行: " + format_cmd(env.root_argv(command)))
    result = run_root(command)
    return result.returncode == 0


def update_aur_packages(
    packages: Sequence[str],
    *,
    helper: str | None = None,
    assume_yes: bool = True,
    skip_review: bool = True,
) -> bool:
    outcome = install_aur_packages(
        packages,
        helper=helper,
        assume_yes=assume_yes,
        skip_review=skip_review,
        only_missing=False,
    )
    return outcome.ok


def update_flatpak_packages(
    packages: Sequence[str],
    *,
    assume_yes: bool = True,
) -> bool:
    if not packages or not have("flatpak"):
        return True
    command = ["flatpak", "update"]
    if assume_yes:
        command.append("-y")
    command.extend(packages)
    info("执行: " + format_cmd(command))
    result = run(command)
    return result.returncode == 0


def update_repo_packages(
    selected: Sequence[str],
    all_available: Sequence[str],
    *,
    assume_yes: bool = True,
) -> bool:
    selected = list(dict.fromkeys(selected))
    if not selected:
        return True
    all_set = set(all_available)
    selected_set = set(selected)
    if selected_set == all_set:
        command = ["pacman", "-Syu"]
        if assume_yes:
            command.append("--noconfirm")
        info("执行: " + format_cmd(env.root_argv(command)))
        return run_root(command).returncode == 0
    warn("当前选择了部分官方仓库更新，Arch 不推荐部分升级，可能导致依赖不一致。")
    sync = ["pacman", "-Sy"]
    if assume_yes:
        sync.append("--noconfirm")
    if run_root(sync).returncode != 0:
        error("刷新仓库数据库失败")
        return False
    command = ["pacman", "-S"]
    if assume_yes:
        command.append("--noconfirm")
    command.extend(["--", *selected])
    info("执行: " + format_cmd(env.root_argv(command)))
    return run_root(command).returncode == 0
