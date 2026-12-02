"""Adwaita application entry point."""
import sys

import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("Adw", "1")

from gi.repository import Adw, Gio, Gtk

from . import APP_ID
from .language import LANGUAGE
from .window import MainWindow


class Application(Adw.Application):
    def __init__(self):
        super().__init__(application_id=APP_ID)

    def do_startup(self):
        Adw.Application.do_startup(self)
        quit_action = Gio.SimpleAction.new("quit", None)
        quit_action.connect("activate", lambda *_: self._quit_windows())
        self.add_action(quit_action)

    def _quit_windows(self):
        for window in list(self.get_windows()):
            window.close()
        self.quit()

    def do_activate(self):
        Gtk.Widget.set_default_direction(Gtk.TextDirection.RTL if LANGUAGE == "ar" else Gtk.TextDirection.LTR)
        window = self.get_active_window() or MainWindow(self)
        window.present()


def main():
    return Application().run(sys.argv)
