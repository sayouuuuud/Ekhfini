#!/usr/bin/env bash
set -euo pipefail

if [[ $# != 3 || $1 != @(stock|patched|compat) ]]; then
    echo "Usage: $0 stock|patched|compat /path/to/mutter/source /path/to/lab" >&2
    exit 2
fi

suite=$1
source=$(realpath -- "$2")
lab=$(realpath -- "$3")
verification=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
project=$(realpath -- "$verification/../..")
runner="$source/src/tests/meta-dbus-runner.py"
instance=$(mktemp -d "$lab/$suite.XXXXXXXX")
chmod 755 "$instance"
echo "Lab session $instance"
mkdir -p "$instance"/{run,config,data/gnome-shell/extensions,cache} "$lab/tmp"
chmod 700 "$instance/run"

export HOME="$instance" XDG_RUNTIME_DIR="$instance/run"
export XDG_CONFIG_HOME="$instance/config" XDG_DATA_HOME="$instance/data"
export XDG_CACHE_HOME="$instance/cache" TMPDIR="$lab/tmp"
export LIBGL_ALWAYS_SOFTWARE=1 MESA_SHADER_CACHE_DISABLE=true
export META_DBUS_RUNNER_DISABLE_LOGIND_PASSTHROUGH=1 GTK_A11Y=none NO_AT_BRIDGE=1
export WAYLAND_DISPLAY=wayland-0 GDK_BACKEND=wayland
extensions="$instance/data/gnome-shell/extensions"

ln -s "${STEALTH_HUD_EXTENSION_SOURCE:-$project/extension/stealth-hud@local}" "$extensions/stealth-hud@local"
ln -s "$verification/phase2-probe@local" "$extensions/phase2-probe@local"
enabled="['stealth-hud@local', 'phase2-probe@local']"

if [[ ${STEALTH_HUD_TEST_QUICK_UI:-} == 1 ]]; then
    ln -s "$lab/compat-extensions/dash-to-dock@micxgx.gmail.com" "$extensions/dash-to-dock@micxgx.gmail.com"
    enabled="${enabled%]}, 'dash-to-dock@micxgx.gmail.com']"
    mkdir -p "$XDG_DATA_HOME/applications"
    for app_id in io.lab.Private io.lab.Mixed; do
        printf '[Desktop Entry]\nType=Application\nName=%s\nExec=true\nStartupWMClass=%s\n' \
            "$app_id" "$app_id" >"$XDG_DATA_HOME/applications/$app_id.desktop"
    done
fi

if [[ $suite == compat ]]; then
    for uuid in blur-my-shell@aunetx rounded-window-corners@fxgn top-bar-organizer@julian.gse.jsts.xyz; do
        test -f "$lab/compat-extensions/$uuid/metadata.json"
        ln -s "$lab/compat-extensions/$uuid" "$extensions/$uuid"
        enabled="${enabled%]}, '$uuid']"
    done
fi

python3 "$runner" --no-isolate-dirs -- bash -ec '
    export GSETTINGS_BACKEND=keyfile
    gsettings set org.gnome.shell disable-user-extensions false
    gsettings set org.gnome.shell enabled-extensions "$1"
    if [[ ${STEALTH_HUD_TEST_QUICK_UI:-} == 1 ]]; then
        export GSETTINGS_SCHEMA_DIR="$XDG_DATA_HOME/gnome-shell/extensions/dash-to-dock@micxgx.gmail.com/schemas"
        gsettings set org.gnome.shell.extensions.dash-to-dock dock-fixed true
        gsettings set org.gnome.shell.extensions.dash-to-dock dock-position BOTTOM
        gsettings set org.gnome.shell.extensions.dash-to-dock show-trash false
        gsettings set org.gnome.shell.extensions.dash-to-dock show-mounts false
        unset GSETTINGS_SCHEMA_DIR
    fi
    if [[ $3 == compat ]]; then
        GSETTINGS_SCHEMA_DIR="$4" gsettings set org.gnome.shell.extensions.blur-my-shell.applications blur true
        GSETTINGS_SCHEMA_DIR="$4" gsettings set org.gnome.shell.extensions.blur-my-shell.applications enable-all true
    fi
    gnome-shell --version
    gnome-shell --wayland --headless --no-x11 --virtual-monitor 1024x768 > "$HOME/shell.log" 2>&1 &
    shell=$!
    trap "kill $shell 2>/dev/null || true; wait $shell 2>/dev/null || true" EXIT
    python3 -u "${STEALTH_HUD_INTEGRATION:-$2/integration.py}" "$3"
' bash "$enabled" "$verification" "$suite" "$lab/compat-extensions/blur-my-shell@aunetx/schemas"
