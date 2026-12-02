#!/usr/bin/env bash
set -euo pipefail

project=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)
patches="$project/mutter-patch"
topdir="${RPM_TOPDIR:-$project/build/rpmbuild}"
jobs="${BUILD_JOBS:-2}"
expected_hash=00d9e8406577605c1ba4cfad8f8c7fb9d143c62c0e153c11d0c916b3f546aa3b

if (( $# != 1 )); then
    echo "Usage: $0 /path/to/mutter-50.6-2.fc44.src.rpm" >&2
    exit 2
fi

srpm=$(realpath -- "$1")
actual_hash=$(sha256sum < "$srpm")
if [[ ${actual_hash%% *} != "$expected_hash" ]]; then
    echo "Expected the official Koji source RPM for mutter-50.6-2.fc44." >&2
    exit 1
fi

if [[ $(rpm -E '%{?fedora}.%{_arch}') != 44.x86_64 ]]; then
    echo "Build inside a Fedora 44 x86_64 environment." >&2
    exit 1
fi
if [[ ! $jobs =~ ^[1-9][0-9]*$ ]]; then
    echo "BUILD_JOBS must be a positive integer." >&2
    exit 2
fi

topdir=$(realpath -m -- "$topdir")
case "$topdir/" in
    /tmp/*|/dev/shm/*)
        echo "Set RPM_TOPDIR to a disk-backed directory." >&2
        exit 2
        ;;
esac
mkdir -p -- "$topdir"/{SOURCES,SPECS,tmp}
export TMPDIR="$topdir/tmp"
staging=$(mktemp -d "$topdir/source.XXXXXXXX")
trap 'rm -rf -- "$staging"' EXIT
(
    cd -- "$staging"
    rpm2cpio "$srpm" | cpio --quiet -id
    patch --batch --forward --fuzz=0 -p1 < "$patches/mutter.spec.patch"
)
install -m 0644 "$staging/mutter.spec" "$topdir/SPECS/mutter.spec"
install -m 0644 "$staging/mutter-50.6.tar.xz" \
    "$staging/0001-wayland-touch-Do-not-crash-on-empty-focus-surface.patch" \
    "$patches/0002-stealth-hud-screencast-exclusion.patch" \
    "$patches/0003-freeze-cursor-sprite.patch" "$topdir/SOURCES/"

rpmbuild -ba --noclean \
    --define "_topdir $topdir" \
    --define "_tmppath $TMPDIR" \
    --define "_smp_build_ncpus $jobs" \
    "$topdir/SPECS/mutter.spec" 2>&1 | tee "$topdir/build.log"
