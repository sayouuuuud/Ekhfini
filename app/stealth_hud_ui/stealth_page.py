"""Capture and compositor settings."""
from pathlib import Path

from .language import LANGUAGE, save_language, tr

from gi.repository import Adw, Gdk, Gtk

from .audio_controls import AudioControls
from .shortcuts import add_shortcuts
from .widgets import button, button_row, choices, choose_directory, group, spin, toggle

CURSORS = ("freeze", "hide", "normal")
SWITCHES = {
    "auto_arm_on_screencast": tr("Auto-Arm on Screen Share"),
    "dnd_shield_enabled": tr("Notification Shield"),
    "hide_from_overview_and_alttab": tr("Hide Excluded Windows from Overview & Alt+Tab"),
    "show_topbar_indicator": tr("Show Top Bar Indicator"),
    "show_floating_controls": tr("Show Floating Quick Controls"),
    "start_in_standby": tr("Start Quiet on Login (Standby)"),
    "cloak_topbar_indicator": tr("Cloak Top Bar Indicator from Screen Share"),
}
CAPTURE = {
    "exclude_stealth_actors": tr("Exclude Stealth Elements by Default"),
    "save_to_disk": tr("Save Screenshots to Disk"),
    "copy_to_clipboard": tr("Copy Screenshots to Clipboard"),
}


class StealthPage(Adw.PreferencesPage):
    def __init__(self, host):
        super().__init__()
        self.host = host
        self.loading = True
        appearance = group(self, tr("Appearance & Language"))
        self.language = choices(appearance, tr("App Language"), ("English", "العربية"), self._language_changed)
        self.language.set_selected(int(LANGUAGE == "ar"))
        self.language.set_subtitle(tr("Close and reopen Stealth HUD to apply the language."))
        stealth = group(self, tr("Stealth Behavior"))
        self.cursor = choices(stealth, tr("Cursor Stealth Mode"), (tr("Freeze (Recommended)"), tr("Hide"), tr("Normal")),
                              lambda i: i < len(CURSORS) and self._apply({"cursor_stealth_mode": CURSORS[i]}))
        self.switches = {key: toggle(stealth, label, lambda enabled, k=key: self._behavior(k, enabled))
                         for key, label in SWITCHES.items()}
        border = group(self, tr("Local Security Border"))
        self.border_enabled = toggle(border, tr("Enable Local-Only Border"),
                                     lambda val: self._apply({"local_border": {"enabled": val}}))
        color_row = Adw.ActionRow(title=tr("Border Color"))
        self.color = Gtk.ColorDialogButton(dialog=Gtk.ColorDialog(with_alpha=False), valign=Gtk.Align.CENTER)
        self.color.connect("notify::rgba", self._color_changed)
        color_row.add_suffix(self.color)
        border.add(color_row)
        self.color_row = color_row
        self.border_width = spin(border, tr("Border Width (px)"), 1, 12, 1,
                                 lambda val: self._apply({"local_border": {"width_px": int(val)}}))
        screenshot = group(self, tr("Silent Screenshot"))
        self.screenshot = {key: toggle(screenshot, label, lambda enabled, k=key:
                                      self._apply({"screenshot": {k: enabled}}))
                           for key, label in CAPTURE.items()}
        self.directory, _ = button_row(screenshot, tr("Save Directory"), tr("Choose…"), self.choose_folder)
        for label, mode in [(tr("Capture Full Screen"), "full"), (tr("Capture Region"), "region"),
                            (tr("Capture Active Window"), "active")]:
            _, control = button_row(screenshot, label, tr("Capture"), lambda m=mode: host.capture(m))
            if mode == "full":
                self.full_button = control
        preview = group(self, tr("Test Screen Share"))
        button_row(preview, tr("Live Share Preview"), tr("Open Live Share Preview"), host.open_preview,
                   tr("Inspect the video sent through the system screen sharing portal."))
        self.audio = AudioControls(self, host)
        self.shortcut_settings = add_shortcuts(self, host)

    def _language_changed(self, index):
        if self.loading or index not in (0, 1):
            return
        try:
            save_language(("en", "ar")[index])
        except OSError:
            self.host.toast(tr("Could not save the language preference."))
            return
        self.host.toast(tr("Close and reopen Stealth HUD to apply the language."))

    def load(self, config):
        self.loading = True
        self.cursor.set_selected(CURSORS.index(config["cursor_stealth_mode"]))
        for key, row in self.switches.items():
            row.set_active(config[key])
        self.switches["cloak_topbar_indicator"].set_sensitive(config["show_topbar_indicator"])
        border = config["local_border"]
        self.border_enabled.set_active(border["enabled"])
        rgba = Gdk.RGBA()
        rgba.parse(border["color"])
        self.color.set_rgba(rgba)
        self.color_row.set_subtitle(border["color"].upper())
        self.border_width.set_value(border["width_px"])
        for key, row in self.screenshot.items():
            row.set_active(config["screenshot"][key])
        self.directory.set_subtitle(config["screenshot"]["save_dir"])
        self.loading = False

    def _apply(self, patch):
        if not self.loading:
            self.host.save(patch)

    def _behavior(self, key, enabled):
        if not self.loading and key == "show_topbar_indicator":
            self.switches["cloak_topbar_indicator"].set_sensitive(enabled)
        self._apply({key: enabled})

    def _color_changed(self, widget, _param):
        rgba = widget.get_rgba()
        color = "#" + "".join(f"{round(value * 255):02X}" for value in (rgba.red, rgba.green, rgba.blue))
        self.color_row.set_subtitle(color)
        self._apply({"local_border": {"color": color}})

    def choose_folder(self):
        choose_directory(self.host, str(Path(self.directory.get_subtitle()).expanduser()), self.set_directory)

    def set_directory(self, path):
        if self.host.save({"screenshot": {"save_dir": path}}):
            self.directory.set_subtitle(path)
