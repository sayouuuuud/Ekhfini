#!/usr/bin/env bash
set -euo pipefail

if [[ $# -gt 1 || ${1:-auto} != @(auto|patched|stock) ]]; then
    echo "Usage: $0 [auto|patched|stock]" >&2
    exit 2
fi

gjs -c '
    const {Gio, GLib} = imports.gi;
    const name = "org.stealthhud.Daemon";
    const path = "/org/stealthhud/Daemon";
    const bus = Gio.DBus.session;
    const call = (method, type) =>
        bus.call_sync(name, path, name, method, null,
            new GLib.VariantType(type), Gio.DBusCallFlags.NO_AUTO_START, 5000, null).deepUnpack();

    const status = JSON.parse(call("GetStatus", "(s)")[0]);
    const windows = JSON.parse(call("ListWindows", "(s)")[0]);
    const expected = ARGV[0];
    if (typeof status.mutter_patch_active !== "boolean" ||
        typeof status.screen_share_active !== "boolean" ||
        typeof status.active_profile !== "string" ||
        (expected !== "auto" && status.mutter_patch_active !== (expected === "patched")))
        throw new Error("Unexpected daemon status: " + JSON.stringify(status));

    if (!Array.isArray(windows) ||
        !windows.every(row => Number.isInteger(row.id) && row.id >= 0 &&
            typeof row.app_id === "string" && typeof row.wm_class === "string" &&
            typeof row.title === "string" && typeof row.is_excluded === "boolean" &&
            typeof row.is_focused === "boolean" && typeof row.rule_matched === "boolean"))
        throw new Error("Unexpected window list");

    print(JSON.stringify({status, windows: windows.length}, null, 2));
' "${1:-auto}"
