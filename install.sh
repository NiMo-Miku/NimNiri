#!/usr/bin/env bash
set -euo pipefail

ASSUME_YES=0
for arg in "$@"; do
    case "$arg" in
        -y|--yes) ASSUME_YES=1 ;;
    esac
done

python_ready() {
    command -v python3 >/dev/null 2>&1 && python3 -c 'import sys; sys.exit(sys.version_info < (3, 11))' 2>/dev/null
}

if ! python_ready; then
    echo "未检测到 Python 3.11 或更新版本。" >&2
    if ! command -v pacman >/dev/null 2>&1; then
        echo "未找到 pacman，请先手动安装 Python 3.11+ 后重试。" >&2
        exit 1
    fi
    reply="n"
    if [[ $ASSUME_YES -eq 1 ]]; then
        reply="y"
    else
        printf '%s' "是否使用 pacman 安装 Python？ [y/N] " >&2
        read -r reply || reply=""
    fi
    case "${reply,,}" in
        y|yes|是) ;;
        *)
            echo "已取消安装。请先安装 Python 3.11+ 后重试。" >&2
            exit 1
            ;;
    esac
    install_cmd=(pacman -S --needed python)
    if [[ ${EUID:-$(id -u)} -ne 0 ]]; then
        if ! command -v sudo >/dev/null 2>&1; then
            echo "安装 Python 需要 root 权限，但未找到 sudo。" >&2
            exit 1
        fi
        install_cmd=(sudo "${install_cmd[@]}")
    fi
    if [[ $ASSUME_YES -eq 1 ]]; then
        install_cmd+=(--noconfirm)
    fi
    "${install_cmd[@]}"
    if ! python_ready; then
        echo "Python 安装后仍不可用，请检查系统环境。" >&2
        exit 1
    fi
fi

REPO_DIR=$(cd -- "$(dirname -- "$(readlink -f -- "${BASH_SOURCE[0]}")")" && pwd)
export PYTHONPATH="$REPO_DIR${PYTHONPATH:+:$PYTHONPATH}"
exec python3 -P -B -m nimniri.bootstrap "$@"
