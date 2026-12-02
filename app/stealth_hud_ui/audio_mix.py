"""Manage a session-local recording input on PipeWire's PulseAudio server."""

import fcntl
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys


SINK = "stealth_hud_audio_bus"
SOURCE = "stealth_hud_audio_mix"


def pulse(*args):
    try:
        result = subprocess.run(["pactl", *args], capture_output=True, text=True, timeout=6, check=True)
    except FileNotFoundError as error:
        raise RuntimeError("pactl is missing. Install pulseaudio-utils.") from error
    except subprocess.CalledProcessError as error:
        command = " ".join(args[:2])
        raise RuntimeError(f"Audio server could not run {command}: {error.stderr.strip()}") from error
    except subprocess.TimeoutExpired as error:
        raise RuntimeError("The audio server did not respond.") from error
    return result.stdout.strip()


def owned_modules():
    owned = []
    for line in pulse("list", "short", "modules").splitlines():
        index, _, module = line.partition("\t")
        if not index.isdecimal():
            continue
        name, _, arguments = module.partition("\t")
        try:
            args = dict(arg.split("=", 1) for arg in shlex.split(arguments) if "=" in arg)
        except ValueError:
            continue
        if (name == "module-null-sink" and args.get("sink_name") == SINK
                or name == "module-loopback" and args.get("sink") == SINK
                or name == "module-remap-source" and args.get("source_name") == SOURCE
                and args.get("master", "").endswith(".monitor")):
            owned.append((int(index), name, args))
    return owned


def sources():
    return {source["name"] for source in json.loads(pulse("--format=json", "list", "sources"))}


def remove(modules):
    order = ("module-remap-source", "module-loopback", "module-null-sink")
    errors = []
    for index, name, _ in sorted(modules, key=lambda entry: order.index(entry[1])):
        try:
            pulse("unload-module", str(index))
        except RuntimeError as error:
            errors.append(str(error))
    if errors:
        raise RuntimeError("\n".join(errors))


def status(modules):
    remap = next((args for _, name, args in modules if name == "module-remap-source"), {})
    mode = "mixed" if remap.get("master") == f"{SINK}.monitor" else "system"
    ready = len(modules) == (4 if mode == "mixed" else 1) and bool(remap) and SOURCE in sources()
    return {"enabled": ready, "cleanup_needed": bool(modules) and not ready,
            "default": ready and pulse("get-default-source") == SOURCE, "mode": mode}


def microphone(modules):
    return next((args["source"] for _, name, args in modules
                 if name == "module-loopback" and args.get("source")
                 and not args["source"].endswith(".monitor")), None)


def make_default(state_file):
    current = pulse("get-default-source")
    if current == SOURCE:
        return
    temporary = state_file.with_suffix(".tmp")
    temporary.write_text(current, encoding="utf-8")
    temporary.replace(state_file)
    pulse("set-default-source", SOURCE)


def restore_default(modules, state_file):
    if pulse("get-default-source") == SOURCE:
        original = (state_file.read_text(encoding="utf-8").strip() if state_file.exists() else None)
        original = original or microphone(modules)
        if original and original in sources():
            pulse("set-default-source", original)
    state_file.unlink(missing_ok=True)


def enable(modules, state_file, mode):
    current = status(modules)
    if current["enabled"] and current["mode"] == mode:
        make_default(state_file)
        return
    if modules:
        restore_default(modules, state_file)
        remove(modules)
    output = pulse("get-default-sink")
    mic = pulse("get-default-source")
    playback = f"{output}.monitor"
    inputs = sources()
    if mode == "mixed" and (mic not in inputs or mic.endswith(".monitor") or mic == SOURCE):
        raise RuntimeError("Select a microphone in Sound Settings before enabling the mix.")
    if output == SINK or playback not in inputs:
        raise RuntimeError("Select a playback device in Sound Settings before enabling the mix.")

    added = []

    def load(name, *args):
        index = pulse("load-module", name, *args)
        added.append((int(index), name, {}))

    try:
        master = playback
        description = "Stealth-HUD-System-Audio"
        if mode == "mixed":
            load("module-null-sink", f"sink_name={SINK}", "channels=2",
                 "sink_properties=device.description=Stealth-HUD-Audio-Bus")
            for source in (mic, playback):
                load("module-loopback", f"source={source}", f"sink={SINK}", "latency_msec=40",
                     "source_dont_move=true", "sink_dont_move=true")
            master = f"{SINK}.monitor"
            description = "Stealth-HUD-Mix"
        load("module-remap-source", f"master={master}", f"source_name={SOURCE}",
             f"source_properties=device.description={description}")
        if SOURCE not in sources():
            raise RuntimeError("The recording input did not appear in the audio server.")
        if pulse("get-default-sink") == SINK:
            pulse("set-default-sink", output)
        if mic != SOURCE:
            state_file.write_text(mic, encoding="utf-8")
        pulse("set-source-volume", SOURCE, "100%")
        pulse("set-source-mute", SOURCE, "0")
        pulse("set-default-source", SOURCE)
    except Exception:
        restore_default(added, state_file)
        remove(added)
        raise


def run(operation):
    runtime = Path(os.environ.get("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}"))
    state_file = runtime / "stealth-hud-previous-input"
    with (runtime / "stealth-hud-audio-mix.lock").open("a", encoding="utf-8") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        modules = owned_modules()
        if operation in ("enable", "enable-mixed"):
            enable(modules, state_file, "mixed" if operation == "enable-mixed" else "system")
        elif operation == "disable" and modules:
            restore_default(modules, state_file)
            remove(modules)
        elif operation == "default":
            if not status(modules)["enabled"]:
                raise RuntimeError("Turn on the recording mix first.")
            make_default(state_file)
        elif operation == "restore" and modules:
            restore_default(modules, state_file)
        return status(owned_modules())


if __name__ == "__main__":
    try:
        print(json.dumps(run(sys.argv[1])))
    except (RuntimeError, OSError, ValueError) as error:
        print(json.dumps({"error": str(error)}))
        sys.exit(1)
