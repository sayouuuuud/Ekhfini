"""Exercise screenshot UI cancellation against a real monitor PipeWire stream."""
import os
from pathlib import Path
import sys
import time

root = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(root / "phase2"), str(root / "phase3")]
import integration as lab
from stream import monitor
from gi.repository import GdkPixbuf


def state():
    return lab.probe("ReadPhase3")


def mapped(name):
    actor = lab.probe("ReadQuickUI")["actors"].get(name)
    return actor if actor and actor["mapped"] else None


def click(name):
    def allocated():
        actor = mapped(name)
        return actor if actor and actor["x"] is not None and actor["y"] is not None else None

    actor = lab.wait_for(allocated, name)
    x, y = round(actor["x"]), round(actor["y"])
    lab.probe("Pointer", "(iis)", x, y, "move")
    lab.wait_for(lambda: state()["pointer"] == [x, y], f"pointer over {name} at {x}, {y}")
    for action in ("down", "up"):
        lab.probe("Pointer", "(iis)", x, y, action)


def test():
    lab.wait_for(lab.alive, "daemon")
    lab.wait_for(state, "lab probe")
    lab.wait_for(lambda: not lab.probe("ReadQuickUI")["desktop_starting_up"], "GNOME Shell startup completed")
    home = Path(os.environ["HOME"])
    lab.write_config({"profiles": {"Interview": {"rules": [
        {"id": "test", "type": "app_id", "pattern": "io.lab.Private"}]}},
        "dnd_shield_enabled": False})
    assert lab.api("ReloadConfig")
    private = lab.open_window("io.lab.Private", "Private Capture Fixture")
    wid = private["id"]
    lab.probe("SetOverview", "(b)", False)
    lab.wait_for(lambda: lab.probe("ReadQuickUI")["desktop_action_mode"] == 1, "normal desktop mode")
    lab.wait_for(lambda: lab.labsnapshot(wid)["mapped"], "private window mapped")
    lab.probe("MoveFixture", "(uii)", wid, 420, 300)
    lab.probe("ActivateWindow", "(u)", wid)
    lab.wait_for(lambda: state()["focus"] == wid, "local private window focused")
    lab.wait_for(lambda: lab.labsnapshot(wid)["first_excluded"], "private first frame")
    time.sleep(.35)
    assert lab.labsnapshot(wid)["excluded"]
    lab.shell_settings = lab.Gio.Settings.new("org.gnome.shell.keybindings")
    lab.shell_settings.set_strv("show-screenshot-ui", ["Print", "<Super><Shift>s"])

    with monitor(lab) as stream:
        lab.wait_for(lambda: lab.status()["screen_share_active"], "share started")
        lab.probe("Pointer", "(iis)", 110, 190, "move")
        baseline = stream.frame(lab, lambda row: row[:2] == (110, 190))
        for _ in range(3):
            baseline = stream.frame(lab, lambda row: row[:2] == (110, 190))
        stream.frames.clear()
        lab.probe("OpenNativeScreenshot")
        lab.wait_for(lambda: state()["screenshot_ui"], "native overlay visible locally")
        opening = stream.frame(lab)
        lab.verify(opening[2:5] == baseline[2:5],
                   f"native screenshot toolbar and desktop snapshot absent from stream: {baseline} -> {opening}")
        lab.probe("ClickScreenshotClose", "(b)", True)
        stream.frame(lab)
        lab.wait_for(lambda: not state()["screenshot_ui"], "native close animation finished")
        stream.frame(lab)
        lab.verify(all(row[2:5] == baseline[2:5] for row in stream.frames),
                   f"excluded window and native toolbar absent through close: {list(stream.frames)}")
        lab.verify(lab.labsnapshot(wid)["excluded"], "native cancellation preserves exclusion")

        for shortcut in ("Print", "s"):
            lab.probe("PressShortcut", "(s)", shortcut)
            lab.wait_for(lambda: mapped("native-screenshot-capture") and state()["freeze"], "native screenshot via " + shortcut)
            lab.verify(state()["screenshot_ui"] and not state()["selection"], f"{shortcut} opens GNOME's original controls")
            assert stream.frame(lab)[2:] == baseline[2:]
            click("native-screenshot-close")
            lab.wait_for(lambda: not state()["screenshot_ui"] and not state()["freeze"], "native X cancels")
            lab.probe("Pointer", "(iis)", 110, 190, "move")
            dismissed = stream.frame(lab, lambda row: row[:2] == baseline[:2])
            lab.verify(dismissed[2:] == baseline[2:], f"physical cancellation restores the shared scene: {dismissed}")
        lab.verify(lab.labsnapshot(wid)["excluded"] and not list(home.glob("**/Screenshots/*.png")),
                   "both shortcuts cancel privately without saving or revealing the window")

        lab.probe("PressShortcut", "(s)", "Print")
        click("native-screenshot-capture")
        saved = lab.wait_for(lambda: list(home.glob("**/Screenshots/*.png")), "GNOME capture button saves a PNG")
        image = GdkPixbuf.Pixbuf.new_from_file(str(saved[0]))
        lab.verify(image.get_width() > 0 and image.get_height() > 0, "GNOME screenshot is a valid image")
        lab.wait_for(lambda: not state()["screenshot_ui"], "GNOME screenshot saved and selector closed")
        notices = state()["screenshot_notices"]
        lab.verify(notices and all(note["acknowledged"] and not note["image"] for note in notices),
                   f"GNOME screenshot notification omits the private thumbnail and banner during sharing: {notices}")


try:
    test()
finally:
    lab.cleanup()
