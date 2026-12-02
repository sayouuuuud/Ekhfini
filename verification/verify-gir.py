#!/usr/bin/env python3
"""Verify the generated GIRs or the XML decompiled from runtime typelibs."""

import argparse
import xml.etree.ElementTree as ET
from pathlib import Path

GI = "{http://www.gtk.org/introspection/core/1.0}"


def member(parent, tag, name):
    result = parent.find(f"{GI}{tag}[@name='{name}']")
    if result is None or result.get("introspectable", "1") == "0":
        raise SystemExit(f"Missing {tag} {name} on {parent.get('name')}")
    return result


def verify(namespace, class_name, property_name, method_names):
    owner = member(namespace, "class", class_name)
    prop = member(owner, "property", property_name)
    if prop.get("writable") != "1":
        raise SystemExit(f"{class_name}.{property_name} is read-only")
    print(f"{namespace.get('name')}.{class_name}.{property_name} (read/write)")
    for name in method_names:
        method = member(owner, "method", name)
        print(f"  {method.get('name')}")


parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("meta", type=Path)
parser.add_argument("clutter", type=Path)
args = parser.parse_args()

meta = ET.parse(args.meta).getroot().find(f"{GI}namespace")
clutter = ET.parse(args.clutter).getroot().find(f"{GI}namespace")
exclusion_methods = ("get_exclude_from_screencast", "set_exclude_from_screencast")
verify(meta, "Window", "exclude-from-screencast", exclusion_methods)
verify(clutter, "Actor", "exclude-from-screencast", exclusion_methods)
verify(meta, "Display", "screencast-cursor-mode",
       ("get_screencast_cursor_mode", "set_screencast_cursor_mode"))
verify(meta, "Display", "force-freeze-screencast-cursor",
       ("get_force_freeze_screencast_cursor", "set_force_freeze_screencast_cursor"))
modes = member(meta, "enumeration", "ScreencastCursorMode")
names = [child.get("name") for child in modes.findall(f"{GI}member")]
if names != ["normal", "freeze", "hide"]:
    raise SystemExit(f"Unexpected cursor modes {names}")
print("Meta.ScreencastCursorMode members: " + ", ".join(names))
