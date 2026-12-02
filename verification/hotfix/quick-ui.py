"""Exercise the private controls and Dash to Dock 110 on a GNOME monitor stream."""
import os
from pathlib import Path
import sys
import time

root = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(root / "phase2"), str(root / "phase3")]
import integration as lab
from stream import monitor

BUTTON = "stealth-hud-floating-button"
MENU = "stealth-hud-floating-menu"


def read():
    return lab.probe("ReadQuickUI")


def icons():
    return read().get("icons", [])


def mapped(name):
    actor = read()["actors"].get(name)
    return actor if actor and actor["mapped"] else None


def click(name):
    actor = lab.wait_for(lambda: mapped(name), f"mapped {name}")
    for action in ("down", "up"):
        lab.probe("Pointer", "(iis)", round(actor["x"]), round(actor["y"]), action)


def is_frozen():
    return lab.probe("ReadPhase3")["freeze"]


def test():
    lab.wait_for(lab.alive, "daemon")
    lab.wait_for(read, "quick UI probe")
    lab.wait_for(lambda: not read()["desktop_starting_up"], "GNOME Shell startup completed")
    lab.probe("SetOverview", "(b)", False)
    lab.wait_for(lambda: mapped(BUTTON), "floating button")
    lab.verify(read()["actors"]["stealth-hud-floating-controls"]["excluded"],
               "floating controls are excluded before first paint")

    ids = ["io.lab.Private", "io.lab.Mixed"]

    private = lab.open_window(ids[0], "Hidden Dock Window")["id"]
    mixed_private = lab.open_window(ids[1], "Hidden Mixed Window")["id"]
    public = lab.open_window(ids[1], "Public Mixed Window")["id"]
    for window_id in (private, mixed_private, public):
        lab.probe("MoveFixture", "(uii)", window_id, 52, 150)
    for window_id in (private, mixed_private):
        assert lab.api("SetWindowExcluded", "(ub)", window_id, True)

    def group(window_id):
        return next((entry for entry in icons() if window_id in entry[2]), None)

    try:
        lab.wait_for(lambda: group(private), "private app initially in dock")
    except AssertionError:
        print("Dock check", {key: val for key, val in read().items() if key != "actors"}, flush=True)
        raise
    lab.wait_for(lambda: set((group(public) or [None, None, []])[2]) == {mixed_private, public},
                 "two windows in the mixed app")
    lab.shell.set_strv("favorite-apps", [ids[0] + ".desktop"])
    lab.probe("ActivateWindow", "(u)", public)
    lab.probe("SetOverview", "(b)", False)
    lab.wait_for(lambda: read()["desktop_action_mode"] == 1 and mapped(BUTTON), "normal desktop controls")
    lab.probe("Pointer", "(iis)", 110, 190, "move")
    with monitor(lab) as stream:
        lab.wait_for(lambda: lab.status()["screen_share_active"], "share started")
        lab.probe("SetOverview", "(b)", False)
        lab.wait_for(lambda: read()["desktop_action_mode"] == 1 and mapped(BUTTON), "normal mode after share setup")
        lab.wait_for(lambda: not any(entry[0] == ids[0] + ".desktop" for entry in icons()), "private pinned icon removed")
        lab.verify(group(public)[2] == [public], "dock keeps the public window of a mixed app and removes its private preview")
        baseline = stream.frame(lab, lambda row: row[:2] == (110, 190))
        time.sleep(.3)
        baseline = stream.frame(lab, lambda row: row[:2] == (110, 190))
        lab.probe("PressShortcut", "(s)", "F8")
        try:
            lab.wait_for(is_frozen, "manual cursor freeze")
        except AssertionError:
            print("Shortcut check", {key: val for key, val in read().items() if key != "actors"}, flush=True)
            raise
        click(BUTTON)
        lab.wait_for(lambda: mapped(MENU), "floating menu open")
        opened = stream.frame(lab)
        lab.verify(opened[:2] == baseline[:2] and opened[5] == baseline[5],
                   f"private floating controls leave the shared crop and cursor intact: {baseline} -> {opened}")

        click(f"stealth-hud-quick-window-{private}")
        lab.wait_for(lambda: read()["focus"] == private and not mapped(MENU), "hidden window activation")
        lab.verify(lab.labsnapshot(private)["excluded"], "switching to a hidden window keeps its capture exclusion")

        click(BUTTON)
        click(f"stealth-hud-quick-pin-{private}")
        lab.wait_for(lambda: lab.labsnapshot(private)["above"], "hidden window pinned")
        lab.probe("ActivateWindow", "(u)", public)
        lab.wait_for(lambda: read()["focus"] == public, "public window focused after pinning")
        stack = lab.probe("CaptureGeometry", "(u)", private)["stack"]
        lab.verify(stack.index(private) > stack.index(public) and lab.labsnapshot(private)["excluded"],
                   "pinned private window stays above a focused public window and remains excluded")
        lab.verify(not lab.api("SetWindowPinned", "(ub)", public, True), "public windows cannot be pinned from the private controls")
        click(BUTTON)
        click(f"stealth-hud-quick-pin-{private}")
        lab.wait_for(lambda: not lab.labsnapshot(private)["above"], "unpin restores previous stacking")

        lab.probe("PressShortcut", "(s)", "Print")
        lab.wait_for(lambda: lab.probe("ReadPhase3")["screenshot_ui"], "screenshot started during manual freeze")
        lab.probe("ClickScreenshotClose", "(b)", True)
        lab.wait_for(lambda: not lab.probe("ReadPhase3")["screenshot_ui"], "screenshot selection closed")
        lab.verify(is_frozen(), "canceling a screenshot preserves the manual freeze")

        click(BUTTON)
        click("stealth-hud-quick-hud")
        lab.wait_for(lambda: lab.probe("ReadPhase3")["hud"], "teleprompter enabled from floating controls")

        destination = (600, 645)
        lab.probe("Pointer", "(iis)", *destination, "move")
        lab.wait_for(lambda: lab.probe("ReadPhase3")["pointer"] == list(destination), "local pointer is on public desktop")
        lab.probe("PressShortcut", "(s)", "F8")
        lab.wait_for(lambda: not is_frozen(), "manual freeze off")
        stream.frame(lab, lambda row: row[:2] == destination)
        lab.verify(True, "a second shortcut press resumes the shared cursor at the local position")

        schema_dir = Path(os.environ["XDG_DATA_HOME"], "gnome-shell/extensions/stealth-hud@local/schemas")
        source = lab.Gio.SettingsSchemaSource.new_from_directory(str(schema_dir), None, False)
        settings = lab.Gio.Settings.new_full(source.lookup("org.gnome.shell.extensions.stealth-hud", False), None, None)
        settings.set_strv("toggle-broadcast-cursor-freeze", ["F9"])
        lab.Gio.Settings.sync()
        time.sleep(.2)
        lab.probe("PressShortcut", "(s)", "F9")
        lab.wait_for(is_frozen, "rebound single key freezes the cursor")
        lab.verify(True, "a reassigned function key toggles manual freeze without reloading")
    lab.wait_for(lambda: not is_frozen() and not lab.status()["screen_share_active"], "end share releases manual freeze")
    lab.verify(read()["freeze_key_allowed"] == 0, "manual freeze and its keybinding are cleared when sharing stops")
    lab.wait_for(lambda: group(private), "private app icon restored after the share")
    lab.verify(lab.shell.get_strv("favorite-apps") == [ids[0] + ".desktop"], "dock restores the icon without altering pinning")


try:
    test()
finally:
    lab.cleanup()
