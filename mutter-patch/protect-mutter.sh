#!/usr/bin/env bash
set -euo pipefail

PACKAGES=(mutter mutter-common mutter-devkit)
LOCK_FILE="/etc/dnf/versionlock.toml"

installed_mutter_packages() {
    local pkg
    for pkg in "${PACKAGES[@]}"; do
        if rpm -q "$pkg" >/dev/null 2>&1; then
            echo "$pkg"
        fi
    done
}

usage() {
    echo "Usage: $0 {status|lock|unlock}" >&2
    exit 2
}

cmd_status() {
    echo "Installed mutter packages:"
    local pkg
    for pkg in "${PACKAGES[@]}"; do
        if rpm -q "$pkg" >/dev/null 2>&1; then
            echo "  $(rpm -q "$pkg")"
        else
            echo "  $pkg (not installed)"
        fi
    done

    local mutter_evr
    if mutter_evr=$(rpm -q --qf '%{version}-%{release}\n' mutter 2>/dev/null); then
        if [[ "$mutter_evr" == *.stealth* ]]; then
            echo "Patched mutter active: yes ($mutter_evr)"
        else
            echo "Patched mutter active: no ($mutter_evr)"
        fi
    else
        echo "Patched mutter active: unknown (mutter not installed)"
    fi

    echo "Versionlock status:"
    if [[ -r "$LOCK_FILE" ]]; then
        dnf versionlock list | grep -i mutter || echo "  (no mutter entries in $LOCK_FILE)"
    elif [[ -e "$LOCK_FILE" ]]; then
        echo "  $LOCK_FILE exists (root-only permissions: $(stat -c '%a %U:%G' "$LOCK_FILE"))"
        echo "  Run 'sudo dnf versionlock list' to view locked entries."
    else
        echo "  $LOCK_FILE does not exist (mutter is not version-locked)."
    fi
}

cmd_lock() {
    local mutter_evr
    mutter_evr=$(rpm -q --qf '%{version}-%{release}\n' mutter 2>/dev/null || true)
    if [[ -z "$mutter_evr" ]]; then
        echo "Error: mutter is not installed." >&2
        exit 1
    fi
    if [[ "$mutter_evr" != *stealth* ]]; then
        echo "Refusing to lock stock Fedora mutter ($mutter_evr). Install the patched stealth build first." >&2
        exit 1
    fi

    mapfile -t targets < <(installed_mutter_packages)
    if (( ${#targets[@]} == 0 )); then
        echo "Error: no mutter packages found to lock." >&2
        exit 1
    fi

    echo "Locking packages with DNF5 versionlock: ${targets[*]}"
    exec sudo dnf versionlock add "${targets[@]}"
}

cmd_unlock() {
    echo "Removing DNF5 versionlock entries for: ${PACKAGES[*]}"
    exec sudo dnf versionlock delete "${PACKAGES[@]}"
}

case "${1:-}" in
    status)
        cmd_status
        ;;
    lock)
        cmd_lock
        ;;
    unlock)
        cmd_unlock
        ;;
    *)
        usage
        ;;
esac
