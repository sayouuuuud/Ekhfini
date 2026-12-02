"""Deterministic portal protocol fixture backed by real Mutter/PipeWire video."""
import os
from pathlib import Path
import socket

from gi.repository import Gio, GLib

NAME = "org.freedesktop.portal.Desktop"
ROOT = "/org/freedesktop/portal/desktop"
CAST = "org.freedesktop.portal.ScreenCast"
REQUEST = "org.freedesktop.portal.Request"
SESSION = "org.freedesktop.portal.Session"

PORTAL_XML = f"""<node><interface name="{CAST}">
<method name="CreateSession"><arg type="a{{sv}}" direction="in"/><arg type="o" direction="out"/></method>
<method name="SelectSources"><arg type="o" direction="in"/><arg type="a{{sv}}" direction="in"/>
<arg type="o" direction="out"/></method>
<method name="Start"><arg type="o" direction="in"/><arg type="s" direction="in"/>
<arg type="a{{sv}}" direction="in"/><arg type="o" direction="out"/></method>
<method name="OpenPipeWireRemote"><arg type="o" direction="in"/>
<arg type="a{{sv}}" direction="in"/><arg type="h" direction="out"/></method>
</interface></node>"""


class PortalFixture:
    def __init__(self, lab):
        self.lab = lab
        self.bus = lab.bus
        self.owner = Gio.bus_own_name_on_connection(self.bus, NAME, Gio.BusNameOwnerFlags.NONE, None, None)
        self.root_register = self.register(ROOT, PORTAL_XML, self.handler)
        self.registered_session = 0
        self.mutter = None
        self.closed = False
        self.node_signal = 0

    def register(self, path, xml, handler):
        node = Gio.DBusNodeInfo.new_for_xml(xml)
        return self.bus.register_object(path, node.interfaces[0], handler, None, None)

    def handler(self, _conn, sender, _path, _interface, method, parameters, invocation):
        args = parameters.unpack()
        if method == "OpenPipeWireRemote":
            remote = Path(os.environ["XDG_RUNTIME_DIR"]) / "pipewire-0"
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as endpoint:
                endpoint.connect(str(remote))
                descriptors = Gio.UnixFDList.new()
                pointer = descriptors.append(endpoint.fileno())
                invocation.return_value_with_unix_fd_list(GLib.Variant("(h)", (pointer,)), descriptors)
            return
        options = args[-1]
        unique = sender[1:].replace(".", "_")
        request = f"{ROOT}/request/{unique}/{options['handle_token']}"
        invocation.return_value(GLib.Variant("(o)", (request,)))
        if method == "CreateSession":
            session = f"{ROOT}/session/{unique}/{options['session_handle_token']}"
            self.registered_session = self.register(session,
                f'<node><interface name="{SESSION}"><method name="Close"/></interface></node>', self.close_request)
            self.respond(request, {"session_handle": GLib.Variant("s", session)})
        elif method == "SelectSources":
            self.respond(request, {})
        elif method == "Start":
            lab = self.lab
            self.mutter = lab.call(lab.CAST, lab.CAST_PATH, lab.CAST, "CreateSession", "(a{sv})", ({},))[0]
            lab.sessions.append(self.mutter)
            stream = lab.call(lab.CAST, self.mutter, lab.CAST + ".Session", "RecordMonitor", "(sa{sv})",
                              ("", {"cursor-mode": GLib.Variant("u", 1)}))[0]

            def node(_conn, _sender, _path, _iface, _signal, params):
                self.respond(request, {"streams": GLib.Variant("a(ua{sv})", [(params.unpack()[0], {})])})

            self.node_signal = self.bus.signal_subscribe(lab.CAST, lab.CAST + ".Stream", "PipeWireStreamAdded",
                stream, None, Gio.DBusSignalFlags.NONE, node)
            lab.call(lab.CAST, self.mutter, lab.CAST + ".Session", "Start")

    def respond(self, request, options):
        self.bus.emit_signal(None, request, REQUEST, "Response", GLib.Variant("(ua{sv})", (0, options)))

    def close_request(self, *args):
        args[-1].return_value(None)
        if self.mutter:
            self.lab.stop_share(self.mutter)
            self.mutter = None
        self.closed = True

    def close(self):
        if self.node_signal:
            self.bus.signal_unsubscribe(self.node_signal)
        if self.registered_session:
            self.bus.unregister_object(self.registered_session)
        self.bus.unregister_object(self.root_register)
        Gio.bus_unown_name(self.owner)
