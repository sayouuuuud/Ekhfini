"""Resolve the extension's GSettings schema and edit its shortcuts."""
import os
from pathlib import Path

from .language import tr

from gi.repository import Adw, Gdk, Gio, GLib, Gtk

from .widgets import button, group

SCHEMA = "org.gnome.shell.extensions.stealth-hud"
CURSOR_FREEZE = "toggle-broadcast-cursor-freeze"
OPTIONAL_KEYS = {CURSOR_FREEZE, "ai-answer-now", "ai-solve-screen", "ai-toggle-style"}
KEYS = {
    "toggle-focused-window": tr("Toggle Focused Window"),
    "panic-interview-mode": tr("Panic: Interview Mode"),
    "toggle-teleprompter": tr("Toggle Teleprompter"),
    CURSOR_FREEZE: tr("Toggle Shared Pointer Freeze"),
    "shrink-teleprompter": tr("Shrink Teleprompter"),
    "expand-teleprompter": tr("Expand Teleprompter"),
    "previous-teleprompter-page": tr("Previous Teleprompter Page"),
    "next-teleprompter-page": tr("Next Teleprompter Page"),
    "capture-region": tr("Capture Region"),
    "capture-full": tr("Capture Full Screen"),
    "ai-answer-now": tr("AI: Answer Now"),
    "ai-solve-screen": tr("AI: Solve Screen"),
    "ai-toggle-style": tr("AI: Switch Answer Style"),
}


def resolve_settings(paths=None, source=None):
    if paths is None:
        relative = Path("gnome-shell/extensions/stealth-hud@local/schemas")
        paths = (os.environ.get("STEALTH_HUD_SCHEMA_DIR"),
                 Path(GLib.get_user_data_dir()) / relative, Path.home() / ".local/share" / relative)
        source = Gio.SettingsSchemaSource.get_default()
    for directory in paths:
        if not directory or not (Path(directory) / "gschemas.compiled").is_file():
            continue
        try:
            local = Gio.SettingsSchemaSource.new_from_directory(str(directory), source, False)
        except GLib.Error:
            continue
        schema = local.lookup(SCHEMA, False)
        if schema and all(schema.has_key(key) for key in KEYS if key not in OPTIONAL_KEYS):
            return Gio.Settings.new_full(schema, None, None)
    schema = source.lookup(SCHEMA, True) if source else None
    return Gio.Settings.new_full(schema, None, None) if schema and all(
        schema.has_key(key) for key in KEYS if key not in OPTIONAL_KEYS) else None


def add_shortcuts(page, host):
    settings = resolve_settings()
    options = group(page, tr("Keyboard Shortcuts"))
    if settings is None:
        options.set_description(tr("Enable the Stealth HUD extension with its compiled GSettings schema to edit shortcuts."))
        return None
    keys = [key for key in KEYS if settings.props.settings_schema.has_key(key)]

    def reset():
        for key in keys:
            if settings.is_writable(key):
                settings.reset(key)

    options.set_header_suffix(button(tr("Reset to Defaults"), reset))
    for key in keys:
        row = Adw.ActionRow(title=KEYS[key])
        control = button(tr("Rebind…"), lambda k=key: capture_key(host, settings, k))
        control.set_sensitive(settings.is_writable(key))
        row.add_suffix(control)
        options.add(row)

        def refresh(*_, binding=key, target=row):
            names = []
            shortcuts = settings.get_strv(binding)
            if (binding == "ai-solve-screen" and
                    shortcuts == settings.get_default_value(binding).unpack()):
                target.set_subtitle("Ctrl + Super + Alt")
                return
            for shortcut in shortcuts:
                valid, keyval, mods = Gtk.accelerator_parse(shortcut)
                names.append(Gtk.accelerator_get_label(keyval, mods) if valid else shortcut)
            target.set_subtitle(", ".join(names) or tr("Disabled"))

        settings.connect(f"changed::{key}", refresh)
        refresh()
    return settings


def capture_key(host, settings, key):
    dialog = Adw.Dialog(title=tr("Set Shortcut"), content_width=430, content_height=240)
    view = Adw.ToolbarView()
    view.add_top_bar(Adw.HeaderBar())
    status = Adw.StatusPage(icon_name="input-keyboard-symbolic", title=KEYS[key],
                            description=tr("Press a key combination. Escape cancels and Backspace clears it."))
    view.set_content(status)
    dialog.set_child(view)
    keyboard = Gtk.EventControllerKey()
    keyboard.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)

    def pressed(_controller, keyval, _keycode, state):
        mods = state & Gtk.accelerator_get_default_mod_mask()
        keyval = Gdk.keyval_to_lower(keyval)
        if keyval == Gdk.KEY_Escape and not mods:
            dialog.close()
        elif keyval == Gdk.KEY_BackSpace and not mods:
            settings.set_strv(key, [])
            dialog.close()
        elif Gtk.accelerator_valid(keyval, mods):
            accelerator = Gtk.accelerator_name(keyval, mods)
            for other in KEYS:
                if other != key and settings.props.settings_schema.has_key(other) and accelerator in settings.get_strv(other):
                    status.set_description(tr("Already assigned to {name}. Choose another shortcut.").format(name=KEYS[other]))
                    return True
            if settings.set_strv(key, [accelerator]):
                dialog.close()
        return True

    keyboard.connect("key-pressed", pressed)
    view.add_controller(keyboard)
    dialog.present(host)
