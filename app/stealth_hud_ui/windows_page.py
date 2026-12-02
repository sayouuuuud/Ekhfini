"""Live window list and profile controls."""
from gi.repository import Adw, Gtk

from .language import tr

from .widgets import button, choices, group


class WindowsPage(Adw.PreferencesPage):
    def __init__(self, host):
        super().__init__()
        self.host = host
        self.profiles = ()
        self.window_rows = {}
        self.items = []
        self.loading = False
        actions = group(self, tr("Session Controls"))
        self.profile = choices(actions, tr("Active Profile"), (), self.select_profile)
        quick = Adw.ActionRow(title=tr("Quick Actions"))
        quick.add_suffix(button(tr("Panic: Interview Mode"), host.panic, "destructive-action"))
        quick.add_suffix(button(tr("Share Preview"), host.open_preview))
        actions.add(quick)

        search_group = group(self, tr("Open Windows"))
        self.search = Gtk.SearchEntry(placeholder_text=tr("Search by title or app ID"))
        self.search.connect("search-changed", lambda *_: self.populate(self.items))
        search_group.add(self.search)
        self.list = group(self, "")
        self.empty = Adw.StatusPage(icon_name="view-conceal-symbolic", title=tr("No Windows to Show"),
                                    description=tr("Open a window or change the search filter."))
        self.list.add(self.empty)

    def select_profile(self, index):
        if not self.loading and index < len(self.profiles):
            self.host.select_profile(self.profiles[index])

    def set_profiles(self, profiles, active):
        self.loading = True
        self.profiles = tuple(profiles)
        self.profile.set_model(Gtk.StringList.new(list(self.profiles)))
        if active in self.profiles:
            self.profile.set_selected(self.profiles.index(active))
        self.loading = False

    def populate(self, windows):
        self.items = windows
        term = self.search.get_text().strip().casefold()
        for row in self.window_rows.values():
            self.list.remove(row)
        self.window_rows.clear()
        for item in windows:
            title = item.get("title") or tr("Untitled Window")
            app = item.get("app_id") or item.get("wm_class") or tr("Unknown Application")
            if term and term not in title.casefold() and term not in app.casefold():
                continue
            locked = item.get("locked", False)
            row = Adw.SwitchRow(title=title, subtitle=app, use_markup=False,
                                active=item.get("is_excluded", False), sensitive=not locked)
            tags = []
            if item.get("is_focused"):
                tags.append(tr("Focused"))
            if item.get("rule_matched") and item.get("rule_id"):
                tags.append(tr("Rule: {name}").format(name=item["rule_id"]))
            if locked:
                tags.append(tr("Locked (Self)"))
            for tag in tags:
                label = Gtk.Label(label=tag, valign=Gtk.Align.CENTER)
                label.add_css_class("caption")
                label.add_css_class("dim-label")
                row.add_suffix(label)
            row.connect("notify::active", lambda widget, _param, wid=item["id"]:
                        self.host.exclude(wid, widget.get_active()))
            if item.get("can_pin"):
                pinned = item.get("is_pinned", False)
                row.add_suffix(button(tr("Unpin") if pinned else tr("Pin Above"),
                                      lambda wid=item["id"], next_pin=not pinned: self.host.pin(wid, next_pin)))
            self.window_rows[item["id"]] = row
            self.list.add(row)
        self.empty.set_visible(not self.window_rows)
