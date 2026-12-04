"""Phase 4 verification with standard-library unittest and system GI."""
from pathlib import Path
import json
import os
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch

from stealth_hud_ui.app import Adw
from stealth_hud_ui.config_store import ConfigError, ConfigStore, validate_rule
from stealth_hud_ui.dbus_client import DaemonClient, NAME, PATH
from stealth_hud_ui.shortcuts import resolve_settings
from gi.repository import Gio, GLib


class ConfigTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.store = ConfigStore(Path(directory.name) / "stealth-hud")

    def test_defaults_and_atomic_patch(self):
        self.assertEqual(self.store.load()["active_profile"], "Interview")
        self.assertTrue(self.store.load()["screenshot"]["exclude_stealth_actors"])
        self.store.patch({"audio": {"future": True}, "ai": {"provider": "test"}})
        old_inode = self.store.path.stat().st_ino
        self.store.patch({"teleprompter": {"padding_px": {"left": 25}}})
        data = self.store.load()
        self.assertEqual(data["teleprompter"]["padding_px"]["left"], 25)
        self.assertEqual(data["teleprompter"]["padding_px"]["right"], 16)
        self.assertEqual(data["audio"], {"future": True})
        self.assertEqual(data["ai"], {"provider": "test"})
        self.assertNotEqual(old_inode, self.store.path.stat().st_ino)
        self.assertEqual(self.store.path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.store.directory.stat().st_mode & 0o777, 0o700)
        self.assertEqual([p.name for p in self.store.directory.iterdir()], ["config.json"])

    def test_invalid_config_does_not_replace_file(self):
        self.store.patch({})
        original = self.store.path.read_bytes()
        with self.assertRaises(ConfigError):
            self.store.patch({"screenshot": {"save_dir": "relative"}})
        with self.assertRaises(ConfigError):
            self.store.patch({"teleprompter": {"opacity": 2}})
        self.assertEqual(self.store.path.read_bytes(), original)
        self.store.path.write_bytes(b"{")
        with self.assertRaises(ConfigError):
            self.store.patch({"dnd_shield_enabled": True})
        self.assertEqual(self.store.path.read_bytes(), b"{")

    def test_rules_and_lock(self):
        for kind, pattern in (("app_id", "io.lab.Window"), ("title_substring", "Notes []"),
                              ("title_regex", r"^(?:Notes|Docs) \d+$")):
            self.assertEqual(validate_rule({"id": "t", "type": kind, "pattern": pattern})["pattern"],
                             pattern)
        with self.assertRaises(ConfigError):
            validate_rule({"id": "t", "type": "title_regex", "pattern": "("})
        with self.assertRaises(ConfigError):
            self.store.patch({"profiles": {"Interview": {"rules": []}}})
        with self.assertRaises(ConfigError):
            self.store.update(lambda data: data["profiles"].pop("Off"))


class ConnectionTests(unittest.TestCase):
    def wait(self, check):
        context = GLib.MainContext.default()
        deadline = time.monotonic() + 5
        while not check():
            while context.pending():
                context.iteration(False)
            if time.monotonic() > deadline:
                self.fail("D-Bus state did not settle")
            time.sleep(.01)

    def test_absent_connected_signals_and_rebind(self):
        states, signals, replies = [], [], []
        client = DaemonClient(states.append, lambda name, args: signals.append((name, args)))
        self.addCleanup(client.close)
        self.wait(lambda: states == [False])
        client.call("GetStatus", callback=lambda value, error: replies.append((value, error)))
        self.assertIsNotNone(replies.pop()[1])
        connection = Gio.bus_get_sync(Gio.BusType.SESSION)
        xml = Gio.DBusNodeInfo.new_for_xml(f'<node><interface name="{NAME}">'
            '<method name="GetStatus"><arg type="s" direction="out"/></method>'
            '</interface></node>')
        registration = connection.register_object(PATH, xml.interfaces[0],
            lambda *args: args[-1].return_value(GLib.Variant("(s)", ('{"active_profile":"Interview"}',))),
            None, None)
        self.addCleanup(connection.unregister_object, registration)
        owner = Gio.bus_own_name_on_connection(connection, NAME, Gio.BusNameOwnerFlags.NONE, None, None)
        self.wait(lambda: client.connected)
        client.read_json("GetStatus", lambda data, error: replies.append((data, error)))
        self.wait(lambda: bool(replies))
        self.assertEqual(replies.pop(), ({"active_profile": "Interview"}, None))
        for name, signature, args in [("WindowsChanged", "()", ()),
                ("ScreenShareStateChanged", "(b)", (True,)),
                ("ViewportBudgetChanged", "(s)", ("{}",)),
                ("ScreenshotCaptured", "(s)", ("",))]:
            connection.emit_signal(None, PATH, NAME, name, GLib.Variant(signature, args))
        self.wait(lambda: len(signals) == 4)
        Gio.bus_unown_name(owner)
        self.wait(lambda: states[-1] is False)
        owner = Gio.bus_own_name_on_connection(connection, NAME, Gio.BusNameOwnerFlags.NONE, None, None)
        self.addCleanup(Gio.bus_unown_name, owner)
        self.wait(lambda: states[-1] is True)
        self.assertEqual(states, [False, True, False, True])

    def test_schema_override_and_missing(self):
        compiled = os.environ["STEALTH_HUD_SCHEMA_DIR"]
        with patch.dict(os.environ, {"STEALTH_HUD_SCHEMA_DIR": compiled}):
            settings = resolve_settings()
            self.assertIsNotNone(settings)
            self.assertEqual(settings.get_default_value("capture-region").unpack(), ["<Super><Alt>x"])
        self.assertIsNone(resolve_settings(["/nonexistent"], None))


if __name__ == "__main__":
    unittest.main(verbosity=2)
