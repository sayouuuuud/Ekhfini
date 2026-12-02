#!/usr/bin/env bash
set -euo pipefail

if [[ $# != 3 || $1 != @(stock|patched|compat) ]]; then
    echo "Usage: $0 stock|patched|compat /path/to/mutter/source /path/to/lab" >&2
    exit 2
fi

here=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
if [[ $1 != stock ]]; then
    binary=$(mktemp "$(realpath "$3")/phase3-pipewire-probe.XXXXXXXX")
    trap 'rm -f -- "$binary"' EXIT
    cc -Wall -Wextra -Werror "$here/pipewire-sample.c" -o "$binary" \
        $(pkg-config --cflags --libs libpipewire-0.3)
    export STEALTH_HUD_PIPEWIRE_PROBE="$binary"
fi
export PYTHONDONTWRITEBYTECODE=1
export STEALTH_HUD_INTEGRATION="$here/integration.py"
bash "$here/../phase2/run-lab.sh" "$@"
