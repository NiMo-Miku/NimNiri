#!/usr/bin/env bash
# Brightness keys: DMS via IPC, with brightnessctl (internal) and ddcutil
# (external) fallbacks.

set -uo pipefail

dir="${1:-}"
case "$dir" in
    up|down) ;;
    *)
        printf 'usage: niri-brightness.sh up|down\n' >&2
        exit 2
        ;;
esac

if command -v dms >/dev/null 2>&1; then
    if [ "$dir" = up ]; then
        if dms ipc call brightness increment 5 "" >/dev/null 2>&1; then
            exit 0
        fi
    else
        if dms ipc call brightness decrement 5 "" >/dev/null 2>&1; then
            exit 0
        fi
    fi
fi

connector=""
if command -v niri >/dev/null 2>&1; then
    connector="$(niri msg focused-output 2>/dev/null | sed -n '1s/.*(\([^)]*\))$/\1/p')"
fi

backlight_dir="${NYXURI_BACKLIGHT_DIR:-/sys/class/backlight}"
has_backlight=false
if [ -d "$backlight_dir" ]; then
    for dev in "$backlight_dir"/*; do
        if [ -e "$dev" ]; then
            has_backlight=true
            break
        fi
    done
fi

is_internal=false
case "$connector" in
    eDP-*|LVDS-*|DSI-*)
        is_internal=true
        ;;
    "")
        if [ "$has_backlight" = true ]; then
            is_internal=true
        fi
        ;;
esac

if [ "$is_internal" = true ]; then
    if command -v brightnessctl >/dev/null 2>&1; then
        if [ "$dir" = up ]; then
            brightnessctl set 5%+ >/dev/null 2>&1 || true
        else
            brightnessctl set 5%- >/dev/null 2>&1 || true
        fi
    fi
    exit 0
fi

# Unknown connector on a machine that already has a sysfs backlight: treat
# as internal so NVIDIA laptops do not hit an I2C timeout on every keypress.
if [ -z "$connector" ] && [ "$has_backlight" = true ]; then
    exit 0
fi

if ! command -v ddcutil >/dev/null 2>&1; then
    exit 0
fi

if [ "$dir" = up ]; then
    ddcutil setvcp 10 + 10 >/dev/null 2>&1 || true
else
    ddcutil setvcp 10 - 10 >/dev/null 2>&1 || true
fi
