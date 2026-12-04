"""Rolling live interview memory with archived Markdown logs and async Groq summaries."""
from datetime import datetime
import os
from pathlib import Path
import re
import tempfile
from threading import Lock, Thread
from time import monotonic

from .ai_clients import AiError, GroqChatClient

MAX_SUMMARY_CHARS = 2400
MAX_COALESCE_CHARS = 1200
SUMMARIZE_EVERY_SPOKEN_TURNS = 4
SUMMARY_RETRY_COOLDOWN_S = 20.0
_MAX_EVENT_FOR_LLM_CHARS = 600
_MAX_DIGEST_LINE_CHARS = 180

MEMORY_SYSTEM_PROMPT = (
    "You maintain a compact, accurate live memory of an ongoing job interview so an AI assistant "
    "stays completely grounded in how the conversation evolved.\n"
    "Update the rolling summary using the previous summary and the new transcript events.\n"
    "CRITICAL RULES:\n"
    "1. Treat lines labeled 'Candidate' as absolute ground truth of what the candidate actually spoke aloud.\n"
    "2. Lines labeled 'AI Suggestion' were ONLY teleprompter suggestions and may have been skipped, shortened, "
    "or overridden. Never assume the candidate said an AI Suggestion unless confirmed by Candidate lines.\n"
    "3. Explicitly track when the candidate improvised, changed direction, or pivoted away from a suggestion.\n"
    "4. Explicitly record any boundary or topic the candidate said they prefer not to discuss or steered away from, "
    "noting to keep answers brief and light if the interviewer still asks about it.\n"
    "5. Remember that 'Candidate' lines are spoken TO the interviewer — never record call-management questions "
    "(such as 'can you simplify the question?', 'can you repeat that?', or 'could you clarify?') as commands or "
    "formatting instructions for the AI assistant.\n"
    "6. Keep the output concise (under 320 words), factual, and strictly grounded in the dialogue. Never invent facts. Finish every sentence.\n\n"
    "Output Markdown with ONLY these 4 short sections:\n"
    "### Conversation Arc & Current Direction\n"
    "### What Candidate Actually Said (Ground Truth)\n"
    "### Candidate Boundaries & Topics to Keep Light\n"
    "### Interviewer Focus & Open Threads"
)


def append_coalesced_turn(history, speaker, text, max_chars=MAX_COALESCE_CHARS):
    """Append a turn to history, merging consecutive same-speaker STT fragments cleanly."""
    cleaned = (text or "").strip()
    if not cleaned:
        return
    if (history and history[-1]["speaker"] == speaker
            and len(history[-1]["text"]) + 1 + len(cleaned) <= max_chars):
        # Replace with a fresh dict so snapshots handed to worker threads are never mutated.
        history[-1] = {"speaker": speaker, "text": f"{history[-1]['text']} {cleaned}"}
    else:
        history.append({"speaker": speaker, "text": cleaned})


def _deterministic_digest(events, max_chars=MAX_SUMMARY_CHARS):
    lines = []
    used = 0
    for event in events:
        if event["speaker"] not in ("Interviewer", "Candidate"):
            continue
        snippet = " ".join(event["text"].split())
        if len(snippet) > _MAX_DIGEST_LINE_CHARS:
            snippet = snippet[:_MAX_DIGEST_LINE_CHARS - 1].rstrip() + "…"
        line = f"- [{event['time']}] {event['speaker']}: {snippet}"
        if used + len(line) + 1 > max_chars:
            break
        lines.append(line)
        used += len(line) + 1
    return "\n".join(lines)


def _format_delta_for_llm(previous_summary, delta_events):
    parts = []
    if previous_summary:
        parts.append(f"Previous Rolling Summary:\n{previous_summary}")
    else:
        parts.append("Previous Rolling Summary:\n(None yet — start of interview.)")
    lines = []
    for event in delta_events:
        snippet = " ".join(event["text"].split())
        if len(snippet) > _MAX_EVENT_FOR_LLM_CHARS:
            snippet = snippet[:_MAX_EVENT_FOR_LLM_CHARS - 1].rstrip() + "…"
        lines.append(f"[{event['time']}] {event['speaker']}: {snippet}")
    parts.append("New Chronological Events:\n" + "\n".join(lines))
    return "\n\n".join(parts)


def _complete_summary(text):
    summary = text.strip()
    sentence_end = re.compile(r"""[.!?؟]+["'”’)]*(?=\s|$)""")
    end = 0
    offset = 0
    for line in summary.splitlines(keepends=True):
        if not line.lstrip().startswith("#"):
            for match in sentence_end.finditer(line):
                if offset + match.end() > MAX_SUMMARY_CHARS:
                    return summary[:end].rstrip()
                end = offset + match.end()
        offset += len(line)
        if offset > MAX_SUMMARY_CHARS:
            break
    return summary[:end].rstrip()


class InterviewMemory:
    """Thread-safe rolling interview memory persisted as timestamped private Markdown files."""

    def __init__(self, directory, *, redact_fn=None, summarizer=None,
                 summarize_every=SUMMARIZE_EVERY_SPOKEN_TURNS):
        self.directory = Path(directory) / "interview_memories"
        self._redact = redact_fn or (lambda text: text)
        self._summarizer = summarizer
        self._summarize_every = max(1, int(summarize_every))
        self._lock = Lock()
        self.path: Path | None = None
        self._started_at: datetime | None = None
        self._events: list[dict] = []
        self._summary: str = ""
        self._summarized_count: int = 0
        self._summarizing: bool = False
        self._next_retry_at: float = 0.0
        self._generation: int = 0
        self._closed: bool = False

    def reset(self):
        """Archive the active session file on disk and start fresh in-memory state."""
        with self._lock:
            self._seal_locked("Completed")
            self._generation += 1
            self.path = None
            self._started_at = None
            self._events = []
            self._summary = ""
            self._summarized_count = 0
            self._summarizing = False
            self._next_retry_at = 0.0

    def finish_session(self):
        """Mark the current archive file as completed without clearing in-memory read access."""
        with self._lock:
            self._seal_locked("Completed")

    def close(self):
        with self._lock:
            self._seal_locked("Completed")
            self._closed = True
            self._generation += 1

    def record(self, speaker, text, *, groq_key="", groq_model="openai/gpt-oss-20b"):
        cleaned = (text or "").strip()
        if not cleaned or speaker not in ("Interviewer", "Candidate", "AI Suggestion"):
            return
        now = datetime.now()
        job = None
        with self._lock:
            if self._closed:
                return
            if self.path is None:
                self._started_at = now
                self.path = self._allocate_path_locked(now)
            timestamp = now.strftime("%H:%M:%S")
            if (speaker in ("Interviewer", "Candidate") and len(self._events) > self._summarized_count
                    and self._events[-1]["speaker"] == speaker
                    and len(self._events[-1]["text"]) + 1 + len(cleaned) <= MAX_COALESCE_CHARS):
                self._events[-1] = {
                    "time": self._events[-1]["time"],
                    "speaker": speaker,
                    "text": f"{self._events[-1]['text']} {cleaned}",
                }
            else:
                self._events.append({"time": timestamp, "speaker": speaker, "text": cleaned})
            self._write_markdown_locked("Active")
            job = self._maybe_prepare_summary_job_locked(groq_key, groq_model)

        if job is not None:
            Thread(target=self._run_summarize, args=job, daemon=True).start()

    def drop_recent_interviewer_echo(self, echoed_text):
        """Remove a just-logged Interviewer turn when late Candidate STT reveals it was mic echo."""
        cleaned = (echoed_text or "").strip()
        if not cleaned:
            return False
        with self._lock:
            if len(self._events) <= self._summarized_count or not self._events:
                return False
            last = self._events[-1]
            if last["speaker"] != "Interviewer":
                return False
            if last["text"] == cleaned:
                self._events.pop()
            elif last["text"].endswith(" " + cleaned):
                self._events[-1] = {**last, "text": last["text"][:-(len(cleaned) + 1)].rstrip()}
            else:
                return False
            self._write_markdown_locked("Active")
            return True

    def prompt_context(self, recent_verbatim_count=0) -> str:
        """Return compact rolling memory for system prompts without blocking."""
        with self._lock:
            summary = self._summary.strip()
            unsummarized_spoken = [
                event for event in self._events[self._summarized_count:]
                if event["speaker"] in ("Interviewer", "Candidate")
            ]
        keep = max(0, int(recent_verbatim_count))
        rolled_off = unsummarized_spoken[:-keep] if keep and len(unsummarized_spoken) > keep else (
            unsummarized_spoken if keep == 0 and not summary else []
        )
        parts = []
        if summary:
            parts.append(summary)
        if rolled_off:
            remaining = MAX_SUMMARY_CHARS - (len(summary) + 40 if summary else 0)
            if remaining > 120:
                digest = _deterministic_digest(rolled_off, max_chars=remaining)
                if digest:
                    parts.append("Earlier turns not yet folded into summary:\n" + digest)
        return "\n\n".join(parts)[:MAX_SUMMARY_CHARS].rstrip()

    def _allocate_path_locked(self, started_at):
        stamp = started_at.strftime("%Y-%m-%d_%H-%M-%S")
        candidate = self.directory / f"interview-{stamp}.md"
        counter = 2
        while candidate.exists():
            candidate = self.directory / f"interview-{stamp}-{counter}.md"
            counter += 1
        return candidate

    def _maybe_prepare_summary_job_locked(self, groq_key, groq_model):
        if self._summarizing or self._closed:
            return None
        if self._summarizer is None and not groq_key:
            return None
        if monotonic() < self._next_retry_at:
            return None
        unsummarized = self._events[self._summarized_count:]
        spoken_since = sum(1 for event in unsummarized if event["speaker"] in ("Interviewer", "Candidate"))
        if spoken_since < self._summarize_every:
            return None
        self._summarizing = True
        return (
            self._generation,
            self._summary,
            [event.copy() for event in unsummarized],
            len(self._events),
            groq_key,
            groq_model or "openai/gpt-oss-20b",
        )

    def _run_summarize(self, generation, previous_summary, delta_events, target_count, groq_key, groq_model):
        updated = None
        try:
            if self._summarizer is not None:
                updated = self._summarizer(previous_summary, delta_events)
            elif groq_key:
                messages = [
                    {"role": "system", "content": MEMORY_SYSTEM_PROMPT},
                    {"role": "user", "content": _format_delta_for_llm(previous_summary, delta_events)},
                ]
                with GroqChatClient(groq_key, timeout=15.0) as client:
                    updated = "".join(client.stream_answer(messages, model=groq_model, max_tokens=550)).strip()
        except (AiError, OSError, RuntimeError, ValueError):
            updated = None

        complete = _complete_summary(updated) if isinstance(updated, str) else ""
        with self._lock:
            if generation != self._generation or self._closed:
                return
            self._summarizing = False
            if complete:
                self._summary = complete
                self._summarized_count = min(target_count, len(self._events))
                self._next_retry_at = 0.0
                self._write_markdown_locked("Active")
            else:
                self._next_retry_at = monotonic() + SUMMARY_RETRY_COOLDOWN_S

    def _seal_locked(self, status):
        if self.path is not None and self._events:
            self._write_markdown_locked(status)

    def _render_markdown_locked(self, status):
        started = self._started_at.strftime("%Y-%m-%d %H:%M:%S") if self._started_at else ""
        summary_block = self._summary.strip() or _deterministic_digest(self._events) or "_No turns recorded yet._"
        lines = [
            "# Live Interview Session Memory",
            f"- Started: {started}",
            f"- Status: {status}",
            f"- Total Logged Events: {len(self._events)}",
            "",
            "## Rolling Conversation Memory",
            summary_block,
            "",
            "## Full Chronological Log",
        ]
        for event in self._events:
            lines.append(f"- **[{event['time']}] {event['speaker']}:** {event['text']}")
        return self._redact("\n".join(lines).rstrip() + "\n")

    def _write_markdown_locked(self, status):
        if self.path is None:
            return
        try:
            self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
            content = self._render_markdown_locked(status)
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=self.directory,
                                             prefix=".memory-", delete=False) as stream:
                temporary = Path(stream.name)
                try:
                    os.fchmod(stream.fileno(), 0o600)
                    stream.write(content)
                    stream.flush()
                    os.replace(temporary, self.path)
                finally:
                    temporary.unlink(missing_ok=True)
        except OSError:
            pass
