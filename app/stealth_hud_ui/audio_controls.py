"""Recording-mix controls shared by all Stealth HUD profiles."""

import json
from pathlib import Path
import sys

from gi.repository import Adw, Gio, GLib, Gtk

from .language import tr
from .widgets import button_row, choices, group


class AudioControls:
    def __init__(self, page, host):
        self.host = host
        self.process = None
        self.state = {}
        self._pending_disable = False
        audio = group(page, tr("Recording Audio"), tr(
            "Records digital system audio in any profile. Start a new recording after turning it on."))
        self.mode = choices(audio, tr("Audio to Record"),
                            (tr("System Audio"), tr("System Audio + Microphone")), lambda _: None)
        self.row, self.toggle = button_row(audio, tr("Recording Input"), tr("Turn On"), self.change)
        self.default_row, self.default_button = button_row(
            audio, tr("System Input"), tr("Use Recording Input as Default"), self.change_default,
            tr("For apps without a microphone chooser. Start a new recording after changing this."))
        self.notice = Adw.ActionRow(title=tr("Audio Status Notice"), use_markup=False)
        icon = Gtk.Image.new_from_icon_name("dialog-warning-symbolic")
        icon.add_css_class("warning")
        self.notice.add_prefix(icon)
        self.notice.set_visible(False)
        audio.add(self.notice)
        page.connect("map", lambda _page: self.run("status"))
        self.update()

    def change(self):
        if self.state.get("enabled") or self.state.get("cleanup_needed"):
            recorders = self.state.get("active_recorders") or []
            if recorders:
                self._confirm_turn_off(recorders)
            else:
                self._pending_disable = True
                self.run("status")
        else:
            self.run("enable-mixed" if self.mode.get_selected() == 1 else "enable")

    def _confirm_turn_off(self, recorders):
        apps = ", ".join(recorders)
        dialog = Adw.AlertDialog(
            heading=tr("Stop Recording Input?"),
            body=tr("The following app is currently recording from this input: {apps}. "
                    "Turning it off may interrupt the recording.").format(apps=apps),
        )
        dialog.add_response("cancel", tr("Cancel"))
        dialog.add_response("disable", tr("Turn Off"))
        dialog.set_response_appearance("disable", Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.set_default_response("cancel")
        dialog.set_close_response("cancel")
        dialog.connect("response::disable", lambda *_: self.run("disable"))
        dialog.present(self.host)

    def change_default(self):
        self.run("restore" if self.state.get("default") else "default")

    def _warnings(self, active, cleanup):
        if self.process or self.state.get("error") or not (active or cleanup):
            return []
        warnings = []
        if self.state.get("legacy"):
            warnings.append(tr("An older recording mix is active. Turn it off and on when no recording is running to upgrade."))
        if self.state.get("sink_mismatch"):
            warnings.append(tr("Your playback device changed. Turn the recording input off and on to follow the new output."))
        mic_pct = self.state.get("mic_volume_pct")
        if active and self.state.get("mode") == "mixed" and mic_pct is not None and mic_pct < 50:
            warnings.append(tr("Your physical microphone is at {pct}% in Sound Settings, so speech may sound quieter than system audio.").format(pct=mic_pct))
        return warnings

    def update(self):
        active = self.state.get("enabled", False)
        default = self.state.get("default", False)
        cleanup = self.state.get("cleanup_needed", False)
        recorders = self.state.get("active_recorders") or []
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
            name = tr("System Audio + Microphone") if self.state.get("mode") == "mixed" else tr("System Audio")
            self.mode.set_selected(int(self.state.get("mode") == "mixed"))
            detail = tr("{name} is the default input" if default else "{name} is available").format(name=name)
            if recorders:
                detail += "\n" + tr("Recording in use by: {apps}").format(apps=", ".join(recorders))
        elif cleanup:
            detail = tr("Recording mix needs to be turned off and on again")
        else:
            detail = tr("Recording mix is off")
        self.row.set_subtitle(detail)
        warnings = self._warnings(active, cleanup)
        self.notice.set_subtitle("\n".join(warnings))
        self.notice.set_visible(bool(warnings))

    def run(self, operation):
        if self.process:
            return
        script = Path(__file__).with_name("audio_mix.py")
        try:
            self.process = Gio.Subprocess.new([sys.executable, str(script), operation],
                Gio.SubprocessFlags.STDOUT_PIPE | Gio.SubprocessFlags.STDERR_PIPE)
        except GLib.Error as error:
            self._pending_disable = False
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
        pending_disable = self._pending_disable
        self._pending_disable = False
        self.state = response if "error" not in response else {**self.state, **response}
        self.update()
        if "error" in response and operation != "status":
            self.host.toast(tr(response["error"]))
            return
        if pending_disable and operation == "status" and "error" not in response:
            recorders = response.get("active_recorders") or []
            if recorders:
                self._confirm_turn_off(recorders)
            elif response.get("enabled") or response.get("cleanup_needed"):
                self.run("disable")
