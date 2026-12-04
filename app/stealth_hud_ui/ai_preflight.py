"""Read-only checks for the Shell, capture devices, and selected answer provider."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
import json
import subprocess
from threading import Thread
from time import monotonic

from gi.repository import GLib

from .ai_audio import SAMPLE_RATE, recorder_command, select_capture_targets
from .ai_backends import CliStreamClient
from .ai_clients import AiError, GeminiStreamClient, GroqSttClient
from .language import tr
from .vosk_engine import vosk_available

_CHECKS = ("Mutter & Daemon", "PipeWire Audio", "Vosk Offline Voice-Follow", "Groq Speech Recognition",
           "Active Answer Backend")


def _pactl(deadline, *args):
    timeout = min(0.8, deadline - monotonic())
    if timeout <= 0:
        raise TimeoutError
    return subprocess.run(["pactl", *args], capture_output=True, text=True, check=True,
                          timeout=timeout).stdout.strip()


def _probe_audio(deadline):
    sink = _pactl(deadline, "get-default-sink")
    sources = json.loads(_pactl(deadline, "--format=json", "list", "sources"))
    try:
        preferred = _pactl(deadline, "get-default-source")
    except subprocess.CalledProcessError:
        preferred = None
    playback, mic = select_capture_targets(sink, sources, preferred)
    if not playback or not mic:
        return "Fail", tr("Could not find both the playback monitor and a physical microphone.")

    with ExitStack() as captures:
        processes = {}
        for target in (playback, mic):
            process = subprocess.Popen(recorder_command(target), stdout=subprocess.PIPE,
                                       stderr=subprocess.DEVNULL)
            processes[target] = process
            captures.callback(_stop_sample, process)
        sample_end = min(monotonic() + 1.2, deadline - 0.4)
        with ThreadPoolExecutor(max_workers=2) as workers:
            results = {target: workers.submit(_read_sample, process, sample_end)
                       for target, process in processes.items()}
            for label, target in (("Playback", playback), ("Microphone", mic)):
                if len(results[target].result()) < SAMPLE_RATE:
                    return "Fail", tr("{source} did not deliver enough PCM data.").format(source=tr(label))

    microphone = next(entry for entry in sources if entry["name"] == mic)
    volumes = []
    for channel in microphone.get("volume", {}).values():
        try:
            volumes.append(int(channel["value_percent"].rstrip("%")))
        except (ValueError, KeyError, TypeError, AttributeError):
            continue
    mic_volume_pct = max(volumes) if volumes else None
    if microphone.get("mute"):
        return "Warn", tr("Both sources captured audio. The microphone is muted.")
    if mic_volume_pct is None:
        return "Warn", tr("Both sources captured audio. Microphone volume is unavailable.")
    message = tr("Both sources captured audio. Microphone volume is {volume}%.").format(volume=mic_volume_pct)
    return ("Warn" if mic_volume_pct < 45 else "Pass"), message


def _read_sample(process, sample_end):
    try:
        data, _ = process.communicate(timeout=max(0, sample_end - monotonic()))
        return data
    except subprocess.TimeoutExpired:
        return _stop_sample(process)


def _stop_sample(process):
    if process.poll() is None:
        process.terminate()
    try:
        data, _ = process.communicate(timeout=0.12)
    except subprocess.TimeoutExpired:
        process.kill()
        data, _ = process.communicate()
    return data


def _provider_check(name, key, settings, deadline, on_usage):
    if not key and (name == "Groq" or settings["answer_backend"] == "api"):
        return "Warn", tr("No API key saved for this check.")
    started = monotonic()
    timeout = min(1.5, (deadline - started) / 4)
    if timeout <= 0:
        return "Fail", tr("The pre-flight check timed out.")
    try:
        if name == "Groq":
            with GroqSttClient(key, timeout=timeout, on_usage=on_usage) as client:
                client.test()
            provider = "Groq"
        elif settings["answer_backend"] == "api":
            with GeminiStreamClient(key, timeout=timeout, on_usage=on_usage) as client:
                client.test(settings["gemini_model"])
            provider = "Gemini"
        else:
            client = CliStreamClient(settings)
            provider = client.test(timeout=timeout)
    except AiError as error:
        return "Fail", str(error)
    return "Pass", tr("{provider} responded in {ms} ms.").format(
        provider=provider, ms=round((monotonic() - started) * 1000))


def run_preflight(dbus_client, store, on_step, on_done, *, on_usage=None):
    """Start a dry run on the GTK thread and report results there within ten seconds."""
    deadline = monotonic() + 10
    pending = set(_CHECKS)

    def complete(name, state, detail):
        if name in pending:
            pending.remove(name)
            on_step(tr(name), tr(state), detail)
            if not pending:
                GLib.source_remove(timer)
                on_done()
        return GLib.SOURCE_REMOVE

    def timed_out():
        for name in _CHECKS:
            if name in pending:
                on_step(tr(name), tr("Fail"), tr("The pre-flight check timed out."))
        pending.clear()
        on_done()
        return GLib.SOURCE_REMOVE

    timer = GLib.timeout_add(10_000, timed_out)
    daemon_results = {}

    def daemon(method, value, error):
        try:
            daemon_results[method] = json.loads(value) if not error else {}
        except (ValueError, TypeError):
            daemon_results[method] = {}
        if len(daemon_results) == 2:
            status, viewport = (daemon_results[name] for name in ("GetStatus", "GetViewportBudget"))
            budget = viewport.get("budget") if isinstance(viewport, dict) else None
            good = (isinstance(status, dict) and status.get("mutter_patch_active") is True
                    and isinstance(budget, dict) and bool(budget.get("max_visible_lines")))
            complete(_CHECKS[0], "Pass" if good else "Fail", tr(
                "Mutter patch and teleprompter viewport are active." if good else
                "Could not confirm the Mutter patch or teleprompter viewport."))

    if dbus_client.connected:
        for method in ("GetStatus", "GetViewportBudget"):
            dbus_client.call(method, callback=lambda v, e, name=method: daemon(name, v, e), timeout=2000)
    else:
        complete(_CHECKS[0], "Fail", tr("The GNOME Shell extension is disconnected."))

    def local_checks():
        try:
            state, message = _probe_audio(min(deadline, monotonic() + 4))
        except (OSError, subprocess.SubprocessError, ValueError, TypeError, KeyError, AttributeError):
            state, message = "Fail", tr("Could not complete the PipeWire capture check.")
        GLib.idle_add(complete, _CHECKS[1], state, message)
        available = vosk_available()
        GLib.idle_add(complete, _CHECKS[2], "Pass" if available else "Warn", tr(
            "Vosk is available." if available else "Vosk or its offline model is unavailable."))

    def check_provider(index, name, key_name):
        try:
            settings, keys = store.load_settings(), store.load_secrets()
            result = _provider_check(name, keys[key_name], settings, deadline, on_usage)
        except (OSError, ValueError, RuntimeError):
            result = "Fail", tr("Could not check the selected AI provider.")
        GLib.idle_add(complete, _CHECKS[index], *result)

    Thread(target=local_checks, daemon=True).start()
    for spec in ((3, "Groq", "groq_api_key"), (4, "Answer", "gemini_api_key")):
        Thread(target=check_provider, args=spec, daemon=True).start()
