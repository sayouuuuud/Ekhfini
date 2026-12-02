"""Private settings and credentials for the AI companion."""
import json
import os
from pathlib import Path
import re
import tempfile

from gi.repository import GLib

DEFAULT_AI_SETTINGS = {
    "gemini_model": "gemini-2.5-flash",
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
}
DEFAULT_KEYS = {"groq_api_key": "", "gemini_api_key": ""}
MAX_CONTEXT = 8192


def valid_model(model):
    return isinstance(model, str) and re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,127}", model) is not None


def valid_key(key):
    return isinstance(key, str) and len(key) <= 512 and all(32 < ord(char) < 127 for char in key)


def _validate_settings(settings):
    return (
        valid_model(settings["gemini_model"])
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
        and len(settings["interview_context"]) <= MAX_CONTEXT
    )


class AiStore:
    def __init__(self, directory=None):
        self.directory = Path(directory or Path(GLib.get_user_config_dir()) / "stealth-hud")
        self.secrets_path = self.directory / "ai_secrets.json"
        self.settings_path = self.directory / "ai_settings.json"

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
        settings = self._load(self.settings_path, DEFAULT_AI_SETTINGS)
        if not _validate_settings(settings):
            raise ValueError("Invalid AI Companion settings")
        return settings

    def save_settings(self, patch):
        settings = {**self.load_settings(), **patch}
        if not _validate_settings(settings):
            raise ValueError("Invalid AI Companion settings")
        self._write(self.settings_path, settings)
        return settings
