"""Open a disposable Wayland window for extension tests."""
import sys

import gi
gi.require_version("Gtk", "4.0")
from gi.repository import Gio, GLib, Gtk

identifier, title = sys.argv[1:3]
GLib.set_prgname(identifier)
app = Gtk.Application(application_id=identifier, flags=Gio.ApplicationFlags.NON_UNIQUE)


def activate(application):
    win = Gtk.ApplicationWindow(application=application, title=title, default_width=300,
                                default_height=220)
    if title == "Private Capture Fixture":
        area = Gtk.DrawingArea()

        def fill(_area, cr, _width, _height):
            cr.set_source_rgb(0.92, 0.05, 0.48)
            cr.paint()

        area.set_draw_func(fill)
        win.set_child(area)
    else:
        win.set_child(Gtk.Label(label=title))
    win.present()


app.connect("activate", activate)
app.run(None)
