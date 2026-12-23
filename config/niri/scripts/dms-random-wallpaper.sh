#!/usr/bin/env bash

set -euo pipefail

usage() {
    cat <<'EOF'
Usage: dms-random-wallpaper.sh [OPTIONS]

Pick a random image or video from DMS wallpaper folders and apply it.

Options:
  -s, --screen NAME  Set the wallpaper for a specific DMS monitor
  -n, --dry-run      Print the selected wallpaper without applying it
  -h, --help         Show this help
EOF
}

die() {
    printf 'dms-random-wallpaper: %s\n' "$*" >&2
    exit 1
}

screen=""
dry_run=false

while (($# > 0)); do
    case "$1" in
        -s|--screen)
            (($# >= 2)) || die "missing value for $1"
            screen="$2"
            shift 2
            ;;
        -n|--dry-run)
            dry_run=true
            shift
            ;;
        -h|--help)
            usage
            exit 0
            ;;
        *)
            die "unknown argument: $1"
            ;;
    esac
done

command -v dms >/dev/null 2>&1 || die "dms command not found"

roots=()
declare -A seen_roots=()

add_root() {
    local dir="$1"
    local real_dir

    [[ -d "$dir" ]] || return 0
    real_dir="$(realpath -m -- "$dir")" || return 0
    [[ -n "${seen_roots[$real_dir]:-}" ]] && return 0

    seen_roots["$real_dir"]=1
    roots+=("$real_dir")
}

if ! folders_output="$(dms ipc call wallpaper folders 2>/dev/null)"; then
    die "DMS IPC is unavailable (is dms.service running?)"
fi

while IFS= read -r folder; do
    [[ -z "$folder" ]] && continue
    [[ "$folder" == ERROR:* ]] && die "DMS wallpaper folders query failed: $folder"
    [[ "$folder" == *" (hidden)" ]] && continue
    add_root "$folder"
done < <(printf '%s\n' "$folders_output")

if ((${#roots[@]} == 0)); then
    pictures_dir=""
    if command -v xdg-user-dir >/dev/null 2>&1; then
        pictures_dir="$(xdg-user-dir PICTURES 2>/dev/null || true)"
    fi
    [[ -n "$pictures_dir" ]] || pictures_dir="$HOME/Pictures"

    add_root "$pictures_dir/Wallpapers"
    add_root "$HOME/Wallpapers"
    add_root "$HOME/图片/Wallpapers"
fi

((${#roots[@]} > 0)) || die "no wallpaper directories found"

current=""
if [[ -n "$screen" ]]; then
    current="$(dms ipc call wallpaper getFor "$screen" 2>/dev/null || true)"
    [[ "$current" == ERROR:* ]] && die "failed to query wallpaper for '$screen': $current"
else
    current="$(dms ipc call wallpaper get 2>/dev/null || true)"
    if [[ "$current" == ERROR:* && "$current" == *[Pp]er-monitor* ]]; then
        die "DMS uses per-monitor wallpapers; rerun with --screen <output>"
    fi
    [[ "$current" == ERROR:* ]] && die "failed to query current wallpaper: $current"
fi

mapfile -d '' -t candidates < <(
    find "${roots[@]}" -type f \
        -not -path '*/.*' \
        \( \
            -iname '*.jpg' -o -iname '*.jpeg' -o -iname '*.png' -o \
            -iname '*.bmp' -o -iname '*.gif' -o -iname '*.webp' -o \
            -iname '*.jxl' -o -iname '*.avif' -o -iname '*.heif' -o \
            -iname '*.exr' -o -iname '*.svg' -o -iname '*.mp4' -o \
            -iname '*.webm' -o -iname '*.mkv' -o -iname '*.mov' -o \
            -iname '*.m4v' -o -iname '*.avi' \
        \) -print0 2>/dev/null | sort -zu
)

((${#candidates[@]} > 0)) || die "no supported wallpapers found"

current_real=""
if [[ -n "$current" ]]; then
    current_real="$(realpath -m -- "$current" 2>/dev/null || printf '%s' "$current")"
fi

available=()
for file in "${candidates[@]}"; do
    file_real="$(realpath -m -- "$file" 2>/dev/null || printf '%s' "$file")"
    [[ -n "$current_real" && "$file_real" == "$current_real" ]] && continue
    available+=("$file")
done

if ((${#available[@]} == 0)); then
    available=("${candidates[@]}")
fi

chosen="${available[RANDOM % ${#available[@]}]}"

if [[ "$dry_run" == true ]]; then
    printf '%s\n' "$chosen"
    exit 0
fi

if [[ -n "$screen" ]]; then
    result="$(dms ipc call wallpaper setFor "$screen" "$chosen" 2>&1 || true)"
else
    result="$(dms ipc call wallpaper set "$chosen" 2>&1 || true)"
fi

[[ "$result" == SUCCESS:* ]] || die "${result:-DMS failed to set the wallpaper}"
