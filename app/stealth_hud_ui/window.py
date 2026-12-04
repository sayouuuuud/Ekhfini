"""GNOME application window and binding of its pages to the daemon."""
import json
from pathlib import Path

from .language import tr

from gi.repository import Adw, Gio, GLib, Gtk

from .ai_page import AiPage
from .ai_prompts import REFINE_MODES
from .config_store import ConfigStore, DEFAULTS, ConfigError
from .dbus_client import DaemonClient
from .preview import SharePreview
from .profiles_page import ProfilesPage
from .stealth_page import StealthPage
from .teleprompter_page import TeleprompterPage
from .widgets import button
from .windows_page import WindowsPage


class MainWindow(Adw.ApplicationWindow):
    def __init__(self, application):
        super().__init__(application=application, title="Ekhfini", default_width=920, default_height=640)
        self.store = ConfigStore()
        self.config = DEFAULTS
        self.status = {}
        self.local_error = None
        self.windows_pending = False
        self.windows_dirty = False
        self.closing = False
        self.preview = None
        self.capture_timer = 0
        self.active_capture = False
        self.profile_loading = False

        self.toasts = Adw.ToastOverlay()
        self.split = Adw.NavigationSplitView(min_sidebar_width=210, max_sidebar_width=260)
        self.toasts.set_child(self.split)
        self.set_content(self.toasts)
        responsive = Adw.Breakpoint.new(Adw.BreakpointCondition.parse("max-width: 760sp"))
        responsive.add_setter(self.split, "collapsed", True)
        self.add_breakpoint(responsive)

        self.windows = WindowsPage(self)
        self.teleprompter = TeleprompterPage(self)
        self.profiles = ProfilesPage(self)
        self.stealth = StealthPage(self)
        self.ai = AiPage(self)
        self.pages = [
            (tr("Windows"), "view-conceal-symbolic", self.windows),
            (tr("Teleprompter"), "document-edit-symbolic", self.teleprompter),
            (tr("Profiles & Rules"), "preferences-system-symbolic", self.profiles),
            (tr("Stealth & Capture"), "security-high-symbolic", self.stealth),
            (tr("AI Companion"), "audio-input-microphone-symbolic", self.ai),
        ]
        self._configure_actions()
        self._build_sidebar()
        self._build_content()
        self.bus = DaemonClient(self.on_connection, self.on_signal)
        self.ai.bind_client(self.bus)
        self.refresh_config()
        self._status_ui()
        self.connect("close-request", self._close)

    def _configure_actions(self):
        for name, activate in (("reload", self.reload_config), ("panic", self.panic),
                               ("about", self.about), ("preview", self.open_preview)):
            action = Gio.SimpleAction.new(name, None)
            action.connect("activate", lambda _action, _parameter, callback=activate: callback())
            self.add_action(action)

    def _build_sidebar(self):
        toolbar = Adw.ToolbarView()
        header = Adw.HeaderBar(title_widget=Adw.WindowTitle(title="Ekhfini"))
        menu = Gio.Menu()
        for label, identifier in [(tr("Reload Config"), "reload"), (tr("Panic: Interview Mode"), "panic"),
                                  (tr("Live Share Preview"), "preview"), (tr("About Stealth HUD"), "about")]:
            menu.append(label, f"win.{identifier}")
        menu_button = Gtk.MenuButton(icon_name="open-menu-symbolic", menu_model=menu,
                                     tooltip_text=tr("Main Menu"))
        header.pack_start(menu_button)
        toolbar.add_top_bar(header)
        sidebar = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.navigation = Gtk.ListBox(selection_mode=Gtk.SelectionMode.SINGLE)
        self.navigation.add_css_class("navigation-sidebar")
        for title, icon, _ in self.pages:
            row = Gtk.Box(spacing=12, margin_start=12, margin_end=12, margin_top=9, margin_bottom=9)
            row.append(Gtk.Image.new_from_icon_name(icon))
            row.append(Gtk.Label(label=title, xalign=0))
            self.navigation.append(row)
        scroll = Gtk.ScrolledWindow(vexpand=True, child=self.navigation)
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        sidebar.append(scroll)
        sidebar.append(Gtk.Separator())
        footer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8,
                         margin_start=12, margin_end=12, margin_top=12, margin_bottom=12)
        row = Gtk.Box(spacing=8)
        self.share_icon = Gtk.Image()
        self.share_label = Gtk.Label(label=tr("Disconnected"), xalign=0)
        self.share_label.add_css_class("caption-heading")
        row.append(self.share_icon)
        row.append(self.share_label)
        footer.append(row)
        self.quick_profile = Gtk.DropDown(tooltip_text=tr("Active Profile"))
        self.quick_profile.update_property([Gtk.AccessibleProperty.LABEL], [tr("Active Profile")])
        self.quick_profile.connect("notify::selected", self._quick_select)
        footer.append(self.quick_profile)
        sidebar.append(footer)
        toolbar.set_content(sidebar)
        self.split.set_sidebar(Adw.NavigationPage(title="Ekhfini", child=toolbar))
        self.navigation.connect("row-activated", self._activate_page)

    def _build_content(self):
        toolbar = Adw.ToolbarView()
        heading = Adw.HeaderBar()
        self.preview_button = Gtk.Button(icon_name="screen-shared-symbolic", tooltip_text=tr("Open Live Share Preview"),
                                         action_name="win.preview")
        heading.pack_end(self.preview_button)
        toolbar.add_top_bar(heading)
        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.banner = Adw.Banner()
        self.banner.connect("button-clicked", self._banner_action)
        content.append(self.banner)
        self.stack = Gtk.Stack(vexpand=True, hhomogeneous=False, vhomogeneous=False)
        for index, (title, _, widget) in enumerate(self.pages):
            self.stack.add_titled(widget, str(index), title)
        content.append(self.stack)
        toolbar.set_content(content)
        self.content_page = Adw.NavigationPage(title=tr("Windows"), child=toolbar)
        self.split.set_content(self.content_page)
        self.navigation.select_row(self.navigation.get_row_at_index(0))

    def _activate_page(self, _list, row):
        index = row.get_index()
        self.stack.set_visible_child_name(str(index))
        self.content_page.set_title(self.pages[index][0])
        self.split.set_show_content(True)

    def toast(self, title, folder=None):
        notification = Adw.Toast(title=title)
        notification.set_use_markup(False)
        if folder:
            notification.set_button_label(tr("Open Folder"))
            notification.connect("button-clicked", lambda *_: self.open_folder(folder))
        self.toasts.add_toast(notification)

    def open_folder(self, path):
        launcher = Gtk.FileLauncher(file=Gio.File.new_for_path(str(path)))

        def opened(source, result):
            try:
                source.launch_finish(result)
            except GLib.Error:
                self.toast(tr("The folder could not be opened."))

        launcher.launch(self, None, opened)

    def _status_ui(self):
        connected = self.bus.connected
        sharing = self.status.get("screen_share_active", False)
        self.share_label.set_label(tr("Sharing Active") if sharing and connected else tr("Idle") if connected else tr("Disconnected"))
        self.share_icon.set_from_icon_name("screen-shared-symbolic" if sharing and connected else
                                          "network-offline-symbolic" if not connected else "media-playback-pause-symbolic")
        self.share_icon.remove_css_class("success")
        if sharing and connected:
            self.share_icon.add_css_class("success")
        error = self.local_error or self.status.get("config_error")
        if not connected:
            title, label = tr("The Stealth HUD extension is disconnected."), tr("Open Extensions")
        elif error:
            title, label = tr("Configuration could not be loaded. Check config.json."), tr("Open Config Folder")
        elif self.status.get("mutter_patch_active") is False:
            title, label = tr("This session is using stock Mutter. Stealth controls are unavailable."), tr("Retry")
        else:
            title, label = "", ""
        self.banner.set_title(title)
        self.banner.set_button_label(label)
        self.banner.set_revealed(bool(title))
        self.quick_profile.set_sensitive(connected)
        self.windows.profile.set_sensitive(connected)
        patched = connected and self.status.get("mutter_patch_active", False)
        self.lookup_action("panic").set_enabled(patched)
        self.teleprompter.visible_row.set_sensitive(patched)
        self.teleprompter.return_button.set_sensitive(patched)

    def _banner_action(self, *_):
        label = self.banner.get_button_label()
        if label == tr("Open Extensions"):
            info = Gio.DesktopAppInfo.new("org.gnome.Extensions.desktop")
            try:
                if info and info.launch([], None):
                    return
            except GLib.Error:
                pass
            self.toast(tr("Enable stealth-hud@local in GNOME Extensions."))
        elif label == tr("Open Config Folder"):
            if self.store.directory.exists():
                self.open_folder(self.store.directory)
            else:
                self.toast(tr("The config folder is not available."))
        else:
            self.refresh_status()

    def refresh_config(self):
        try:
            self.config = self.store.load()
            self.local_error = None
        except (OSError, ConfigError) as error:
            self.local_error = str(error)
        self.refresh_profiles()
        self.teleprompter.load(self.config)
        self.profiles.load(self.config)
        self.stealth.load(self.config)
        self._status_ui()

    def refresh_profiles(self):
        self.profile_names = list(self.config["profiles"])
        active = self.status.get("active_profile", self.config["active_profile"])
        self.profile_loading = True
        self.quick_profile.set_model(Gtk.StringList.new(self.profile_names))
        if active in self.profile_names:
            self.quick_profile.set_selected(self.profile_names.index(active))
        self.windows.set_profiles(self.profile_names, active)
        self.profile_loading = False

    def _quick_select(self, widget, _param):
        index = widget.get_selected()
        if not self.profile_loading and index < len(self.profile_names):
            self.select_profile(self.profile_names[index])

    def on_connection(self, connected):
        self.ai.connection_changed(connected)
        self.windows_pending = self.windows_dirty = self.status_pending = False
        self.active_capture = False
        if connected:
            self.bus.call("WakeSession")
            self.teleprompter.flush()
            self.refresh_config()
            self.refresh_status()
            self.refresh_windows()
            self.bus.read_json("GetViewportBudget", self._budget)
        else:
            self.status = {}
            self.windows.populate([])
            self.teleprompter.live_budget({})
            self.ai.daemon_disconnected()
            self._status_ui()

    def on_signal(self, signal, args):
        if signal == "AiActionRequested":
            action = args[0]
            if action.startswith("refine_") and (mode := action.removeprefix("refine_")) in REFINE_MODES:
                self.ai.service.refine_last_answer(mode)
            else:
                self.ai.handle_action(action)
        elif signal == "WindowsChanged":
            self.refresh_windows()
            self.refresh_status()
        elif signal == "ScreenShareStateChanged":
            self.status["screen_share_active"] = bool(args[0])
            self._status_ui()
        elif signal == "ViewportBudgetChanged":
            try:
                self._budget(json.loads(args[0]), None)
            except (ValueError, KeyError, TypeError):
                self._budget({}, None)
        elif signal == "ScreenshotCaptured":
            path = args[0]
            self.toast(tr("Screenshot captured") if path else tr("Copied to clipboard"),
                       Path(path).parent if path else None)
            self.capture_reported = True

    def _budget(self, value, error):
        if not error and isinstance(value, dict):
            self.teleprompter.live_budget(value)
            self.ai.live_budget(value)

    def refresh_status(self):
        if not self.bus.connected or getattr(self, "status_pending", False):
            return
        self.status_pending = True

        def receive(status, error):
            self.status_pending = False
            if not error and isinstance(status, dict):
                active = self.status.get("active_profile")
                self.status = status
                if active != status.get("active_profile"):
                    self.refresh_profiles()
                self._status_ui()

        self.bus.read_json("GetStatus", receive)

    def refresh_windows(self):
        if not self.bus.connected:
            return
        if self.windows_pending:
            self.windows_dirty = True
            return
        self.windows_pending = True

        def receive(items, error):
            self.windows_pending = False
            if not error and isinstance(items, list):
                self.windows.populate(items)
            if self.windows_dirty:
                self.windows_dirty = False
                self.refresh_windows()

        self.bus.read_json("ListWindows", receive)

    def action(self, method, signature="()", args=(), *, after=None, declined=None):
        def receive(ok, error):
            if error or ok is not True:
                self.toast(declined or tr("The extension could not apply this action."))
            if after:
                after(ok is True and not error)

        self.bus.call(method, signature, args, receive)

    def exclude(self, window_id, excluded):
        self.action("SetWindowExcluded", "(ub)", (window_id, excluded),
                    declined=tr("That window’s exclusion could not be changed."),
                    after=lambda _: self.refresh_windows())

    def pin(self, window_id, pinned):
        self.action("SetWindowPinned", "(ub)", (window_id, pinned),
                    declined=tr("That window could not be pinned."),
                    after=lambda _: self.refresh_windows())

    def select_profile(self, name):
        def complete(_ok):
            try:
                self.config = self.store.load()
            except (OSError, ConfigError):
                pass
            self.refresh_profiles()
            self.refresh_status()
            self.refresh_windows()

        self.action("SetProfile", "(s)", (name,), after=complete)

    def panic(self):
        self.action("ActivatePanic", after=lambda _: self.refresh_status(),
                    declined=tr("Panic Mode requires the Phase 4 extension update. The Shell shortcut is also available."))

    def _persist(self, write, after):
        try:
            self.config = write()
        except (OSError, ValueError) as error:
            self.toast(str(error) if isinstance(error, ConfigError) else tr("Could not save the configuration file."))
            return False
        self.local_error = None
        if self.bus.connected:
            self.action("ReloadConfig", after=lambda ok: self._saved(ok, after))
        self.refresh_profiles()
        return True

    def _saved(self, ok, after):
        self.refresh_status()
        if ok and after:
            after()

    def save(self, patch, after=None):
        return self._persist(lambda: self.store.patch(patch), after)

    def commit(self, change, after=None):
        return self._persist(lambda: self.store.update(change), after)

    def reload_config(self):
        self.teleprompter.flush()
        if self.teleprompter.card_dirty:
            prompt = Adw.AlertDialog(heading=tr("Reload Saved Configuration?"),
                                     body=tr("Unsaved note edits will be discarded."))
            prompt.add_response("cancel", tr("Cancel"))
            prompt.add_response("reload", tr("Reload"))
            prompt.set_close_response("cancel")
            prompt.connect("response::reload", lambda *_: self._reload_saved())
            prompt.present(self)
        else:
            self._reload_saved()

    def _reload_saved(self):
        self.teleprompter.card_dirty = False
        self.refresh_config()
        if self.bus.connected:
            self.action("ReloadConfig", after=lambda _: self.refresh_status())

    def save_layout(self, patch):
        return self.save({"teleprompter": patch}, after=lambda: self.send_layout(patch))

    def send_layout(self, patch):
        self.action("SetTeleprompterLayout", "(s)", (json.dumps(patch),))

    def capture(self, mode):
        if self.active_capture or self.capture_timer:
            return
        if mode == "active" and self.bus.connected:
            self.toast(tr("Switch to the target window now. Capture starts in 3 seconds."))
            self.capture_timer = GLib.timeout_add(3000, self._capture_active)
        else:
            self._capture(mode)

    def _capture_active(self):
        self.capture_timer = 0
        self._capture("active")
        return GLib.SOURCE_REMOVE

    def _capture(self, mode):
        self.active_capture = True
        self.capture_reported = False
        config = self.config["screenshot"]

        def finished(path, error):
            self.active_capture = False
            if error:
                self.toast(tr("The extension could not capture the screen."))
            elif not path and not self.capture_reported:
                self.toast(tr("No screenshot was captured."))

        self.bus.call("CaptureSilent", "(sbb)",
                      (mode, config["exclude_stealth_actors"], config["copy_to_clipboard"]),
                      finished, timeout=60000 if mode == "region" else 15000)

    def open_preview(self):
        if self.preview is None:
            preview = SharePreview()
            self.preview = preview
            preview.connect("closed", lambda *_: setattr(self, "preview", None))
            preview.present(self)
            preview.start()

    def about(self):
        dialog = Adw.AboutDialog(application_name="Ekhfini",
                                 application_icon="io.local.StealthHUD", version="4.0",
                                 developer_name="Stealth HUD", comments=tr("Controls for the Stealth HUD GNOME extension."))
        dialog.present(self)

    def _close(self, *_):
        self.closing = True
        self.ai.shutdown()
        self.teleprompter.flush()
        if self.capture_timer:
            GLib.source_remove(self.capture_timer)
            self.capture_timer = 0
        if self.preview:
            self.preview.force_close()
        self.bus.close()
        return False
