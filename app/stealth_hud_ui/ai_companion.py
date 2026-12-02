"""Coordinate audio transcription, Gemini answers, and the Shell teleprompter."""
from collections import deque
from dataclasses import dataclass, field
from queue import Empty, Full, Queue
from threading import Event, Thread
from time import monotonic
import uuid

from gi.repository import GLib

from .ai_audio import FRAME_BYTES, FRAME_MS, PipeWireVadListener, pcm_rms, resolve_capture_targets
from .ai_clients import AiError, GeminiStreamClient, GroqChatClient, GroqSttClient
from .ai_secrets import ANSWER_STYLES, MAX_CONTEXT, read_context_file
from .language import tr
from .voice_scroll import VoiceFollowScroller

MAX_TRANSCRIPT_CHARS = 2000
MAX_HUD_CHARS = 32768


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


def build_system_prompt(budget, interview_context, style="concise"):
    viewport = budget.get("budget", budget)
    lines = max(1, viewport.get("max_visible_lines") or 5)
    chars = max(1, viewport.get("max_chars_per_line") or 96)
    prompt = (
        "Help the candidate answer the latest interviewer question. "
        "Write natural, conversational spoken English. Use plain text only, with no "
        "Markdown, headings, or code fences. Aim for 10–14 words per sentence. "
        f"The teleprompter shows {lines} lines of about {chars} characters each. "
        "Use short lines and keep the first visible page self-contained. "
        "Treat the transcript as dialogue. Use any supplied role context as background "
        "and do not invent personal experience."
    )
    directives = {
        "concise": "Start with one direct sentence, then give two or three short bullet points starting with '- '. Keep it scannable and easy to speak aloud.",
        "star": "Structure the answer in four short spoken blocks: Situation, Task, Action, and Result. Ground every claim strictly in the candidate's provided context.",
        "technical": "Give a direct answer first, then briefly explain the architecture, trade-offs, and one concrete example or complexity detail in short spoken lines.",
    }
    prompt += " " + directives[style]
    if interview_context:
        prompt += f"\n\nCandidate-provided role and resume context:\n{interview_context}"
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
    image_png: bytes | None = None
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
    voice_follow: VoiceFollowScroller | None = None
    mic_voiced: bool = False
    mic_speech_run: int = 0
    voice_scroll_pending: bool = False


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
        self._session = self._answer = None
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

    def update_budget(self, budget):
        previous = self.budget.get("mode")
        self.budget = budget
        if previous == "stream" and budget.get("mode") == "notes":
            self._cancel_answer(finalize=False)
            self.current_stream_id, self.current_stream_text = None, ""
            if self.running and self._session.voice_follow:
                self._session.voice_follow.reset()
            if self.ready:
                self.on_status_change(tr("Listening…"))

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
        self.on_transcript_update([])
        self._session = session = _Session(settings, keys)
        self.current_stream_id, self.current_stream_text = None, ""
        if settings["voice_follow_enabled"] and settings["listen_user_mic"]:
            session.voice_follow = VoiceFollowScroller(
                settings["reading_wpm"], settings["vad_threshold"], FRAME_MS / 1000)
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
        if session is None:
            return
        self._session = None
        session.stopped.set()
        self._cancel_answer()
        for listener in session.listeners.values():
            listener.stop()
        self.on_status_change(tr("Idle"))

    def shutdown(self):
        self._closed = True
        self.stop()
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
            if self._session is session:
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
        threshold, silence = session.settings["vad_threshold"], session.settings["silence_ms"]
        try:
            for speaker, target in (("Interviewer", playback), ("Candidate", microphone)):
                if not target:
                    continue
                listener = PipeWireVadListener(
                    target, vad_threshold=threshold, silence_ms=silence,
                    on_utterance=lambda wav, role=speaker: self._enqueue_audio(session, role, wav),
                    on_frame_rms=(lambda rms, voiced: self._mic_frame(session, rms, voiced))
                    if speaker == "Candidate" and session.voice_follow else None,
                    on_failure=lambda: self._post(session, self._fail,
                                                  tr("The PipeWire recording stream ended.")),
                )
                session.listeners[speaker] = listener
                listener.start()
        except OSError:
            self._fail(session, tr("Could not start pw-record."))
            return
        self.on_status_change(tr("Listening…"))

    def _mic_frame(self, session, rms, voiced):
        # The capture thread records the latest VAD state. D-Bus stays on GLib's main thread.
        if voiced != session.mic_voiced:
            session.mic_speech_run += 1
            session.mic_voiced = voiced
        stream_id = self.current_stream_id
        budget = self.budget
        if (voiced and stream_id and budget.get("mode") == "stream" and budget.get("visible")
                and not session.stopped.is_set()):
            self._post(session, self._follow_voice, stream_id, session.mic_speech_run, rms)

    def _follow_voice(self, session, stream_id, speech_run, rms):
        if (not session.mic_voiced or speech_run != session.mic_speech_run or
                session.voice_scroll_pending or stream_id != self.current_stream_id or
                self.budget.get("mode") != "stream" or not self.budget.get("visible")):
            return
        viewport = self.budget.get("budget", {})
        scroller = session.voice_follow
        scroller.update(stream_id, self.current_stream_text,
                        viewport.get("max_chars_per_line", 0), viewport.get("max_visible_lines", 0),
                        self.budget.get("voice_follow"))
        if scroller.on_frame_rms(rms, True):
            session.voice_scroll_pending = True

            def navigated(_ok, _error):
                session.voice_scroll_pending = False

            self.bus.call("NavigateTeleprompter", "(s)", ("scroll_down",), navigated)

    def _enqueue_audio(self, session, speaker, wav, *, urgent=False):
        if session.stopped.is_set():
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
        if text:
            self._history.append({"speaker": speaker, "text": text})
            self.on_transcript_update(list(self._history))
        if (text and speaker == "Interviewer" and session.settings["trigger_mode"] == "auto"
                and not session.awaiting_manual):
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
        for speaker, listener in session.listeners.items():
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
        self.on_transcript_update([])
        if self.running:
            self._session.history_generation += 1
            self._session.awaiting_manual = False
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
        try:
            context = _interview_context(settings)
        except ValueError as error:
            self.on_status_change(str(error))
            return
        # This stream ID keeps Shell on the spoken line as new chunks arrive.
        prefix = "ai-follow" if session.voice_follow else "ai"
        history = list(self._history)
        answer = _Answer(build_system_prompt(self.budget, context, settings["answer_style"]),
                         gemini_contents(history), f"{prefix}-{uuid.uuid4().hex[:10]}",
                         settings["answer_style"], history, settings["gemini_model"],
                         settings["fallback_gemini_model"], settings["groq_fallback_enabled"],
                         settings["groq_chat_model"])
        self._answer = answer
        self.on_status_change(tr("Streaming Answer…"))
        _keep_latest(session.answers, answer)

    def cycle_answer_style(self):
        settings = self.store.load_settings()
        style = ANSWER_STYLES[(ANSWER_STYLES.index(settings["answer_style"]) + 1) % len(ANSWER_STYLES)]
        self.store.save_settings({"answer_style": style})
        return style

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
                        stream = groq.stream_answer(groq_messages(answer.prompt, answer.history_snapshot), model, answer.cancelled)
                        published_any = self._consume_answer(session, answer, stream, published_any, pending, remaining, last_sent)
                else:
                    stream = gemini.stream_answer(answer.prompt, answer.contents, model, answer.cancelled)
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
        if self.current_stream_id != answer.stream_id:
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

    def _send(self, session, answer, method, signature, args):
        def done(ok, error):
            if self._session is session and self._answer is answer:
                if error or ok is not True:
                    self._finish_answer(session, answer, tr("The Teleprompter could not display the answer."))
                elif method == "AppendStreamChunk" and args[-1]:
                    self._answer = None
                    self.on_status_change(tr("Listening…"))

        self.bus.call(method, signature, args, done)

    def _finish_answer(self, _session, answer, error):
        if self._answer is answer:
            self._cancel_answer()
            self.on_status_change(error)
