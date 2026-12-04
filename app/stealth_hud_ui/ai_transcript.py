"""Transcript formatting, secret redaction, atomic export, and interview review helpers."""
from datetime import datetime
import os
from pathlib import Path
import tempfile

from .ai_backends import CliStreamClient
from .ai_clients import AiError, GeminiStreamClient
from .ai_prompts import REVIEW_SYSTEM_PROMPT
from .language import tr

MAX_SESSION_LOG = 500
MAX_REVIEW_CHARS = 32000
DEFAULT_TRANSCRIPTS_DIR = Path.home() / "Documents" / "Ekhfini-Transcripts"
OMITTED_NOTE = "[Earlier turns omitted for length]"


def format_transcript_markdown(entries, title="Ekhfini Interview Transcript"):
    lines = [f"# {title}"]
    for entry in entries:
        lines.append(f"\n## {entry['time']} — {entry['speaker']}\n\n{entry['text']}")
    return "\n".join(lines) + "\n"


def review_transcript(entries):
    items = [f"[{entry['time']}] {entry['speaker']}: {entry['text']}" for entry in entries]
    text = "\n".join(items)
    if len(text) <= MAX_REVIEW_CHARS:
        return text
    remaining = MAX_REVIEW_CHARS - len(OMITTED_NOTE) - 2
    kept = []
    for item in reversed(items):
        needed = len(item) + bool(kept)
        if needed > remaining:
            if not kept:
                kept.append(item[-remaining:])
            break
        kept.append(item)
        remaining -= needed
    return OMITTED_NOTE + "\n\n" + "\n".join(reversed(kept))


def redact_secrets(text, secret_values):
    for secret in secret_values:
        if secret:
            text = text.replace(secret, "[REDACTED]")
    return text


def save_markdown(text, prefix, directory=None):
    directory = Path(directory or DEFAULT_TRANSCRIPTS_DIR)
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y-%m-%d-%H%M%S")
    fd, temporary = tempfile.mkstemp(prefix=".ekhfini-", dir=directory)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        number = 1
        while True:
            suffix = f"-{number}" if number > 1 else ""
            path = directory / f"{prefix}-{stamp}{suffix}.md"
            try:
                os.link(temporary, path)
                return path
            except FileExistsError:
                number += 1
    finally:
        Path(temporary).unlink(missing_ok=True)


def generate_review_text(entries, settings, keys, on_usage=None, cancel_event=None):
    secret_values = keys.values()
    sanitized = [{**entry, "text": redact_secrets(entry["text"], secret_values)} for entry in entries]
    text = review_transcript(sanitized)
    if settings.get("answer_backend", "api") != "api":
        return CliStreamClient(settings).generate_text(REVIEW_SYSTEM_PROMPT, text, cancel_event=cancel_event)
    key = keys["gemini_api_key"]
    if not key:
        raise AiError(tr("Save your Gemini API key before requesting a review."))
    if cancel_event is not None and cancel_event.is_set():
        return ""
    with GeminiStreamClient(key, on_usage=on_usage) as client:
        try:
            return client.generate_text(REVIEW_SYSTEM_PROMPT, text, settings["gemini_model"])
        except AiError as error:
            fallback = settings["fallback_gemini_model"]
            if (not error.retryable or not fallback or fallback == settings["gemini_model"]
                    or (cancel_event is not None and cancel_event.is_set())):
                raise
            return client.generate_text(REVIEW_SYSTEM_PROMPT, text, fallback)
