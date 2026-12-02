"""Asynchronous connection to the owner of the Shell extension's session service."""
import json

from gi.repository import Gio, GLib

NAME = "org.stealthhud.Daemon"
PATH = "/org/stealthhud/Daemon"
SIGNALS = ("WindowsChanged", "ScreenShareStateChanged", "ViewportBudgetChanged", "ScreenshotCaptured",
           "AiActionRequested")


class DaemonClient:
    def __init__(self, on_connection, on_signal):
        self.on_connection = on_connection
        self.on_signal = on_signal
        self.connection = None
        self.owner = None
        self.subscription = 0
        self.pending = None
        self.watch = Gio.bus_watch_name(Gio.BusType.SESSION, NAME, Gio.BusNameWatcherFlags.NONE,
                                       self._appeared, self._vanished)

    @property
    def connected(self):
        return bool(self.owner)

    def _appeared(self, connection, _name, owner):
        self._detach()
        self.connection, self.owner = connection, owner
        self.pending = Gio.Cancellable()
        self.subscription = connection.signal_subscribe(owner, NAME, None, PATH, None,
            Gio.DBusSignalFlags.NONE, self._signal)
        self.on_connection(True)

    def _vanished(self, _connection, _name):
        self._detach()
        self.on_connection(False)

    def _detach(self):
        if self.subscription:
            self.connection.signal_unsubscribe(self.subscription)
            self.subscription = 0
        if self.pending:
            self.pending.cancel()
        self.connection = self.owner = self.pending = None

    def _signal(self, _conn, owner, _path, _interface, signal, parameters):
        if self.owner == owner and signal in SIGNALS:
            self.on_signal(signal, parameters.unpack())

    def call(self, method, signature="()", args=(), callback=None, timeout=5000):
        if not self.connected:
            if callback:
                callback(None, "The GNOME Shell extension is disconnected.")
            return
        cancellable = self.pending

        def done(connection, result):
            try:
                response = connection.call_finish(result).unpack()
                value, error = response[0] if response else None, None
            except GLib.Error as exc:
                value, error = None, exc.message
            if callback and cancellable is self.pending:
                callback(value, error)

        self.connection.call(self.owner, PATH, NAME, method, GLib.Variant(signature, args),
            None, Gio.DBusCallFlags.NO_AUTO_START, timeout, cancellable, done)

    def read_json(self, method, callback):
        def unpack(value, error):
            if error is None:
                try:
                    value = json.loads(value)
                except (ValueError, TypeError):
                    error = "The extension returned malformed data."
            callback(value, error)

        self.call(method, callback=unpack)

    def close(self):
        Gio.bus_unwatch_name(self.watch)
        self._detach()
