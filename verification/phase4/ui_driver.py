"""Drive the actual GTK widgets from inside their own test process."""
import json
import os
from pathlib import Path
import sys
import time
import traceback

from stealth_hud_ui.app import Application
from stealth_hud_ui.window import MainWindow
from gi.repository import GLib

MODE, TARGET = sys.argv[1], int(sys.argv[2])


class Exercise(Application):
    failed = False

    def do_activate(self):
        window = MainWindow(self)
        if MODE == "absent":
            window.set_default_size(680, 560)
        window.present()
        self.steps = self.workflow(window)
        self.resume_at = time.monotonic()
        self.step = None
        GLib.timeout_add(25, self.advance, window)

    def advance(self, window):
        try:
            if self.step is None:
                self.step = next(self.steps)
                self.resume_at = time.monotonic() + 10
            predicate, label = self.step
            if predicate():
                print("PASS", label, flush=True)
                self.step = None
            elif time.monotonic() > self.resume_at:
                raise AssertionError(label)
            return GLib.SOURCE_CONTINUE
        except StopIteration:
            window.close()
        except Exception:
            traceback.print_exc()
            self.failed = True
            window.close()
        return GLib.SOURCE_REMOVE

    def workflow(self, win):
        if MODE == "preview":
            win.open_preview()
            preview = win.preview
            yield lambda: preview.stack.get_visible_child_name() == "picture", "portal pipeline rendered a PipeWire frame"
            assert preview.picture.get_paintable().get_width() == 1024
            assert preview.picture.get_paintable().get_height() == 768
            preview.close()
            yield lambda: (win.preview is None and preview.pipeline is None and
                           preview.fd is None and not preview.timer), "closing preview releases pipeline and descriptor"
            return
        if MODE == "absent":
            yield lambda: win.banner.get_revealed() and "disconnected" in win.banner.get_title(), "disconnected banner"
            assert win.share_label.get_label() == "Disconnected"
            assert not win.windows.profile.get_sensitive()
            yield lambda: win.split.get_collapsed(), "navigation collapses at narrow widths"
            win.open_preview()
            preview = win.preview
            yield lambda: preview.status.get_title() == "Live Preview Unavailable", "unavailable portal shows a status page"
            preview.close()
            return
        if MODE == "stock":
            yield lambda: win.banner.get_revealed() and "stock Mutter" in win.banner.get_title(), "stock Mutter banner"
            assert win.share_label.get_label() == "Idle"
            return
        yield lambda: win.bus.connected and TARGET in win.windows.window_rows, "window page connected and populated"
        assert win.stealth.shortcut_settings is not None
        yield lambda: not win.banner.get_revealed(), "healthy status hides banner"
        yield lambda: Path(os.environ["XDG_RUNTIME_DIR"], "self-cloak-verified").is_file(), "first frame proof collected"
        row = win.windows.window_rows[TARGET]
        row.set_active(True)
        yield lambda: (win.windows.window_rows.get(TARGET) is not row and
                       win.windows.window_rows[TARGET].get_active()), "window switch applies exclusion"
        row = win.windows.window_rows[TARGET]
        row.set_active(False)
        yield lambda: (win.windows.window_rows.get(TARGET) is not row and
                       not win.windows.window_rows[TARGET].get_active()), "window switch restores public state"
        win.windows.profile.set_selected(win.windows.profiles.index("Work"))
        yield lambda: win.status.get("active_profile") == "Work", "active profile row calls SetProfile"

        win._activate_page(win.navigation, win.navigation.get_row_at_index(2))
        dialog = win.profiles.edit_rule()
        dialog.kind.set_selected(2)
        dialog.pattern.set_text("(")
        assert not dialog.save_button.get_sensitive()
        dialog.kind.set_selected(1)
        dialog.pattern.set_text("Phase Four Public")
        assert dialog.save_button.get_sensitive()
        dialog.save_button.emit("clicked")
        yield lambda: any(r["pattern"] == "Phase Four Public" for r in win.store.load()["profiles"]["Interview"]["rules"]), "rule dialog validates and persists a rule"
        win.lookup_action("panic").activate(None)
        yield lambda: (win.status.get("active_profile") == "Interview" and win.status.get("dnd_active") and
                       win.windows.window_rows[TARGET].get_active()), "Panic re-cloaks manual reveals and activates DND"

        win._activate_page(win.navigation, win.navigation.get_row_at_index(1))
        win.teleprompter.add_card()
        win.teleprompter.title.set_text("Phase 4 Card")
        win.teleprompter.body.get_buffer().set_text("- Verify native editing")
        win.teleprompter.show_card()
        yield lambda: win.store.load()["notes"][0]["title"] == "Phase 4 Card", "note card edits persist"
        win.teleprompter.visible_row.set_active(True)
        yield lambda: (win.store.load()["teleprompter"]["visible"] and
                       "Notes mode" in win.teleprompter.budget_row.get_subtitle()), "teleprompter switch and live budget"
        win.teleprompter.height.set_value(174)
        yield lambda: (win.store.load()["teleprompter"]["height_px"] == 174 and
                       "174 px" in win.teleprompter.budget_row.get_subtitle()), "layout edits update persisted height and viewport signal"
        win.bus.call("AppendStreamChunk", "(ssb)", ("phase4-test", "Temporary stream", False))
        yield lambda: "Stream mode" in win.teleprompter.budget_row.get_subtitle(), "live stream mode badge"
        win.teleprompter.return_button.emit("clicked")
        yield lambda: "Notes mode" in win.teleprompter.budget_row.get_subtitle(), "Return to Notes button exits stream"

        win._activate_page(win.navigation, win.navigation.get_row_at_index(3))
        for key in ("exclude_stealth_actors", "save_to_disk", "copy_to_clipboard"):
            win.stealth.screenshot[key].set_active(False)
        yield lambda: all(win.store.load()["screenshot"][key] is False for key in
                          ("exclude_stealth_actors", "save_to_disk", "copy_to_clipboard")), "screenshot switches persist all three settings"
        folder = Path(os.environ["XDG_RUNTIME_DIR"]) / "captures"
        win.stealth.set_directory(str(folder))
        win.stealth.screenshot["exclude_stealth_actors"].set_active(True)
        win.stealth.screenshot["save_to_disk"].set_active(True)
        win.stealth.full_button.emit("clicked")
        yield lambda: win.capture_reported and len(list(folder.glob("*.png"))) == 1, "Capture Silent button saves PNG and receives signal"
        assert win.store.load()["audio"]["future"] == "kept"
        assert win.store.load()["ai"]["provider"] == "future"
        yield lambda: True, "future configuration sections survived UI edits"


app = Exercise()
code = app.run([sys.argv[0]])
raise SystemExit(1 if app.failed else code)
