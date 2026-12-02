#!/usr/bin/env bash
set -euo pipefail
data_home="${XDG_DATA_HOME:-$HOME/.local/share}"
app_dir="$data_home/stealth-hud"
launcher="$HOME/.local/bin/stealth-hud"
if [[ $(readlink -- "$launcher" || true) == "$app_dir/bin/stealth-hud" ]]; then
    rm -- "$launcher"
fi
rm -f -- "$data_home/applications/io.local.StealthHUD.desktop" \
    "$data_home/icons/hicolor/scalable/apps/io.local.StealthHUD.svg" \
    "$data_home/icons/hicolor/128x128/apps/io.local.StealthHUD.png" \
    "$data_home/icons/hicolor/256x256/apps/io.local.StealthHUD.png" \
    "$data_home/icons/hicolor/512x512/apps/io.local.StealthHUD.png"
gtk-update-icon-cache -f -t "$data_home/icons/hicolor" 2>/dev/null || true
update-desktop-database "$data_home/applications" 2>/dev/null || true
rm -f -- "$app_dir/bin/stealth-hud" "$app_dir"/app/stealth_hud_ui/*.py \
    "$app_dir"/contracts/config.{example,schema}.json
if [[ -d "$app_dir/app/stealth_hud_ui/__pycache__" ]]; then
    rm -f -- "$app_dir"/app/stealth_hud_ui/__pycache__/*.pyc
    rmdir -- "$app_dir/app/stealth_hud_ui/__pycache__"
fi
for directory in "$app_dir/app/stealth_hud_ui" "$app_dir/app" "$app_dir/contracts" "$app_dir/bin" "$app_dir"; do
    rmdir -- "$directory" 2>/dev/null || true
done
echo "Stealth HUD desktop controls removed. Your settings are kept."
