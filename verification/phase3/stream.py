"""Sample video pixels and cursor metadata from a real Mutter PipeWire stream."""
from collections import deque
from contextlib import contextmanager
import os
import select
import subprocess
import time

from gi.repository import Gio, GLib


class Stream:
    def __init__(self, process):
        self.process = process
        self.pending = b""
        self.frames = deque(maxlen=128)

    def _read(self, timeout):
        if not select.select([self.process.stdout], [], [], timeout)[0]:
            return []
        chunk = os.read(self.process.stdout.fileno(), 4096)
        if not chunk:
            raise AssertionError("PipeWire sample process ended")
        *lines, self.pending = (self.pending + chunk).split(b"\n")
        rows = [tuple(map(int, line.split())) for line in lines]
        self.frames.extend(row[:-1] for row in rows)
        return rows

    def frame(self, lab, check=lambda row: True):
        self._read(0)
        end = time.monotonic() + 5
        recent = []
        while time.monotonic() < end:
            marker = lab.probe("Redraw")
            rows = self._read(0.15)
            recent = (recent + rows)[-6:]
            for row in rows:
                if row[-1] == marker and check(row[:-1]):
                    return row[:-1]
        raise AssertionError(f"No matching PipeWire frame. Recent samples {recent}")


@contextmanager
def monitor(lab, cursor_mode=2, area=None):
    binary = os.environ["STEALTH_HUD_PIPEWIRE_PROBE"]
    cast, root = lab.CAST, lab.CAST_PATH
    session = lab.call(cast, root, cast, "CreateSession", "(a{sv})", ({},))[0]
    lab.sessions.append(session)
    props = {"cursor-mode": GLib.Variant("u", cursor_mode)}
    if area is None:
        stream = lab.call(cast, session, cast + ".Session", "RecordMonitor", "(sa{sv})",
                          ("", props))[0]
    else:
        stream = lab.call(cast, session, cast + ".Session", "RecordArea", "(iiiia{sv})",
                          (*area, props))[0]
    nodes = []

    def on_node(_connection, _sender, _path, _interface, _signal, parameters, _data):
        nodes.append(parameters.unpack()[0])

    subscription = lab.bus.signal_subscribe(cast, cast + ".Stream", "PipeWireStreamAdded",
        stream, None, Gio.DBusSignalFlags.NONE, on_node, None)
    process = None
    try:
        lab.call(cast, session, cast + ".Session", "Start")
        node = lab.wait_for(lambda: nodes and nodes[0], "PipeWire display node")
        process = subprocess.Popen([binary, str(node)], stdout=subprocess.PIPE)
        yield Stream(process)
    finally:
        if process:
            process.terminate()
            process.wait(timeout=3)
            process.stdout.close()
        lab.bus.signal_unsubscribe(subscription)
        lab.stop_share(session)
