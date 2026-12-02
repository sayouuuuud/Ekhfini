#!/usr/bin/env bash
set -euo pipefail

if (( $# != 2 )); then
    echo "Usage: $0 /path/to/rpmbuild/RPMS /path/to/disk-backed-scratch" >&2
    exit 2
fi

rpm_dir=$(realpath -- "$1")
scratch=$(realpath -- "$2")
verification=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
version=50.6-2.stealth1.fc44
runtime="$rpm_dir/x86_64/mutter-$version.x86_64.rpm"
devel="$rpm_dir/x86_64/mutter-devel-$version.x86_64.rpm"

for specification in mutter:x86_64 mutter-common:noarch mutter-devkit:x86_64 mutter-devel:x86_64; do
    name=${specification%:*}
    arch=${specification#*:}
    file="$rpm_dir/$arch/$name-$version.$arch.rpm"
    expected="$name-$version.$arch"
    actual=$(rpm -qp --qf '%{NAME}-%{VERSION}-%{RELEASE}.%{ARCH}' "$file")
    [[ $actual == "$expected" ]]
    rpm -K --nosignature "$file"
done

extract=$(mktemp -d "$scratch/inspect.XXXXXXXX")
trap 'rm -rf -- "$extract"' EXIT
(
    cd -- "$extract"
    rpm2cpio "$runtime" | cpio --quiet -id
    rpm2cpio "$devel" | cpio --quiet -id
)

gi_dir="$extract/usr/lib64/mutter-18"
python3 "$verification/verify-gir.py" "$gi_dir/Meta-18.gir" "$gi_dir/Clutter-18.gir"
echo "GIR line numbers"
grep -nE 'property name="(exclude-from-screencast|screencast-cursor-mode|force-freeze-screencast-cursor)"|enumeration name="ScreencastCursorMode"' \
    "$gi_dir/Meta-18.gir" "$gi_dir/Clutter-18.gir" | sed "s|$gi_dir/||"

export GI_TYPELIB_PATH="$gi_dir"
export LD_LIBRARY_PATH="$extract/usr/lib64:$gi_dir"
for namespace in Meta Clutter; do
    test -s "$gi_dir/$namespace-18.typelib"
    gi-inspect-typelib --typelib-version=18 --print-shlibs "$namespace"
done

if command -v gjs >/dev/null; then
    gjs -m "$verification/verify-gjs.mjs"
fi
