"""Recording-mix controls shared by all Stealth HUD profiles."""

import json
from pathlib import Path
import sys

from gi.repository import Gio, GLib

from .language import tr
from .widgets import button_row, choices, group


class AudioControls:
    def __init__(self, page, host):
        self.host = host
        self.process = None
        self.state = {}
        audio = group(page, tr("Recording Audio"), tr(
            "Records digital system audio in any profile. Start a new recording after turning it on."))
        self.mode = choices(audio, tr("Audio to Record"),
                            (tr("System Audio"), tr("System Audio + Microphone")), lambda _: None)
        self.row, self.toggle = button_row(audio, tr("Recording Input"), tr("Turn On"), self.change)
        self.default_row, self.default_button = button_row(
            audio, tr("System Input"), tr("Use Recording Input as Default"), self.change_default,
            tr("For apps without a microphone chooser. Start a new recording after changing this."))
        page.connect("map", lambda _page: self.run("status"))
        self.update()

    def change(self):
        if self.state.get("enabled") or self.state.get("cleanup_needed"):
            self.run("disable")
        else:
            self.run("enable-mixed" if self.mode.get_selected() == 1 else "enable")

    def change_default(self):
        self.run("restore" if self.state.get("default") else "default")

    def update(self):
        active = self.state.get("enabled", False)
        default = self.state.get("default", False)
        cleanup = self.state.get("cleanup_needed", False)
        self.toggle.set_label(tr("Turn Off") if active or cleanup else tr("Turn On"))
        self.default_button.set_label(tr("Restore Microphone") if default else tr("Use Recording Input as Default"))
        self.mode.set_sensitive(not active and self.process is None)
        self.toggle.set_sensitive(self.process is None)
        self.default_button.set_sensitive(active and self.process is None)
        if self.process:
            detail = tr("Checking audio…")
        elif self.state.get("error"):
            detail = tr("Recording mix unavailable")
        elif active:
            name = "Stealth-HUD-Mix" if self.state.get("mode") == "mixed" else "Stealth-HUD-System-Audio"
            self.mode.set_selected(int(self.state.get("mode") == "mixed"))
            detail = tr("{name} is the default input" if default else "{name} is available").format(name=name)
        elif cleanup:
            detail = tr("Recording mix needs to be turned off and on again")
        else:
            detail = tr("Recording mix is off")
        self.row.set_subtitle(detail)

    def run(self, operation):
        if self.process:
            return
        script = Path(__file__).with_name("audio_mix.py")
        try:
            self.process = Gio.Subprocess.new([sys.executable, str(script), operation],
                Gio.SubprocessFlags.STDOUT_PIPE | Gio.SubprocessFlags.STDERR_PIPE)
        except GLib.Error as error:
            self.finish({"error": error.message}, operation)
            return
        self.update()

        def completed(process, result):
            try:
                _, output, errors = process.communicate_utf8_finish(result)
                response = json.loads(output) if output else {"error": errors.strip() or "Audio helper failed."}
            except (GLib.Error, ValueError) as error:
                response = {"error": str(error)}
            self.finish(response, operation)

        self.process.communicate_utf8_async(None, None, completed)

    def finish(self, response, operation):
        self.process = None
        self.state = response if "error" not in response else {**self.state, **response}
        self.update()
        if "error" in response and operation != "status":
            self.host.toast(tr(response["error"]))
