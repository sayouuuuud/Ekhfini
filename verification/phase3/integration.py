"""Exercise Phase 3 through GNOME Shell, private D-Bus and virtual input."""
from collections import Counter
import json
import os
from pathlib import Path
import sys

from gi.repository import Gio, GLib
import gi
gi.require_version("GdkPixbuf", "2.0")
from gi.repository import GdkPixbuf

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "phase2"))
import integration as lab
from stream import monitor

LAB_PATH = "/org/stealthhud/LabProbe"
DAEMON_PATH = "/org/stealthhud/Daemon"


def budget():
    return json.loads(lab.api("GetViewportBudget"))


def state():
    return lab.probe("ReadPhase3")


def pointer(x, y, action="move"):
    lab.probe("Pointer", "(iis)", x, y, action)


def capture(mode, clean=True, clipboard=False):
    return lab.api("CaptureSilent", "(sbb)", mode, clean, clipboard)


def begin_region():
    result = {}

    def complete(connection, response, _data):
        try:
            result["value"] = connection.call_finish(response).unpack()[0]
        except GLib.Error as error:
            result["error"] = error.message

    lab.bus.call(lab.DAEMON, DAEMON_PATH, lab.DAEMON, "CaptureSilent",
                 GLib.Variant("(sbb)", ("region", True, False)), None,
                 Gio.DBusCallFlags.NO_AUTO_START, 10000, None, complete, None)
    return result


def image(path):
    return GdkPixbuf.Pixbuf.new_from_file(path)


def pixel(pixbuf, x, y):
    offset = y * pixbuf.get_rowstride() + x * pixbuf.get_n_channels()
    return tuple(pixbuf.get_pixels()[offset:offset + 3])


def run():
    lab.wait_for(lab.alive, "Stealth HUD daemon")
    lab.wait_for(state, "Phase 3 probe")
    if lab.MODE == "stock":
        lab.verify(not lab.api("SetTeleprompterVisible", "(b)", True) and budget() == {} and
                   capture("full") == "", "stock Mutter safely declines Phase 3 features")
        return

    signals = {"bounds": [], "captures": []}

    def changed(_connection, _sender, _path, _interface, name, parameters, _data):
        if name == "ViewportBudgetChanged":
            signals["bounds"].append(json.loads(parameters.unpack()[0]))
        elif name == "ScreenshotCaptured":
            signals["captures"].append(parameters.unpack()[0])

    lab.bus.signal_subscribe(lab.DAEMON, lab.DAEMON, None, DAEMON_PATH, None,
                             Gio.DBusSignalFlags.NONE, changed, None)
    target = lab.open_window("io.lab.Notes", "Phase 3 Focus Target")
    lab.probe("SetOverview", "(b)", False)
    lab.wait_for(lambda: not lab.labsnapshot()["overview_visible"] and lab.labsnapshot(target["id"])["mapped"],
                 "display test window")
    lab.probe("ActivateWindow", "(u)", target["id"])
    lab.wait_for(lambda: state()["focus"] == target["id"], "focus target")

    directory = Path(os.environ["XDG_CONFIG_HOME"]) / "stealth-hud"
    notes = directory / "notes"
    notes.mkdir(parents=True)
    (notes / "Local.md").write_text("- ملف محلي 🎬\n", encoding="utf-8")
    output = Path(os.environ["XDG_RUNTIME_DIR"]) / "test-captures"
    lab.write_config({"notes": [{"title": "First note", "body": "- User notes"}],
                      "teleprompter": {"opacity": 1},
                      "screenshot": {"save_dir": str(output), "copy_to_clipboard": False}})
    lab.verify(lab.api("ReloadConfig"), "Phase 3 configuration reload")
    lab.verify(not state()["hud"]["excluded"], "hidden HUD releases its actor exclusion")
    lab.probe("PressShortcut", "(s)", "t")
    lab.wait_for(lambda: state()["hud"]["visible"], "Super+Shift+T")
    hud = state()["hud"]
    lab.verify(hud["y"] == 0 and hud["x"] == 172 and hud["excluded"] and not hud["reactive"] and
               state()["focus"] == target["id"], "camera-aligned click-through HUD preserves focus")
    lab.probe("PressShortcut", "(s)", "Right")
    lab.wait_for(lambda: "Local" in state()["hud"]["lines"], "next note hotkey")
    lab.verify("• ملف محلي 🎬" in state()["hud"]["lines"] and state()["focus"] == target["id"],
               "hotkey pages to UTF-8 Markdown from notes directory without changing focus")
    lab.probe("PressShortcut", "(s)", "Left")
    lab.wait_for(lambda: "First note" in state()["hud"]["lines"], "previous note hotkey")
    original = budget()
    lab.verify(lab.api("SetTeleprompterLayout", "(s)", json.dumps({"width_percent": 50, "font_size_px": 24,
                    "padding_px": {"left": 48}})), "D-Bus updates layout")
    revised = budget()
    lab.verify(revised["box_px"]["width"] == 512 and revised["font_size_px"] == 24 and
               revised["budget"]["max_chars_per_line"] < original["budget"]["max_chars_per_line"],
               "width, padding and font recalculate Pango budget")
    lab.verify(not lab.api("SetTeleprompterLayout", "(s)", '{"font_size_px":-1}') and budget() == revised,
               "invalid layout is rejected without changing current state")
    lab.wait_for(lambda: revised in signals["bounds"], "ViewportBudgetChanged payload")
    lab.probe("PressShortcut", "(s)", "Down")
    lab.wait_for(lambda: budget()["box_px"]["height"] == 144, "expand height hotkey")
    lab.probe("PressShortcut", "(s)", "Up")
    lab.wait_for(lambda: budget()["box_px"]["height"] == 120, "shrink height hotkey")

    pointer(512, 116)
    try:
        lab.wait_for(lambda: (s := state())["pointer"] == [512, 116] and
                     s["pick"] == "stealth-hud-resize-handle", "resize handle allocation and pointer")
    except AssertionError:
        print("Resize diagnostics", state())
        raise
    pointer(512, 116, "down")
    lab.wait_for(lambda: state()["freeze"], "drag freezes remote cursor")
    lab.wait_for(lambda: len(signals["bounds"]) > 0, "budget subscription ready")
    signals["bounds"].clear()
    motions = 0
    for distance in (12, 28, 52):
        lab.probe("ResizeBurst", "(iii)", 512, 116, distance)
        motions += distance
        expected_height = 120 + distance
        lab.wait_for(lambda: budget()["box_px"]["height"] == expected_height, "HUD resizes live")
    final_budget = budget()
    pointer(512, 168, "up")
    lab.wait_for(lambda: not state()["freeze"], "resize releases remote cursor")
    lab.wait_for(lambda: signals["bounds"] and signals["bounds"][-1] == final_budget,
                 "exact final budget delivered on release")
    lab.verify(len(signals["bounds"]) < 3 and state()["hud"]["height"] == 172,
               f"resize publishes {len(signals['bounds'])} budget signals for {motions} motion events")
    lab.verify(state()["focus"] == target["id"], "resize preserves client focus")

    lab.verify(lab.api("SetTeleprompterContent", "(sss)", "Incoming", "Prelude\n", "stream"),
               "D-Bus sets streaming content")
    lab.verify(lab.api("AppendStreamChunk", "(ssb)", "test", "Middle\n" * 20, False) and
               lab.api("AppendStreamChunk", "(ssb)", "test", "آخر 🎬", True),
               "D-Bus accepts multiple stream chunks")
    lab.verify("آخر 🎬" in state()["hud"]["lines"] and budget()["mode"] == "stream" and
               not lab.api("AppendStreamChunk", "(ssb)", "test", "Extra", False),
               "stream follows overflow and rejects text after final chunk")
    lab.api("NavigateTeleprompter", "(s)", "prev_card")
    lab.verify("آخر 🎬" not in state()["hud"]["lines"], "stream can page backward")

    lab.verify(lab.api("SetTeleprompterLayout", "(s)", '{"active_note_index":0}') and
               budget()["mode"] == "notes" and "First note" in state()["hud"]["lines"],
               "explicit card selection replaces streamed content immediately")
    lab.wait_for(lambda: signals["bounds"][-1]["mode"] == "notes", "notes mode signal after card selection")
    assert lab.api("AppendStreamChunk", "(ssb)", "return-test", "Temporary stream", False)
    lab.verify(lab.api("NavigateTeleprompter", "(s)", "return_to_notes") and
               budget()["mode"] == "notes" and "First note" in state()["hud"]["lines"],
               "return_to_notes exits streaming and displays the selected card")
    lab.wait_for(lambda: signals["bounds"][-1]["mode"] == "notes", "notes mode signal after navigation")
    assert lab.api("AppendStreamChunk", "(ssb)", "reload-test", "Preserved stream", False)
    lab.verify(lab.api("ReloadConfig") and budget()["mode"] == "stream",
               "ReloadConfig preserves an active stream")
    assert lab.api("SetTeleprompterContent", "(sss)", "Temporary note", "Override", "notes")
    lab.verify(lab.api("ReloadConfig") and "First note" in state()["hud"]["lines"],
               "ReloadConfig clears a notes override")
    assert lab.api("SetTeleprompterVisible", "(b)", True)
    lab.verify(lab.api("SetTeleprompterLayout", "(s)", '{"active_note_index":1}') and
               "Local" in state()["hud"]["lines"], "select a local notes file")
    alternate = directory / "alternates"
    alternate.mkdir()
    (alternate / "Alternate.txt").write_text("New directory", encoding="utf-8")
    lab.verify(lab.api("SetTeleprompterLayout", "(s)", json.dumps({"notes_dir": str(alternate)})) and
               "Alternate" in state()["hud"]["lines"], "live notes directory change reloads the selected card")
    before = state()
    unclean = capture("full", False)
    clean = capture("full", True, True)
    full = image(clean)
    lab.verify((full.get_width(), full.get_height()) == (1024, 768) and
               pixel(image(unclean), 500, 100) != pixel(full, 500, 100) and state()["hud"]["visible"],
               "full primary PNG omits local HUD only when requested and restores it")
    copied = lab.call(lab.PROBE, LAB_PATH, lab.PROBE, "ReadClipboard")[0]
    lab.verify(copied == Path(clean).stat().st_size and Path(clean).stat().st_mode & 0o077 == 0,
               "clipboard contains PNG and saved file is private")
    lab.probe("ActivateWindow", "(u)", target["id"])
    lab.wait_for(lambda: state()["focus"] == target["id"] and
                 lab.labsnapshot(target["id"])["mapped"], "active window target mapped")
    active = capture("active")
    if not active:
        print("Active capture diagnostics", state(), lab.labsnapshot(target["id"]))
    window = image(active)
    lab.verify(window.get_width() < 1024 and window.get_height() < 768, "active mode captures one window")
    lab.api("SetWindowExcluded", "(ub)", target["id"], True)
    lab.verify(capture("active") == "", "active mode declines excluded windows")
    lab.api("SetWindowExcluded", "(ub)", target["id"], False)
    lab.probe("PressShortcut", "(s)", "a")
    lab.wait_for(lambda: len(signals["captures"]) == 4, "full capture hotkey and ScreenshotCaptured signals")
    lab.verify(signals["captures"][:3] == [unclean, clean, active], "D-Bus reports saved screenshot paths in order")

    added = Counter(state()["notifications"]) - Counter(before["notifications"])
    lab.verify(not added and not state()["screenshot_ui"],
               f"full and active capture leave the screenshot UI closed; new notifications {dict(added)}")
    lab.probe("InstallFixture")
    with monitor(lab) as stream:
        lab.wait_for(lambda: lab.status()["screen_share_active"], "active PipeWire share")
        pointer(110, 190)
        lab.wait_for(lambda: state()["pointer"] == [110, 190], "place cursor before share drag")
        lab.api("SetTeleprompterVisible", "(b)", False)
        baseline = stream.frame(lab, lambda row: row[:2] == (110, 190))
        lab.api("SetTeleprompterVisible", "(b)", True)
        shown = stream.frame(lab, lambda row: row[:2] == (110, 190))
        lab.verify(baseline[2:] == shown[2:], f"HUD leaves PipeWire video unchanged {baseline} -> {shown}")

        notices = state()["notifications"]
        result = begin_region()
        lab.wait_for(lambda: state()["selection"] == {"excluded": True, "outline": True} and state()["freeze"],
                     "region selector is cloaked and freezes cursor")
        pointer(130, 210, "down")
        pointer(320, 380)
        lab.wait_for(lambda: state()["selection"]["outline"] and state()["pointer"] == [320, 380],
                     "region outline is visible locally and pointer has moved")
        during = stream.frame(lab)
        lab.verify(during == shown and state()["pointer"] == [320, 380],
                   f"PipeWire selector crop, HUD crop and cursor metadata remain unchanged {during}")
        lab.verify(capture("full") == "", "second capture is declined during region selection")
        pointer(320, 380, "up")
        lab.wait_for(lambda: "value" in result or "error" in result, "region D-Bus reply")
        region = image(result["value"])
        lab.verify((region.get_width(), region.get_height()) == (190, 170) and
                   state()["focus"] == target["id"] and not state()["freeze"] and not state()["selection"],
                   "region PNG has drag dimensions and restores focus and cursor")
        lab.verify(not state()["screenshot_ui"] and not (Counter(state()["notifications"]) - Counter(notices)),
                   "region capture leaves GNOME screenshot UI and notifications untouched")
        resumed = stream.frame(lab, lambda row: row[:2] == (320, 380))
        lab.verify(resumed[2:] == shown[2:], f"PipeWire cursor resumes after selector closes {resumed}")
    cancelled = begin_region()
    lab.wait_for(lambda: state()["selection"], "silent region selection")
    lab.probe("PressShortcut", "(s)", "Escape")
    lab.wait_for(lambda: not state()["selection"] and not state()["freeze"], "Escape cancels region")
    lab.wait_for(lambda: "value" in cancelled, "silent capture cancellation reply")
    count = len(list(output.glob("*.png")))
    lab.verify(count == 5 and not state()["screenshot_ui"],
               f"region cancellation saves no PNG ({count} files for five captures)")
    clipboard_dir = output / "clipboard-only"
    lab.write_config({"screenshot": {"save_dir": str(clipboard_dir), "save_to_disk": False}})
    lab.verify(lab.api("ReloadConfig"), "clipboard-only configuration accepted")
    # Replace the earlier clipboard image with plain text before this assertion.
    lab.probe("ClearImageClipboard")
    assert lab.call(lab.PROBE, LAB_PATH, lab.PROBE, "ReadClipboard")[0] == 0
    assert capture("full", True, True) == ""
    lab.wait_for(lambda: len(signals["captures"]) == 6, "clipboard-only success signal")
    lab.verify(signals["captures"][-1] == "" and not clipboard_dir.exists() and
               lab.call(lab.PROBE, LAB_PATH, lab.PROBE, "ReadClipboard")[0] > 0,
               "clipboard-only delivers a new PNG and success signal without creating a directory")
    lab.verify(capture("region", True, False) == "" and not state()["selection"],
               "no output requested declines region before grabbing input")
    lab.write_config({"screenshot": {"save_dir": str(output)}})
    assert lab.api("ReloadConfig")
    lockdown = Gio.Settings.new("org.gnome.desktop.lockdown")
    lockdown.set_boolean("disable-save-to-disk", True)
    Gio.Settings.sync()
    lab.verify(capture("full", True, False) == "" and len(list(output.glob("*.png"))) == count,
               "GNOME disk lockdown prevents file output")
    lockdown.reset("disable-save-to-disk")
    Gio.Settings.sync()
    verify_full_stealth(output / "stealth-scope", target["id"], signals)
    lab.write_config({"screenshot": {"save_dir": str(output)}})
    assert lab.api("ReloadConfig")
    interrupted = begin_region()
    lab.wait_for(lambda: state()["selection"] and state()["freeze"], "region pending before disable")
    lab.shell.set_strv("enabled-extensions", [uuid for uuid in lab.shell.get_strv("enabled-extensions")
                                             if uuid != lab.EXTENSION])
    Gio.Settings.sync()
    lab.wait_for(lambda: not lab.alive() and not state()["selection"] and not state()["hud"] and
                 not state()["freeze"] and "value" in interrupted, "disable releases pending capture")
    lab.verify(interrupted["value"] == "" and len(list(output.glob("*.png"))) == count,
               "extension disable closes the selector and releases a waiting D-Bus caller")



def verify_full_stealth(folder, ordinary_id, signals):
    lab.write_config({"screenshot": {"save_dir": str(folder), "copy_to_clipboard": False},
                      "teleprompter": {"visible": True, "opacity": 1},
                      "profiles": {"Interview": {"rules": [
                          {"id": "private-fixture", "type": "app_id", "pattern": "io.lab.Private"}
                      ]}}})
    assert lab.api("ReloadConfig")
    lab.probe("MoveFixture", "(uii)", ordinary_id, 20, 400)
    with monitor(lab) as stream:
        baseline = image(capture("full"))
        baseline_frame = stream.frame(lab)
        stream.frames.clear()
        private = lab.open_window("io.lab.Private", "Private Capture Fixture")
        wid = private["id"]
        lab.wait_for(lambda: lab.labsnapshot(wid)["mapped"], "private fixture mapped")
        lab.probe("MoveFixture", "(uii)", wid, 420, 300)
        assert private["is_excluded"]
        get_geometry = lambda: lab.probe("CaptureGeometry", "(u)", wid)
        geom = lab.wait_for(lambda: (g if (g := get_geometry())["border"] and g["window"][:2] == [420, 300] else None),
            "private fixture positioned and bordered")
        if lab.MODE == "compat":
            lab.wait_for(lambda: get_geometry()["shadow"] and lab.labsnapshot(wid)["shadow_cloaked"],
                         "real RWC shadow visible and excluded")
        lab.probe("ActivateWindow", "(u)", wid)
        lab.wait_for(lambda: state()["focus"] == wid, "excluded fixture focused")
        geom = get_geometry()
        assert geom["excluded"] and geom["indicator_excluded"]
        count = len(signals["captures"])
        lab.probe("PressShortcut", "(s)", "a")
        lab.wait_for(lambda: len(signals["captures"]) > count, "default screenshot hotkey")
        filtered = image(signals["captures"][-1])
        raw = image(capture("full", False))

        x, y, w, h = geom["window"]
        interior = (x + w // 2, y + h // 2)
        body = pixel(raw, *interior)
        lab.verify(body[0] > 215 and body[1] < 30 and 90 < body[2] < 145 and
                   pixel(filtered, *interior) == pixel(baseline, *interior),
                   "default capture removes the solid private window; opt-out shows it")
        edge = [(x, row) for row in range(y + 15, y + h - 15)]
        green = [(u, v) for u, v in edge if pixel(raw, u, v) == (46, 194, 126)]
        lab.verify(green and all(pixel(filtered, u, v) == pixel(baseline, u, v) for u, v in green),
                   "default capture removes the local security border")
        lab.verify(pixel(raw, 500, 95) != pixel(filtered, 500, 95) and
                   pixel(filtered, 500, 95) == pixel(baseline, 500, 95),
                   "default capture removes the HUD; opt-out shows it")
        ix, iy, iw, ih = geom["indicator"]
        icon_pixels = [(u, v) for u in range(ix, ix + iw) for v in range(iy, iy + ih)
                       if pixel(raw, u, v) != pixel(baseline, u, v)]
        lab.verify(icon_pixels and all(pixel(filtered, u, v) == pixel(baseline, u, v) for u, v in icon_pixels),
                   "default capture removes the cloaked panel indicator")
        if lab.MODE == "compat":
            halo = [(u, v) for u in range(x + 25, x + w - 25) for v in range(y + h + 2, y + h + 24)
                    if pixel(raw, u, v) != pixel(baseline, u, v)]
            lab.verify(halo and all(pixel(filtered, u, v) == pixel(baseline, u, v) for u, v in halo),
                       "default capture removes the detached RWC shadow")
        lab.verify(state()["focus"] == wid and get_geometry() == geom and capture("active") == "",
                   "capture leaves the focus, stacking, flags and exclusions intact")
        stream.frame(lab)
        lab.verify(all(frame[4] == baseline_frame[4] for frame in stream.frames),
                   "live PipeWire frames retain the same window and shadow crop through capture")


if __name__ == "__main__":
    try:
        run()
    finally:
        lab.cleanup()
