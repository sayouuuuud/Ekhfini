#!/usr/bin/env bash
set -euo pipefail
here=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
binary=$(mktemp "$(realpath "$2")/quick-ui-probe.XXXXXXXX")
trap 'rm -f -- "$binary"' EXIT
cc -Wall -Wextra -Werror "$here/../phase3/pipewire-sample.c" -o "$binary" \
    $(pkg-config --cflags --libs libpipewire-0.3)
export STEALTH_HUD_PIPEWIRE_PROBE="$binary"
export STEALTH_HUD_INTEGRATION="$here/quick-ui.py"
export STEALTH_HUD_TEST_QUICK_UI=1
export PYTHONDONTWRITEBYTECODE=1
bash "$here/../phase2/run-lab.sh" patched "$@"
