"""Exercise the extension against GNOME Shell 50 in a disposable Wayland session."""
import json
import os
from pathlib import Path
import subprocess
import sys
import time

from gi.repository import Gio, GLib

MODE = sys.argv[1]
HERE = Path(__file__).resolve().parent
DAEMON = "org.stealthhud.Daemon"
PROBE = "org.stealthhud.LabProbe"
CAST = "org.gnome.Mutter.ScreenCast"
CAST_PATH = "/org/gnome/Mutter/ScreenCast"
EXTENSION = "stealth-hud@local"
COMPAT = ["blur-my-shell@aunetx", "rounded-window-corners@fxgn",
          "top-bar-organizer@julian.gse.jsts.xyz"]

bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
loop = GLib.MainContext.default()
notifications = Gio.Settings.new("org.gnome.desktop.notifications")
shell = Gio.Settings.new("org.gnome.shell")
processes = []
sessions = []
events = {"windows": 0, "shares": []}


def call(destination, path, interface, method, signature=None, args=()):
    arguments = GLib.Variant(signature, args) if signature else None
    return bus.call_sync(destination, path, interface, method, arguments, None,
                         Gio.DBusCallFlags.NO_AUTO_START, 3000, None).unpack()


def api(method, signature=None, *args):
    return call(DAEMON, "/org/stealthhud/Daemon", DAEMON, method, signature, args)[0]


def probe(method, signature=None, *args):
    result = call(PROBE, "/org/stealthhud/LabProbe", PROBE, method, signature, args)
    return json.loads(result[0]) if result else None


def verify(condition, label):
    if not condition:
        raise AssertionError(label)
    print("PASS", label, flush=True)


def wait_for(predicate, label, duration=7):
    until = time.monotonic() + duration
    last = None
    while time.monotonic() < until:
        while loop.pending():
            loop.iteration(False)
        try:
            last = predicate()
            if last:
                return last
        except GLib.Error as err:
            last = err.message
        time.sleep(0.04)
    raise AssertionError(f"Timed out on {label}: {last}")


def alive():
    return call("org.freedesktop.DBus", "/org/freedesktop/DBus",
                "org.freedesktop.DBus", "NameHasOwner", "(s)", (DAEMON,))[0]


def status():
    return json.loads(api("GetStatus"))


def window_by_title(title):
    matches = [window for window in json.loads(api("ListWindows")) if window["title"] == title]
    return matches[0] if matches else None


def open_window(app_id, title):
    proc = subprocess.Popen([sys.executable, str(HERE / "window.py"), app_id, title])
    processes.append(proc)
    return wait_for(lambda: window_by_title(title), title)


def labsnapshot(window_id=None):
    state = probe("Snapshot")
    if window_id is None:
        return state
    return next(item for item in state["windows"] if item["id"] == window_id)


def new_share():
    path = call(CAST, CAST_PATH, CAST, "CreateSession", "(a{sv})", ({},))[0]
    call(CAST, path, CAST + ".Session", "RecordMonitor", "(sa{sv})", ("", {}))
    call(CAST, path, CAST + ".Session", "Start")
    sessions.append(path)
    return path


def stop_share(path):
    call(CAST, path, CAST + ".Session", "Stop")
    sessions.remove(path)


def signal(_connection, _sender, _path, _interface, name, parameters, _data):
    if name == "ScreenShareStateChanged":
        events["shares"].append(parameters.unpack()[0])
    elif name == "WindowsChanged":
        events["windows"] += 1


def write_config(value):
    path = Path(os.environ["XDG_CONFIG_HOME"]) / "stealth-hud"
    path.mkdir(exist_ok=True)
    (path / "config.json").write_text(json.dumps(value))


def test_stock():
    verify(status()["mutter_patch_active"] is False, "stock Mutter reports an unavailable patch")
    ordinary = open_window("io.lab.Normal", "Stock Window")
    verify(not ordinary["is_excluded"] and not api("SetWindowExcluded", "(ub)", ordinary["id"], True),
           "stock Mutter lists windows and declines exclusion safely")
    verify(labsnapshot()["indicator"] and not labsnapshot()["indicator_cloaked"],
           "stock Mutter keeps the status menu usable")


def test_patched():
    verify(status()["mutter_patch_active"] is True, "patched Mutter reports available APIs")
    verify(labsnapshot()["cursor"] == 1, "applies configured Freeze cursor mode")
    config = {
        "active_profile": "Interview",
        "cloak_topbar_indicator": True,
        "profiles": {
            "Interview": {"rules": [
                {"id": "regex", "type": "title_regex", "pattern": "^Secret [0-9]+$"},
                {"id": "app", "type": "app_id", "pattern": "io.lab.Rule"},
            ]},
            "Work": {"rules": []},
        },
        "notes": [{"title": "Later phase"}],
    }
    write_config(config)
    verify(api("ReloadConfig"), "configuration reload succeeds")
    ordinary = open_window("io.lab.Ordinary", "Ordinary Notes")
    probe("SetOverview", "(b)", False)
    wait_for(lambda: not labsnapshot()["overview_visible"] and labsnapshot(ordinary["id"])["mapped"],
             "hide startup overview and show ordinary window")
    snap = labsnapshot()
    verify(snap["indicator_cloaked"] and not snap["menu_cloaked"],
           "Interview excludes the indicator and releases the closed menu")
    probe("SetIndicatorMenu", "(b)", True)
    snap = labsnapshot()
    verify(snap["menu_mapped"] and snap["menu_at_map"] and snap["menu_cloaked"],
           f"Interview excludes the menu before it maps (mapped={snap['menu_mapped']}, "
           f"at-map={snap['menu_at_map']}, excluded={snap['menu_cloaked']})")
    verify(api("SetProfile", "(s)", "Off"), "select Off while menu is open")
    snap = labsnapshot()
    verify(snap["menu_mapped"] and not snap["menu_cloaked"] and not snap["indicator_cloaked"],
           "Off immediately releases both indicator and open menu exclusions")
    verify(api("SetProfile", "(s)", "Interview") and labsnapshot()["menu_cloaked"],
           "Interview restores the open menu exclusion")
    probe("SetIndicatorMenu", "(b)", False)
    snap = labsnapshot()
    verify(not snap["menu_mapped"] and not snap["menu_cloaked"],
           "closing the menu hides it and releases its exclusion")
    secret = open_window("io.lab.Secret", "Secret 47")
    ruled = open_window("io.lab.Rule", "Application rule")
    locked = open_window("io.local.StealthHUD", "Stealth HUD Control")
    for row, rule in [(secret, "regex"), (ruled, "app"), (locked, "self")]:
        verify(row["is_excluded"] and row["rule_id"] == rule, f"{rule} exclusion applies")
        observed = wait_for(lambda: (state if state["first_excluded"] is not None else None)
                            if (state := labsnapshot(row["id"])) else None, f"{rule} first frame")
        verify((observed["created_excluded"] is True or observed["map_excluded"] is True)
               and observed["first_excluded"] is True,
               f"{rule} exclusion is set before the first frame")
        try:
            wait_for(lambda: labsnapshot(row["id"])["border_cloaked"], f"{rule} border")
        except AssertionError:
            print("Border diagnostics", json.dumps(labsnapshot()), flush=True)
            raise
    verify(not api("SetWindowExcluded", "(ub)", locked["id"], False), "self-exclusion stays locked")
    if MODE == "compat":
        wait_for(lambda: labsnapshot(secret["id"])["shadow_cloaked"],
                 "excluded Rounded Window Corners shadow")
        wait_for(lambda: labsnapshot(ordinary["id"])["shadow"], "public Rounded Window Corners shadow")
        verify(not labsnapshot(ordinary["id"])["shadow_cloaked"],
               "Rounded Window Corners shadows are filtered only for excluded windows")
        wait_for(lambda: labsnapshot(secret["id"])["blur_child"], "Blur my Shell private window child")
        verify(labsnapshot(secret["id"])["excluded"],
               "Blur my Shell's app blur stays in the excluded window subtree")

    oid, sid = ordinary["id"], secret["id"]
    verify(api("SetWindowExcluded", "(ub)", oid, True)
           and window_by_title("Ordinary Notes")["is_excluded"], "D-Bus hides a selected window")
    verify(api("SetWindowExcluded", "(ub)", oid, False), "D-Bus reveals a selected window")
    probe("ActivateWindow", "(u)", oid)
    wait_for(lambda: window_by_title("Ordinary Notes")["is_focused"], "ordinary window focus")
    verify(api("ToggleFocusedWindow") and not api("ToggleFocusedWindow"), "D-Bus toggles the focused window")
    probe("PressShortcut", "(s)", "h")
    wait_for(lambda: window_by_title("Ordinary Notes")["is_excluded"], "Super+Shift+H")
    probe("PressShortcut", "(s)", "h")
    wait_for(lambda: not window_by_title("Ordinary Notes")["is_excluded"], "Super+Shift+H restore")
    verify(events["windows"] > 0, "WindowsChanged was emitted")

    verify(api("SetWindowExcluded", "(ub)", sid, False) and
           api("SetWindowExcluded", "(ub)", oid, True), "set manual reveal and hide before panic")
    verify(api("SetProfile", "(s)", "Work") and not window_by_title("Secret 47")["is_excluded"],
           "Work profile clears Interview rules")
    notes = json.loads((Path(os.environ["XDG_CONFIG_HOME"]) / "stealth-hud/config.json").read_text())["notes"]
    verify(notes[0]["title"] == "Later phase", "profile update preserves later-phase fields")
    notifications.set_boolean("show-banners", True)
    probe("PressShortcut", "(s)", "p")
    wait_for(lambda: status()["dnd_active"] and status()["active_profile"] == "Interview", "Super+Shift+P")
    verify(window_by_title("Secret 47")["is_excluded"] and window_by_title("Ordinary Notes")["is_excluded"],
           "panic clears a rule window's manual reveal and preserves a manually hidden window")
    verify(api("SetWindowExcluded", "(ub)", oid, False), "restore public window for share tests")
    verify(api("SetProfile", "(s)", "Interview"), "manual Interview selection exits panic")
    wait_for(lambda: notifications.get_boolean("show-banners"), "manual profile selection restores DND")

    verify(all(sid in ids for ids in probe("ReadSwitchers").values()), "switchers include private windows when idle")
    probe("SetOverview", "(b)", True)
    wait_for(lambda: sid in labsnapshot()["previews"], "initial Overview preview")
    first = new_share()
    wait_for(lambda: status()["screen_share_active"] and status()["dnd_active"], "share activation")
    wait_for(lambda: sid not in labsnapshot()["previews"] and oid in labsnapshot()["previews"],
             "filtered Overview previews")
    verify(sid not in labsnapshot()["thumbnails"], "Overview thumbnails drop excluded windows")
    switchers = probe("ReadSwitchers")
    verify(all(sid not in ids and oid in ids for ids in switchers.values()), "both Alt+Tab switchers filter")
    second = new_share()
    stop_share(first)
    verify(status()["screen_share_active"] and not notifications.get_boolean("show-banners"),
           "overlapping shares keep DND engaged")
    stop_share(second)
    wait_for(lambda: not status()["screen_share_active"] and notifications.get_boolean("show-banners"),
             "restore DND after last share")
    wait_for(lambda: sid in labsnapshot()["previews"], "restore Overview previews")
    verify(events["shares"] == [True, False], "ScreenShareStateChanged emits only actual transitions")
    probe("SetOverview", "(b)", False)
    wait_for(lambda: not labsnapshot()["overview_visible"], "hide overview before close test")
    closing = open_window("io.lab.Rule", "Closing rule window")
    proc = processes[-1]
    wait_for(lambda: labsnapshot(closing["id"])["mapped"], "closing test window mapped")
    probe("WatchWindowClose", "(u)", closing["id"])
    proc.terminate()
    proc.wait(timeout=3)
    processes.remove(proc)
    observed = wait_for(lambda: (state if "excluded_at_destroy" in state else None)
                        if (state := labsnapshot()["close"]) else None, "closing actor destroy")
    verify(observed == {"actor_alive": True, "excluded_while_alive": True, "excluded_at_destroy": False},
           f"closing window holds its exclusion until actor destroy and releases it immediately {observed}")

    config["show_topbar_indicator"] = False
    write_config(config)
    verify(api("ReloadConfig") and not labsnapshot()["indicator"], "optional top-bar indicator can be turned off")
    config["show_topbar_indicator"] = True
    config["cloak_topbar_indicator"] = False
    write_config(config)
    verify(api("ReloadConfig") and labsnapshot()["indicator"] and not labsnapshot()["indicator_cloaked"],
           "top-bar capture visibility is configurable")

    active = new_share()
    wait_for(lambda: status()["dnd_active"], "share before disable")
    shell.set_strv("enabled-extensions", [uuid for uuid in shell.get_strv("enabled-extensions") if uuid != EXTENSION])
    Gio.Settings.sync()
    wait_for(lambda: not alive() and notifications.get_boolean("show-banners"), "disable cleanup")
    snap = labsnapshot()
    verify(not snap["indicator"] and not any(row["border"] or row["excluded"] for row in snap["windows"]),
           "disable removes indicators and borders and restores window flags")
    verify(snap["cursor"] == 0, "disable restores the previous Mutter cursor mode")
    if MODE == "compat":
        verify(not any(row["shadow_cloaked"] for row in snap["windows"]),
               "disable restores Rounded Window Corners shadow flags")
    shell.set_strv("enabled-extensions", [EXTENSION] + shell.get_strv("enabled-extensions"))
    Gio.Settings.sync()
    wait_for(lambda: status()["screen_share_active"] and status()["dnd_active"], "enable during an existing share")
    verify(status()["screen_share_active"] and status()["dnd_active"], "re-enable attaches to an existing share")
    stop_share(active)
    wait_for(lambda: not status()["screen_share_active"] and notifications.get_boolean("show-banners"),
             "DND restored after re-enable")
    verify(not status()["dnd_active"], "re-enabled extension releases DND at share stop")
    if MODE == "compat":
        state = labsnapshot()["extensions"]
        verify(all(state[uuid] == 1 for uuid in COMPAT), f"all three companion extensions stay active {state}")


def main():
    wait_for(alive, "extension name")
    wait_for(lambda: probe("Snapshot"), "probe name")
    bus.signal_subscribe(DAEMON, DAEMON, None, "/org/stealthhud/Daemon", None,
                         Gio.DBusSignalFlags.NONE, signal, None)
    if MODE == "stock":
        test_stock()
    else:
        test_patched()


def cleanup():
    for path in sessions[:]:
        try:
            stop_share(path)
        except GLib.Error:
            pass
    for proc in processes:
        proc.terminate()
        proc.wait(timeout=3)


if __name__ == "__main__":
    try:
        main()
    finally:
        cleanup()
