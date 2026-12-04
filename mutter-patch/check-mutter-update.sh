#!/usr/bin/env bash
set -euo pipefail

script_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
build_script="$script_dir/build-mutter-rpm.sh"

patched_base="50.6-2.fc44"
if [[ -f "$build_script" ]]; then
    parsed=$(sed -n 's/.*mutter-\([0-9][0-9.]*-[0-9][0-9.]*\.fc[0-9][0-9]*\)\.src\.rpm.*/\1/p' "$build_script" | head -n 1)
    if [[ -n "$parsed" ]]; then
        patched_base="$parsed"
    fi
fi

installed_evr=$(rpm -q --qf '%{version}-%{release}\n' mutter 2>/dev/null || echo "not-installed")
fedora_rel=$(rpm -E '%{?fedora}')
arch=$(uname -m)

tmp_root=$(mktemp -d /tmp/ekhfini-mutter-check.XXXXXX)
trap 'rm -rf -- "$tmp_root"' EXIT
mkdir -p "$tmp_root/etc/dnf" "$tmp_root/var/lib/dnf"
touch "$tmp_root/etc/dnf/versionlock.toml"

query_repo() {
    local cache_flag=()
    if [[ "${1:-}" == "--cacheonly" ]]; then
        cache_flag=(-C)
    fi
    dnf -q "${cache_flag[@]}" \
        --installroot="$tmp_root" \
        --setopt=reposdir=/etc/yum.repos.d \
        --setopt=cachedir="${XDG_CACHE_HOME:-$HOME/.cache}/libdnf5" \
        --releasever="$fedora_rel" \
        --forcearch="$arch" \
        --disablerepo='*' \
        --enablerepo=fedora \
        --enablerepo=updates \
        repoquery \
        --arch="$arch" \
        --latest-limit=1 \
        --qf '%{version}-%{release}\n' \
        mutter 2>/dev/null | tail -n 1
}

repo_latest=$(query_repo || query_repo --cacheonly || true)

echo "Installed mutter:    $installed_evr"
echo "Patched base mutter: $patched_base"
echo "Latest repo mutter:  ${repo_latest:-unknown}"

if [[ -z "$repo_latest" ]]; then
    echo "Status: Could not query latest Fedora repo mutter version." >&2
    exit 1
fi

cmp=$(python3 - "$repo_latest" "$patched_base" <<'EOF'
import sys
repo_evr, base_evr = sys.argv[1], sys.argv[2]
try:
    import rpm
    def split_evr(evr):
        v, _, r = evr.partition("-")
        return ("0", v, r)
    print(rpm.labelCompare(split_evr(repo_evr), split_evr(base_evr)))
except ImportError:
    print(0 if repo_evr == base_evr else (1 if repo_evr > base_evr else -1))
EOF
)

if (( cmp > 0 )); then
    echo "Status: UPDATE AVAILABLE — Fedora shipped newer upstream mutter ($repo_latest > $patched_base). Rebuild recommended."
else
    echo "Status: UP TO DATE — No newer upstream mutter beyond patched base ($patched_base). Rebuild not needed."
fi
