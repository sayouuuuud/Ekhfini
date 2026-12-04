"""Coordinate audio transcription, answer providers, and the Shell teleprompter."""
from collections import deque
from contextlib import ExitStack
from dataclasses import dataclass, field
from datetime import datetime
from queue import Empty, Full, Queue
import re
import shutil
from threading import Event, Lock, Thread
from time import monotonic
import uuid

from gi.repository import GLib

from .ai_audio import FRAME_MS, PipeWireDeviceWatcher, PipeWireVadListener, resolve_capture_targets
from .ai_backends import CliStreamClient
from .ai_clients import AiError, GeminiStreamClient, GroqChatClient, GroqSttClient
from .ai_memory import InterviewMemory, append_coalesced_turn
from .ai_prompts import (
    MAX_TRANSCRIPT_CHARS,
    REFINE_MODES,
    answer_max_tokens,
    build_refine_prompt,
    build_screen_ocr_prompt,
    build_screen_prompt,
    build_system_prompt,
    context_budget_status,
    gemini_contents,
    groq_messages,
    interview_context,
    is_backchannel,
    is_candidate_echo,
    is_non_question_turn,
    normalize_words,
    silence_hallucination,
)
from .ai_secrets import AI_MODES, ANSWER_STYLES, DEFAULT_AI_SETTINGS
from .ai_transcript import (
    MAX_SESSION_LOG,
    format_transcript_markdown,
    generate_review_text,
    redact_secrets,
    save_markdown,
)
from .ai_vision import compress_screen_image, extract_screen_text, read_ai_capture
from .language import tr
from .voice_scroll import TranscriptWordFollower
from .vosk_engine import VoskWordStream, vosk_available

MAX_HUD_CHARS = 32768
_SPEAKER_PREFIX = re.compile(r"^(?:Candidate|Assistant|Answer|AI|You|Me|Sayed)\s*:\s*", re.IGNORECASE)
_OPENING_BUFFER_CHARS = 28
_MIN_ANSWER_CHARS = 12
_RECENT_CANDIDATE_SPEECH_SECONDS = 3.0


def _prompt_options(settings):
    return {key: settings.get(key, DEFAULT_AI_SETTINGS[key])
            for key in ("english_level", "show_question_simplifier", "simplifier_language")}


def _answer_opening(text, *, final=False):
    """Wait for real answer text before replacing the last complete HUD stream."""
    text = text.lstrip()
    if not final and len(text) < _OPENING_BUFFER_CHARS and not any(mark in text for mark in ("\n", ":")):
        return None
    text = _SPEAKER_PREFIX.sub("", text, count=1)
    cue = ""
    if text.startswith("Q: "):
        question, newline, text = text.partition("\n")
        if not newline:
            return None
        cue = question.rstrip() + newline
        text = _SPEAKER_PREFIX.sub("", text.lstrip(), count=1)
    if not text.strip():
        return None
    first_line, newline, _ = text.partition("\n")
    short_complete = len(first_line.strip()) >= 3 and (
        newline or (final and first_line.rstrip().endswith((".", "!", "?", "؟", "…"))))
    if len("".join(text.split())) < _MIN_ANSWER_CHARS and not short_complete:
        return None
    return cue + text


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
    cli: CliStreamClient | None = None
    keys: dict = field(default_factory=dict)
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
    last_interviewer_utterance: tuple[float, str] | None = None
    last_candidate_speech_at: float = float("-inf")
    targets: dict = field(default_factory=dict)
    watcher: PipeWireDeviceWatcher | None = None
    rebind_lock: Lock = field(default_factory=Lock)
    rebind_running: bool = False
    rebind_pending: bool = False
    failed_listeners: dict = field(default_factory=dict)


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

    _read_ai_capture = staticmethod(read_ai_capture)

    def __init__(self, dbus_client, store, on_status_change, on_transcript_update, on_quota_update=None):
        self.bus = dbus_client
        self.store = store
        self.on_status_change = on_status_change
        self.on_transcript_update = on_transcript_update
        self.on_quota_update = on_quota_update
        self._quota_idle_pending = False
        self._quota_lock = Lock()
        self.budget = {}
        self.current_stream_id = None
        self.current_stream_text = ""
        self._history = deque()
        self._session_log = deque(maxlen=MAX_SESSION_LOG)
        self._memory = InterviewMemory(store.directory, redact_fn=self._redact_keys)
        self._review_generation = 0
        self._review_cancel = Event()
        self._session = self._answer = None
        self._vision_session = None
        self._capture_pending = False
        self._transcription_sessions = Queue(maxsize=1)
        self._answer_sessions = Queue(maxsize=1)
        self._transcription_worker = self._answer_worker = None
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

    @property
    def memory_path(self):
        return self._memory.path

    @property
    def latest_answer(self):
        return self.current_stream_text.strip() or next(
            (entry["text"] for entry in reversed(self._session_log) if entry["speaker"] == "AI Answer"), "")

    def get_quota_summary(self):
        return self.store.load_usage()

    def record_usage(self, provider, **fields):
        try:
            self.store.record_usage(provider, **fields)
        except (OSError, ValueError):
            return
        if self.on_quota_update is None:
            return

        def deliver():
            with self._quota_lock:
                self._quota_idle_pending = False
            if not self._closed:
                self.on_quota_update(self.get_quota_summary())
            return GLib.SOURCE_REMOVE

        with self._quota_lock:
            if self._quota_idle_pending:
                return
            self._quota_idle_pending = True
        GLib.idle_add(deliver)

    def _log_turn(self, speaker, text):
        self._session_log.append({"time": datetime.now().strftime("%H:%M:%S"),
                                  "speaker": speaker, "text": text})

    def _redact_keys(self, text):
        try:
            return redact_secrets(text, self.store.load_secrets().values())
        except (OSError, ValueError):
            raise ValueError(tr("Could not load AI Companion keys.")) from None

    def save_transcript(self, directory=None):
        if not self.has_session_log:
            raise ValueError(tr("No transcript entries to save yet."))
        text = self._redact_keys(format_transcript_markdown(self._session_log))
        return save_markdown(text, "interview", directory)

    def save_review_markdown(self, review_text, directory=None):
        return save_markdown(self._redact_keys(review_text), "review", directory)

    def generate_review(self, on_done):
        entries = [entry.copy() for entry in self._session_log if entry["speaker"] in ("Interviewer", "You")]
        if not entries:
            on_done(None, tr("No transcript entries to review yet."))
            return
        self._review_generation += 1
        generation = self._review_generation
        self._review_cancel.set()
        self._review_cancel = cancel = Event()

        def run():
            try:
                settings = self.store.load_settings()
                keys = self.store.load_secrets()
                result, error = generate_review_text(entries, settings, keys, self.record_usage, cancel), None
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
        if not keys["groq_api_key"]:
            self.on_status_change(tr("Save your Groq API key before starting."))
            return
        try:
            self._answer_backend(settings, keys)
        except AiError as error:
            self.on_status_change(str(error))
            return
        try:
            context_budget_status(settings)
        except ValueError as error:
            self.on_status_change(str(error))
            return
        if self._vision_session is not None:
            self._vision_session.stopped.set()
            self._vision_session = None
            self._cancel_answer()
        self._history = deque(maxlen=settings["max_history_turns"])
        self._session_log.clear()
        self._memory.reset()
        self._review_cancel.set()
        self._review_generation += 1
        self.on_transcript_update([])
        self._session = session = _Session(settings, keys)
        self.current_stream_id, self.current_stream_text = None, ""
        if settings["voice_follow_enabled"] and settings["listen_user_mic"] and vosk_available():
            session.voice_follow = TranscriptWordFollower()
            session.vosk_worker = Thread(target=self._vosk_loop, args=(session,), daemon=True)
            session.vosk_worker.start()
        self.on_status_change(tr("Connecting to audio…"))
        if self._transcription_worker is None:
            self._transcription_worker = Thread(target=self._work,
                                               args=(self._transcription_sessions, self._transcribe), daemon=True)
            self._transcription_worker.start()
        self._watch_answers(session)
        _keep_latest(self._transcription_sessions, session)

    def _watch_answers(self, session):
        if self._answer_worker is None:
            self._answer_worker = Thread(target=self._work,
                                         args=(self._answer_sessions, self._stream_answers), daemon=True)
            self._answer_worker.start()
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
        self._memory.finish_session()
        self.on_status_change(tr("Idle"))

    def shutdown(self):
        self._closed = True
        self._review_cancel.set()
        self._memory.close()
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
        with GroqSttClient(session.keys["groq_api_key"], on_usage=self.record_usage) as groq:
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
                if text and silence_hallucination(text, wav, settings["vad_threshold"]):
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
        def note_candidate_speech(_rms, voiced):
            if voiced:
                session.last_candidate_speech_at = monotonic()

        listener = PipeWireVadListener(
            target, vad_threshold=session.settings["vad_threshold"], silence_ms=session.settings["silence_ms"],
            on_utterance=lambda wav: self._enqueue_audio(session, speaker, wav),
            on_frame_rms=note_candidate_speech if speaker == "Candidate" else None,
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
        now = monotonic()
        interview_turn = bool(text and speaker == "Interviewer" and mode == "interview")
        non_question = False
        if interview_turn:
            if is_candidate_echo(text, session.recent_candidate_utterances) or is_backchannel(text):
                if self._answer is None and not session.awaiting_manual:
                    self.on_status_change(tr("Listening…"))
                return
            non_question = is_non_question_turn(text)
        recent_short_interruption = (
            interview_turn and now - session.last_candidate_speech_at < _RECENT_CANDIDATE_SPEECH_SECONDS
            and bool(self.current_stream_id and self.current_stream_text and self.budget.get("visible", True))
            and not any(mark in text for mark in ("?", "؟")) and len(normalize_words(text)) < 6
        )
        if text:
            if speaker == "Candidate":
                session.last_candidate_speech_at = max(session.last_candidate_speech_at, now)
                words = normalize_words(text)
                if words:
                    session.recent_candidate_utterances.append((now, set(words), " ".join(words)))
                    if mode == "interview":
                        self._retract_late_interviewer_echo(session, now, words)
            elif interview_turn and not non_question and not recent_short_interruption:
                session.last_interviewer_utterance = (now, text)
            append_coalesced_turn(self._history, speaker, text)
            self._log_turn("You" if speaker == "Candidate" else speaker, text)
            if mode == "interview":
                self._memory.record(
                    speaker,
                    text,
                    groq_key=session.keys.get("groq_api_key", ""),
                    groq_model=session.settings.get("groq_chat_model", "openai/gpt-oss-20b"),
                )
            self.on_transcript_update(list(self._history))
        if (interview_turn and not non_question and not recent_short_interruption
                and session.settings["trigger_mode"] == "auto" and not session.awaiting_manual):
            self._request_answer(session)
        elif self._answer is None and not session.awaiting_manual:
            self.on_status_change(tr("Listening…"))

    def _retract_late_interviewer_echo(self, session, now, candidate_words):
        last = session.last_interviewer_utterance
        if last is None:
            return
        iv_ts, iv_text = last
        if now - iv_ts > 5.0:
            return
        probe = deque([(now, set(candidate_words), " ".join(candidate_words))])
        if not is_candidate_echo(iv_text, probe, now=now):
            return
        session.last_interviewer_utterance = None
        cleaned = iv_text.strip()
        if self._history and self._history[-1]["speaker"] == "Interviewer":
            if self._history[-1]["text"] == cleaned:
                self._history.pop()
            elif self._history[-1]["text"].endswith(" " + cleaned):
                self._history[-1] = {
                    "speaker": "Interviewer",
                    "text": self._history[-1]["text"][:-(len(cleaned) + 1)].rstrip(),
                }
        if (self._session_log and self._session_log[-1]["speaker"] == "Interviewer"
                and self._session_log[-1]["text"] == cleaned):
            self._session_log.pop()
        self._memory.drop_recent_interviewer_echo(cleaned)
        if self._answer is not None:
            self._cancel_answer()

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
        self._memory.reset()
        self.current_stream_id, self.current_stream_text = None, ""
        self._review_cancel.set()
        self._review_generation += 1
        self.on_transcript_update([])
        if self.running:
            self._session.history_generation += 1
            self._session.awaiting_manual = False
            self._session.recent_candidate_utterances.clear()
            self._session.last_interviewer_utterance = None
            self._session.last_candidate_speech_at = float("-inf")
            for listener in self._session.listeners.values():
                listener.clear()
            if self.ready:
                self.on_status_change(tr("Listening…"))

    @staticmethod
    def _answer_backend(settings, keys, *, vision=False):
        if settings.get("answer_backend", "api") == "api":
            if not keys["gemini_api_key"]:
                raise AiError(tr("Save your Gemini API key before generating answers."))
            return None
        cli = CliStreamClient(settings)
        cli.check_ready()
        if vision and not cli.supports_vision:
            raise AiError(tr("The selected answer CLI does not support screen images."))
        return cli

    def _request_answer(self, session):
        try:
            settings = self.store.load_settings()
        except (OSError, ValueError):
            self.on_status_change(tr("Could not load AI Companion settings."))
            return
        mode = settings["ai_mode"]
        try:
            context = interview_context(settings) if mode == "interview" else ""
            cli = self._answer_backend(settings, session.keys)
        except (ValueError, AiError) as error:
            self.on_status_change(str(error))
            return
        session.settings["ai_mode"] = mode
        memory = self._memory.prompt_context(len(self._history)) if mode == "interview" else ""
        prompt = build_system_prompt(self.budget, context, settings["answer_style"], mode=mode,
                                     session_memory=memory, **_prompt_options(settings))
        self._queue_answer(settings, session.keys, cli, prompt, list(self._history))

    def refine_last_answer(self, mode):
        if mode not in REFINE_MODES or self._closed or not self.bus.connected:
            return
        previous = self.latest_answer
        if not previous:
            self.on_status_change(tr("Generate an answer before refining it."))
            return
        try:
            settings, keys = self.store.load_settings(), self.store.load_secrets()
            cli = self._answer_backend(settings, keys)
            context = interview_context(settings)
        except (ValueError, AiError) as error:
            self.on_status_change(str(error))
            return
        except OSError:
            self.on_status_change(tr("Could not load AI Companion settings or keys."))
            return
        memory = self._memory.prompt_context(len(self._history)) if settings["ai_mode"] == "interview" else ""
        prompt, history = build_refine_prompt(mode, previous, self.budget, context, settings["ai_mode"],
                                              session_memory=memory, **_prompt_options(settings))
        self._queue_answer(settings, keys, cli, prompt, history,
                           style="technical" if mode == "deeper" else "concise")

    def _queue_answer(self, settings, keys, cli, prompt, history, *, style=None, image=None):
        self._cancel_answer()
        session = self._session or self._vision_session
        if session is None:
            self._vision_session = session = _Session(settings, keys)
            self._watch_answers(session)
        prefix = "ai-follow" if session.voice_follow else "ai"
        image_bytes, image_mime = image or (None, "image/png")
        answer = _Answer(prompt, gemini_contents(history), f"{prefix}-{uuid.uuid4().hex[:10]}",
                         style or settings["answer_style"], history, settings["gemini_model"],
                         settings["fallback_gemini_model"], settings["groq_fallback_enabled"],
                         settings["groq_chat_model"], mode=settings["ai_mode"], image_png=image_bytes,
                         image_mime_type=image_mime, cli=cli, keys=keys)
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
            cli = self._answer_backend(settings, keys, vision=False)
            if (cli is not None and not cli.supports_vision
                    and not shutil.which("tesseract") and not keys.get("gemini_api_key")):
                raise AiError(tr("The selected answer CLI does not support screen images."))
        except AiError as error:
            self.on_status_change(str(error))
            return
        except (OSError, ValueError):
            self.on_status_change(tr("Could not load AI Companion settings or keys."))
            return
        mode = settings.get("ai_mode", "interview")
        try:
            context = interview_context(settings) if mode == "interview" else ""
        except ValueError as error:
            self.on_status_change(str(error))
            return
        options = _prompt_options(settings)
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
            memory = self._memory.prompt_context(len(self._history)) if mode == "interview" else ""
            if cli is None or cli.supports_vision:
                image = compress_screen_image(png) if cli is None else (png, "image/png")
                prompt, history = build_screen_prompt(self.budget, context, settings["answer_style"], mode,
                                                      session_memory=memory, **options)
                self._queue_answer(settings, keys, cli, prompt, history, image=image)
                return

            self.on_status_change(tr("Reading screen text…"))

            def deliver(screen_text):
                if self._closed or not self.bus.connected:
                    return GLib.SOURCE_REMOVE
                if len("".join(screen_text.split())) >= 12:
                    prompt, history = build_screen_ocr_prompt(
                        screen_text, self.budget, context, settings["answer_style"], mode,
                        session_memory=memory, **options
                    )
                    self._queue_answer(settings, keys, cli, prompt, history, image=None)
                elif keys.get("gemini_api_key"):
                    self.on_status_change(tr("Using Gemini vision for screen image…"))
                    image = compress_screen_image(png)
                    prompt, history = build_screen_prompt(self.budget, context, settings["answer_style"], mode,
                                                          session_memory=memory, **options)
                    self._queue_answer(settings, keys, None, prompt, history, image=image)
                else:
                    self.on_status_change(
                        tr("No readable text found on screen. Install tesseract or save a Gemini API key.")
                    )
                return GLib.SOURCE_REMOVE

            def run_ocr():
                screen_text = extract_screen_text(png)
                GLib.idle_add(deliver, screen_text)

            Thread(target=run_ocr, daemon=True).start()

        self.bus.call("CaptureForAi", callback=captured, timeout=10000)

    def _cancel_answer(self, finalize=True):
        answer, self._answer = self._answer, None
        if answer is not None:
            answer.cancelled.set()
            if finalize and self.current_stream_id == answer.stream_id:
                self.bus.call("AppendStreamChunk", "(ssb)", (answer.stream_id, "", True))

    def _stream_answers(self, session):
        gemini = gemini_key = None
        with ExitStack() as providers:
            for answer in _jobs(session.answers, session.stopped):
                if answer.cancelled.is_set():
                    continue
                try:
                    if answer.cli is not None:
                        stream = answer.cli.stream_answer(
                            answer.prompt, answer.contents, cancel_event=answer.cancelled,
                            image_png_bytes=answer.image_png, image_mime_type=answer.image_mime_type,
                            max_tokens=answer_max_tokens(answer.mode, answer.style, answer.image_png is not None),
                        )
                        self._consume_answer(session, answer, stream)
                    else:
                        key = answer.keys["gemini_api_key"]
                        if key != gemini_key:
                            providers.close()
                            gemini_key = None
                            gemini = providers.enter_context(GeminiStreamClient(key, on_usage=self.record_usage))
                            gemini_key = key
                        self._stream_answer(session, gemini, answer)
                except AiError as error:
                    self._post(session, self._finish_answer, answer, str(error))

    def _stream_answer(self, session, gemini, answer):
        providers = [("primary", answer.gemini_model)]
        if answer.fallback_gemini_model and answer.fallback_gemini_model != answer.gemini_model:
            providers.append(("fallback", answer.fallback_gemini_model))
        if answer.groq_fallback_enabled and answer.image_png is None:
            providers.append(("groq", answer.groq_chat_model))
        max_tokens = answer_max_tokens(answer.mode, answer.style, answer.image_png is not None)
        for index, (provider, model) in enumerate(providers):
            if answer.cancelled.is_set() or session.stopped.is_set():
                return
            if provider != "primary":
                message = tr("Switched to Groq backup model…") if provider == "groq" else tr("Switched to fallback model…")
                self._post(session, self._fallback_status, answer, message)
            try:
                if provider == "groq":
                    with GroqChatClient(answer.keys["groq_api_key"], on_usage=self.record_usage) as groq:
                        stream = groq.stream_answer(groq_messages(answer.prompt, answer.history_snapshot), model,
                                                    answer.cancelled, max_tokens=max_tokens)
                        self._consume_answer(session, answer, stream)
                else:
                    if answer.image_png is None:
                        stream = gemini.stream_answer(answer.prompt, answer.contents, model, answer.cancelled,
                                                      max_tokens=max_tokens)
                    else:
                        stream = gemini.stream_answer(answer.prompt, answer.contents, model, answer.cancelled,
                                                      image_png_bytes=answer.image_png, max_tokens=max_tokens,
                                                      image_mime_type=answer.image_mime_type)
                    self._consume_answer(session, answer, stream)
                return
            except AiError as error:
                if answer.cancelled.is_set() or session.stopped.is_set():
                    return
                if not error.retryable or getattr(error, "published_any", False) or index == len(providers) - 1:
                    raise

    def _fallback_status(self, _session, answer, message):
        if self._answer is answer and not answer.cancelled.is_set():
            self.on_status_change(message)

    def _consume_answer(self, session, answer, stream):
        published_any = False
        pending, remaining, last_sent = "", MAX_HUD_CHARS, monotonic()
        try:
            for text in stream:
                if answer.cancelled.is_set() or session.stopped.is_set():
                    return
                encoded = text.encode("utf-16-le", errors="replace")[:remaining * 2]
                text = encoded.decode("utf-16-le", errors="ignore")
                pending += text
                remaining -= len(encoded) // 2
                now = monotonic()
                if not published_any:
                    opening = _answer_opening(pending)
                    if opening is not None:
                        self._post(session, self._publish, answer, opening, False)
                        published_any = True
                        pending, last_sent = "", now
                elif pending and ("\n" in text or now - last_sent >= 0.05):
                    self._post(session, self._publish, answer, pending, False)
                    pending, last_sent = "", now
                if remaining == 0:
                    break
            if answer.cancelled.is_set() or session.stopped.is_set():
                return
            if not published_any:
                pending = _answer_opening(pending, final=True)
                if pending is None:
                    message = "The answer CLI returned no text." if answer.cli else "Gemini returned no answer."
                    raise AiError(tr(message), retryable=True)
            self._post(session, self._publish, answer, pending, True)
        except AiError as error:
            error.published_any = published_any
            raise
        finally:
            stream.close()

    def _publish(self, session, answer, chunk, final):
        if self._answer is not answer:
            return
        is_new_stream = self.current_stream_id != answer.stream_id
        if is_new_stream:
            if not chunk:
                if final:
                    message = "The answer CLI returned no text." if answer.cli else "Gemini returned no answer."
                    self._finish_answer(session, answer, tr(message))
                return
            self.current_stream_id, self.current_stream_text = answer.stream_id, ""
            if session.settings["auto_show_hud"] and not self.budget.get("visible"):
                self._send(session, answer, "SetTeleprompterVisible", "(b)", (True,))
            title = "" if session.voice_follow else tr("AI Answer")
            self._send(session, answer, "SetTeleprompterContent", "(sss)", (title, "", "stream"))
        self.current_stream_text += chunk
        if is_new_stream:
            self.on_transcript_update(list(self._history))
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
                        final_text = self.current_stream_text.strip()
                        self._log_turn("AI Answer", final_text)
                        if session.settings.get("ai_mode", "interview") == "interview":
                            self._memory.record("AI Suggestion", final_text)
                        self.on_transcript_update(list(self._history))
                    self._answer = None
                    self.on_status_change(tr("Listening…") if self.running else tr("Idle"))

        self.bus.call(method, signature, args, done)

    def _finish_answer(self, _session, answer, error):
        if self._answer is answer:
            self._cancel_answer()
            self.on_status_change(error)
