"""Adwaita application entry point."""
import sys

import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("Adw", "1")

from gi.repository import Adw, Gtk

from . import APP_ID
from .language import LANGUAGE
from .window import MainWindow


class Application(Adw.Application):
    def __init__(self):
        super().__init__(application_id=APP_ID)

    def do_activate(self):
        Gtk.Widget.set_default_direction(Gtk.TextDirection.RTL if LANGUAGE == "ar" else Gtk.TextDirection.LTR)
        window = self.get_active_window() or MainWindow(self)
        window.present()


def main():
    return Application().run(sys.argv)
