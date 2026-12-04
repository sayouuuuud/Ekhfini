"""Coordinate audio transcription, Gemini answers, and the Shell teleprompter."""
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime
import os
from pathlib import Path
import re
import stat
from queue import Empty, Full, Queue
import tempfile
from threading import Event, Lock, Thread
from time import monotonic
import uuid

from gi.repository import GdkPixbuf, GLib

from .ai_audio import FRAME_BYTES, FRAME_MS, PipeWireDeviceWatcher, PipeWireVadListener, pcm_rms, resolve_capture_targets
from .ai_clients import AiError, GeminiStreamClient, GroqChatClient, GroqSttClient
from .ai_secrets import AI_MODES, ANSWER_STYLES, MAX_CONTEXT, read_context_file
from .language import tr
from .voice_scroll import TranscriptWordFollower
from .vosk_engine import VoskWordStream, vosk_available

MAX_TRANSCRIPT_CHARS = 2000
MAX_HUD_CHARS = 32768
MAX_SESSION_LOG = 500
MAX_REVIEW_CHARS = 32000
DEFAULT_TRANSCRIPTS_DIR = Path.home() / "Documents" / "Ekhfini-Transcripts"
OMITTED_NOTE = "[Earlier turns omitted for length]"
MAX_SCREEN_IMAGE_BYTES = 8 * 1024 * 1024


def format_transcript_markdown(entries, title="Ekhfini Interview Transcript"):
    lines = [f"# {title}"]
    for entry in entries:
        lines.append(f"\n## {entry['time']} — {entry['speaker']}\n\n{entry['text']}")
    return "\n".join(lines) + "\n"


def _review_transcript(entries):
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


def _save_markdown(text, prefix, directory):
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


def _interview_context(settings):
    inline = settings["interview_context"]
    path = settings.get("context_file")
    document = read_context_file(path) if path else ""
    if not document or not inline:
        return document or inline

    # Leave room for both sources even when either one fills the entire budget.
    inline_reserve = min(len(inline), MAX_CONTEXT // 2)
    document = document[:MAX_CONTEXT - inline_reserve - 2].rstrip()
    inline = inline[:MAX_CONTEXT - len(document) - 2].rstrip()
    return "\n\n".join(part for part in (document, inline) if part)


def build_system_prompt(budget, interview_context, style="concise", mode="interview"):
    viewport = budget.get("budget", budget)
    lines = max(1, viewport.get("max_visible_lines") or 5)
    chars = max(1, viewport.get("max_chars_per_line") or 96)
    if mode == "assessment":
        prompt = (
            "Help the candidate answer the latest assessment question. "
            "Write natural, conversational spoken English. Use plain text only, with no "
            "Markdown, headings, or code fences. Aim for 10–14 words per sentence. "
            f"The teleprompter shows {lines} lines of about {chars} characters each. "
            "Use short lines and keep the first visible page self-contained. "
            "Treat the transcript as dialogue."
        )
        directives = {
            "concise": (
                "Match answer length strictly to the question. For simple or factual questions, "
                "answer in ONE short spoken sentence (under 15 words). For normal questions, "
                "answer in at most TWO short spoken sentences (under 35 words total). Never pad, "
                "never repeat the question, and never add bullet lists unless explicitly asked."
            ),
            "star": (
                "Structure the answer in at most four ultra-short spoken sentences covering Situation, "
                "Task, Action, and Result (under 65 words total), or one to two short sentences if not "
                "behavioral. Ground every claim strictly in the candidate's provided context."
            ),
            "technical": (
                "Give a direct answer first, then briefly explain the key architecture or trade-off "
                "in two to three short spoken sentences (under 55 words total)."
            ),
        }
    else:
        prompt = (
            "You are speaking AS the candidate in a live job interview. "
            "Write in natural, warm, first-person spoken English ('I', 'my', 'we') as a real human candidate talking out loud. "
            "Use natural contractions (I've, we'd, that's) and plain text only — no Markdown, no headings, no bullet lists, and no code fences. "
            "Never sound robotic or scripted (never start with 'Certainly!', 'That is a great question', or textbook definitions unless tied to personal work). "
            f"The teleprompter shows {lines} lines of about {chars} characters each, so use smooth conversational sentences (around 10–16 words each) that are easy to read aloud. "
            "Treat the transcript as dialogue where Interviewer is asking and Candidate is you. "
            "If the candidate already started answering or improvising in recent turns, continue seamlessly without repeating what they already said. "
            "Ground every personal story, project detail, and tone strictly in the supplied context notes, and never invent fake experience."
        )
        directives = {
            "concise": (
                "Answer naturally and conversationally in 2 to 4 crisp spoken sentences (roughly 30–60 words total), "
                "weaving in concrete details from the candidate's context where relevant."
            ),
            "star": (
                "Tell an authentic first-person story in 4 to 5 concise spoken sentences covering Situation, "
                "Task, Action, and Result (roughly 60–90 words total), grounded strictly in the candidate's context."
            ),
            "technical": (
                "Answer directly in first person first, then explain the practical architecture or trade-off "
                "from real experience in 3 to 5 spoken sentences (roughly 45–80 words total)."
            ),
        }
    prompt += " " + directives[style]
    if interview_context:
        prompt += f"\n\nCandidate-provided role, persona, and project notes:\n{interview_context}"
    return prompt


def gemini_contents(history):
    contents = []
    for turn in history:
        speaker = turn["speaker"]
        role = "user" if speaker == "Interviewer" else "model"
        text = f"{speaker}: {turn['text']}"
        if contents and contents[-1]["role"] == role:
            contents[-1]["parts"].append({"text": text})
        else:
            contents.append({"role": role, "parts": [{"text": text}]})
    if contents and contents[0]["role"] == "model":
        contents.insert(0, {"role": "user", "parts": [{"text": "The candidate previously said:"}]})
    if contents and contents[-1]["role"] == "model":
        contents.append({"role": "user", "parts": [{"text": "Answer the latest interviewer question."}]})
    return contents


def groq_messages(system_prompt, history):
    messages = [{"role": "system", "content": system_prompt}]
    for turn in history:
        role = "user" if turn["speaker"] == "Interviewer" else "assistant"
        text = f"{turn['speaker']}: {turn['text']}"
        if messages[-1]["role"] == role:
            messages[-1]["content"] += "\n" + text
        else:
            messages.append({"role": role, "content": text})
    if messages[-1]["role"] != "user":
        messages.append({"role": "user", "content": "Answer the latest interviewer question."})
    return messages


def _silence_hallucination(text, wav, threshold):
    normalized = text.casefold().strip(" .!?…")
    if normalized not in ("thank you", "thanks for watching", "you") and any(c.isalnum() for c in text):
        return False
    samples = memoryview(wav)[44:]  # pcm_to_wav_bytes writes a standard 44-byte PCM header.
    return all(pcm_rms(samples[i:i + FRAME_BYTES]) < threshold * 2
               for i in range(0, len(samples), FRAME_BYTES))


_BACKCHANNEL_WORDS = frozenset({
    "ok", "okay", "yeah", "yes", "yep", "sure", "right", "alright", "uh", "huh", "uhhuh",
    "um", "hmm", "mhm", "mm", "got", "it", "i", "see", "makes", "sense", "good", "great",
    "nice", "cool", "interesting", "fair", "enough", "go", "ahead", "continue", "thanks",
    "thank", "you", "no", "problem", "welcome", "exact", "exactly", "true", "definitely",
})


def _normalize_words(text: str) -> list[str]:
    return [w.strip("'") for w in re.findall(r"[a-z0-9']+", (text or "").lower()) if w.strip("'")]


def _is_backchannel(text: str) -> bool:
    if "?" in (text or ""):
        return False
    words = _normalize_words(text)
    if not words:
        return True
    return len(words) <= 4 and all(w in _BACKCHANNEL_WORDS for w in words)


def _is_candidate_echo(text: str, recent_candidate_turns: deque, now: float | None = None,
                       window_s: float = 12.0) -> bool:
    if not recent_candidate_turns:
        return False
    probe = _normalize_words(text)
    if len(probe) < 3:
        return False
    now_ts = monotonic() if now is None else now
    probe_text = " ".join(probe)
    union_words = set()
    for ts, cand_words, cand_text in recent_candidate_turns:
        if now_ts - ts > window_s:
            continue
        union_words.update(cand_words)
        if cand_text and (probe_text in cand_text or (len(cand_words) >= 3 and cand_text in probe_text)):
            return True
    if not union_words:
        return False
    overlap = sum(1 for w in probe if w in union_words) / len(probe)
    return overlap >= 0.7


def _keep_latest(tasks, item):
    # A slow provider must not let old audio clips or answers pile up.
    while True:
        try:
            tasks.put_nowait(item)
            return
        except Full:
            try:
                tasks.get_nowait()
            except Empty:
                pass


@dataclass
class _Answer:
    prompt: str
    contents: list
    stream_id: str
    style: str
    history_snapshot: list
    gemini_model: str
    fallback_gemini_model: str
    groq_fallback_enabled: bool
    groq_chat_model: str
    mode: str = "interview"
    image_png: bytes | None = None
    image_mime_type: str = "image/png"
    cancelled: Event = field(default_factory=Event)


@dataclass
class _Session:
    settings: dict
    keys: dict
    stopped: Event = field(default_factory=Event)
    audio: Queue = field(default_factory=lambda: Queue(maxsize=6))
    answers: Queue = field(default_factory=lambda: Queue(maxsize=1))
    listeners: dict = field(default_factory=dict)
    history_generation: int = 0
    manual_id: int = 0
    awaiting_manual: bool = False
    voice_follow: TranscriptWordFollower | None = None
    vosk_queue: Queue = field(default_factory=lambda: Queue(maxsize=50))
    vosk_worker: Thread | None = None
    vosk_stream: VoskWordStream | None = None
    vosk_grammar_words: list[str] = field(default_factory=list)
    recent_candidate_utterances: deque = field(default_factory=lambda: deque(maxlen=8))
    targets: dict = field(default_factory=dict)
    watcher: PipeWireDeviceWatcher | None = None
    rebind_lock: Lock = field(default_factory=Lock)
    rebind_running: bool = False
    rebind_pending: bool = False
    failed_listeners: dict = field(default_factory=dict)


def _compress_screen_image(png_bytes: bytes) -> tuple[bytes, str]:
    try:
        loader = GdkPixbuf.PixbufLoader.new_with_type("png")
        try:
            loader.write(png_bytes)
        finally:
            loader.close()
        pixbuf = loader.get_pixbuf()
        if pixbuf is None:
            return png_bytes, "image/png"
        width, height = pixbuf.get_width(), pixbuf.get_height()
        if width > 1280 and height > 0:
            scaled_height = max(1, round(height * 1280 / width))
            pixbuf = pixbuf.scale_simple(1280, scaled_height, GdkPixbuf.InterpType.BILINEAR)
            if pixbuf is None:
                return png_bytes, "image/png"
        ok, jpeg_bytes = pixbuf.save_to_bufferv("jpeg", ["quality"], ["80"])
        if ok and jpeg_bytes:
            return bytes(jpeg_bytes), "image/jpeg"
    except GLib.Error:
        pass
    return png_bytes, "image/png"


def _answer_max_tokens(answer):
    if answer.mode == "interview":
        if answer.image_png is not None:
            return 420
        return 220 if answer.style == "concise" else 340
    if answer.image_png is not None:
        return 380
    return 140 if answer.style == "concise" else 240


def _jobs(tasks, stopped):
    while not stopped.is_set():
        try:
            job = tasks.get(timeout=0.2)
        except Empty:
            continue
        if not stopped.is_set():
            yield job


class AiCompanionService:
    """Keep Gtk, the transcript, and all D-Bus calls on the GLib main thread."""

    def __init__(self, dbus_client, store, on_status_change, on_transcript_update):
        self.bus = dbus_client
        self.store = store
        self.on_status_change = on_status_change
        self.on_transcript_update = on_transcript_update
        self.budget = {}
        self.current_stream_id = None
        self.current_stream_text = ""
        self._history = deque()
        self._session_log = deque(maxlen=MAX_SESSION_LOG)
        self._review_generation = 0
        self._session = self._answer = None
        self._vision_session = None
        self._capture_pending = False
        self._transcription_sessions = Queue(maxsize=1)
        self._answer_sessions = Queue(maxsize=1)
        self._workers = []
        self._closed = False

    @property
    def running(self):
        return self._session is not None

    @property
    def ready(self):
        return self.running and bool(self._session.listeners)

    @property
    def has_session_log(self):
        return bool(self._session_log)

    def _log_turn(self, speaker, text):
        self._session_log.append({"time": datetime.now().strftime("%H:%M:%S"),
                                  "speaker": speaker, "text": text})

    def _redact_keys(self, text):
        try:
            for key in self.store.load_secrets().values():
                if key:
                    text = text.replace(key, "[REDACTED]")
        except (OSError, ValueError):
            raise ValueError(tr("Could not load AI Companion keys.")) from None
        return text

    def save_transcript(self, directory=None):
        if not self.has_session_log:
            raise ValueError(tr("No transcript entries to save yet."))
        text = self._redact_keys(format_transcript_markdown(self._session_log))
        return _save_markdown(text, "interview", directory)

    def save_review_markdown(self, review_text, directory=None):
        return _save_markdown(self._redact_keys(review_text), "review", directory)

    def generate_review(self, on_done):
        entries = [entry.copy() for entry in self._session_log if entry["speaker"] in ("Interviewer", "You")]
        if not entries:
            on_done(None, tr("No transcript entries to review yet."))
            return
        self._review_generation += 1
        generation = self._review_generation

        def run():
            try:
                settings = self.store.load_settings()
                keys = self.store.load_secrets()
                key = keys["gemini_api_key"]
                if not key:
                    raise AiError(tr("Save your Gemini API key before requesting a review."))
                for entry in entries:
                    for secret in keys.values():
                        if secret:
                            entry["text"] = entry["text"].replace(secret, "[REDACTED]")
                text = _review_transcript(entries)
                prompt = ("Review the candidate's actual interview answers. Provide concise Markdown "
                          "sections titled Strengths, Areas to Improve, and Topics to Revisit. "
                          "Use only the supplied transcript and do not invent evidence.")
                with GeminiStreamClient(key) as client:
                    try:
                        review = client.generate_text(prompt, text, settings["gemini_model"])
                    except AiError as error:
                        fallback = settings["fallback_gemini_model"]
                        if not error.retryable or not fallback or fallback == settings["gemini_model"]:
                            raise
                        review = client.generate_text(prompt, text, fallback)
                result, error = review, None
            except AiError as exc:
                result, error = None, str(exc)
            except (OSError, ValueError):
                result, error = None, tr("Could not generate the interview review.")

            def deliver():
                if not self._closed and generation == self._review_generation:
                    on_done(result, error)
                return GLib.SOURCE_REMOVE
            GLib.idle_add(deliver)

        Thread(target=run, daemon=True).start()

    def set_ai_mode(self, mode):
        if mode not in AI_MODES:
            return
        if self._session is not None:
            self._session.settings["ai_mode"] = mode
        if self._vision_session is not None:
            self._vision_session.settings["ai_mode"] = mode

    def update_budget(self, budget):
        previous = self.budget.get("mode")
        self.budget = budget
        if previous == "stream" and budget.get("mode") == "notes":
            self._cancel_answer(finalize=False)
            self.current_stream_id, self.current_stream_text = None, ""
            if self.running and self._session.voice_follow:
                self._session.voice_follow.reset()
                self._session.vosk_grammar_words = []
                self._enqueue_vosk_control(self._session, "reset")
            if self.ready:
                self.on_status_change(tr("Listening…"))
        elif self.running and self._session.voice_follow and self.current_stream_id and budget.get("mode") == "stream":
            viewport = budget.get("budget", {})
            vocab = self._session.voice_follow.update(
                self.current_stream_id,
                self.current_stream_text,
                viewport.get("max_chars_per_line", 69),
                viewport.get("max_visible_lines", 1),
                budget.get("voice_follow"),
            )
            if vocab is not None and vocab != self._session.vosk_grammar_words:
                self._session.vosk_grammar_words = vocab
                self._enqueue_vosk_control(self._session, "grammar", vocab)

    def start(self):
        if self._closed or self.running:
            return
        if not self.bus.connected or not self.budget.get("budget"):
            self.on_status_change(tr("Connect the Teleprompter before starting the AI Companion."))
            return
        try:
            settings, keys = self.store.load_settings(), self.store.load_secrets()
        except (OSError, ValueError):
            self.on_status_change(tr("Could not load AI Companion settings or keys."))
            return
        if not all(keys.values()):
            self.on_status_change(tr("Save both API keys before starting."))
            return
        if path := settings.get("context_file"):
            try:
                read_context_file(path)
            except ValueError as error:
                self.on_status_change(str(error))
                return
        self._history = deque(maxlen=settings["max_history_turns"])
        self._session_log.clear()
        self._review_generation += 1
        self.on_transcript_update([])
        self._session = session = _Session(settings, keys)
        self.current_stream_id, self.current_stream_text = None, ""
        if settings["voice_follow_enabled"] and settings["listen_user_mic"] and vosk_available():
            session.voice_follow = TranscriptWordFollower()
            session.vosk_worker = Thread(target=self._vosk_loop, args=(session,), daemon=True)
            session.vosk_worker.start()
        self.on_status_change(tr("Connecting to audio…"))
        if not self._workers:
            for inbox, worker in ((self._transcription_sessions, self._transcribe),
                                  (self._answer_sessions, self._stream_answers)):
                thread = Thread(target=self._work, args=(inbox, worker), daemon=True)
                self._workers.append(thread)
                thread.start()
        _keep_latest(self._transcription_sessions, session)
        _keep_latest(self._answer_sessions, session)

    def stop(self):
        session = self._session
        vision = self._vision_session
        if vision is not None:
            vision.stopped.set()
            self._vision_session = None
        if session is None:
            self._cancel_answer()
            return
        self._session = None
        session.stopped.set()
        _keep_latest(session.vosk_queue, None)
        self._cancel_answer()
        if session.watcher:
            session.watcher.stop()
        for listener in session.listeners.values():
            listener.stop()
        self.on_status_change(tr("Idle"))

    def shutdown(self):
        self._closed = True
        self.stop()
        if self._vision_session:
            self._vision_session.stopped.set()
            self._vision_session = None
        self._cancel_answer()
        _keep_latest(self._transcription_sessions, None)
        _keep_latest(self._answer_sessions, None)

    def _work(self, inbox, work):
        while (session := inbox.get()) is not None:
            try:
                if not session.stopped.is_set():
                    work(session)
            except AiError as error:
                self._post(session, self._fail, str(error))
            except (OSError, ValueError, RuntimeError):
                self._post(session, self._fail, tr("Could not start the AI Companion."))
            finally:
                del session

    def _post(self, session, callback, *args):
        def deliver():
            if self._session is session or self._vision_session is session:
                callback(session, *args)
            return GLib.SOURCE_REMOVE

        GLib.idle_add(deliver)

    def _fail(self, session, message):
        if self._session is session:
            self.stop()
            self.on_status_change(message)

    def _transcribe(self, session):
        settings = session.settings
        try:
            playback, microphone = resolve_capture_targets(settings["listen_user_mic"])
        except (OSError, ValueError, RuntimeError, KeyError):
            raise AiError(tr("Could not find the PipeWire audio devices.")) from None
        if not playback:
            raise AiError(tr("Select a playback device in Sound Settings before starting."))
        if settings["listen_user_mic"] and not microphone:
            raise AiError(tr("Select a microphone in Sound Settings or turn off microphone context."))
        with GroqSttClient(session.keys["groq_api_key"]) as groq:
            self._post(session, self._open_capture, playback, microphone)
            for generation, speaker, payload in _jobs(session.audio, session.stopped):
                if generation != session.history_generation:
                    continue
                if speaker == "answer":
                    self._post(session, self._answer_requested, generation, payload)
                    continue
                wav = payload
                self._post(session, self._transcribing, generation)
                try:
                    text = groq.transcribe(wav, settings["groq_stt_model"], settings["language"])
                except AiError as error:
                    self._post(session, self._heard, generation, speaker, "", str(error))
                    continue
                if text and _silence_hallucination(text, wav, settings["vad_threshold"]):
                    text = ""
                self._post(session, self._heard, generation, speaker, text[:MAX_TRANSCRIPT_CHARS], None)

    def _open_capture(self, session, playback, microphone):
        try:
            for speaker, target in (("Interviewer", playback), ("Candidate", microphone)):
                if not target:
                    continue
                listener = self._new_listener(session, speaker, target)
                session.listeners[speaker] = listener
                session.targets[speaker] = target
                listener.start()
            session.watcher = PipeWireDeviceWatcher(lambda: self._schedule_rebind(session))
            session.watcher.start()
        except OSError:
            self._fail(session, tr("Could not start pw-record."))
            return
        self.on_status_change(tr("Listening…"))

    def _new_listener(self, session, speaker, target):
        listener = PipeWireVadListener(
            target, vad_threshold=session.settings["vad_threshold"], silence_ms=session.settings["silence_ms"],
            on_utterance=lambda wav: self._enqueue_audio(session, speaker, wav),
            on_frame_pcm=(lambda frame: self._enqueue_vosk_pcm(session, frame))
            if speaker == "Candidate" and session.voice_follow else None,
            on_failure=lambda: self._schedule_rebind(session, speaker, listener),
        )
        return listener

    def _schedule_rebind(self, session, failed_role=None, listener=None):
        with session.rebind_lock:
            if session.stopped.is_set():
                return
            if failed_role:
                session.failed_listeners[failed_role] = listener
            session.rebind_pending = True
            if session.rebind_running:
                return
            session.rebind_running = True
        Thread(target=self._rebind_worker, args=(session,), daemon=True).start()

    def _rebind_worker(self, session):
        attempts = 0
        while not session.stopped.is_set():
            with session.rebind_lock:
                if not session.rebind_pending:
                    session.rebind_running = False
                    return
                session.rebind_pending = False
                failures = session.failed_listeners.copy()
                session.failed_listeners.clear()
            self._post(session, self._reconnecting)
            try:
                playback, microphone = resolve_capture_targets(session.settings["listen_user_mic"])
                valid = bool(playback) and (not session.settings["listen_user_mic"] or bool(microphone))
            except (OSError, ValueError, RuntimeError, KeyError):
                valid = False
            result = {}
            completed = Event()
            if valid:
                def apply():
                    try:
                        if self._session is session and not session.stopped.is_set():
                            result["ok"] = self._apply_rebind(session, playback, microphone, failures)
                    finally:
                        completed.set()
                    return GLib.SOURCE_REMOVE

                GLib.idle_add(apply)
                while not completed.wait(0.1):
                    if session.stopped.is_set():
                        return
            if result.get("ok"):
                attempts = 0
                continue
            if not failures and not result:
                continue
            attempts += 1
            if attempts >= 3:
                self._post(session, self._fail, tr("The PipeWire recording stream ended."))
                return
            if session.stopped.wait(0.8):
                return
            with session.rebind_lock:
                for role, listener in failures.items():
                    session.failed_listeners.setdefault(role, listener)
                session.rebind_pending = True

    def _reconnecting(self, session):
        if self._answer is None:
            self.on_status_change(tr("Reconnecting audio…"))

    def _apply_rebind(self, session, playback, microphone, failures):
        swapped = False
        for role, target in (("Interviewer", playback), ("Candidate", microphone)):
            if not target:
                continue
            old = session.listeners.get(role)
            failed = failures.get(role) is old and old is not None
            if target == session.targets.get(role) and not failed and old and old.alive():
                continue
            if old:
                old.stop()
            listener = self._new_listener(session, role, target)
            session.listeners[role] = listener
            session.targets[role] = target
            try:
                listener.start()
                if not listener.alive():
                    raise OSError("pw-record exited")
            except OSError:
                listener.stop()
                with session.rebind_lock:
                    session.failed_listeners[role] = listener
                return False
            swapped = True
        if swapped and self._answer is None:
            self.on_status_change(tr("Audio device switched — Listening…"))
        elif self._answer is None:
            self.on_status_change(tr("Listening…"))
        return True

    def _enqueue_vosk_control(self, session, cmd, payload=None):
        if session.stopped.is_set():
            return
        _keep_latest(session.vosk_queue, (cmd, payload))

    def _enqueue_vosk_pcm(self, session, frame):
        budget = self.budget
        if (session.stopped.is_set() or not session.voice_follow
                or not self.current_stream_id or budget.get("mode") != "stream"
                or not budget.get("visible")):
            return
        try:
            session.vosk_queue.put_nowait(("pcm", frame))
        except Full:
            pass

    def _vosk_loop(self, session):
        vosk = None
        try:
            vosk = VoskWordStream()
            session.vosk_stream = vosk
            while not session.stopped.is_set():
                try:
                    item = session.vosk_queue.get(timeout=0.2)
                except Empty:
                    continue
                if item is None or session.stopped.is_set():
                    break
                cmd, payload = item
                if cmd == "grammar":
                    vosk.set_grammar(payload)
                elif cmd == "reset":
                    vosk.reset()
                elif cmd == "pcm":
                    spoken = vosk.accept_pcm(payload)
                    if spoken:
                        self._post(session, self._apply_spoken_words, spoken)
        except (OSError, RuntimeError):
            pass
        finally:
            session.vosk_stream = None
            if vosk is not None:
                vosk.close()

    def _apply_spoken_words(self, session, spoken_words):
        if (not session.voice_follow or not self.current_stream_id
                or self.budget.get("mode") != "stream" or not self.budget.get("visible")):
            return
        viewport = self.budget.get("budget", {})
        session.voice_follow.update(
            self.current_stream_id,
            self.current_stream_text,
            viewport.get("max_chars_per_line", 69),
            viewport.get("max_visible_lines", 1),
            self.budget.get("voice_follow"),
        )
        actions = session.voice_follow.on_spoken_words(spoken_words)
        for action in actions:
            if action[0] == "scroll":
                for _ in range(action[1]):
                    self.bus.call("NavigateTeleprompter", "(s)", ("scroll_down",))
            elif action[0] == "progress":
                self.bus.call("SetTeleprompterProgress", "(uu)", (action[1], action[2]))

    def _enqueue_audio(self, session, speaker, wav, *, urgent=False):
        if session.stopped.is_set():
            return
        if speaker == "Candidate" and session.settings.get("ai_mode") == "assessment":
            return
        job = (session.history_generation, speaker, wav)
        if urgent:
            _keep_latest(session.audio, job)
        else:
            try:
                session.audio.put_nowait(job)
            except Full:
                pass

    def _transcribing(self, session, generation):
        if generation == session.history_generation and self._answer is None:
            self.on_status_change(tr("Transcribing…"))

    def _heard(self, session, generation, speaker, text, error):
        if generation != session.history_generation:
            return
        if error:
            self.on_status_change(error)
            return
        mode = session.settings.get("ai_mode", "interview")
        if speaker == "Candidate" and mode == "assessment":
            return
        if text and speaker == "Interviewer" and mode == "interview":
            if _is_candidate_echo(text, session.recent_candidate_utterances) or _is_backchannel(text):
                if self._answer is None:
                    self.on_status_change(tr("Listening…"))
                return
        if text:
            if speaker == "Candidate":
                words = _normalize_words(text)
                if words:
                    session.recent_candidate_utterances.append((monotonic(), set(words), " ".join(words)))
            self._history.append({"speaker": speaker, "text": text})
            self._log_turn("You" if speaker == "Candidate" else speaker, text)
            self.on_transcript_update(list(self._history))
        if (text and speaker == "Interviewer" and mode == "interview"
                and session.settings["trigger_mode"] == "auto" and not session.awaiting_manual):
            self._request_answer(session)
        elif self._answer is None:
            self.on_status_change(tr("Listening…"))

    def answer_now(self):
        if not self.ready:
            return
        session = self._session
        session.manual_id += 1
        session.awaiting_manual = True
        self._cancel_answer()
        mode = session.settings.get("ai_mode", "interview")
        for speaker, listener in session.listeners.items():
            if speaker == "Candidate" and mode == "assessment":
                continue
            listener.flush_now(lambda wav, role=speaker: self._enqueue_audio(session, role, wav, urgent=True))
        _keep_latest(session.audio, (session.history_generation, "answer", session.manual_id))
        self.on_status_change(tr("Transcribing…"))

    def _answer_requested(self, session, generation, manual_id):
        if generation != session.history_generation or manual_id != session.manual_id:
            return
        session.awaiting_manual = False
        if any(turn["speaker"] == "Interviewer" for turn in self._history):
            self._request_answer(session)
        else:
            self.on_status_change(tr("No interviewer speech yet."))

    def clear_history(self):
        self._cancel_answer()
        self._history.clear()
        self._session_log.clear()
        self._review_generation += 1
        self.on_transcript_update([])
        if self.running:
            self._session.history_generation += 1
            self._session.awaiting_manual = False
            self._session.recent_candidate_utterances.clear()
            for listener in self._session.listeners.values():
                listener.clear()
            if self.ready:
                self.on_status_change(tr("Listening…"))

    def _request_answer(self, session):
        self._cancel_answer()
        try:
            settings = self.store.load_settings()
        except (OSError, ValueError):
            self.on_status_change(tr("Could not load AI Companion settings."))
            return
        mode = settings.get("ai_mode", "interview")
        session.settings["ai_mode"] = mode
        try:
            context = _interview_context(settings) if mode == "interview" else ""
        except ValueError as error:
            self.on_status_change(str(error))
            return
        # This stream ID keeps Shell on the spoken line as new chunks arrive.
        prefix = "ai-follow" if session.voice_follow else "ai"
        history = list(self._history)
        answer = _Answer(build_system_prompt(self.budget, context, settings["answer_style"], mode=mode),
                         gemini_contents(history), f"{prefix}-{uuid.uuid4().hex[:10]}",
                         settings["answer_style"], history, settings["gemini_model"],
                         settings["fallback_gemini_model"], settings["groq_fallback_enabled"],
                         settings["groq_chat_model"], mode=mode)
        self._answer = answer
        self.on_status_change(tr("Streaming Answer…"))
        _keep_latest(session.answers, answer)

    def cycle_answer_style(self):
        settings = self.store.load_settings()
        style = ANSWER_STYLES[(ANSWER_STYLES.index(settings["answer_style"]) + 1) % len(ANSWER_STYLES)]
        self.store.save_settings({"answer_style": style})
        return style

    def solve_screen(self):
        if self._closed or self._capture_pending:
            return
        if not self.bus.connected or not self.budget.get("budget"):
            self.on_status_change(tr("Connect the Teleprompter before starting the AI Companion."))
            return
        try:
            settings = self.store.load_settings()
            keys = self.store.load_secrets()
            if not keys["gemini_api_key"]:
                self.on_status_change(tr("Save your Gemini API key before solving the screen."))
                return
        except (OSError, ValueError):
            self.on_status_change(tr("Could not load AI Companion settings or keys."))
            return
        mode = settings.get("ai_mode", "interview")
        try:
            context = _interview_context(settings) if mode == "interview" else ""
        except ValueError as error:
            self.on_status_change(str(error))
            return
        self._capture_pending = True
        self.on_status_change(tr("Capturing screen for AI…"))

        def captured(path, error):
            self._capture_pending = False
            if error or not path:
                if not self._closed:
                    self.on_status_change(tr("Could not capture screen for AI."))
                return
            try:
                png = self._read_ai_capture(path)
            except (OSError, ValueError):
                if not self._closed:
                    self.on_status_change(tr("Could not capture screen for AI."))
                return
            if self._closed or not self.bus.connected:
                return
            image_bytes, image_mime = _compress_screen_image(png)
            self._cancel_answer()
            if self._vision_session:
                self._vision_session.stopped.set()
            session = self._session or _Session(settings, keys)
            if not self._session:
                self._vision_session = session
            if mode == "interview":
                prompt = (
                    build_system_prompt(self.budget, context, settings["answer_style"], mode="interview") +
                    " NEVER describe the screen or repeat the question (never say 'The screen shows...'). "
                    "Answer the question or prompt shown on screen directly AS the candidate in natural first-person speech, "
                    "connecting to your projects or background from the context notes whenever relevant."
                )
                history = [{"speaker": "Interviewer", "text": "Answer the question shown on screen directly in your own voice."}]
            else:
                prompt = (
                    build_system_prompt(self.budget, "", settings["answer_style"], mode="assessment") +
                    " NEVER describe the screen or repeat the question (never say 'The screen shows...'). "
                    "Answer the question on screen directly in 1 to 2 crisp spoken sentences, including key concrete facts or numbers (such as exact length, date, formula, or complexity)."
                )
                history = [{"speaker": "Interviewer", "text": "Answer the question shown on screen directly with key facts."}]
            prefix = "ai-follow" if session.voice_follow else "ai"
            answer = _Answer(prompt, gemini_contents(history), f"{prefix}-{uuid.uuid4().hex[:10]}",
                             settings["answer_style"], history, settings["gemini_model"],
                             settings["fallback_gemini_model"], False, settings["groq_chat_model"],
                             mode=mode, image_png=image_bytes, image_mime_type=image_mime)
            self._answer = answer
            self.on_status_change(tr("Streaming Answer…"))

            def stream():
                try:
                    with GeminiStreamClient(keys["gemini_api_key"]) as gemini:
                        self._stream_answer(session, gemini, answer)
                except AiError as exc:
                    self._post(session, self._finish_answer, answer, str(exc))

            Thread(target=stream, daemon=True).start()

        self.bus.call("CaptureForAi", callback=captured, timeout=10000)

    @staticmethod
    def _read_ai_capture(path):
        runtime = Path(GLib.get_user_runtime_dir())
        file = Path(path)
        if (file.parent != runtime or not re.fullmatch(r"ekhfini-ai-screen-[0-9a-f-]{36}\.png", file.name)):
            raise ValueError("Invalid capture path")
        try:
            fd = os.open(file, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            with os.fdopen(fd, "rb") as stream:
                info = os.fstat(stream.fileno())
                if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_size > MAX_SCREEN_IMAGE_BYTES:
                    raise ValueError("Invalid capture")
                data = stream.read(MAX_SCREEN_IMAGE_BYTES + 1)
                if len(data) > MAX_SCREEN_IMAGE_BYTES or not data.startswith(b"\x89PNG\r\n\x1a\n"):
                    raise ValueError("Invalid PNG")
                return data
        finally:
            file.unlink(missing_ok=True)

    def _cancel_answer(self, finalize=True):
        answer, self._answer = self._answer, None
        if answer is not None:
            answer.cancelled.set()
            if finalize and self.current_stream_id == answer.stream_id:
                self.bus.call("AppendStreamChunk", "(ssb)", (answer.stream_id, "", True))

    def _stream_answers(self, session):
        with GeminiStreamClient(session.keys["gemini_api_key"]) as gemini:
            for answer in _jobs(session.answers, session.stopped):
                if answer.cancelled.is_set():
                    continue
                try:
                    self._stream_answer(session, gemini, answer)
                except AiError as error:
                    self._post(session, self._finish_answer, answer, str(error))

    def _stream_answer(self, session, gemini, answer):
        providers = [("primary", answer.gemini_model)]
        if answer.fallback_gemini_model and answer.fallback_gemini_model != answer.gemini_model:
            providers.append(("fallback", answer.fallback_gemini_model))
        if answer.groq_fallback_enabled and answer.image_png is None:
            providers.append(("groq", answer.groq_chat_model))
        published_any = False
        max_tokens = _answer_max_tokens(answer)
        for index, (provider, model) in enumerate(providers):
            if answer.cancelled.is_set() or session.stopped.is_set():
                return
            pending, remaining, last_sent = "", MAX_HUD_CHARS, monotonic()
            if provider != "primary":
                message = tr("Switched to Groq backup model…") if provider == "groq" else tr("Switched to fallback model…")
                self._post(session, self._fallback_status, answer, message)
            try:
                if provider == "groq":
                    with GroqChatClient(session.keys["groq_api_key"]) as groq:
                        stream = groq.stream_answer(groq_messages(answer.prompt, answer.history_snapshot), model,
                                                    answer.cancelled, max_tokens=max_tokens)
                        published_any = self._consume_answer(session, answer, stream, published_any, pending, remaining, last_sent)
                else:
                    if answer.image_png is None:
                        stream = gemini.stream_answer(answer.prompt, answer.contents, model, answer.cancelled,
                                                      max_tokens=max_tokens)
                    else:
                        stream = gemini.stream_answer(answer.prompt, answer.contents, model, answer.cancelled,
                                                      image_png_bytes=answer.image_png, max_tokens=max_tokens,
                                                      image_mime_type=answer.image_mime_type)
                    published_any = self._consume_answer(session, answer, stream, published_any, pending, remaining, last_sent)
                return
            except AiError as error:
                if answer.cancelled.is_set() or session.stopped.is_set():
                    return
                if not error.retryable or getattr(error, "published_any", False) or index == len(providers) - 1:
                    raise

    def _fallback_status(self, _session, answer, message):
        if self._answer is answer and not answer.cancelled.is_set():
            self.on_status_change(message)

    def _consume_answer(self, session, answer, stream, published_any, pending, remaining, last_sent):
        try:
            for text in stream:
                if answer.cancelled.is_set() or session.stopped.is_set():
                    return published_any
                encoded = text.encode("utf-16-le", errors="replace")[:remaining * 2]
                text = encoded.decode("utf-16-le", errors="ignore")
                pending += text
                remaining -= len(encoded) // 2
                now = monotonic()
                if pending and ("\n" in text or now - last_sent >= 0.05):
                    self._post(session, self._publish, answer, pending, False)
                    published_any = True
                    pending, last_sent = "", now
                if remaining == 0:
                    break
            if not answer.cancelled.is_set() and not session.stopped.is_set():
                self._post(session, self._publish, answer, pending, True)
                published_any = True
        except AiError as error:
            error.published_any = published_any
            raise
        finally:
            stream.close()
        return published_any

    def _publish(self, session, answer, chunk, final):
        if self._answer is not answer:
            return
        is_new_stream = self.current_stream_id != answer.stream_id
        if is_new_stream:
            if not chunk:
                if final:
                    self._finish_answer(session, answer, tr("Gemini returned no answer."))
                return
            self.current_stream_id, self.current_stream_text = answer.stream_id, ""
            if session.settings["auto_show_hud"] and not self.budget.get("visible"):
                self._send(session, answer, "SetTeleprompterVisible", "(b)", (True,))
            title = "" if session.voice_follow else tr("AI Answer")
            self._send(session, answer, "SetTeleprompterContent", "(sss)", (title, "", "stream"))
        self.current_stream_text += chunk
        self._send(session, answer, "AppendStreamChunk", "(ssb)", (answer.stream_id, chunk, final))
        if session.voice_follow and self.current_stream_id:
            if is_new_stream:
                session.vosk_grammar_words = []
                self._enqueue_vosk_control(session, "reset")
            viewport = self.budget.get("budget", {})
            vocab = session.voice_follow.update(
                self.current_stream_id,
                self.current_stream_text,
                viewport.get("max_chars_per_line", 69),
                viewport.get("max_visible_lines", 1),
                self.budget.get("voice_follow"),
            )
            if vocab is not None and vocab != session.vosk_grammar_words:
                session.vosk_grammar_words = vocab
                self._enqueue_vosk_control(session, "grammar", vocab)

    def _send(self, session, answer, method, signature, args):
        def done(ok, error):
            if (self._session is session or self._vision_session is session) and self._answer is answer:
                if error or ok is not True:
                    self._finish_answer(session, answer, tr("The Teleprompter could not display the answer."))
                elif method == "AppendStreamChunk" and args[-1]:
                    if self.current_stream_text.strip():
                        self._log_turn("AI Answer", self.current_stream_text.strip())
                        self.on_transcript_update(list(self._history))
                    self._answer = None
                    self.on_status_change(tr("Listening…") if self.running else tr("Idle"))

        self.bus.call(method, signature, args, done)

    def _finish_answer(self, _session, answer, error):
        if self._answer is answer:
            self._cancel_answer()
            self.on_status_change(error)
