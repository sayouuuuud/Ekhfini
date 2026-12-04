"""Core AI Companion checks with in-memory HTTP and fake CLI executables."""
from collections import deque
from datetime import UTC, datetime
import json
from pathlib import Path
from queue import Queue
import shlex
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Event, Thread, get_ident
from time import monotonic
import unittest
from unittest.mock import Mock, patch

import httpx
from stealth_hud_ui import app as _app  # Pin the desktop GI versions.
from gi.repository import GLib
from stealth_hud_ui.ai_audio import pcm_to_wav_bytes
from stealth_hud_ui.ai_backends import CliStreamClient
from stealth_hud_ui.ai_clients import AiError, GeminiStreamClient, GroqChatClient, GroqSttClient
from stealth_hud_ui.ai_companion import AiCompanionService
from stealth_hud_ui.ai_preflight import _probe_audio, run_preflight
from stealth_hud_ui.ai_prompts import (
    REFINE_MODES, build_refine_prompt, is_backchannel, is_candidate_echo, normalize_words,
)
from stealth_hud_ui.ai_secrets import AiStore, DEFAULT_AI_SETTINGS
from stealth_hud_ui.ai_transcript import generate_review_text


class ArabicAndRefineTests(unittest.TestCase):
    def test_unicode_questions_backchannels_and_echo(self):
        self.assertEqual(normalize_words("إِلى مَـدْرَسَة آدَم, don't_stop"), ["الي", "مدرسه", "ادم", "don't", "stop"])
        self.assertTrue(is_backchannel("أيوه، شُكراً"))
        self.assertFalse(is_backchannel("أيوه؟"))
        self.assertFalse(is_backchannel("Okay?"))
        candidate = normalize_words("بَنَيْتُ خِدْمَة سريعة مع PipeWire")
        turns = deque([(100, set(candidate), " ".join(candidate))])
        self.assertTrue(is_candidate_echo("بنيت خدمة سريعة مع PipeWire", turns, now=103))
        self.assertFalse(is_candidate_echo("كيف يعمل PipeWire مع GNOME؟", turns, now=103))
        self.assertFalse(is_candidate_echo("بنيت خدمة سريعة مع PipeWire", turns, now=120))

    def test_refine_prompts(self):
        for mode, cue in zip(REFINE_MODES, ("one or two", "trade-offs", "strictly"), strict=True):
            with self.subTest(mode=mode):
                prompt, turns = build_refine_prompt(mode, "Old answer", {"max_visible_lines": 3},
                                                   "My notes", "interview")
                self.assertIn(cue, prompt)
                self.assertIn("My notes", prompt)
                self.assertIn("3 lines", prompt)
                self.assertIn("Old answer", turns[-1]["text"])

    def test_refine_replaces_stream_and_uses_saved_backend_without_audio(self):
        with TemporaryDirectory() as directory:
            store = AiStore(directory)
            store.save_settings({"answer_backend": "custom_cli", "cli_command_template": "/bin/cat",
                                 "interview_context": "Candidate notes"})
            bus = Mock(connected=True)
            service = AiCompanionService(bus, store, Mock(), Mock())
            service.budget = {"budget": {"max_visible_lines": 2}}
            service._log_turn("AI Answer", "Completed answer")
            with patch.object(service, "_watch_answers"):
                service.refine_last_answer("shorter")
                session = service._vision_session
                first = session.answers.get_nowait()
                self.assertEqual(first.cli.backend, "custom_cli")
                self.assertFalse(service.running)
                self.assertIn("Completed answer", first.contents[0]["parts"][0]["text"])
                service.current_stream_id, service.current_stream_text = first.stream_id, "Latest partial"
                service.refine_last_answer("deeper")
                second = session.answers.get_nowait()
                self.assertTrue(first.cancelled.is_set())
                bus.call.assert_called_once_with("AppendStreamChunk", "(ssb)", (first.stream_id, "", True))
                self.assertIn("Latest partial", second.contents[0]["parts"][0]["text"])
                service.refine_last_answer("unknown")
                self.assertIs(service._answer, second)
                service.shutdown()
            self.assertTrue(second.cancelled.is_set())

    def test_screen_and_review_use_cli_without_gemini_key(self):
        with TemporaryDirectory() as directory:
            store = AiStore(directory)
            store.save_settings({"answer_backend": "custom_cli",
                                 "cli_command_template": "/bin/cat --image {image_path}"})
            bus = Mock(connected=True)
            bus.call.side_effect = lambda _method, **kwargs: kwargs["callback"]("/mock.png", None)
            service = AiCompanionService(bus, store, Mock(), Mock())
            service.budget = {"budget": {"max_visible_lines": 2}}
            with patch.object(service, "_watch_answers"), patch.object(service, "_read_ai_capture", return_value=b"PNG"):
                service.solve_screen()
                answer = service._vision_session.answers.get_nowait()
                self.assertEqual(answer.cli.backend, "custom_cli")
                self.assertEqual(answer.image_png, b"PNG")
                self.assertFalse(service.running)
            with patch("stealth_hud_ui.ai_transcript.CliStreamClient") as cli:
                cli.return_value.generate_text.return_value = "Review"
                entries = [{"time": "00:00:00", "speaker": "You", "text": "Hello"}]
                result = generate_review_text(entries, store.load_settings(), store.load_secrets())
                self.assertEqual(result, "Review")
                self.assertIn("Hello", cli.return_value.generate_text.call_args.args[1])


class QuotaTests(unittest.TestCase):
    def test_headers_429_usage_permissions_and_utc_reset(self):
        with TemporaryDirectory() as directory:
            store = AiStore(directory)
            headers = {
                "x-ratelimit-remaining-requests": "3",
                "x-ratelimit-limit-requests": "10",
                "x-ratelimit-reset-requests": "2m59.56s",
                "x-ratelimit-remaining-tokens": "394",
                "x-ratelimit-limit-tokens": "500",
                "x-ratelimit-reset-tokens": "1.5s",
                "authorization": "Never store this",
            }
            def respond(request):
                if request.url.path.endswith("/transcriptions"):
                    return httpx.Response(200, headers=headers, json={"text": "Hello"})
                return httpx.Response(429, headers={**headers, "retry-after": "6"})
            real_client = httpx.Client
            transport = httpx.MockTransport(respond)
            with patch.object(httpx, "Client", side_effect=lambda **kw: real_client(transport=transport, **kw)):
                with GroqSttClient("groq-private", on_usage=store.record_usage) as stt:
                    stt.transcribe(pcm_to_wav_bytes([b"\0\0" * 16000]))
                with GroqChatClient("groq-private", on_usage=store.record_usage) as chat:
                    with self.assertRaises(AiError) as raised:
                        list(chat.stream_answer([]))
                    self.assertTrue(raised.exception.retryable)
                with GeminiStreamClient("gemini-private", on_usage=store.record_usage) as gemini:
                    with self.assertRaises(AiError):
                        gemini.test("gemini-2.5-flash")
                    with self.assertRaises(AiError):
                        list(gemini.stream_answer("system", []))
            snapshot = store.load_usage()
            self.assertEqual(snapshot["groq_audio_seconds"], 1)
            self.assertEqual(snapshot["gemini_requests"], 2)
            self.assertEqual(snapshot["retry_after"], {"Groq": "6", "Gemini": "6"})
            self.assertEqual(snapshot["groq_headers"], {k: v for k, v in headers.items() if k != "authorization"})
            self.assertEqual(store.usage_path.stat().st_mode & 0o777, 0o600)
            self.assertNotIn("private", store.usage_path.read_text())
            with patch("stealth_hud_ui.ai_secrets.datetime") as clock:
                clock.now.return_value = datetime(2100, 1, 1, tzinfo=UTC)
                self.assertEqual(store.load_usage()["groq_audio_seconds"], 0)
                self.assertEqual(store.load_usage()["gemini_requests"], 0)
                store.record_usage("Gemini", requested=True)
                self.assertEqual(store.load_usage()["date_utc"], "2100-01-01")
                self.assertEqual(store.load_usage()["gemini_requests"], 1)
                self.assertEqual(store.load_usage()["groq_headers"], {})


class CliTests(unittest.TestCase):
    def cli(self, code, args="", backend="custom_cli"):
        command = f"{shlex.quote(sys.executable)} -u -c {shlex.quote(code)} {args}".rstrip()
        return CliStreamClient({**DEFAULT_AI_SETTINGS, "answer_backend": backend, "cli_command_template": command})

    def test_text_and_empty_working_directory(self):
        code = """
import os, sys
assert not os.listdir()
assert 'Question' in sys.stdin.read()
print('أهلاً')
print('hello')
"""
        cli = self.cli(code, "--model {model} --image={image_path}")
        real_popen = subprocess.Popen

        def spawn(*args, **kwargs):
            self.assertTrue(Path(kwargs["cwd"]).is_dir())
            self.assertFalse(kwargs["shell"])
            self.assertNotIn("--model", args[0])
            self.assertFalse(any("--image" in arg for arg in args[0]))
            return real_popen(*args, **kwargs)

        with patch("stealth_hud_ui.ai_backends.subprocess.Popen", side_effect=spawn) as runner:
            self.assertEqual(cli.generate_text("System", "Question"), "أهلاً\nhello")
        self.assertFalse(Path(runner.call_args.kwargs["cwd"]).exists())

    def test_jsonl_and_local_override(self):
        events = [
            {"type": "item.completed", "item": {"type": "reasoning", "text": "Ignore"}},
            {"type": "item.completed", "item": {"type": "agent_message", "text": "One "}},
            {"delta": {"content": [{"type": "output_text", "text": "two"}]}},
            {"event": "step_update", "step_update": {"text_delta": " three"}},
        ]
        lines = "\n".join(map(json.dumps, events))
        preset = {"stream_format": "jsonl", "jsonl_text_keys": ["item.text", "delta", "step_update.text_delta"],
                  "verified_on_host": True}
        with patch.dict("stealth_hud_ui.ai_backends.LOCAL_CLI_PRESETS", {"custom_cli": preset}):
            cli = self.cli(f"print({lines!r})")
        self.assertTrue(cli.preset["verified_on_host"])
        self.assertEqual(cli.generate_text("System", "Question"), "One two three")

    def test_codex_tools_disabled_and_optional_flags(self):
        settings = {**DEFAULT_AI_SETTINGS, "answer_backend": "codex_cli"}
        with patch("stealth_hud_ui.ai_backends._resolve_binary", return_value="/bin/codex"):
            cli = CliStreamClient(settings)
            values = {"model": "", "image_path": "", "system_prompt": "", "prompt": ""}
            args = cli._command(values)
            self.assertIn("shell_tool", args)
            self.assertIn("unified_exec", args)
            self.assertIn("read-only", args)
            self.assertIn("--ignore-user-config", args)
            self.assertNotIn("-m", args)
            self.assertNotIn("--image", args)
            command = "codex exec --dangerously-bypass-approvals-and-sandbox -"
            with self.assertRaises(AiError):
                CliStreamClient({**settings, "cli_command_template": command})._command(values)

    def test_antigravity_requires_its_official_deny_rules(self):
        settings = {**DEFAULT_AI_SETTINGS, "answer_backend": "antigravity_cli"}
        with TemporaryDirectory() as directory, patch("stealth_hud_ui.ai_backends.Path.home",
                                                      return_value=Path(directory)), patch(
                "stealth_hud_ui.ai_backends._resolve_binary", return_value="/bin/agy"):
            cli = CliStreamClient(settings)
            with self.assertRaisesRegex(AiError, "deny rules"):
                cli.check_ready()
            policy = Path(directory) / ".gemini/antigravity-cli/settings.json"
            policy.parent.mkdir(parents=True)
            policy.write_text(json.dumps({"permissions": {"deny": ["command(*)", "read_file(*)", "write_file(*)"]}}))
            values = {"model": "", "image_path": "", "system_prompt": "", "prompt": "question"}
            args = cli._command(values)
            self.assertIn("--mode=plan", args)
            self.assertIn("--sandbox", args)
            self.assertIn("--print=question", args)
            self.assertFalse(cli.supports_vision)

    def test_image_is_private_and_cancel_kills_then_unlinks_prompt_input(self):
        code = """
from pathlib import Path
import signal, sys, time
file = Path(sys.argv[1])
assert file.stat().st_mode & 0o777 == 0o600
assert file.read_bytes() == b'PNG'
signal.signal(signal.SIGTERM, signal.SIG_IGN)
print('started', flush=True)
time.sleep(8)
"""
        cancel = Event()
        ready = Queue()
        cli = self.cli(code, "{image_path}")
        with TemporaryDirectory() as directory, patch("stealth_hud_ui.ai_backends.GLib.get_user_runtime_dir",
                                                      return_value=directory):
            real_popen = subprocess.Popen
            with patch("stealth_hud_ui.ai_backends.subprocess.Popen", wraps=real_popen) as launch:
                stream = cli.stream_answer("System", [], cancel_event=cancel, image_png_bytes=b"PNG")
                def consume():
                    try:
                        for text in stream:
                            ready.put(text)
                    except Exception as error:
                        ready.put(error)
                worker = Thread(target=consume, daemon=True)
                worker.start()
                try:
                    self.assertEqual(ready.get(timeout=2), "started\n")
                    self.assertEqual(len(list(Path(directory).iterdir())), 1)
                finally:
                    begin = monotonic()
                    cancel.set()
                    worker.join(timeout=1)
                self.assertFalse(worker.is_alive())
                self.assertLess(monotonic() - begin, 0.3)
                self.assertEqual(list(Path(directory).iterdir()), [])
                self.assertFalse(Path(launch.call_args.kwargs["cwd"]).exists())
                self.assertTrue(ready.empty())

    def test_binary_auto_discovery_and_manual_paths(self):
        with TemporaryDirectory() as directory:
            home = Path(directory)
            local_bin = home / ".local" / "bin"
            local_bin.mkdir(parents=True)
            agy_bin = local_bin / "agy"
            agy_bin.write_text("#!/bin/sh\necho ok\n", encoding="utf-8")
            agy_bin.chmod(0o755)
            custom_dir = home / "tools"
            custom_dir.mkdir()
            manual_bin = custom_dir / "my-cli"
            manual_bin.write_text("#!/bin/sh\necho custom\n", encoding="utf-8")
            manual_bin.chmod(0o755)

            with patch.dict("os.environ", {"HOME": str(home), "PATH": "/usr/bin:/bin"}), patch(
                    "stealth_hud_ui.ai_backends.LOCAL_CLI_PRESETS", {}), patch(
                    "stealth_hud_ui.ai_backends.Path.home", return_value=home):
                cli = CliStreamClient({**DEFAULT_AI_SETTINGS, "answer_backend": "antigravity_cli"})
                self.assertTrue(cli.available)
                self.assertEqual(cli.executable, str(agy_bin))

                tilde_cli = CliStreamClient({**DEFAULT_AI_SETTINGS, "answer_backend": "custom_cli",
                                             "cli_command_template": "~/tools/my-cli --flag"})
                self.assertTrue(tilde_cli.available)
                self.assertEqual(tilde_cli.executable, str(manual_bin))

                abs_cli = CliStreamClient({**DEFAULT_AI_SETTINGS, "answer_backend": "custom_cli",
                                           "cli_command_template": f"{manual_bin} --flag"})
                self.assertTrue(abs_cli.available)
                self.assertEqual(abs_cli.executable, str(manual_bin))

                missing_cli = CliStreamClient({**DEFAULT_AI_SETTINGS, "answer_backend": "custom_cli",
                                               "cli_command_template": "definitely-missing-ekhfini-bin"})
                self.assertFalse(missing_cli.available)
                self.assertIsNone(missing_cli.executable)
                with self.assertRaises(AiError):
                    missing_cli.check_ready()


class PreflightTests(unittest.TestCase):
    def test_capture_probes_both_sources_and_warns_for_low_microphone_volume(self):
        sources = [{"name": "alsa_output.monitor"},
                   {"name": "alsa_input", "mute": False, "volume": {"mono": {"value_percent": "42%"}}}]
        responses = ["alsa_output", json.dumps(sources), "alsa_input"]
        processes = []

        real_popen = subprocess.Popen

        def spawn(command, **kwargs):
            processes.append(command)
            return real_popen([sys.executable, "-c", "import sys; sys.stdout.buffer.write(b'0' * 32000)"], **kwargs)

        with patch("stealth_hud_ui.ai_preflight._pactl", side_effect=responses), patch(
                "stealth_hud_ui.ai_preflight.subprocess.Popen", side_effect=spawn):
            state, message = _probe_audio(monotonic() + 3)
        self.assertEqual(state, "Warn")
        self.assertIn("42%", message)
        self.assertIn("alsa_output", processes[0])
        self.assertIn("stream.capture.sink", " ".join(processes[0]))
        self.assertIn("alsa_input", processes[1])


    def test_completion_and_callbacks_are_dispatched_on_glib_thread(self):
        thread = get_ident()
        checks = []
        done = []
        bus = Mock(connected=True)
        bus.call.side_effect = lambda method, callback, timeout: callback(json.dumps(
            {"mutter_patch_active": True} if method == "GetStatus" else {"budget": {"max_visible_lines": 2}}
        ), None)
        store = Mock()
        store.load_settings.return_value = DEFAULT_AI_SETTINGS
        store.load_secrets.return_value = {"groq_api_key": "", "gemini_api_key": ""}
        with patch("stealth_hud_ui.ai_preflight._probe_audio", return_value=("Warn", "Low mic")), patch(
                "stealth_hud_ui.ai_preflight.vosk_available", return_value=True):
            run_preflight(bus, store, lambda *result: checks.append((get_ident(), *result)),
                          lambda: done.append(get_ident()))
            context = GLib.MainContext.default()
            deadline = monotonic() + 2
            while not done and monotonic() < deadline:
                context.iteration(True)
        self.assertEqual(done, [thread])
        self.assertEqual(len(checks), 5)
        self.assertTrue(all(result[0] == thread for result in checks))
        self.assertIn((thread, "Mutter & Daemon", "Pass", "Mutter patch and teleprompter viewport are active."), checks)


if __name__ == "__main__":
    unittest.main(verbosity=2)
