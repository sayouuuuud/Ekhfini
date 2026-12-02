#!/usr/bin/env bash
set -euo pipefail
helper=$(realpath -- "$1")
lab=$(mktemp -d "$2/audio-lab.XXXXXXXX")
export XDG_RUNTIME_DIR="$lab" XDG_STATE_HOME="$lab/state"
export PIPEWIRE_RUNTIME_DIR="$lab" PIPEWIRE_REMOTE=pipewire-0
export PULSE_RUNTIME_PATH="$lab/pulse" PULSE_SERVER="unix:$lab/pulse/native"
mkdir -p "$PULSE_RUNTIME_PATH" "$XDG_STATE_HOME"
jobs=()
cleanup() {
    if (( ${#jobs[@]} )); then
        kill "${jobs[@]}" 2>/dev/null || true
        wait "${jobs[@]}" 2>/dev/null || true
    fi
}
trap cleanup EXIT
pipewire > "$lab/pipewire.log" 2>&1 &
jobs+=("$!")
wireplumber --profile=policy > "$lab/wireplumber.log" 2>&1 &
jobs+=("$!")
pipewire-pulse > "$lab/pulse.log" 2>&1 &
jobs+=("$!")
for attempt in {1..40}; do
    if [[ -S "$PULSE_RUNTIME_PATH/native" ]] && pactl info >/dev/null 2>&1; then
        break
    fi
    sleep .1
done
test -S "$PULSE_RUNTIME_PATH/native"
pactl load-module module-null-sink sink_name=lab_playback >/dev/null
pactl load-module module-null-sink sink_name=lab_mic_bus >/dev/null
pactl load-module module-remap-source master=lab_mic_bus.monitor source_name=lab_mic >/dev/null
pactl set-default-sink lab_playback
pactl set-default-source lab_mic

python3 - "$lab" <<'PY'
import math, struct, sys
from pathlib import Path
path = Path(sys.argv[1])
for frequency in (437, 911):
    tone = struct.pack("<48000h", *(int(4700 * math.sin(math.tau * frequency * i / 48000))
                                   for i in range(48000)))
    (path / f"{frequency}.raw").write_bytes(tone * 8)
PY

record() {
    local mode=$1 playback mic
    pacat --playback --device=lab_playback --latency-msec=80 --rate=48000 --channels=1 --format=s16le < "$lab/437.raw" &
    playback=$!
    jobs+=("$playback")
    pacat --playback --device=lab_mic_bus --latency-msec=80 --rate=48000 --channels=1 --format=s16le < "$lab/911.raw" &
    mic=$!
    jobs+=("$mic")
    sleep 1
    timeout 4 parec --latency-msec=80 --rate=48000 --channels=1 --format=s16le > "$lab/capture.raw" ||
        test "$?" -eq 124
    kill "$playback" "$mic" 2>/dev/null || true
    wait "$playback" "$mic" 2>/dev/null || true
    python3 - "$lab" "$mode" <<'PY'
import math, struct, sys
from pathlib import Path
raw = (Path(sys.argv[1]) / "capture.raw").read_bytes()
window = struct.unpack("<48000h", raw[-96000:])
for frequency in (437, 911):
    angular = math.tau * frequency / 48000
    real = sum(sample * math.cos(i * angular) for i, sample in enumerate(window))
    imaginary = sum(sample * math.sin(i * angular) for i, sample in enumerate(window))
    level = math.hypot(real, imaginary) / len(window)
    expected = frequency == 437 or sys.argv[2] == "mixed"
    assert level > 1500 if expected else level < 25, (frequency, level)
    print(f"PASS {sys.argv[2]} recording has {frequency} Hz at level {level:.0f}")
PY
}

python3 "$helper" enable
python3 "$helper" enable
test "$(pactl get-default-source)" == stealth_hud_audio_mix
test "$(pactl get-default-sink)" == lab_playback
! pactl list short modules | grep -q 'module-loopback.*stealth_hud_audio_bus'
echo 'PASS system audio is the default and uses a direct digital input'
record system
python3 "$helper" enable-mixed
test "$(pactl get-default-source)" == stealth_hud_audio_mix
record mixed
python3 "$helper" disable
test "$(pactl get-default-source)" == lab_mic
test "$(pactl get-default-sink)" == lab_playback
if pactl list short modules | grep -q 'stealth_hud_audio'; then
    echo 'Stealth HUD audio modules remain after disable'
    exit 1
fi
echo 'PASS disabling removes all mix modules and restores the microphone'
