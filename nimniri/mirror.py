"""国内可信镜像测速与 mirrorlist 原子更新（默认不生成备份）。"""

from __future__ import annotations

import concurrent.futures
import os
import platform
import re
import tempfile
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Callable

from . import env

ARCH_HOSTS = (
    "https://mirrors.tuna.tsinghua.edu.cn",
    "https://mirrors.ustc.edu.cn",
    "https://mirrors.sjtug.sjtu.edu.cn",
    "https://mirrors.nju.edu.cn",
    "https://mirrors.aliyun.com",
    "https://mirrors.bfsu.edu.cn",
    "https://mirrors.hit.edu.cn",
)

CACHYOS_HOSTS = (
    "https://mirror.nju.edu.cn/cachyos/repo",
    "https://mirrors.ustc.edu.cn/cachyos/repo",
)

SERVER_RE = re.compile(r"^\s*Server\s*=\s*https?://\S+", re.MULTILINE)


@dataclass(frozen=True)
class MirrorTarget:
    path: Path
    family: str
    template: str
    placeholder: str
    arch_value: str
    probe_repos: tuple[str, ...]
    hosts: tuple[str, ...]


ProbeFn = Callable[[str], float | None]


def _read_os_release(root: Path) -> dict[str, str]:
    path = root / "etc" / "os-release"
    data: dict[str, str] = {}
    if not path.is_file():
        return data
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return data
    for line in lines:
        if "=" not in line or line.lstrip().startswith("#"):
            continue
        key, value = line.split("=", 1)
        data[key.strip()] = value.strip().strip("\"'")
    return data


def _pacman_includes(root: Path) -> dict[str, list[str]]:
    path = root / "etc" / "pacman.conf"
    result: dict[str, list[str]] = {}
    if not path.is_file():
        return result
    current_repo = ""
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return result
    for raw in lines:
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("[") and line.endswith("]"):
            current_repo = line[1:-1].strip()
            continue
        match = re.match(r"^Include\s*=\s*/etc/pacman\.d/([^\s]+)", line)
        if match and current_repo:
            result.setdefault(match.group(1), [])
            if current_repo not in result[match.group(1)]:
                result[match.group(1)].append(current_repo)
    return result


def _cachy_placeholder(filename: str) -> str:
    if "v4" in filename:
        return "$arch_v4"
    if "v3" in filename:
        return "$arch_v3"
    return "$arch"


def _arch_value(machine: str, placeholder: str) -> str:
    if machine.startswith("x86_64"):
        if placeholder == "$arch_v3":
            return "x86_64_v3"
        if placeholder == "$arch_v4":
            return "x86_64_v4"
    return machine


def _cachy_probe_repos(filename: str, included: list[str]) -> tuple[str, ...]:
    fallbacks = {
        "cachyos-mirrorlist": ("cachyos", "cachyos-core"),
        "cachyos-v3-mirrorlist": ("cachyos-v3", "cachyos-core-v3"),
        "cachyos-v4-mirrorlist": (
            "cachyos-znver4",
            "cachyos-core-znver4",
            "cachyos-v4",
        ),
    }.get(filename, ("cachyos",))
    return tuple(dict.fromkeys([*included, *fallbacks]))


def detect_targets(root: Path | None = None, machine: str | None = None) -> list[MirrorTarget]:
    root = root or Path("/")
    machine = machine or platform.machine()
    os_release = _read_os_release(root)
    includes = _pacman_includes(root)
    mirror_dir = root / "etc" / "pacman.d"
    targets: list[MirrorTarget] = []

    arch_path = mirror_dir / "mirrorlist"
    if arch_path.is_file():
        targets.append(
            MirrorTarget(
                path=arch_path,
                family="arch",
                template="{host}/archlinux/$repo/os/$arch",
                placeholder="$arch",
                arch_value=machine,
                probe_repos=("core", "extra"),
                hosts=ARCH_HOSTS,
            )
        )

    cachy_names = [
        name
        for name in ("cachyos-mirrorlist", "cachyos-v3-mirrorlist", "cachyos-v4-mirrorlist")
        if (mirror_dir / name).is_file() or name in includes
    ]
    if not cachy_names and os_release.get("ID", "").lower() == "cachyos":
        cachy_names = ["cachyos-mirrorlist"]
    for name in cachy_names:
        placeholder = _cachy_placeholder(name)
        targets.append(
            MirrorTarget(
                path=mirror_dir / name,
                family="cachyos",
                template="{host}/" + placeholder + "/$repo",
                placeholder=placeholder,
                arch_value=_arch_value(machine, placeholder),
                probe_repos=_cachy_probe_repos(name, includes.get(name, [])),
                hosts=CACHYOS_HOSTS,
            )
        )
    return targets


def probe_url(url: str, timeout: int = 20) -> float | None:
    result = env.run(
        [
            "curl",
            "-sSL",
            "-o",
            "/dev/null",
            "--connect-timeout",
            "5",
            "--max-time",
            str(timeout),
            "-w",
            "%{http_code} %{time_total}",
            "--",
            url,
        ],
        capture=True,
        timeout=timeout + 5,
    )
    if result.returncode != 0:
        return None
    parts = (result.stdout or "").strip().split()
    if len(parts) != 2 or parts[0] != "200":
        return None
    try:
        return float(parts[1])
    except ValueError:
        return None


def _probe_host(target: MirrorTarget, host: str, probe: ProbeFn) -> tuple[float, str] | None:
    for repo in target.probe_repos:
        if target.family == "arch":
            base = f"{host}/archlinux/{repo}/os/{target.arch_value}/{repo}.db"
        else:
            base = f"{host}/{target.arch_value}/{repo}/{repo}.db"
        elapsed = probe(base)
        if elapsed is not None:
            return elapsed, host
    return None


def rank_mirrors(target: MirrorTarget, probe: ProbeFn | None = None) -> list[tuple[float, str]]:
    probe = probe or probe_url
    if not target.hosts:
        return []
    results: list[tuple[float, str]] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=min(8, len(target.hosts))) as pool:
        futures = [pool.submit(_probe_host, target, host, probe) for host in target.hosts]
        for future in concurrent.futures.as_completed(futures):
            try:
                item = future.result()
            except Exception:
                item = None
            if item:
                results.append(item)
    results.sort(key=lambda item: (item[0], item[1]))
    return results


def build_mirrorlist(target: MirrorTarget, hosts: list[str]) -> str:
    lines = [
        f"# Generated by NimNiri at {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
        "# 仅使用国内可信镜像，按实测延迟从快到慢排列",
    ]
    for host in hosts:
        lines.append("Server = " + target.template.format(host=host))
    return "\n".join(lines) + "\n"


def validate_mirrorlist(content: str) -> bool:
    return bool(SERVER_RE.search(content))


def _write_mirrorlist(target: Path, content: str, *, dry_run: bool = False) -> bool:
    if not validate_mirrorlist(content):
        env.error(f"生成的 mirrorlist 不含有效 Server，保持原文件不变: {target}")
        return False
    if dry_run:
        print(f"[计划] 写入 {target}:")
        for line in content.rstrip().splitlines():
            print("  " + line)
        return True
    env.ensure_dir(env.cache_dir())
    fd, temp_name = tempfile.mkstemp(prefix="nimniri-mirror-", dir=str(env.cache_dir()))
    temp = Path(temp_name)
    try:
        with open(fd, "wb") as handle:
            handle.write(content.encode("utf-8"))
            handle.flush()
            os.fsync(handle.fileno())
        result = env.run_root(["install", "-m", "0644", "--", str(temp), str(target)], capture=True)
        if result.returncode != 0:
            env.error(
                f"写入 {target} 失败，原文件保持不变："
                + (result.stderr or result.stdout).strip()
            )
            return False
        return True
    finally:
        try:
            temp.unlink()
        except OSError:
            pass


def update_mirrors(
    *,
    dry_run: bool = False,
    probe: ProbeFn | None = None,
    root: Path | None = None,
    machine: str | None = None,
) -> int:
    if not env.have("curl"):
        env.error("缺少 curl，无法测速镜像源。")
        return 0
    targets = detect_targets(root, machine)
    if not targets:
        env.warn("未发现可更新的 pacman mirrorlist 文件。")
        return 0
    updated = 0
    for target in targets:
        env.info(f"测速 {target.path.name} 的国内镜像...")
        ranked = rank_mirrors(target, probe)
        if not ranked:
            env.warn(f"{target.path.name} 所有国内候选镜像均不可用，保持原文件不变。")
            continue
        hosts = [host for _, host in ranked]
        content = build_mirrorlist(target, hosts)
        if not validate_mirrorlist(content):
            env.warn(f"{target.path.name} 生成内容校验失败，保持原文件不变。")
            continue
        if _write_mirrorlist(target.path, content, dry_run=dry_run):
            updated += 1
            if not dry_run:
                env.ok(f"已更新 {target.path.name}（{len(hosts)} 个可用镜像，按延迟排序）")
    return updated
