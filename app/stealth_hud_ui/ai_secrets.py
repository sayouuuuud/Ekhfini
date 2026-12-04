"""Private settings and credentials for the AI companion."""
from datetime import UTC, datetime
import fcntl
import json
import math
import os
from pathlib import Path
import re
import shlex
import stat
import tempfile

from gi.repository import GLib

from .language import tr

CLI_BACKENDS = ("codex_cli", "antigravity_cli", "custom_cli")
ANSWER_BACKENDS = ("api", *CLI_BACKENDS)

DEFAULT_AI_SETTINGS = {
    "ai_mode": "interview",
    "answer_backend": "api",
    "cli_command_template": "",
    "cli_model": "",
    "cli_models": {backend: "" for backend in CLI_BACKENDS},
    "gemini_model": "gemini-2.5-flash",
    "fallback_gemini_model": "gemini-2.5-flash-lite",
    "groq_fallback_enabled": True,
    "groq_chat_model": "openai/gpt-oss-20b",
    "answer_style": "concise",
    "english_level": "b1_b2",
    "show_question_simplifier": True,
    "simplifier_language": "en",
    "groq_stt_model": "whisper-large-v3-turbo",
    "language": "en",
    "trigger_mode": "auto",
    "listen_user_mic": True,
    "auto_show_hud": True,
    "voice_follow_enabled": True,
    "reading_wpm": 145,
    "silence_ms": 750,
    "vad_threshold": 0.015,
    "max_history_turns": 12,
    "interview_context": "",
    "context_file": None,
    "role_notes_file": None,
}
DEFAULT_KEYS = {"groq_api_key": "", "gemini_api_key": ""}
MAX_PROFILE_CHARS = 48_000
MAX_ROLE_NOTES_CHARS = 32_000
MAX_CONTEXT = MAX_PROFILE_CHARS + MAX_ROLE_NOTES_CHARS
MAX_GROQ_CONTEXT = 16_000
MAX_CONTEXT_BYTES = 512 * 1024
ANSWER_STYLES = ("cues", "concise", "star", "technical")
ENGLISH_LEVELS = ("b1_b2", "natural_c1")
SIMPLIFIER_LANGUAGES = ("en", "ar")
AI_MODES = ("interview", "assessment")
GROQ_RATE_HEADERS = tuple(f"x-ratelimit-{field}-{unit}"
                         for unit in ("requests", "tokens")
                         for field in ("remaining", "limit", "reset"))


def valid_model(model):
    return isinstance(model, str) and re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,127}", model) is not None


def valid_groq_chat_model(model):
    return isinstance(model, str) and re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_./-]{0,127}", model) is not None


def valid_key(key):
    return isinstance(key, str) and len(key) <= 512 and all(32 < ord(char) < 127 for char in key)


def _valid_context_path(path):
    if path is None:
        return True
    if (not isinstance(path, str) or not 0 < len(path) <= 4096
            or "\0" in path or not (Path(path).is_absolute() or path.startswith("~/"))):
        return False
    try:
        path.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def read_context_file(path, max_chars=MAX_CONTEXT) -> str:
    try:
        # Nonblocking open lets us reject named pipes without waiting for a writer.
        fd = os.open(Path(path).expanduser(), os.O_RDONLY | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode):
                raise ValueError(tr("Could not read the selected context file."))
            if info.st_size > MAX_CONTEXT_BYTES:
                raise ValueError(tr("The selected context file exceeds 512 KiB."))
            data = stream.read(MAX_CONTEXT_BYTES + 1)
    except FileNotFoundError:
        raise ValueError(tr("The selected context file was not found.")) from None
    except (OSError, RuntimeError):
        raise ValueError(tr("Could not read the selected context file.")) from None

    if len(data) > MAX_CONTEXT_BYTES:
        raise ValueError(tr("The selected context file exceeds 512 KiB."))
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise ValueError(tr("The selected context file must be UTF-8 text.")) from None
    if re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", text):
        raise ValueError(tr("The selected context file must be UTF-8 text."))
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    return text if max_chars is None else text[:max_chars].rstrip()


def _valid_cli_model_name(model):
    if not isinstance(model, str) or len(model) > 128 or model.startswith("-") or any(ord(char) < 32 for char in model):
        return False
    try:
        model.encode("utf-8")
    except UnicodeError:
        return False
    return True


def active_cli_model(settings):
    backend = settings.get("answer_backend", "api")
    if backend == "api":
        return ""
    cli_models = settings.get("cli_models")
    if isinstance(cli_models, dict):
        selected = cli_models.get(backend, "")
        if isinstance(selected, str) and selected:
            return selected
        if any(isinstance(v, str) and v for v in cli_models.values()):
            return ""
    legacy = settings.get("cli_model", "")
    return legacy if isinstance(legacy, str) else ""


def _valid_cli_settings(settings):
    template = settings["cli_command_template"]
    model = settings["cli_model"]
    cli_models = settings.get("cli_models")
    if (settings["answer_backend"] not in ANSWER_BACKENDS
            or not isinstance(template, str) or len(template) > 4096 or "\0" in template
            or not _valid_cli_model_name(model)
            or not isinstance(cli_models, dict)
            or not set(cli_models).issubset(CLI_BACKENDS)
            or not all(_valid_cli_model_name(value) for value in cli_models.values())):
        return False
    try:
        template.encode("utf-8")
        return not template or bool(shlex.split(template))
    except (ValueError, UnicodeError):
        return False


def _validate_settings(settings):
    return (
        _valid_cli_settings(settings)
        and settings["ai_mode"] in AI_MODES
        and valid_model(settings["gemini_model"])
        and (settings["fallback_gemini_model"] == "" or valid_model(settings["fallback_gemini_model"]))
        and type(settings["groq_fallback_enabled"]) is bool
        and valid_groq_chat_model(settings["groq_chat_model"])
        and settings["answer_style"] in ANSWER_STYLES
        and settings["english_level"] in ENGLISH_LEVELS
        and type(settings["show_question_simplifier"]) is bool
        and settings["simplifier_language"] in SIMPLIFIER_LANGUAGES
        and settings["groq_stt_model"] in ("whisper-large-v3-turbo", "whisper-large-v3")
        and isinstance(settings["language"], str)
        and re.fullmatch(r"[a-z]{2}", settings["language"]) is not None
        and settings["trigger_mode"] in ("auto", "manual")
        and type(settings["listen_user_mic"]) is bool
        and type(settings["auto_show_hud"]) is bool
        and type(settings["voice_follow_enabled"]) is bool
        and type(settings["reading_wpm"]) is int
        and 90 <= settings["reading_wpm"] <= 220
        and type(settings["silence_ms"]) is int
        and 400 <= settings["silence_ms"] <= 2000
        and type(settings["vad_threshold"]) in (int, float)
        and 0 < settings["vad_threshold"] <= 1
        and type(settings["max_history_turns"]) is int
        and 2 <= settings["max_history_turns"] <= 40
        and isinstance(settings["interview_context"], str)
        and len(settings["interview_context"]) <= MAX_ROLE_NOTES_CHARS
        and _valid_context_path(settings["context_file"])
        and _valid_context_path(settings["role_notes_file"])
    )


class AiStore:
    def __init__(self, directory=None):
        self.directory = Path(directory or Path(GLib.get_user_config_dir()) / "stealth-hud")
        self.secrets_path = self.directory / "ai_secrets.json"
        self.settings_path = self.directory / "ai_settings.json"
        self.usage_path = self.directory / "ai_usage.json"

    @staticmethod
    def _load(path, defaults):
        try:
            with path.open(encoding="utf-8") as stream:
                data = json.load(stream)
        except FileNotFoundError:
            return defaults.copy()
        if not isinstance(data, dict):
            raise ValueError("Invalid AI Companion file")
        return {**defaults, **data}

    def _write(self, path, data):
        self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=self.directory,
                                         prefix=".ai-", delete=False) as stream:
            temporary = Path(stream.name)
            try:
                os.fchmod(stream.fileno(), 0o600)
                json.dump(data, stream, ensure_ascii=False, indent=2, allow_nan=False)
                stream.write("\n")
                stream.flush()
                os.fsync(stream.fileno())
                os.replace(temporary, path)
            finally:
                temporary.unlink(missing_ok=True)

    def load_secrets(self):
        data = self._load(self.secrets_path, DEFAULT_KEYS)
        keys = {name: data[name] for name in DEFAULT_KEYS}
        if not all(map(valid_key, keys.values())):
            raise ValueError("Invalid AI Companion keys")
        return keys

    def save_secrets(self, groq_key, gemini_key):
        keys = {"groq_api_key": groq_key.strip(), "gemini_api_key": gemini_key.strip()}
        if not all(map(valid_key, keys.values())):
            raise ValueError("Invalid AI Companion keys")
        self._write(self.secrets_path, keys)

    def load_settings(self):
        try:
            with self.settings_path.open(encoding="utf-8") as stream:
                raw = json.load(stream)
        except FileNotFoundError:
            raw = {}
        if not isinstance(raw, dict):
            raise ValueError("Invalid AI Companion file")
        defaults = {**DEFAULT_AI_SETTINGS, "cli_models": DEFAULT_AI_SETTINGS["cli_models"].copy()}
        if "job_context_file" in raw:
            raw.setdefault("role_notes_file", raw.pop("job_context_file"))
        settings = {**defaults, **raw}
        raw_models = raw.get("cli_models")
        merged_models = {**DEFAULT_AI_SETTINGS["cli_models"], **(raw_models if isinstance(raw_models, dict) else {})}
        if "cli_models" not in raw and isinstance(raw.get("cli_model"), str) and raw["cli_model"]:
            backend = settings.get("answer_backend", "api")
            if backend in merged_models:
                merged_models[backend] = raw["cli_model"]
        settings["cli_models"] = merged_models
        if not _validate_settings(settings):
            raise ValueError("Invalid AI Companion settings")
        return settings

    def save_settings(self, patch):
        current = self.load_settings()
        patch = dict(patch)
        if "job_context_file" in patch:
            patch.setdefault("role_notes_file", patch.pop("job_context_file"))
        if isinstance(patch.get("cli_models"), dict):
            patch["cli_models"] = {**current["cli_models"], **patch["cli_models"]}
        settings = {**current, **patch}
        if not _validate_settings(settings):
            raise ValueError("Invalid AI Companion settings")
        self._write(self.settings_path, settings)
        return settings

    def load_usage(self):
        today = datetime.now(UTC).date().isoformat()
        empty = {"date_utc": today, "groq_audio_seconds": 0.0, "groq_headers": {},
                 "gemini_requests": 0, "retry_after": {}}
        try:
            data = self._load(self.usage_path, empty)
        except (OSError, ValueError):
            return empty
        audio, requests = data["groq_audio_seconds"], data["gemini_requests"]
        if (data["date_utc"] != today or type(audio) not in (float, int)
                or not 0 <= audio <= 1e12 or not math.isfinite(audio)
                or type(requests) is not int or requests < 0):
            return empty
        for name in ("groq_headers", "retry_after"):
            if not isinstance(data[name], dict):
                data[name] = {}
        return data

    def record_usage(self, provider, *, headers=None, audio_seconds=0, requested=False, retry_after=None):
        self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        # Lock the directory to serialize updates even across concurrent app processes.
        fd = os.open(self.directory, os.O_RDONLY | os.O_DIRECTORY)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            usage = self.load_usage()
            if provider == "Groq":
                if headers:
                    usage["groq_headers"] = headers
                usage["groq_audio_seconds"] += audio_seconds
            if provider == "Gemini" and requested:
                usage["gemini_requests"] += 1
            if retry_after is not None:
                usage["retry_after"][provider] = retry_after
            self._write(self.usage_path, usage)
        finally:
            os.close(fd)
