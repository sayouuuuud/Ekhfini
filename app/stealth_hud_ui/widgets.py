"""Shared builders for Adwaita preferences controls."""
from pathlib import Path

from gi.repository import Adw, Gio, GLib, Gtk

from .language import tr


def group(page, title, description=None):
    result = Adw.PreferencesGroup(title=GLib.markup_escape_text(title))
    if description:
        result.set_description(description)
    page.add(result)
    return result


def button(label, callback, style=None):
    widget = Gtk.Button(label=label, valign=Gtk.Align.CENTER)
    if style:
        widget.add_css_class(style)
    widget.connect("clicked", lambda _button: callback())
    return widget


def button_row(container, title, label, callback, subtitle=""):
    row = Adw.ActionRow(title=title, subtitle=subtitle, use_markup=False)
    control = button(label, callback)
    row.add_suffix(control)
    row.set_activatable_widget(control)
    container.add(row)
    return row, control


def choices(container, title, values, change):
    row = Adw.ComboRow(title=title, model=Gtk.StringList.new(list(values)))
    row.connect("notify::selected", lambda w, _param: change(w.get_selected()))
    container.add(row)
    return row


def toggle(container, title, change, subtitle=""):
    row = Adw.SwitchRow(title=title, subtitle=subtitle, use_markup=False)
    row.connect("notify::active", lambda w, _param: change(w.get_active()))
    container.add(row)
    return row


def spin(container, title, minimum, maximum, step, change, digits=0):
    adjustment = Gtk.Adjustment(value=minimum, lower=minimum, upper=maximum,
                                step_increment=step, page_increment=step * 10)
    row = Adw.SpinRow(title=title, adjustment=adjustment, digits=digits)
    row.connect("notify::value", lambda w, _param: change(w.get_value()))
    if isinstance(container, Adw.ExpanderRow):
        container.add_row(row)
    else:
        container.add(row)
    return row


def choose_directory(parent, current, callback):
    dialog = Gtk.FileDialog(title=tr("Choose a Folder"))
    if current:
        dialog.set_initial_folder(Gio.File.new_for_path(current))

    def done(widget, result):
        try:
            file = widget.select_folder_finish(result)
        except GLib.Error:
            return
        if file and file.get_path():
            callback(file.get_path())

    dialog.select_folder(parent, None, done)


def choose_file(parent, current, callback, title, patterns):
    dialog = Gtk.FileDialog(title=title)
    if current:
        path = Path(current).expanduser()
        if path.exists():
            folder = path if path.is_dir() else path.parent
            dialog.set_initial_folder(Gio.File.new_for_path(str(folder)))

    supported = Gtk.FileFilter(name=tr("Supported Files"))
    for pattern in patterns:
        supported.add_pattern(pattern)
    all_files = Gtk.FileFilter(name=tr("All Files"))
    all_files.add_pattern("*")
    filters = Gio.ListStore.new(Gtk.FileFilter)
    filters.append(supported)
    filters.append(all_files)
    dialog.set_filters(filters)
    dialog.set_default_filter(supported)

    def done(widget, result):
        try:
            file = widget.open_finish(result)
        except GLib.Error:
            return
        if file and (path := file.get_path()):
            callback(path)

    dialog.open(parent, None, done)
