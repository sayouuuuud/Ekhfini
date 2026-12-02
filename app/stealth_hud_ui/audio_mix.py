"""Manage a session-local recording input on PipeWire's PulseAudio server."""

import fcntl
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys


SINK = "stealth_hud_audio_bus"
SOURCE_SYSTEM = "stealth_hud_system_audio"
SOURCE_MIXED = "stealth_hud_mixed_audio"
LEGACY_SOURCE = "stealth_hud_audio_mix"
VIRTUAL_SOURCES = (SOURCE_SYSTEM, SOURCE_MIXED, LEGACY_SOURCE)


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
                or name == "module-remap-source" and args.get("source_name") in VIRTUAL_SOURCES
                and args.get("master", "").endswith(".monitor")):
            owned.append((int(index), name, args))
    return owned


def sources_info():
    return json.loads(pulse("--format=json", "list", "sources"))


def source_outputs_info():
    return json.loads(pulse("--format=json", "list", "source-outputs"))


def sources():
    return {source["name"] for source in sources_info()}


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


def _remap_args(modules):
    return next((args for _, name, args in modules if name == "module-remap-source"), {})


def _attached_sink(modules, mode, remap):
    if mode == "mixed":
        source = next((args.get("source") for _, name, args in modules
                       if name == "module-loopback" and args.get("source", "").endswith(".monitor")), None)
    else:
        master = remap.get("master")
        source = master if master and master != f"{SINK}.monitor" and master.endswith(".monitor") else None
    return source.removesuffix(".monitor") if source else None


def _source_volume_pct(source_entry):
    if not source_entry:
        return None
    volumes = []
    for channel in (source_entry.get("volume") or {}).values():
        if not isinstance(channel, dict):
            continue
        raw = str(channel.get("value_percent", "")).strip()
        if raw.endswith("%"):
            try:
                volumes.append(int(raw[:-1]))
            except ValueError:
                pass
    return round(sum(volumes) / len(volumes)) if volumes else None


def _active_recorders(modules, source_entry):
    if not source_entry:
        return []
    target_index = source_entry.get("index")
    target_name = source_entry.get("name")
    owned_ids = {str(index) for index, _, _ in modules}
    internal_nodes = {f"input.{name}" for name in VIRTUAL_SOURCES}
    recorders = []
    for output in source_outputs_info():
        source_ref = output.get("source")
        if source_ref != target_index and str(source_ref) != str(target_index) and source_ref != target_name:
            continue
        if str(output.get("owner_module")) in owned_ids:
            continue
        props = output.get("properties") or {}
        node_name = props.get("node.name") or ""
        if node_name.startswith("input.loopback-") or node_name in internal_nodes:
            continue
        label = (props.get("application.name") or props.get("application.process.binary")
                 or node_name or props.get("media.name") or "Unknown app")
        if label not in recorders:
            recorders.append(label)
    return recorders


def status(modules):
    remap = _remap_args(modules)
    source_name = remap.get("source_name")
    mode = "mixed" if remap.get("master") == f"{SINK}.monitor" else "system"
    source_list = sources_info()
    by_name = {source["name"]: source for source in source_list}
    ready = len(modules) == (4 if mode == "mixed" else 1) and bool(source_name) and source_name in by_name
    default_source = pulse("get-default-source")
    default_sink = pulse("get-default-sink")
    attached_sink = _attached_sink(modules, mode, remap)
    attached_mic = microphone(modules) if mode == "mixed" else None
    source_entry = by_name.get(source_name) if source_name else None
    return {
        "enabled": ready,
        "cleanup_needed": bool(modules) and not ready,
        "default": ready and default_source == source_name,
        "mode": mode,
        "source_name": source_name if (source_entry or modules) else None,
        "legacy": source_name == LEGACY_SOURCE,
        "attached_sink": attached_sink,
        "default_sink": default_sink,
        "sink_mismatch": bool(ready and attached_sink and default_sink and attached_sink != default_sink),
        "attached_mic": attached_mic,
        "mic_volume_pct": _source_volume_pct(by_name.get(attached_mic)) if attached_mic else None,
        "active_recorders": _active_recorders(modules, source_entry),
    }


def microphone(modules):
    return next((args["source"] for _, name, args in modules
                 if name == "module-loopback" and args.get("source")
                 and not args["source"].endswith(".monitor")), None)


def _write_state(state_file, value):
    state_file.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    temporary = state_file.with_name(f"{state_file.name}.tmp")
    temporary.write_text(value, encoding="utf-8")
    temporary.replace(state_file)


def _fallback_input(source_list):
    for source in source_list:
        name = source.get("name", "")
        if name and not name.endswith(".monitor") and name not in VIRTUAL_SOURCES:
            return name
    return None


def make_default(state_file, source_name):
    current = pulse("get-default-source")
    if current == source_name:
        return
    if current not in VIRTUAL_SOURCES and not current.endswith(".monitor"):
        _write_state(state_file, current)
    pulse("set-default-source", source_name)


def restore_default(modules, state_file):
    current = pulse("get-default-source")
    remap_source = _remap_args(modules).get("source_name")
    if current in VIRTUAL_SOURCES or (remap_source and current == remap_source):
        source_list = sources_info()
        available = {source["name"] for source in source_list}
        saved = state_file.read_text(encoding="utf-8").strip() if state_file.exists() else None
        candidates = (saved, microphone(modules), _fallback_input(source_list))
        target = next((name for name in candidates
                       if name and name in available and not name.endswith(".monitor") and name not in VIRTUAL_SOURCES),
                      None)
        if target:
            pulse("set-default-source", target)
    state_file.unlink(missing_ok=True)


def enable(modules, state_file, mode):
    target_source = SOURCE_MIXED if mode == "mixed" else SOURCE_SYSTEM
    current = status(modules)
    if current["enabled"] and current["mode"] == mode and not current["legacy"]:
        make_default(state_file, target_source)
        return
    if modules:
        restore_default(modules, state_file)
        remove(modules)
    output = pulse("get-default-sink")
    mic = pulse("get-default-source")
    playback = f"{output}.monitor"
    inputs = sources()
    if mode == "mixed" and (mic not in inputs or mic.endswith(".monitor") or mic in VIRTUAL_SOURCES):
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
        load("module-remap-source", f"master={master}", f"source_name={target_source}",
             f"source_properties=device.description={description}")
        if target_source not in sources():
            raise RuntimeError("The recording input did not appear in the audio server.")
        if pulse("get-default-sink") == SINK:
            pulse("set-default-sink", output)
        if mic not in VIRTUAL_SOURCES and not mic.endswith(".monitor"):
            _write_state(state_file, mic)
        pulse("set-source-volume", target_source, "100%")
        pulse("set-source-mute", target_source, "0")
        pulse("set-default-source", target_source)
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
            current = status(modules)
            if not current["enabled"] or not current["source_name"]:
                raise RuntimeError("Turn on the recording mix first.")
            make_default(state_file, current["source_name"])
        elif operation == "restore" and modules:
            restore_default(modules, state_file)
        return status(owned_modules())


if __name__ == "__main__":
    try:
        print(json.dumps(run(sys.argv[1])))
    except (RuntimeError, OSError, ValueError) as error:
        print(json.dumps({"error": str(error)}))
        sys.exit(1)
