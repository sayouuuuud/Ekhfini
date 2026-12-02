#!/usr/bin/env bash
set -euo pipefail
root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)
data_home="${XDG_DATA_HOME:-$HOME/.local/share}"
local_bin="$HOME/.local/bin"
app_dir="$data_home/stealth-hud"
install -d "$app_dir/app/stealth_hud_ui" "$app_dir/bin" "$app_dir/contracts" "$local_bin"
install -m 644 "$root"/app/stealth_hud_ui/*.py "$app_dir/app/stealth_hud_ui/"
install -m 644 "$root"/contracts/config.{example,schema}.json "$app_dir/contracts/"
install -m 755 "$root/bin/stealth-hud" "$app_dir/bin/stealth-hud"
if [[ -e "$local_bin/stealth-hud" || -L "$local_bin/stealth-hud" ]]; then
    if [[ $(readlink -- "$local_bin/stealth-hud" || true) != "$app_dir/bin/stealth-hud" ]]; then
        echo "A different launcher already exists at $local_bin/stealth-hud." >&2
        exit 1
    fi
else
    ln -s -- "$app_dir/bin/stealth-hud" "$local_bin/stealth-hud"
fi
install -Dm644 "$root/data/io.local.StealthHUD.desktop" "$data_home/applications/io.local.StealthHUD.desktop"
rm -f -- "$data_home/icons/hicolor/scalable/apps/io.local.StealthHUD.svg"
for size in 128x128 256x256 512x512; do
    install -Dm644 "$root/data/icons/$size/io.local.StealthHUD.png" \
        "$data_home/icons/hicolor/$size/apps/io.local.StealthHUD.png"
done
gtk-update-icon-cache -f -t "$data_home/icons/hicolor" 2>/dev/null || true
update-desktop-database "$data_home/applications" 2>/dev/null || true
echo "Ekhfini is available in the GNOME app launcher."
