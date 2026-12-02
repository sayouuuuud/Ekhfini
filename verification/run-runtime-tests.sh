#!/usr/bin/env bash
set -euo pipefail

if (( $# != 1 )); then
    echo "Usage: $0 /path/to/prepared/mutter-50.6/redhat-linux-build" >&2
    exit 2
fi

build=$(realpath -- "$1")
source=$(dirname -- "$build")
verification=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
test_dir="$source/src/tests"
test_tmp="${STEALTH_TEST_TMPDIR:-$(dirname -- "$verification")/build/test-tmp}"
mkdir -p -- "$test_tmp"
export TMPDIR="$test_tmp"
export META_DBUS_RUNNER_DISABLE_LOGIND_PASSTHROUGH=1
export LIBGL_ALWAYS_SOFTWARE=1
export MESA_SHADER_CACHE_DISABLE=true
export GTK_A11Y=none
export NO_AT_BRIDGE=1
export RPM_ARCH="${RPM_ARCH:-$(uname -m)}"
export RPM_PACKAGE_NAME="${RPM_PACKAGE_NAME:-mutter}"
export RPM_PACKAGE_VERSION="${RPM_PACKAGE_VERSION:-50.6}"
export RPM_PACKAGE_RELEASE="${RPM_PACKAGE_RELEASE:-2.stealth1.fc44}"

backup=$(mktemp -d "$TMPDIR/phase1.XXXXXXXX")
sources=(stage-tests.c native-screen-cast.c
         cursor-tests-screen-cast-client.c remote-desktop-utils.c window-created-tests.c)

restore() {
    for name in "${sources[@]}"; do
        cp -- "$backup/$name" "$test_dir/$name"
    done
    rm -rf -- "$backup"
}

for name in "${sources[@]}"; do
    cp -- "$test_dir/$name" "$backup/$name"
done
trap restore EXIT

python3 - "$test_dir" "$verification" <<'PY'
import sys
from pathlib import Path

test_dir, verification = map(Path, sys.argv[1:])


def change(name, replacements):
    path = test_dir / name
    text = path.read_text()
    for before, after in replacements:
        if text.count(before) != 1:
            raise SystemExit(f"Upstream test layout changed in {name}: {before!r}")
        text = text.replace(before, after)
    path.write_text(text)


def include(name):
    return f'#include "{verification / name}"'


change("stage-tests.c", [
    ("int\nmain (", '#include "meta/display.h"\n' +
     include("phase1-stage-case.c") + "\n\nint\nmain ("),
    ('  g_test_add_func ("/stage/scheduling/delayed-show",',
     '  g_test_add_func ("/stage/screencast-exclusion",\n'
     '                   meta_test_stage_screencast_exclusion);\n'
     '  g_test_add_func ("/stage/scheduling/delayed-show",'),
])
change("native-screen-cast.c", [
    ("static void\nprocess_line (",
     include("phase1-pipewire-producer.c") + "\n\nstatic void\nprocess_line ("),
    ("  else\n    {\n      g_error (\"Unknown command",
     '  else if (g_strcmp0 (line, "advance_capture") == 0)\n'
     '    {\n      /* The test client negotiates one video frame per second. */\n'
     '      g_timeout_add_once (1100, advance_capture, NULL);\n    }\n'
     '  else\n    {\n      g_error ("Unknown command'),
    ('  g_test_add_func ("/backends/native/screen-cast/record-virtual",',
     '  g_test_add_func ("/backends/native/screen-cast/filtered",\n'
     '                   meta_test_screen_cast_filtered);\n'
     '  g_test_add_func ("/backends/native/screen-cast/record-virtual",'),
])
change("cursor-tests-screen-cast-client.c", [
    ("int\nmain (", include("phase1-pipewire-consumer.c") + "\n\nint\nmain ("),
    ("  g_test_init (&argc, &argv, NULL);",
     '  if (argc == 4 && g_str_equal (argv[1], "--phase1"))\n'
     '    return test_filtered_capture (argv[2], argv[3]);\n\n'
     '  g_test_init (&argc, &argv, NULL);'),
])
change("window-created-tests.c", [
    ("static void\ninit_tests (",
     include("phase1-window-case.c") + "\n\nstatic void\ninit_tests ("),
    ('  g_test_add_func ("/wm/display/window-created/wayland",',
     '  g_test_add_func ("/wm/display/window-created/screencast-transients",\n'
     '                   test_screencast_window_transients);\n'
     '  g_test_add_func ("/wm/display/window-created/wayland",'),
])
change("remote-desktop-utils.c", [
    ("const char *\nsession_get_id (",
     include("phase1-record-area.c") + "\n\nconst char *\nsession_get_id ("),
])
PY

meson compile -C "$build" -j 2 mutter-stage mutter-native-screen-cast \
    mutter-cursor-tests-screen-cast-client mutter-window-created
python3 "$test_dir/meta-dbus-runner.py" -- \
    meson test -C "$build" --setup plain --no-rebuild --verbose --print-errorlogs \
        --no-suite gvdb --timeout-multiplier 2 stage native-screen-cast cursor-overlay-tests window-created
