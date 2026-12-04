"""Read system playback and microphone PCM without changing audio routing."""
from collections import deque
import io
import json
import math
import struct
import subprocess
from threading import Event, Lock, Thread, Timer
import wave

from .audio_mix import VIRTUAL_SOURCES, pulse, sources_info

SAMPLE_RATE = 16000
FRAME_MS = 100
FRAME_BYTES = SAMPLE_RATE * FRAME_MS // 1000 * 2
MIN_SPEECH_MS = 400
MAX_CLIP_MS = 20000
WARMUP_FRAMES = 5


def resolve_capture_targets(include_microphone=True):
    sink = pulse("get-default-sink")
    sources = sources_info()
    playback, microphone = select_capture_targets(sink, sources, include_microphone=include_microphone)
    if not microphone:
        return playback, None
    try:
        preferred = pulse("get-default-source")
    except RuntimeError:
        return playback, microphone
    return select_capture_targets(sink, sources, preferred)


def select_capture_targets(sink, source_entries, preferred=None, include_microphone=True):
    sources = {entry["name"] for entry in source_entries}
    playback = f"{sink}.monitor"
    if not sink or playback not in sources or sink.startswith("stealth_hud"):
        return None, None
    if not include_microphone:
        return playback, None
    physical = sorted(name for name in sources if not name.endswith(".monitor")
                      and name not in VIRTUAL_SOURCES and not name.startswith("stealth_hud"))
    microphone = preferred if preferred in physical else next(iter(physical), None)
    return playback, microphone


def recorder_command(target):
    properties = {"node.dont-fallback": True, "node.dont-reconnect": True}
    if target.endswith(".monitor"):
        # PipeWire exposes playback monitor ports on the sink node itself.
        properties["stream.capture.sink"] = True
    return ["pw-record", "--raw", "--target", target.removesuffix(".monitor"), "--rate", str(SAMPLE_RATE),
            "--channels", "1", "--format", "s16", "--properties", json.dumps(properties), "-"]


def pcm_rms(chunk):
    samples = len(chunk) // 2
    if not samples:
        return 0.0
    values = struct.unpack(f"<{samples}h", chunk[:samples * 2])
    mean = sum(values) / samples
    return math.sqrt(sum((value - mean) ** 2 for value in values) / samples) / 32768.0


def pcm_to_wav_bytes(pcm_chunks, sample_rate=SAMPLE_RATE):
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as writer:
        writer.setparams((1, 2, sample_rate, 0, "NONE", "not compressed"))
        writer.writeframes(b"".join(pcm_chunks))
    return buffer.getvalue()


class PipeWireVadListener:
    def __init__(self, target, *, vad_threshold, silence_ms, on_utterance,
                 on_frame_rms=None, on_frame_pcm=None, on_failure=None):
        self.target = target
        self.vad_threshold = vad_threshold
        self.silence_ms = silence_ms
        self.on_utterance = on_utterance
        self.on_frame_rms = on_frame_rms
        self.on_frame_pcm = on_frame_pcm
        self.on_failure = on_failure
        self._pre_roll = deque(maxlen=3)
        self._frames = []
        self._silent_ms = self._voiced_ms = 0
        self._lock = Lock()
        self._stopped = Event()
        self._process = self._thread = None

    def start(self):
        self._process = subprocess.Popen(recorder_command(self.target),
                                         stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        self._thread = Thread(target=self._read, args=(self._process.stdout,), daemon=True)
        self._thread.start()

    def _read(self, stream):
        warmup = WARMUP_FRAMES
        try:
            with stream:
                while not self._stopped.is_set():
                    frame = stream.read(FRAME_BYTES)
                    if len(frame) != FRAME_BYTES:
                        break
                    if warmup > 0:
                        warmup -= 1
                        continue
                    rms = pcm_rms(frame)
                    voiced = rms >= self.vad_threshold
                    with self._lock:
                        frames = self._add_frame(frame, voiced)
                        if frames:
                            self.on_utterance(pcm_to_wav_bytes(frames))
                    if self.on_frame_rms:
                        self.on_frame_rms(rms, voiced)
                    if self.on_frame_pcm:
                        self.on_frame_pcm(frame)
        except OSError:
            pass
        finally:
            if not self._stopped.is_set() and self.on_failure:
                self.on_failure()

    def _add_frame(self, frame, voiced):
        if not self._frames:
            if not voiced:
                self._pre_roll.append(frame)
                return None
            self._frames.extend(self._pre_roll)
            self._pre_roll.clear()
        self._frames.append(frame)
        if voiced:
            self._voiced_ms += FRAME_MS
            self._silent_ms = 0
        else:
            self._silent_ms += FRAME_MS
        if self._silent_ms >= self.silence_ms or len(self._frames) * FRAME_MS >= MAX_CLIP_MS:
            return self._finish(self._voiced_ms >= MIN_SPEECH_MS)
        return None

    def _finish(self, keep):
        frames, self._frames = self._frames, []
        self._silent_ms = self._voiced_ms = 0
        return frames if keep else None

    def flush_now(self, on_utterance=None):
        with self._lock:
            frames = self._finish(True)
            if not frames or self._stopped.is_set():
                return False
            (on_utterance or self.on_utterance)(pcm_to_wav_bytes(frames))
            return True

    def clear(self):
        with self._lock:
            self._pre_roll.clear()
            self._finish(False)

    def alive(self):
        return self._process is not None and self._process.poll() is None

    def stop(self):
        self._stopped.set()
        process, self._process = self._process, None
        if process is None:
            return
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
        self._thread.join(timeout=1)
        self.clear()


class PipeWireDeviceWatcher:
    """Observe PulseAudio device changes, polling if the subscription ends."""

    def __init__(self, on_change, debounce_s=0.4, poll_interval_s=2.0):
        self.on_change = on_change
        self.debounce_s = debounce_s
        self.poll_interval_s = poll_interval_s
        self._stopped = Event()
        self._lock = Lock()
        self._timer = None
        self._process = None
        self._thread = None

    def start(self):
        self._thread = Thread(target=self._watch, daemon=True)
        self._thread.start()

    def _watch(self):
        try:
            with self._lock:
                if self._stopped.is_set():
                    return
                self._process = subprocess.Popen(["pactl", "subscribe"], stdout=subprocess.PIPE,
                                                 stderr=subprocess.DEVNULL, text=True)
                process = self._process
            for line in process.stdout:
                lower = line.lower()
                if (any(name in lower for name in ("sink", "source", "server")) and
                        any(event in lower for event in ("change", "new", "remove"))):
                    self._debounce()
                if self._stopped.is_set():
                    break
        except OSError:
            pass
        finally:
            if self._process is not None:
                self._process.wait()
                self._process.stdout.close()
        while not self._stopped.wait(self.poll_interval_s):
            self.on_change()

    def _debounce(self):
        with self._lock:
            if self._stopped.is_set():
                return
            if self._timer:
                self._timer.cancel()
            timer = Timer(self.debounce_s, self._fire)
            timer.daemon = True
            self._timer = timer
            timer.start()

    def _fire(self):
        with self._lock:
            if self._stopped.is_set():
                return
            self._timer = None
        self.on_change()

    def stop(self):
        self._stopped.set()
        with self._lock:
            if self._timer:
                self._timer.cancel()
                self._timer = None
            process = self._process
            if process and process.poll() is None:
                process.terminate()
        if process:
            try:
                process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
        if self._thread:
            self._thread.join(timeout=2)
