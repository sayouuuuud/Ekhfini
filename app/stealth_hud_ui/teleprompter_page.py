"""Teleprompter layout, viewport, and note card controls."""
from copy import deepcopy
from pathlib import Path
import uuid

from .language import tr

from gi.repository import Adw, GLib, Gtk

from .config_store import ConfigError
from .widgets import button, button_row, choices, choose_directory, group, spin, toggle

ALIGNMENTS = ("center", "full", "left", "right")
POSITIONS = ("top", "custom")
POSITION_KEYS = ("position_mode", "x_px", "y_px")
PADDING = ("top", "bottom", "left", "right")


class TeleprompterPage(Adw.PreferencesPage):
    def __init__(self, host):
        super().__init__()
        self.host = host
        self.loading = True
        self.timer = 0
        self.pending = {}
        self.pending_padding = {}
        self.cards = []
        self.index = None
        self.card_dirty = False
        self.restored_notes = []
        self.live_position = None
        self.live_position_mode = "top"
        live = group(self, tr("Live Controls"))
        self.visible_row = toggle(live, tr("Show Camera Teleprompter"), self._visibility)
        self.show_on_login_row = toggle(live, tr("Show on Login"), self._show_on_login)
        self.budget_row = Adw.ActionRow(title=tr("Viewport Budget"), subtitle=tr("Waiting for viewport data"))
        live.add(self.budget_row)
        navigation = Adw.ActionRow(title=tr("Notes and Stream Navigation"))
        for label, action in [(tr("Previous Card"), "prev_card"), (tr("Next Card"), "next_card"),
                              (tr("Return to Notes"), "return_to_notes")]:
            control = button(label, lambda a=action: host.action("NavigateTeleprompter", "(s)", (a,)))
            navigation.add_suffix(control)
        self.return_button = control
        live.add(navigation)

        appearance = group(self, tr("Layout & Appearance"))
        self.position_mode = choices(appearance, tr("Position"),
            (tr("Top (Under Camera)"), tr("Custom (Pinned Anywhere)")), self._position_mode)
        self.x_px = spin(appearance, tr("X Position (px)"), 0, 3840, 1, lambda v: self._edit_coordinate("x_px", v))
        self.y_px = spin(appearance, tr("Y Position (px)"), 0, 2160, 1, lambda v: self._edit_coordinate("y_px", v))
        pin = Adw.ActionRow(title=tr("Pinned Position"),
            subtitle=tr("Drag the top bar of the teleprompter on screen to pin it anywhere"))
        self.save_pin_button = button(tr("Save Pinned Position"), self._save_pinned_position)
        self.reset_top_button = button(tr("Reset to Top"), self._reset_to_top)
        pin.add_suffix(self.save_pin_button)
        pin.add_suffix(self.reset_top_button)
        appearance.add(pin)
        self.alignment = choices(appearance, tr("Alignment"),
            (tr("Center (Under Camera)"), tr("Full Width"), tr("Left"), tr("Right")), self._alignment)
        self.percent_mode = toggle(appearance, tr("Use Percentage Width"), self._width_mode)
        self.width_px = spin(appearance, tr("Width (px)"), 160, 3840, 1,
                             lambda v: self._edit("width_px", int(v), width=True))
        self.width_percent = spin(appearance, tr("Width (%)"), 10, 100, 1,
                                  lambda v: self._edit("width_percent", v, width=True))
        self.height = spin(appearance, tr("Height (px)"), 40, 800, 1, lambda v: self._edit("height_px", int(v)))
        self.font = spin(appearance, tr("Font Size (px)"), 10, 48, 1, lambda v: self._edit("font_size_px", int(v)))
        self.line = spin(appearance, tr("Line Height"), 1.0, 2.5, .05, lambda v: self._edit("line_height", v), 2)
        self.opacity = spin(appearance, tr("Background Opacity"), .1, 1.0, .05, lambda v: self._edit("opacity", v), 2)
        padding = Adw.ExpanderRow(title=tr("Text Padding"))
        appearance.add(padding)
        self.padding = {key: spin(padding, tr(key.title()), 0, 128, 1,
                                  lambda v, k=key: self._set_padding(k, int(v))) for key in PADDING}
        self.highlight = toggle(appearance, tr("Highlight Key Terms & Opening"),
                                lambda value: self._edit("highlight_keywords", value))
        self.click = toggle(appearance, tr("Click-Through Mode"), lambda val: self._edit("click_through", val))
        button_row(appearance, tr("Save Pending Layout Changes"), tr("Save Layout"), self.flush)

        notes = group(self, tr("Notes Folder"))
        self.directory, _ = button_row(notes, tr("Local Notes Folder"), tr("Choose…"), self._choose_notes)
        self.directory.add_suffix(button(tr("Use Default"), lambda: self._notes_folder(None)))
        self.cards_group = group(self, tr("Note Cards"), tr("Use hyphens or asterisks for bullets. Save to apply card edits."))
        self.selector = choices(self.cards_group, tr("Selected Card"), (), self.select_card)
        self.title = Adw.EntryRow(title=tr("Card Title"))
        self.title.connect("changed", self._card_changed)
        self.cards_group.add(self.title)
        self.body = Gtk.TextView(wrap_mode=Gtk.WrapMode.WORD_CHAR)
        self.body.get_buffer().connect("changed", self._card_changed)
        view = Gtk.ScrolledWindow(min_content_height=100, child=self.body)
        view.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.cards_group.add(view)
        controls = Adw.ActionRow(title=tr("Manage Cards"))
        for symbol, callback in [(tr("Add"), self.add_card), (tr("Delete"), self.delete_card),
                                 (tr("Move Up"), lambda: self.move_card(-1)), (tr("Move Down"), lambda: self.move_card(1))]:
            controls.add_suffix(button(symbol, callback))
        self.cards_group.add(controls)
        controls = Adw.ActionRow(title=tr("Apply Cards"))
        controls.add_suffix(button(tr("Save Cards"), self.save_cards, "suggested-action"))
        controls.add_suffix(button(tr("Select on HUD"), self.show_card))
        self.cards_group.add(controls)

    def load(self, config):
        self.loading = True
        settings = config["teleprompter"]
        self.show_on_login_row.set_active(settings.get("show_on_login", False))
        if self.live_position is not None:
            self._show_position(self.live_position_mode, *self.live_position)
        else:
            self._show_position(settings.get("position_mode", "top"),
                                settings.get("x_px") or 0, settings.get("y_px") or 0)
        self.alignment.set_selected(ALIGNMENTS.index(settings["alignment"]))
        self.percent_mode.set_active(settings["width_percent"] is not None)
        for row, value in [(self.width_px, settings["width_px"]), (self.width_percent, settings["width_percent"] or 50),
                           (self.height, settings["height_px"]), (self.font, settings["font_size_px"]),
                           (self.line, settings["line_height"]), (self.opacity, settings["opacity"])]:
            row.set_value(value)
        for key, row in self.padding.items():
            row.set_value(settings["padding_px"][key])
        self.click.set_active(settings["click_through"])
        self.highlight.set_active(settings.get("highlight_keywords", True))
        self.directory.set_subtitle(settings["notes_dir"] or str(self.host.store.directory / "notes"))
        if not self.card_dirty:
            self.restored_notes = deepcopy(config["notes"])
            self.cards = deepcopy(self.restored_notes)
            self._update_cards(self.index if self.index is not None else settings["active_note_index"])
        self._position_sensitivity()
        self.loading = False

    def live_budget(self, data):
        position = data.get("position_px", {})
        mode = data.get("position_mode")
        x, y = (position.get("x"), position.get("y")) if isinstance(position, dict) else (None, None)
        if mode in POSITIONS and all(type(n) is int and 0 <= n <= 8192 for n in (x, y)):
            self.live_position, self.live_position_mode = (x, y), mode
            if not any(key in self.pending for key in POSITION_KEYS):
                self._show_position(mode, x, y)
        else:
            self.live_position, self.live_position_mode = None, "top"
        self._position_sensitivity()
        budget = data.get("budget")
        if not budget:
            self.budget_row.set_subtitle(tr("Viewport capacity is unavailable"))
            self.return_button.remove_css_class("suggested-action")
            return
        # The HUD can be toggled by the compositor shortcut.
        if "visible" in data:
            previous = self.loading
            self.loading = True
            self.visible_row.set_active(data["visible"])
            self.loading = previous
        mode = tr("Stream") if data.get("mode") == "stream" else tr("Notes")
        box = data.get("box_px", {})
        summary = tr("{lines} lines × {chars} chars (~{total} chars) · {mode} mode").format(
            lines=budget["max_visible_lines"], chars=budget["max_chars_per_line"],
            total=budget["recommended_total_chars"], mode=mode)
        size = tr("{width} × {height} px").format(width=box.get("width", 0), height=box.get("height", 0))
        self.budget_row.set_subtitle(summary + "\n" + size)
        if mode == tr("Stream"):
            self.return_button.add_css_class("suggested-action")
        else:
            self.return_button.remove_css_class("suggested-action")

    def _visibility(self, value):
        if self.loading:
            return
        self.flush()
        self.host.action("SetTeleprompterVisible", "(b)", (value,))

    def _show_on_login(self, value):
        if not self.loading:
            self.flush()
            self.host.save({"teleprompter": {"show_on_login": value}})

    def _alignment(self, index):
        self._width_sensitivity()
        if index < len(ALIGNMENTS):
            self._edit("alignment", ALIGNMENTS[index])

    def _show_position(self, mode, x, y):
        previous, self.loading = self.loading, True
        self.position_mode.set_selected(POSITIONS.index(mode))
        self.x_px.set_value(x)
        self.y_px.set_value(y)
        self.loading = previous

    def _position_sensitivity(self):
        custom = self.position_mode.get_selected() == POSITIONS.index("custom")
        live_custom = self.live_position is not None and self.live_position_mode == "custom"
        self.alignment.set_sensitive(not custom)
        self.x_px.set_sensitive(custom)
        self.y_px.set_sensitive(custom)
        self.save_pin_button.set_sensitive(custom and live_custom)
        self.reset_top_button.set_sensitive(custom or live_custom)
        self._width_sensitivity()

    def _position_mode(self, index):
        if self.loading or index >= len(POSITIONS):
            return
        if POSITIONS[index] == "top":
            self._reset_to_top()
        else:
            x, y = self.live_position or (int(self.x_px.get_value()), int(self.y_px.get_value()))
            self.pending.update(position_mode="custom", x_px=x, y_px=y)
            self._position_sensitivity()
            self._schedule()

    def _edit_coordinate(self, key, value):
        if self.loading or self.position_mode.get_selected() != POSITIONS.index("custom"):
            return
        x, y = self.live_position or (int(self.x_px.get_value()), int(self.y_px.get_value()))
        self.pending.setdefault("x_px", x)
        self.pending.setdefault("y_px", y)
        self.pending.update(position_mode="custom")
        self.pending[key] = int(value)
        self._schedule()

    def _save_pinned_position(self):
        if self.live_position is None or self.live_position_mode != "custom":
            return
        x, y = self.live_position
        self.pending.setdefault("x_px", x)
        self.pending.setdefault("y_px", y)
        self.pending.update(position_mode="custom")
        self.flush()

    def _reset_to_top(self):
        self._show_position("top", 0, 0)
        self._position_sensitivity()
        self.pending.update(position_mode="top", x_px=None, y_px=None)
        self.flush()

    def _full_width(self):
        return (self.position_mode.get_selected() == POSITIONS.index("top")
                and self.alignment.get_selected() == ALIGNMENTS.index("full"))

    def _width_sensitivity(self):
        full = self._full_width()
        percent = self.percent_mode.get_active()
        self.percent_mode.set_sensitive(not full)
        self.width_px.set_sensitive(not full and not percent)
        self.width_percent.set_sensitive(not full and percent)

    def _width_mode(self, enabled):
        self._width_sensitivity()
        if not self.loading:
            self.pending.update(width_percent=self.width_percent.get_value() if enabled else None)
            if not enabled:
                self.pending["width_px"] = int(self.width_px.get_value())
            self._schedule()

    def _edit(self, key, value, width=False):
        if not self.loading and (not width or (
                not self._full_width() and
                (key == "width_percent") == self.percent_mode.get_active())):
            self.pending[key] = value
            self._schedule()

    def _set_padding(self, key, value):
        if not self.loading:
            self.pending_padding[key] = value
            self._schedule()

    def _schedule(self):
        if self.timer:
            GLib.source_remove(self.timer)
        self.timer = GLib.timeout_add(180, self._flush_timeout)

    def _flush_timeout(self):
        self.timer = 0
        self.flush()
        return GLib.SOURCE_REMOVE

    def flush(self):
        if self.timer:
            GLib.source_remove(self.timer)
            self.timer = 0
        if not self.pending and not self.pending_padding:
            return
        patch = self.pending
        self.pending = {}
        if self.pending_padding:
            patch["padding_px"], self.pending_padding = self.pending_padding, {}
        self.host.save_layout(patch)

    def _choose_notes(self):
        choose_directory(self.host, str(Path(self.directory.get_subtitle()).expanduser()), self._notes_folder)

    def _notes_folder(self, path):
        self.flush()
        if self.host.save({"teleprompter": {"notes_dir": path}}):
            self.directory.set_subtitle(path or str(self.host.store.directory / "notes"))

    def _update_cards(self, index):
        saved, self.loading = self.loading, True
        names = [str(card.get("title") or tr("Untitled Card")) if isinstance(card, dict) else tr("Unsupported Card")
                 for card in self.cards]
        self.selector.set_model(Gtk.StringList.new(names))
        self.index = min(index, len(self.cards) - 1) if names else None
        if self.index is not None:
            self.selector.set_selected(self.index)
        self._load_card()
        self.loading = saved

    def select_card(self, index):
        if not self.loading and index < len(self.cards):
            self.index = index
            self.loading = True
            self._load_card()
            self.loading = False

    def _load_card(self):
        card = self.cards[self.index] if self.index is not None else None
        editable = isinstance(card, dict)
        for widget in (self.title, self.body):
            widget.set_sensitive(editable)
        self.title.set_text(str(card.get("title", "")) if editable else "")
        self.body.get_buffer().set_text(str(card.get("body", "")) if editable else "")

    def _card_changed(self, *_):
        if self.loading or self.index is None:
            return
        card = self.cards[self.index]
        buffer = self.body.get_buffer()
        card.update(title=self.title.get_text(), body=buffer.get_text(*buffer.get_bounds(), True))
        self.selector.get_model().splice(self.index, 1, [card["title"] or tr("Untitled Card")])
        self.card_dirty = True

    def add_card(self):
        self.cards.append({"id": uuid.uuid4().hex, "title": tr("New Card"), "body": ""})
        self.card_dirty = True
        self._update_cards(len(self.cards) - 1)
        self.title.grab_focus()

    def delete_card(self):
        if self.index is not None:
            del self.cards[self.index]
            self.card_dirty = True
            self._update_cards(self.index)

    def move_card(self, delta):
        if self.index is None or not 0 <= self.index + delta < len(self.cards):
            return
        new = self.index + delta
        self.cards[self.index], self.cards[new] = self.cards[new], self.cards[self.index]
        self.card_dirty = True
        self._update_cards(new)

    def save_cards(self, *, select=False):
        self.flush()
        selected = self.index

        def update(config):
            if config["notes"] != self.restored_notes:
                raise ConfigError(tr("The notes file changed outside this window. Reload Config before editing again."))
            if any(isinstance(c, dict) and (len(str(c.get("title", ""))) > 512 or
                                          len(str(c.get("body", ""))) > 32768) for c in self.cards):
                raise ConfigError(tr("A card can contain up to 512 title characters and 32,768 body characters."))
            config["notes"] = deepcopy(self.cards)
            if select and selected is not None:
                config["teleprompter"]["active_note_index"] = selected

        after = (lambda: self.host.send_layout({"active_note_index": selected})) if select else None
        if self.host.commit(update, after=after):
            self.restored_notes = deepcopy(self.cards)
            self.card_dirty = False

    def show_card(self):
        if self.index is not None:
            self.save_cards(select=True)
