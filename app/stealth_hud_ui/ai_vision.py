"""Screen-capture validation and in-memory image compression for AI vision."""
import os
from pathlib import Path
import re
import stat

import gi
gi.require_version("GdkPixbuf", "2.0")
from gi.repository import GdkPixbuf, GLib

MAX_SCREEN_IMAGE_BYTES = 8 * 1024 * 1024


def read_ai_capture(path):
    runtime = Path(GLib.get_user_runtime_dir())
    file = Path(path)
    if (file.parent != runtime or not re.fullmatch(r"ekhfini-ai-screen-[0-9a-f-]{36}\.png", file.name)):
        raise ValueError("Invalid capture path")
    try:
        fd = os.open(file, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_size > MAX_SCREEN_IMAGE_BYTES:
                raise ValueError("Invalid capture")
            data = stream.read(MAX_SCREEN_IMAGE_BYTES + 1)
            if len(data) > MAX_SCREEN_IMAGE_BYTES or not data.startswith(b"\x89PNG\r\n\x1a\n"):
                raise ValueError("Invalid PNG")
            return data
    finally:
        file.unlink(missing_ok=True)


def compress_screen_image(png_bytes: bytes) -> tuple[bytes, str]:
    try:
        loader = GdkPixbuf.PixbufLoader.new_with_type("png")
        try:
            loader.write(png_bytes)
        finally:
            loader.close()
        pixbuf = loader.get_pixbuf()
        if pixbuf is None:
            return png_bytes, "image/png"
        width, height = pixbuf.get_width(), pixbuf.get_height()
        if width > 1280 and height > 0:
            scaled_height = max(1, round(height * 1280 / width))
            pixbuf = pixbuf.scale_simple(1280, scaled_height, GdkPixbuf.InterpType.BILINEAR)
            if pixbuf is None:
                return png_bytes, "image/png"
        ok, jpeg_bytes = pixbuf.save_to_bufferv("jpeg", ["quality"], ["80"])
        if ok and jpeg_bytes:
            return bytes(jpeg_bytes), "image/jpeg"
    except GLib.Error:
        pass
    return png_bytes, "image/png"
