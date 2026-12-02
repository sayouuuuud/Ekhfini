"""User-approved ScreenCast portal preview with local PipeWire playback."""
import os
import uuid

from .language import tr

import gi
from gi.repository import Adw, Gdk, Gio, GLib, Gtk

PORTAL = "org.freedesktop.portal.Desktop"
ROOT = "/org/freedesktop/portal/desktop"
CAST = "org.freedesktop.portal.ScreenCast"


class SharePreview(Adw.Dialog):
    def __init__(self):
        super().__init__(title=tr("Live Share Preview"), content_width=720, content_height=440)
        self.connection = None
        self.request = None
        self.subscription = 0
        self.session = None
        self.session_subscription = 0
        self.fd = None
        self.pipeline = None
        self.bus = None
        self.timer = 0
        self.closed = False
        self.cancel = Gio.Cancellable()
        view = Adw.ToolbarView()
        view.add_top_bar(Adw.HeaderBar())
        self.stack = Gtk.Stack()
        self.status = Adw.StatusPage(icon_name="screen-shared-symbolic",
                                     title=tr("Share a Screen to Preview"),
                                     description=tr("Choose a screen in the system sharing dialog."))
        self.picture = Gtk.Picture(can_shrink=True, content_fit=Gtk.ContentFit.CONTAIN)
        self.stack.add_named(self.status, "status")
        self.stack.add_named(self.picture, "picture")
        view.set_content(self.stack)
        self.set_child(view)
        self.connect("closed", self._closed)

    def start(self):
        try:
            gi.require_version("Gst", "1.0")
            from gi.repository import Gst
        except (ImportError, ValueError):
            self._fail(tr("GStreamer or its system GI bindings are missing."))
            return
        Gst.init(None)
        self.Gst = Gst
        if any(not Gst.ElementFactory.find(name) for name in ("pipewiresrc", "videoconvert", "appsink")):
            self._fail(tr("Install the Fedora PipeWire and GStreamer playback plugins to use this preview."))
            return
        Gio.bus_get(Gio.BusType.SESSION, self.cancel, self._bus_ready)

    def _bus_ready(self, _source, result):
        if self.closed:
            return
        try:
            self.connection = Gio.bus_get_finish(result)
            sender = self.connection.get_unique_name()[1:].replace(".", "_")
            self.sender = sender
            token = "s" + uuid.uuid4().hex
            self.session = f"{ROOT}/session/{sender}/{token}"
            self._options_call("CreateSession", "(a{sv})", (),
                               {"session_handle_token": GLib.Variant("s", token)}, self._created)
        except (GLib.Error, ValueError):
            self._fail(tr("The desktop ScreenCast portal is unavailable."))

    def _options_call(self, method, signature, prefix, options, callback):
        token = "r" + uuid.uuid4().hex
        options["handle_token"] = GLib.Variant("s", token)
        self.request = f"{ROOT}/request/{self.sender}/{token}"

        def response(_conn, _sender, _path, _iface, _signal, params):
            self._forget_request()
            code, data = params.unpack()
            if self.closed:
                return
            if code == 0:
                callback(data)
            else:
                self._fail(tr("Screen sharing was cancelled or denied."))

        self.subscription = self.connection.signal_subscribe(PORTAL, "org.freedesktop.portal.Request",
            "Response", self.request, None, Gio.DBusSignalFlags.NONE, response)

        def finish(connection, result):
            try:
                connection.call_finish(result)
            except GLib.Error:
                if not self.closed:
                    self._fail(tr("The desktop ScreenCast portal could not start the preview."))

        self.connection.call(PORTAL, ROOT, CAST, method, GLib.Variant(signature, (*prefix, options)),
                             GLib.VariantType.new("(o)"), Gio.DBusCallFlags.NONE, 15000, self.cancel, finish)

    def _forget_request(self):
        if self.subscription:
            self.connection.signal_unsubscribe(self.subscription)
            self.subscription = 0
        self.request = None

    def _created(self, data):
        session = data.get("session_handle")
        if not session:
            self._fail(tr("The portal did not return a screen share session."))
            return
        self.session = session
        self.session_subscription = self.connection.signal_subscribe(
            PORTAL, "org.freedesktop.portal.Session", "Closed", session, None, Gio.DBusSignalFlags.NONE,
            lambda *_: self._fail(tr("The system ended this screen share.")))
        self._options_call("SelectSources", "(oa{sv})", (session,), {
            "types": GLib.Variant("u", 1),
            "multiple": GLib.Variant("b", False),
            "cursor_mode": GLib.Variant("u", 2),
        }, lambda _: self._options_call("Start", "(osa{sv})", (session, ""), {}, self._started))

    def _started(self, data):
        streams = data.get("streams", [])
        if not streams:
            self._fail(tr("The portal did not provide a video stream."))
            return
        node = streams[0][0]

        def ready(connection, result):
            try:
                reply, descriptors = connection.call_with_unix_fd_list_finish(result)
                fd = descriptors.get(reply.unpack()[0])
                if self.closed or not self.session:
                    os.close(fd)
                    return
                self.fd = fd
                self._play(node)
            except (GLib.Error, RuntimeError, OSError, AttributeError):
                self._fail(tr("The PipeWire stream could not be opened."))

        self.connection.call_with_unix_fd_list(PORTAL, ROOT, CAST, "OpenPipeWireRemote",
            GLib.Variant("(oa{sv})", (self.session, {})), GLib.VariantType.new("(h)"),
            Gio.DBusCallFlags.NONE, 15000, None, self.cancel, ready)

    def _play(self, node):
        Gst = self.Gst
        self.pipeline = Gst.parse_launch(
            "pipewiresrc name=source ! videoconvert ! video/x-raw,format=BGRA ! "
            "appsink name=frames sync=false max-buffers=1 drop=true")
        source = self.pipeline.get_by_name("source")
        source.set_property("fd", self.fd)
        source.set_property("path", str(node))
        self.frames = self.pipeline.get_by_name("frames")
        self.bus = self.pipeline.get_bus()
        self.bus.add_signal_watch()
        self.bus.connect("message::error", lambda *_: self._fail(tr("The selected screen could not be played.")))
        self.bus.connect("message::eos", lambda *_: self._fail(tr("The selected stream ended.")))
        if self.pipeline.set_state(Gst.State.PLAYING) == Gst.StateChangeReturn.FAILURE:
            self._fail(tr("The PipeWire video pipeline could not start."))
            return
        self.status.set_description(tr("Waiting for frames from the selected screen."))
        self.timer = GLib.timeout_add(33, self._render)

    def _render(self):
        sample = self.frames.emit("try-pull-sample", 0)
        if sample is None:
            return GLib.SOURCE_CONTINUE
        caps = sample.get_caps().get_structure(0)
        width = caps.get_value("width")
        height = caps.get_value("height")
        buffer = sample.get_buffer()
        size = buffer.get_size()
        # BGRA is a single plane. videoconvert delivers packed rows, possibly padded.
        stride = size // height if height else 0
        if stride < width * 4 or size != stride * height:
            self.timer = 0
            self._fail(tr("The screen stream returned an unsupported video layout."))
            return GLib.SOURCE_REMOVE
        frame = GLib.Bytes.new(buffer.extract_dup(0, size))
        self.picture.set_paintable(Gdk.MemoryTexture.new(
            width, height, Gdk.MemoryFormat.B8G8R8A8, frame, stride))
        self.stack.set_visible_child_name("picture")
        return GLib.SOURCE_CONTINUE

    def _fail(self, detail):
        if self.closed:
            return
        self._stop()
        self.status.set_title(tr("Live Preview Unavailable"))
        self.status.set_description(detail)
        self.stack.set_visible_child_name("status")

    def _close_handle(self, path, interface):
        self.connection.call(PORTAL, path, interface, "Close", None, None,
                             Gio.DBusCallFlags.NO_AUTO_START, 2000, None, None)

    def _stop(self):
        self.cancel.cancel()
        if self.request:
            self._close_handle(self.request, "org.freedesktop.portal.Request")
            self._forget_request()
        if self.session_subscription:
            self.connection.signal_unsubscribe(self.session_subscription)
            self.session_subscription = 0
        if self.session:
            self._close_handle(self.session, "org.freedesktop.portal.Session")
            self.session = None
        if self.timer:
            GLib.source_remove(self.timer)
            self.timer = 0
        if self.bus:
            self.bus.remove_signal_watch()
            self.bus = None
        if self.pipeline:
            self.pipeline.set_state(self.Gst.State.NULL)
            self.pipeline = None
            self.frames = None
        if self.fd is not None:
            os.close(self.fd)
            self.fd = None
        self.picture.set_paintable(None)

    def _closed(self, *_):
        self.closed = True
        self._stop()
