#!/usr/bin/env bash
set -euo pipefail
here=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
export PYTHONDONTWRITEBYTECODE=1
export STEALTH_HUD_INTEGRATION="$here/integration.py"
bash "$here/../phase2/run-lab.sh" "$@"
