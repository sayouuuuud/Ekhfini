"""Profile administration and rule editor."""
import uuid

from .language import tr

from gi.repository import Adw, GLib, Gtk

from .config_store import BUILTINS, ConfigError, validate_rule
from .widgets import button, choices, group, toggle

TYPES = ("app_id", "title_substring", "title_regex")
LABELS = (tr("App ID"), tr("Title Substring"), tr("Title Regex"))


def confirm(host, heading, body, callback):
    dialog = Adw.AlertDialog(heading=heading, body=body)
    dialog.add_response("cancel", tr("Cancel"))
    dialog.add_response("delete", tr("Delete"))
    dialog.set_response_appearance("delete", Adw.ResponseAppearance.DESTRUCTIVE)
    dialog.set_default_response("cancel")
    dialog.set_close_response("cancel")
    dialog.connect("response::delete", lambda *_: callback())
    dialog.present(host)


class ProfilesPage(Adw.PreferencesPage):
    def __init__(self, host):
        super().__init__()
        self.host = host
        self.loading = False
        self.names = []
        self.current = "Interview"
        self.rows = []
        profiles = group(self, tr("Manage Profiles"))
        self.selector = choices(profiles, tr("Profile to Edit"), (), self.select)
        controls = Adw.ActionRow(title=tr("Profiles"))
        controls.add_suffix(button(tr("New Profile"), self.new_profile))
        self.delete_button = button(tr("Delete Custom Profile"), self.delete_profile)
        controls.add_suffix(self.delete_button)
        profiles.add(controls)
        self.notice = Adw.ActionRow(title=tr("Off Mode"),
            subtitle=tr("User auto-rules are disabled. Stealth HUD itself remains protected."))
        profiles.add(self.notice)
        self.rules = group(self, tr("Auto-Exclusion Rules"))
        self.rules.set_header_suffix(button(tr("Add Rule"), self.edit_rule, "suggested-action"))

    def load(self, config):
        self.data = config["profiles"]
        self.names = list(self.data)
        if self.current not in self.data:
            self.current = config["active_profile"]
        self.loading = True
        self.selector.set_model(Gtk.StringList.new(self.names))
        self.selector.set_selected(self.names.index(self.current))
        self.loading = False
        self.render_rules()

    def select(self, index):
        if not self.loading and index < len(self.names):
            self.current = self.names[index]
            self.render_rules()

    def render_rules(self):
        self.notice.set_visible(self.current == "Off")
        self.delete_button.set_sensitive(self.current not in BUILTINS)
        for row in self.rows:
            self.rules.remove(row)
        self.rows.clear()
        for rule in self.data[self.current]["rules"]:
            kind = self.rule_type(rule)
            detail = LABELS[TYPES.index(kind)]
            if rule.get("ignore_case"):
                detail += " · " + tr("Case Insensitive")
            if rule.get("locked"):
                detail += " · " + tr("Locked")
            row = Adw.ActionRow(title=rule["pattern"], subtitle=detail, use_markup=False)
            if not rule.get("locked"):
                row.add_suffix(button(tr("Edit"), lambda r=rule: self.edit_rule(r)))
                row.add_suffix(button(tr("Delete"), lambda r=rule: self.delete_rule(r)))
            self.rules.add(row)
            self.rows.append(row)
        if not self.rows:
            row = Adw.ActionRow(title=tr("No Rules"), subtitle=tr("Add a rule to match windows automatically."))
            self.rules.add(row)
            self.rows.append(row)

    @staticmethod
    def rule_type(rule):
        if rule["type"] == "title":
            return "title_regex" if rule.get("match") == "regex" else "title_substring"
        return rule["type"]

    def new_profile(self):
        dialog = Adw.AlertDialog(heading=tr("New Profile"), body=tr("Give the profile a unique name."))
        name = Gtk.Entry(placeholder_text=tr("Profile name"), max_length=64, activates_default=True)
        dialog.set_extra_child(name)
        dialog.add_response("cancel", tr("Cancel"))
        dialog.add_response("create", tr("Create"))
        dialog.set_default_response("create")
        dialog.set_close_response("cancel")
        dialog.set_response_appearance("create", Adw.ResponseAppearance.SUGGESTED)
        dialog.set_response_enabled("create", False)
        name.connect("changed", lambda *_: dialog.set_response_enabled(
            "create", bool(name.get_text().strip()) and name.get_text().strip() not in self.data))

        def create(*_):
            title = name.get_text().strip()

            def update(config):
                if title in config["profiles"]:
                    raise ConfigError(tr("A profile with this name already exists."))
                config["profiles"][title] = {"rules": []}

            if self.host.commit(update):
                self.current = title
                self.load(self.host.config)

        dialog.connect("response::create", create)
        dialog.present(self.host)

    def delete_profile(self):
        name = self.current
        if name in BUILTINS:
            return

        def update(config):
            if name not in config["profiles"]:
                raise ConfigError(tr("That profile has already been removed."))
            del config["profiles"][name]
            if config["active_profile"] == name:
                config["active_profile"] = "Interview"

        def delete():
            if self.host.commit(update):
                self.load(self.host.config)
                self.host.refresh_profiles()

        confirm(self.host, tr("Delete Custom Profile?"), name, delete)

    def edit_rule(self, original=None):
        if original and original.get("locked"):
            return
        profile = self.current
        dialog = RuleDialog(self.host, profile, original, self._save_rule)
        dialog.present(self.host)
        return dialog

    def _save_rule(self, profile, original, rule):
        def update(config):
            if profile not in config["profiles"]:
                raise ConfigError(tr("That profile no longer exists."))
            rules = config["profiles"][profile]["rules"]
            if original is None:
                rules.append(rule)
            elif original in rules:
                rules[rules.index(original)] = rule
            else:
                raise ConfigError(tr("That rule changed outside this window. Reload Config to continue."))

        if self.host.commit(update):
            self.load(self.host.config)
            return True
        return False

    def delete_rule(self, rule):
        profile = self.current

        def update(config):
            rules = config["profiles"].get(profile, {}).get("rules", [])
            if rule not in rules:
                raise ConfigError(tr("That rule no longer exists."))
            rules.remove(rule)

        def delete():
            if self.host.commit(update):
                self.load(self.host.config)

        confirm(self.host, tr("Delete Rule?"), rule["pattern"], delete)


class RuleDialog(Adw.Dialog):
    def __init__(self, host, profile, original, save):
        super().__init__(title=tr("Edit Rule") if original else tr("Add Rule"), content_width=520, content_height=460)
        self.original = original
        view = Adw.ToolbarView()
        bar = Adw.HeaderBar()
        view.add_top_bar(bar)
        self.save_button = button(tr("Save Rule"), lambda: self._save(profile, save), "suggested-action")
        bar.pack_end(self.save_button)
        page = Adw.PreferencesPage()
        settings = group(page, tr("Match a Window"))
        self.kind = choices(settings, tr("Rule Type"), LABELS, self._type_changed)
        self.pattern = Adw.EntryRow(title=tr("Pattern"))
        self.pattern.connect("changed", lambda *_: self._validate())
        settings.add(self.pattern)
        self.case = toggle(settings, tr("Case Insensitive"), lambda *_: self._validate())
        self.error = Adw.ActionRow(title=tr("Pattern Validation"))
        self.error.add_css_class("error")
        settings.add(self.error)
        self.window_options = []
        self.pick = choices(settings, tr("Pick from Open Windows…"), (tr("Choose a window"),), self._pick)
        host.bus.read_json("ListWindows", self._load_windows)
        if original:
            self.kind.set_selected(TYPES.index(ProfilesPage.rule_type(original)))
            self.pattern.set_text(original["pattern"])
            self.case.set_active(original.get("ignore_case", False))
        self._type_changed(self.kind.get_selected())
        view.set_content(page)
        self.set_child(view)

    def _load_windows(self, items, error):
        if error or not isinstance(items, list):
            self.pick.set_subtitle(tr("Open windows are unavailable."))
            return
        self.window_options = items
        self.pick.set_model(Gtk.StringList.new([tr("Choose a window")] + [
            f"{item.get('title') or tr('Untitled')} · {item.get('app_id') or item.get('wm_class') or tr('Unknown')}"
            for item in items]))

    def _pick(self, index):
        if not 1 <= index <= len(self.window_options):
            return
        window = self.window_options[index - 1]
        if self.kind.get_selected() == 0:
            self.pattern.set_text(window.get("app_id") or window.get("wm_class") or "")
        else:
            title = window.get("title") or ""
            if self.kind.get_selected() == 2:
                title = GLib.Regex.escape_string(title)
            self.pattern.set_text(title)

    def _type_changed(self, index):
        self.case.set_sensitive(index != 0)
        self._validate()

    def _rule(self):
        base = dict(self.original) if self.original else {"id": uuid.uuid4().hex}
        base.pop("match", None)
        kind = TYPES[self.kind.get_selected()]
        base.update(type=kind, pattern=self.pattern.get_text(),
                    ignore_case=kind != "app_id" and self.case.get_active())
        return validate_rule(base)

    def _validate(self):
        try:
            self._rule()
            error = ""
        except ConfigError as exc:
            error = str(exc)
        self.error.set_subtitle(error)
        self.error.set_visible(bool(error))
        self.save_button.set_sensitive(not error)

    def _save(self, profile, save):
        try:
            rule = self._rule()
        except ConfigError:
            self._validate()
            return
        if save(profile, self.original, rule):
            self.close()
