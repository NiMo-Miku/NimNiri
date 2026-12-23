"""原生接管 DMS 与 DMS Greeter 的安装、配置、权限与卸载流程。"""

from __future__ import annotations

import json
import os
import pwd
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Sequence

from . import env
from .state import State

GREETER_USER = "greeter"
GREETER_GROUP = "greeter"
GREETER_HOME = Path("/var/lib/greeter")
GREETER_CACHE_DIR = Path("/var/cache/dms-greeter")
GREETD_CONFIG_DIR = Path("/etc/greetd")
SYSTEMD_USER_DMS_UNIT = "/usr/lib/systemd/user/dms.service"
SYSTEMD_SYSTEM_GREETD_UNIT = "/usr/lib/systemd/system/greetd.service"
DISPLAY_MANAGER_LINK = "/etc/systemd/system/display-manager.service"
GREETER_BINARY = "/usr/bin/dms-greeter"
MANAGED_MARKER = "Managed by NimNiri"

GREETER_NIRI_CONFIG = """// Managed by NimNiri (dms-greeter)
hotkey-overlay {
    skip-at-startup
}

environment {
    DMS_RUN_GREETER "1"
}

input {
    keyboard {
        xkb {
        }
        numlock
    }

    touchpad {
        tap
        natural-scroll
    }

    mouse {
    }

    trackpoint {
    }
}

gestures {
    hot-corners {
        off
    }
}

layout {
    background-color "#000000"
}

include "/etc/greetd/niri/dms.kdl"
"""

GREETER_NIRI_DMS_CONFIG = """// Managed by NimNiri (dms-greeter)
input {
    keyboard {
        xkb
        numlock
    }
    touchpad {
        tap
        natural-scroll
        dwt
        dwtp
    }
    mouse {
        accel-speed -0.72
    }
    trackpoint
}

debug {
    honor-xdg-activation-with-invalid-serial
}

cursor {
    xcursor-theme "Adwaita"
    xcursor-size 24
}
"""

GREETD_CONFIG = f"""# {MANAGED_MARKER} (dms-greeter)
[terminal]
vt = 1

[default_session]
command = "{GREETER_BINARY} --command niri --cache-dir {GREETER_CACHE_DIR} -C /etc/greetd/niri/config.kdl"
user = "{GREETER_USER}"
"""


def _default_colors_json() -> dict:
    return {
        "mode": "dark",
        "dank16": {
            "color0": {"dark": "#000000", "light": "#f9f5f8", "default": "#000000"},
            "color1": {"dark": "#f2b8b5", "light": "#8c1d18", "default": "#f2b8b5"},
            "color2": {"dark": "#a6dba0", "light": "#256b32", "default": "#a6dba0"},
            "color3": {"dark": "#e8d584", "light": "#705d00", "default": "#e8d584"},
            "color4": {"dark": "#a7c7e7", "light": "#345b7d", "default": "#a7c7e7"},
            "color5": {"dark": "#4f378b", "light": "#4f378b", "default": "#4f378b"},
            "color6": {"dark": "#d0bcff", "light": "#65558f", "default": "#d0bcff"},
            "color7": {"dark": "#e6e1e5", "light": "#1c1b1f", "default": "#e6e1e5"},
            "color8": {"dark": "#948f99", "light": "#625b71", "default": "#948f99"},
            "color9": {"dark": "#ffb4ab", "light": "#8c1d18", "default": "#ffb4ab"},
            "color10": {"dark": "#bfe9c1", "light": "#256b32", "default": "#bfe9c1"},
            "color11": {"dark": "#f0e3a0", "light": "#705d00", "default": "#f0e3a0"},
            "color12": {"dark": "#c7daf5", "light": "#345b7d", "default": "#c7daf5"},
            "color13": {"dark": "#d6c7ff", "light": "#4f378b", "default": "#d6c7ff"},
            "color14": {"dark": "#e9defa", "light": "#625b71", "default": "#e9defa"},
            "color15": {"dark": "#fffbfe", "light": "#1c1b1f", "default": "#fffbfe"},
        },
        "colors": {
            "dark": {
                "primary": "#d0bcff",
                "on_primary": "#381e72",
                "primary_container": "#4f378b",
                "on_primary_container": "#eaddff",
                "secondary": "#ccc2dc",
                "on_secondary": "#332d41",
                "secondary_container": "#4a4458",
                "on_secondary_container": "#e8def8",
                "tertiary": "#efb8c8",
                "on_tertiary": "#492532",
                "tertiary_container": "#633b48",
                "on_tertiary_container": "#ffd8e4",
                "background": "#1c1b1f",
                "on_background": "#e6e1e5",
                "surface": "#1c1b1f",
                "on_surface": "#e6e1e5",
                "surface_variant": "#49454f",
                "on_surface_variant": "#cac4d0",
                "outline": "#938f99",
                "outline_variant": "#49454f",
                "error": "#f2b8b5",
                "on_error": "#601410",
                "error_container": "#8c1d18",
                "on_error_container": "#f9dedc",
                "surface_tint": "#d0bcff",
                "surface_container_lowest": "#0f0d13",
                "surface_container_low": "#1d1b20",
                "surface_container": "#211f26",
                "surface_container_high": "#2b2930",
                "surface_container_highest": "#36343b",
                "surface_bright": "#36343b",
                "surface_dim": "#141218",
                "inverse_surface": "#e6e1e5",
                "inverse_on_surface": "#313033",
            },
            "light": {
                "primary": "#65558f",
                "on_primary": "#ffffff",
                "primary_container": "#eaddff",
                "on_primary_container": "#21005d",
                "secondary": "#625b71",
                "on_secondary": "#ffffff",
                "secondary_container": "#e8def8",
                "on_secondary_container": "#1d192b",
                "tertiary": "#7d5260",
                "on_tertiary": "#ffffff",
                "tertiary_container": "#ffd8e4",
                "on_tertiary_container": "#31111d",
                "background": "#fffbfe",
                "on_background": "#1c1b1f",
                "surface": "#fffbfe",
                "on_surface": "#1c1b1f",
                "surface_variant": "#e7e0ec",
                "on_surface_variant": "#49454f",
                "outline": "#79747e",
                "outline_variant": "#cac4d0",
                "error": "#b3261e",
                "on_error": "#ffffff",
                "error_container": "#f9dedc",
                "on_error_container": "#410e0b",
                "surface_tint": "#65558f",
                "surface_container_lowest": "#ffffff",
                "surface_container_low": "#f7f2fa",
                "surface_container": "#f3edf7",
                "surface_container_high": "#ece6f0",
                "surface_container_highest": "#e6e0e9",
                "surface_bright": "#fffbfe",
                "surface_dim": "#ded8e1",
                "inverse_surface": "#313033",
                "inverse_on_surface": "#f4eff4",
            },
        },
    }


def _current_username() -> str:
    sudo_user = os.environ.get("SUDO_USER")
    if os.geteuid() == 0 and sudo_user:
        return sudo_user
    user = os.environ.get("USER")
    if user:
        return user
    try:
        return pwd.getpwuid(os.getuid()).pw_name
    except KeyError:
        return "root"


@dataclass(frozen=True)
class DmsPaths:
    home: Path
    config_home: Path
    data_home: Path
    state_home: Path
    cache_home: Path
    etc_dir: Path = GREETD_CONFIG_DIR
    var_cache_dir: Path = GREETER_CACHE_DIR
    var_lib_dir: Path = GREETER_HOME
    systemd_user_dir: Path | None = None
    systemd_system_dir: Path = Path("/etc/systemd/system")
    pam_dir: Path = Path("/etc/pam.d")
    username: str = ""
    virtual_root: Path | None = None

    def __post_init__(self) -> None:
        if not self.username:
            object.__setattr__(self, "username", _current_username())
        if self.systemd_user_dir is None:
            object.__setattr__(
                self,
                "systemd_user_dir",
                self.config_home / "systemd" / "user",
            )

    @classmethod
    def default(cls) -> "DmsPaths":
        return cls(
            home=env.home_dir(),
            config_home=env.xdg_config_home(),
            data_home=env.xdg_data_home(),
            state_home=env.xdg_state_home(),
            cache_home=env.xdg_cache_home(),
        )

    @classmethod
    def under_root(cls, root: Path, username: str = "nimo") -> "DmsPaths":
        home = root / "home" / username
        return cls(
            home=home,
            config_home=home / ".config",
            data_home=home / ".local" / "share",
            state_home=home / ".local" / "state",
            cache_home=home / ".cache",
            etc_dir=root / "etc" / "greetd",
            var_cache_dir=root / "var" / "cache" / "dms-greeter",
            var_lib_dir=root / "var" / "lib" / "greeter",
            systemd_system_dir=root / "etc" / "systemd" / "system",
            pam_dir=root / "etc" / "pam.d",
            username=username,
            virtual_root=root,
        )


def default_paths() -> DmsPaths:
    return DmsPaths.default()


def _group_exists(name: str) -> bool:
    return env.run(["getent", "group", name], capture=True, timeout=15).returncode == 0


def _user_exists(name: str) -> bool:
    return env.run(["getent", "passwd", name], capture=True, timeout=15).returncode == 0


def _user_groups(name: str) -> set[str]:
    result = env.run(["id", "-nG", name], capture=True, timeout=15)
    if result.returncode != 0:
        return set()
    return set(result.stdout.split())


def _have_setfacl() -> bool:
    return env.have("setfacl")


def _pick_color(value: object, fallback: str) -> str:
    if isinstance(value, str) and value.startswith("#"):
        return value
    if isinstance(value, dict):
        for key in ("default", "dark", "light"):
            candidate = value.get(key)
            if isinstance(candidate, str) and candidate.startswith("#"):
                return candidate
    return fallback


def _pick_nested(data: dict, section: str, key: str, fallback: str) -> str:
    raw = data.get(section)
    if not isinstance(raw, dict):
        return fallback
    return _pick_color(raw.get(key), fallback)


def render_dms_colors_kdl(colors_data: dict | None = None) -> str:
    data = colors_data if isinstance(colors_data, dict) else {}
    dark = data.get("colors", {}).get("dark", {}) if isinstance(data.get("colors"), dict) else {}
    dank = data.get("dank16", {}) if isinstance(data.get("dank16"), dict) else {}
    active = _pick_color(dank.get("color6"), "") or _pick_color(dark.get("primary"), "#d0bcff")
    inactive = _pick_color(dank.get("color8"), "") or _pick_color(
        dark.get("on_surface_variant"), "#948f99"
    )
    urgent = _pick_color(dark.get("error"), "") or _pick_color(dank.get("color1"), "#f2b8b5")
    recent = _pick_color(dank.get("color5"), "") or _pick_color(
        dark.get("primary_container"), "#4f378b"
    )
    insert_hint = active if len(active) == 9 else f"{active}80" if len(active) == 7 else "#d0bcff80"
    return f"""// ! Auto-generated file. Generated by NimNiri. Do not edit directly.
// Remove `include "dms/colors.kdl"` from your config to override.

layout {{
    background-color "transparent"

    focus-ring {{
        active-color   "{active}"
        inactive-color "{inactive}"
        urgent-color   "{urgent}"
    }}

    border {{
        active-color   "{active}"
        inactive-color "{inactive}"
        urgent-color   "{urgent}"
    }}

    shadow {{
        color "#00000070"
    }}

    tab-indicator {{
        active-color   "{active}"
        inactive-color "{inactive}"
        urgent-color   "{urgent}"
    }}

    insert-hint {{
        color "{insert_hint}"
    }}
}}

recent-windows {{
    highlight {{
        active-color   "{recent}"
        urgent-color   "{urgent}"
    }}
}}
"""


def _read_json(path: Path) -> dict | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _ensure_user_symlink(link: Path, target: str) -> bool:
    link.parent.mkdir(parents=True, exist_ok=True)
    if link.is_symlink():
        if os.readlink(link) == target:
            return True
        link.unlink()
    elif link.exists():
        env.warn(f"目标已存在且不是符号链接，跳过：{link}")
        return False
    os.symlink(target, link)
    return True


class _SystemOps:
    def __init__(
        self,
        paths: DmsPaths,
        run_root_fn: Callable[..., subprocess.CompletedProcess],
    ) -> None:
        self.paths = paths
        self.virtual = paths.virtual_root is not None
        self.run_root_fn = run_root_fn

    def run(self, argv: Sequence[str], *, timeout: float = 120) -> subprocess.CompletedProcess:
        return self.run_root_fn(list(argv), capture=True, timeout=timeout)

    def run_ok(self, argv: Sequence[str], *, desc: str, timeout: float = 120) -> bool:
        result = self.run(argv, timeout=timeout)
        if result.returncode != 0:
            detail = (result.stderr or result.stdout or "").strip()
            message = f"{desc} 失败（退出码 {result.returncode}）"
            if detail:
                message += f"：{detail}"
            env.warn(message)
            return False
        return True

    def ensure_dir(
        self,
        path: Path,
        mode: int,
        owner: str | None = None,
        group: str | None = None,
    ) -> bool:
        if self.virtual:
            path.mkdir(parents=True, exist_ok=True)
            try:
                os.chmod(path, mode)
            except OSError:
                pass
            return True
        argv = ["install", "-d", "-m", f"{mode:o}"]
        if owner:
            argv += ["-o", owner]
        if group:
            argv += ["-g", group]
        argv.append(str(path))
        return self.run_ok(argv, desc=f"创建目录 {path}")

    def write_text(
        self,
        path: Path,
        text: str,
        mode: int = 0o644,
        owner: str | None = None,
        group: str | None = None,
    ) -> bool:
        if self.virtual:
            env.write_atomic(path, text.encode("utf-8"), mode=mode)
            return True
        fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp")
        tmp = Path(tmp_name)
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(text.encode("utf-8"))
                handle.flush()
                os.fsync(handle.fileno())
            os.chmod(tmp, mode)
            argv = ["install", "-D", "-m", f"{mode:o}"]
            if owner:
                argv += ["-o", owner]
            if group:
                argv += ["-g", group]
            argv += [str(tmp), str(path)]
            return self.run_ok(argv, desc=f"写入 {path}")
        finally:
            try:
                tmp.unlink()
            except OSError:
                pass

    def symlink(
        self,
        link: Path,
        target: str,
        *,
        owner: str | None = None,
        group: str | None = None,
    ) -> bool:
        if self.virtual:
            link.parent.mkdir(parents=True, exist_ok=True)
            if link.is_symlink() or link.exists():
                if link.is_dir() and not link.is_symlink():
                    shutil.rmtree(link)
                else:
                    link.unlink()
            os.symlink(target, link)
            return True
        if not link.parent.is_dir() and not self.ensure_dir(link.parent, 0o755):
            return False
        if not self.run_ok(["ln", "-sfn", "--", target, str(link)], desc=f"创建符号链接 {link}"):
            return False
        if owner and group:
            self.run_ok(["chown", "-h", f"{owner}:{group}", str(link)], desc=f"设置所有者 {link}")
        return True

    def remove(self, path: Path, *, recursive: bool = True) -> bool:
        if self.virtual:
            try:
                if path.is_symlink() or path.is_file():
                    path.unlink()
                elif path.is_dir():
                    if recursive:
                        shutil.rmtree(path)
                    else:
                        path.rmdir()
            except OSError:
                return False
            return True
        flag = "-rf" if recursive else "-f"
        return self.run_ok(["rm", flag, "--", str(path)], desc=f"删除 {path}")

    def rmdir(self, path: Path) -> bool:
        if self.virtual:
            try:
                path.rmdir()
            except OSError:
                return False
            return True
        return self.run_ok(["rmdir", str(path)], desc=f"删除空目录 {path}")


def _ensure_privilege(paths: DmsPaths, enabled: bool = True) -> bool:
    if not enabled or paths.virtual_root is not None or os.geteuid() == 0:
        return True
    if not env.have("sudo"):
        env.error("需要 root 权限，但未找到 sudo。")
        return False
    if env.run(["sudo", "-v"]).returncode != 0:
        env.error("sudo 身份验证失败。")
        return False
    return True


def _ensure_group(ops: _SystemOps, name: str) -> bool:
    if _group_exists(name):
        return True
    return ops.run_ok(["groupadd", "--system", name], desc=f"创建用户组 {name}")


def _ensure_user(ops: _SystemOps, name: str, home: Path) -> bool:
    if _user_exists(name):
        return True
    return ops.run_ok(
        [
            "useradd",
            "--system",
            "--gid",
            GREETER_GROUP,
            "--home-dir",
            str(home),
            "--create-home",
            "--shell",
            "/bin/bash",
            name,
        ],
        desc=f"创建系统用户 {name}",
    )


def _ensure_member(ops: _SystemOps, user: str, group: str) -> bool:
    if group in _user_groups(user):
        return True
    return ops.run_ok(["usermod", "-aG", group, user], desc=f"将 {user} 加入 {group} 组")


def _prepare_user_dms_files(paths: DmsPaths) -> bool:
    state_dms = paths.state_home / "dms"
    state_dms.mkdir(parents=True, exist_ok=True)
    session = state_dms / "session.json"
    if not session.exists():
        env.write_atomic(session, b"{}\n", mode=0o644)
    colors = state_dms / "dms-colors.json"
    if not colors.exists():
        payload = json.dumps(_default_colors_json(), ensure_ascii=False, indent=2) + "\n"
        env.write_atomic(colors, payload.encode("utf-8"), mode=0o644)
    (paths.cache_home / "dms" / "video-wallpaper").mkdir(parents=True, exist_ok=True)
    (paths.cache_home / "quickshell").mkdir(parents=True, exist_ok=True)
    return True


def _apply_greeter_permissions(ops: _SystemOps, paths: DmsPaths) -> None:
    docs = [
        paths.config_home / "dms",
        paths.state_home / "dms",
        paths.cache_home / "dms",
        paths.cache_home / "quickshell",
    ]
    existing = [str(path) for path in docs if path.exists()]
    if existing:
        ops.run_ok(["chgrp", "-R", GREETER_GROUP, *existing], desc="设置 greeter 组权限")
        ops.run_ok(["chmod", "-R", "g+rX", *existing], desc="授予 greeter 组读取权限")
    if not _have_setfacl():
        env.warn("未找到 setfacl，跳过 ACL 权限设置（建议安装 acl）。")
        return
    if existing:
        ops.run_ok(
            ["setfacl", "-R", "-m", f"u:{GREETER_USER}:rX", *existing],
            desc="为 greeter 补充目录 ACL",
        )
        for path in existing:
            ops.run_ok(
                ["setfacl", "-m", f"d:u:{GREETER_USER}:rX", path],
                desc=f"设置默认 ACL {path}",
            )
    parents = [
        paths.home,
        paths.config_home,
        paths.data_home,
        paths.state_home,
        paths.cache_home,
    ]
    for path in parents:
        if path.exists():
            ops.run_ok(
                ["setfacl", "-m", f"u:{GREETER_USER}:x", str(path)],
                desc=f"设置 ACL {path}",
            )
    session = _read_json(paths.state_home / "dms" / "session.json") or {}
    wallpaper = session.get("wallpaperPath")
    if isinstance(wallpaper, str):
        wallpaper_path = Path(wallpaper)
        if wallpaper_path.is_file():
            ops.run_ok(
                ["setfacl", "-m", f"u:{GREETER_USER}:r", str(wallpaper_path)],
                desc=f"授予壁纸读取权限 {wallpaper_path}",
            )
            parent = wallpaper_path.parent
            while parent != paths.home and paths.home in parent.parents:
                ops.run_ok(
                    ["setfacl", "-m", f"u:{GREETER_USER}:x", str(parent)],
                    desc=f"授予壁纸目录通行权限 {parent}",
                )
                parent = parent.parent


def _sync_greeter_links(ops: _SystemOps, paths: DmsPaths) -> bool:
    targets = {
        "colors.json": paths.state_home / "dms" / "dms-colors.json",
        "session.json": paths.state_home / "dms" / "session.json",
        "settings.json": paths.config_home / "dms" / "settings.json",
        "video-wallpaper": paths.cache_home / "dms" / "video-wallpaper",
        "memory.json": paths.var_cache_dir / ".local" / "state" / "memory.json",
    }
    ok = True
    for name, target in targets.items():
        ok = (
            ops.symlink(
                paths.var_cache_dir / name,
                str(target),
                owner=GREETER_USER,
                group=GREETER_GROUP,
            )
            and ok
        )
    slot = paths.var_cache_dir / "users" / paths.username
    for name in ("colors.json", "session.json", "settings.json", "video-wallpaper"):
        ok = (
            ops.symlink(
                slot / name,
                str(targets[name]),
                owner=GREETER_USER,
                group=GREETER_GROUP,
            )
            and ok
        )
    return ok


def _write_greeter_env(ops: _SystemOps, paths: DmsPaths) -> bool:
    lines = [
        f"{key}={os.environ[key]}"
        for key in sorted(os.environ)
        if key == "LANG" or key.startswith("LC_")
    ]
    if not lines:
        lines = ["LANG=C.UTF-8"]
    content = "\n".join(lines) + "\n"
    target = paths.var_cache_dir / "greeter.env"
    try:
        if target.is_file() and target.read_text(encoding="utf-8") == content:
            return True
    except OSError:
        pass
    return ops.write_text(
        target,
        content,
        mode=0o644,
        owner=GREETER_USER,
        group=GREETER_GROUP,
    )


def _enable_greetd(ops: _SystemOps, paths: DmsPaths) -> bool:
    link_ok = ops.symlink(
        paths.systemd_system_dir / "display-manager.service",
        SYSTEMD_SYSTEM_GREETD_UNIT,
        owner="root",
        group="root",
    )
    ops.run_ok(["systemctl", "enable", "greetd"], desc="启用 greetd 服务")
    ops.run_ok(["systemctl", "set-default", "graphical.target"], desc="设置图形登录默认目标")
    return link_ok


def native_install_steps(app_id: str) -> list[str]:
    if app_id == "dms":
        return [
            "生成 ~/.config/niri/dms/colors.kdl（仅缺失时，不覆盖现有 matugen 配色）",
            "创建 ~/.config/systemd/user/niri.service.wants/dms.service 会话自启链接",
        ]
    if app_id == "dms-greeter":
        return [
            "创建 greeter 用户/组，并加入 video 与 greeter 组",
            "创建 /var/lib/greeter 与 /var/cache/dms-greeter（2770 greeter:greeter）",
            "写入 /etc/greetd/config.toml 与 /etc/greetd/niri/*.kdl",
            "同步 DMS 配置符号链接、用户槽位与 greeter.env",
            "配置 ACL 并启用 greetd / graphical.target（不生成备份）",
        ]
    return []


def install_dms(
    *,
    paths: DmsPaths | None = None,
    state: State | None = None,
    dry_run: bool = False,
    generate_colors: bool = True,
) -> bool:
    paths = paths or default_paths()
    if dry_run:
        for step in native_install_steps("dms"):
            env.info("[计划] " + step)
        return True

    if generate_colors:
        colors_path = paths.config_home / "niri" / "dms" / "colors.kdl"
        if colors_path.exists():
            env.info(f"保留现有 DMS 颜色配置：{colors_path}")
        else:
            state_json = _read_json(paths.state_home / "dms" / "dms-colors.json")
            text = render_dms_colors_kdl(state_json)
            payload = text.encode("utf-8")
            env.write_atomic(colors_path, payload, mode=0o644)
            if state is not None:
                state.record_managed_file(
                    colors_path,
                    source="generated:niri/dms/colors.kdl",
                    app="dms",
                    sha256=env.sha256_bytes(payload),
                    mode=0o644,
                )
            env.ok(f"已生成 DMS 颜色配置：{colors_path}")

    wants_link = paths.systemd_user_dir / "niri.service.wants" / "dms.service"
    if not _ensure_user_symlink(wants_link, SYSTEMD_USER_DMS_UNIT):
        return False
    env.ok("DMS 已接入 Niri 用户会话（niri.service.wants/dms.service）")
    return True


def uninstall_dms(*, paths: DmsPaths | None = None, dry_run: bool = False) -> bool:
    paths = paths or default_paths()
    wants_link = paths.systemd_user_dir / "niri.service.wants" / "dms.service"
    if dry_run:
        env.info(f"[计划] 移除 DMS 会话自启链接：{wants_link}")
        return True
    if wants_link.is_symlink():
        try:
            wants_link.unlink()
        except OSError as exc:
            env.warn(f"移除 DMS 会话自启链接失败：{exc}")
            return False
    elif wants_link.exists():
        env.warn(f"目标不是符号链接，保留：{wants_link}")
        return False
    try:
        wants_link.parent.rmdir()
    except OSError:
        pass
    env.ok("已移除 DMS 的 Niri 会话自启链接")
    return True


def install_dms_greeter(
    *,
    paths: DmsPaths | None = None,
    dry_run: bool = False,
    check_privilege: bool = True,
    run_root_fn: Callable[..., subprocess.CompletedProcess] | None = None,
) -> bool:
    paths = paths or default_paths()
    if dry_run:
        for step in native_install_steps("dms-greeter"):
            env.info("[计划] " + step)
        return True
    if not _ensure_privilege(paths, enabled=check_privilege):
        return False
    ops = _SystemOps(paths, run_root_fn or env.run_root)

    if not _ensure_group(ops, GREETER_GROUP):
        return False
    if not _ensure_user(ops, GREETER_USER, paths.var_lib_dir):
        return False
    if _group_exists("video"):
        _ensure_member(ops, GREETER_USER, "video")
    user_added = False
    if GREETER_GROUP not in _user_groups(paths.username):
        if not _ensure_member(ops, paths.username, GREETER_GROUP):
            return False
        user_added = True

    for directory, mode in (
        (paths.var_lib_dir, 0o755),
        (paths.var_cache_dir, 0o2770),
        (paths.var_cache_dir / "users", 0o2770),
        (paths.var_cache_dir / "users" / paths.username, 0o2770),
        (paths.var_cache_dir / ".local" / "state", 0o2770),
    ):
        if not ops.ensure_dir(directory, mode, GREETER_USER, GREETER_GROUP):
            return False

    memory_file = paths.var_cache_dir / ".local" / "state" / "memory.json"
    if not memory_file.exists():
        if not ops.write_text(
            memory_file,
            "{}\n",
            mode=0o644,
            owner=GREETER_USER,
            group=GREETER_GROUP,
        ):
            return False

    _prepare_user_dms_files(paths)
    _apply_greeter_permissions(ops, paths)

    if not ops.ensure_dir(paths.etc_dir, 0o755, "root", "root"):
        return False
    if not ops.ensure_dir(paths.etc_dir / "niri", 0o755, "root", "root"):
        return False
    for path, text in (
        (paths.etc_dir / "config.toml", GREETD_CONFIG),
        (paths.etc_dir / "niri" / "config.kdl", GREETER_NIRI_CONFIG),
        (paths.etc_dir / "niri" / "dms.kdl", GREETER_NIRI_DMS_CONFIG),
    ):
        if not ops.write_text(path, text, mode=0o644, owner="root", group="root"):
            return False

    if not _sync_greeter_links(ops, paths):
        env.error("同步 DMS 登录界面缓存符号链接失败")
        return False
    if not _write_greeter_env(ops, paths):
        env.error("写入 greeter.env 失败")
        return False
    if not _enable_greetd(ops, paths):
        env.error("配置 greetd 显示管理器链接失败")
        return False

    env.ok("DMS 登录界面已由 NimNiri 原生配置完成（重启后生效）")
    if user_added:
        env.warn(f"已将 {paths.username} 加入 greeter 组，注销并重新登录后生效。")
    return True


def _contains_dms_greeter(path: Path) -> bool:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return False
    return "dms-greeter" in text or MANAGED_MARKER in text


def _is_template_file(path: Path, expected: str) -> bool:
    try:
        content = path.read_text(encoding="utf-8")
    except OSError:
        return False
    return content.strip() == expected.strip() or MANAGED_MARKER in content


def uninstall_dms_greeter(
    *,
    paths: DmsPaths | None = None,
    purge: bool = False,
    dry_run: bool = False,
    check_privilege: bool = True,
    run_root_fn: Callable[..., subprocess.CompletedProcess] | None = None,
) -> bool:
    paths = paths or default_paths()
    if dry_run:
        env.info(f"[计划] 移除 DMS 登录界面配置：{paths.etc_dir}")
        env.info(f"[计划] 清理 DMS 登录界面缓存：{paths.var_cache_dir}")
        env.info("[计划] 移除 greetd 显示管理器链接并禁用 greetd")
        return True
    if not _ensure_privilege(paths, enabled=check_privilege):
        return False
    ops = _SystemOps(paths, run_root_fn or env.run_root)
    ok = True

    config_toml = paths.etc_dir / "config.toml"
    if _contains_dms_greeter(config_toml):
        ok = ops.remove(config_toml, recursive=False) and ok
    niri_dir = paths.etc_dir / "niri"
    for path, expected in (
        (niri_dir / "config.kdl", GREETER_NIRI_CONFIG),
        (niri_dir / "dms.kdl", GREETER_NIRI_DMS_CONFIG),
    ):
        if not path.exists():
            continue
        if _is_template_file(path, expected):
            ok = ops.remove(path, recursive=False) and ok
        else:
            env.warn(f"保留已被修改的配置：{path}")
    if niri_dir.is_dir():
        ops.rmdir(niri_dir)
    if paths.etc_dir.is_dir():
        ops.rmdir(paths.etc_dir)

    if purge:
        ok = ops.remove(paths.var_cache_dir, recursive=True) and ok
        if paths.var_lib_dir.is_dir():
            try:
                if not any(paths.var_lib_dir.iterdir()):
                    ops.rmdir(paths.var_lib_dir)
            except OSError:
                pass
    else:
        users_dir = paths.var_cache_dir / "users"
        other_slots = []
        if users_dir.is_dir():
            try:
                other_slots = [path for path in users_dir.iterdir() if path.name != paths.username]
            except OSError:
                other_slots = []
        if not other_slots:
            if paths.var_cache_dir.exists() or paths.var_cache_dir.is_symlink():
                ok = ops.remove(paths.var_cache_dir, recursive=True) and ok
        else:
            slot = users_dir / paths.username
            if slot.exists() or slot.is_symlink():
                ok = ops.remove(slot, recursive=True) and ok
            for name in ("colors.json", "session.json", "settings.json", "video-wallpaper"):
                link = paths.var_cache_dir / name
                if not link.is_symlink():
                    continue
                try:
                    target = os.readlink(link)
                except OSError:
                    continue
                if str(paths.home) in target:
                    ok = ops.remove(link, recursive=False) and ok

    display_link = paths.systemd_system_dir / "display-manager.service"
    if display_link.is_symlink():
        try:
            if os.readlink(display_link) == SYSTEMD_SYSTEM_GREETD_UNIT:
                ok = ops.remove(display_link, recursive=False) and ok
        except OSError:
            pass
    ops.run_ok(["systemctl", "disable", "greetd"], desc="禁用 greetd 服务")
    if ok:
        env.ok("DMS 登录界面配置与缓存已清理")
    return ok


def greeter_status(*, paths: DmsPaths | None = None) -> bool:
    paths = paths or default_paths()
    print("== DMS 登录界面状态 ==")
    config_text = ""
    config_path = paths.etc_dir / "config.toml"
    try:
        config_text = config_path.read_text(encoding="utf-8")
    except OSError:
        pass
    enabled = "dms-greeter" in config_text and f'user = "{GREETER_USER}"' in config_text
    print(f"登录界面配置: {'已启用' if enabled else '未启用'}（{config_path}）")
    niri_config = paths.etc_dir / "niri" / "config.kdl"
    niri_dms = paths.etc_dir / "niri" / "dms.kdl"
    niri_ok = niri_config.is_file() and niri_dms.is_file()
    print(f"Niri 登录配置: {'完整' if niri_ok else '缺失'}")
    groups = _user_groups(paths.username)
    print(
        f"用户组: {paths.username} "
        f"{'属于' if GREETER_GROUP in groups else '不属于'} {GREETER_GROUP} 组"
    )
    cache_ok = paths.var_cache_dir.is_dir()
    print(f"缓存目录: {'存在' if cache_ok else '缺失'}（{paths.var_cache_dir}）")
    links = ["colors.json", "session.json", "settings.json", "video-wallpaper", "memory.json"]
    link_ok = sum(1 for name in links if (paths.var_cache_dir / name).is_symlink())
    print(f"符号链接: {link_ok}/{len(links)} 正常")
    display_link = paths.systemd_system_dir / "display-manager.service"
    display_ok = False
    if display_link.is_symlink():
        try:
            display_ok = os.readlink(display_link) == SYSTEMD_SYSTEM_GREETD_UNIT
        except OSError:
            display_ok = False
    print(f"显示管理器: {'已指向 greetd' if display_ok else '未指向 greetd'}")
    return enabled and niri_ok and GREETER_GROUP in groups and cache_ok and link_ok == len(links) and display_ok
