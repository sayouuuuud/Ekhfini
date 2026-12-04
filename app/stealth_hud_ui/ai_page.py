"""GTK controls for the opt-in AI Companion session."""
from threading import Thread

from gi.repository import Adw, GLib, Gtk

from .ai_clients import AiError, test_gemini, test_groq
from .ai_companion import AiCompanionService
from .ai_secrets import AI_MODES, ANSWER_STYLES, AiStore, DEFAULT_AI_SETTINGS, DEFAULT_KEYS, MAX_CONTEXT, read_context_file, valid_key, valid_model
from .language import tr
from .widgets import button, button_row, choices, choose_file, group, spin, toggle

STT_MODELS = ("whisper-large-v3-turbo", "whisper-large-v3")
TRIGGER_MODES = ("auto", "manual")


class AiPage(Adw.PreferencesPage):
    def __init__(self, host):
        super().__init__()
        self.host = host
        self.store = AiStore(host.store.directory)
        self.service = None
        self._closed = self._testing = False
        self._loading = True

        live = group(self, tr("Live AI Companion"),
                     tr("Audio from the selected sources goes to Groq for transcription. "
                        "Transcripts and interview context go to Gemini when you generate an answer."))
        self.status, self.listen = button_row(live, tr("Session"), tr("Start Listening"),
                                              self._toggle_listening, tr("Idle"))
        self.listen.add_css_class("suggested-action")
        self.ai_mode = choices(
            live,
            tr("AI Mode"),
            (tr("Interview Mode (Humanized + .md Persona)"), tr("Assessment Mode (Direct + Locked Teleprompter)")),
            self._ai_mode_changed,
        )
        actions = Adw.ActionRow(title=tr("Live Actions"))
        self.answer = button(tr("Answer Now"), lambda: self.service.answer_now())
        self.solve = button(tr("Solve Screen"), lambda: self.service.solve_screen())
        self.solve.set_sensitive(False)
        self.clear = button(tr("Clear History"), lambda: self.service.clear_history())
        self.answer.set_sensitive(False)
        self.clear.set_sensitive(False)
        actions.add_suffix(self.answer)
        actions.add_suffix(self.solve)
        actions.add_suffix(self.clear)
        live.add(actions)
        export = Adw.ActionRow(title=tr("Session Export & Review"),
                               subtitle=tr("Review sends the transcript to Gemini."), use_markup=False)
        self.save_transcript_btn = button(tr("Save Transcript (.md)"), self._save_transcript)
        self.review_btn = button(tr("Review Performance"), self._review_performance)
        self.save_transcript_btn.set_sensitive(False)
        self.review_btn.set_sensitive(False)
        self._review_running = False
        export.add_suffix(self.save_transcript_btn)
        export.add_suffix(self.review_btn)
        live.add(export)
        self.transcript = self._text_area(live, tr("Recent Transcript"), 90, editable=False)

        credentials = group(self, tr("API Keys (Saved Locally)"))
        self.groq_key = Adw.PasswordEntryRow(title=tr("Groq API Key"))
        self.gemini_key = Adw.PasswordEntryRow(title=tr("Gemini API Key"))
        credentials.add(self.groq_key)
        credentials.add(self.gemini_key)
        keys = Adw.ActionRow(title=tr("API Connections"))
        keys.add_suffix(button(tr("Save Keys"), self._save_keys))
        self.test_connection = button(tr("Test Connection"), self._test_connection)
        keys.add_suffix(self.test_connection)
        credentials.add(keys)

        models = group(self, tr("Model & Trigger Settings"),
                       tr("Settings changes apply the next time you start listening."))
        self.gemini_model = Adw.EntryRow(title=tr("Gemini Model"), show_apply_button=True)
        self.gemini_model.connect("apply", lambda *_: self._save_model(report=True))
        models.add(self.gemini_model)
        self.fallback_model = Adw.EntryRow(title=tr("Fallback Gemini Model"), show_apply_button=True)
        self.fallback_model.connect("apply", lambda *_: self._save_fallback_model(report=True))
        models.add(self.fallback_model)
        self.groq_fallback = toggle(models, tr("Use Groq Backup on Rate Limit"),
                                    lambda value: self._save_setting("groq_fallback_enabled", value))
        self.answer_style = choices(models, tr("Answer Style"),
                                    (tr("Concise (Bullets)"), tr("STAR (Behavioral)"), tr("Technical Deep Dive")),
                                    lambda index: self._choose("answer_style", ANSWER_STYLES, index))
        self.groq_model = choices(models, tr("Groq STT Model"), STT_MODELS,
                                  lambda index: self._choose("groq_stt_model", STT_MODELS, index))
        self.trigger = choices(models, tr("Trigger Mode"),
                               (tr("Auto on Interviewer Pause"), tr('Manual (“Answer Now” Only)')),
                               lambda index: self._choose("trigger_mode", TRIGGER_MODES, index))
        self.mic = toggle(models, tr("Listen to My Mic for Context"),
                          lambda value: self._save_setting("listen_user_mic", value))
        self.auto_show = toggle(models, tr("Auto-Show Teleprompter on Answer"),
                                lambda value: self._save_setting("auto_show_hud", value))
        self.silence = spin(models, tr("Pause Detection (ms)"), 400, 2000, 50,
                            lambda value: self._save_setting("silence_ms", int(value)))
        self.voice_follow = toggle(models, tr("Voice-Follow Auto-Scroll"), self._voice_follow_changed,
                                   tr("Requires Listen to My Mic for Context."))
        self.reading_wpm = spin(models, tr("Reading Speed (WPM)"), 90, 220, 1,
                                lambda value: self._save_setting("reading_wpm", int(value)))

        context = group(self, tr("Interview Context (Role / Resume Notes)"))
        self.context_file_row, _ = button_row(context, tr("Context File (.md / .txt)"),
                                              tr("Choose File…"), self._choose_context_file)
        self.clear_context_file = button(tr("Clear"), lambda: self._set_context_file(None))
        self.context_file_row.add_suffix(self.clear_context_file)
        self.context = self._text_area(context, tr("Interview Context"), 100)
        button_row(context, tr("Role and Resume Notes"), tr("Save Context"), self._save_context)
        self._load()

    @staticmethod
    def _text_area(container, title, height, editable=True):
        label = Gtk.Label(label=title, xalign=0, margin_top=8)
        text = Gtk.TextView(editable=editable, cursor_visible=editable, wrap_mode=Gtk.WrapMode.WORD_CHAR,
                            top_margin=8, bottom_margin=8, left_margin=8, right_margin=8)
        text.update_relation([Gtk.AccessibleRelation.LABELLED_BY], [[label]])
        scroll = Gtk.ScrolledWindow(min_content_height=height, child=text, margin_bottom=8)
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        container.add(label)
        container.add(scroll)
        return text

    def bind_client(self, dbus_client):
        self.service = AiCompanionService(dbus_client, self.store, self._status_changed, self._transcript_changed)

    def connection_changed(self, connected):
        self.solve.set_sensitive(connected)

    def handle_action(self, action):
        if action == "answer_now":
            self.service.answer_now()
        elif action == "solve_screen":
            self.service.solve_screen()
        elif action == "toggle_style":
            try:
                style = self.service.cycle_answer_style()
            except (OSError, ValueError):
                self.host.toast(tr("Could not save the AI Companion settings."))
                return
            self._settings["answer_style"] = style
            self._loading = True
            self.answer_style.set_selected(ANSWER_STYLES.index(style))
            self._loading = False
            labels = (tr("Concise (Bullets)"), tr("STAR (Behavioral)"), tr("Technical Deep Dive"))
            self.host.toast(tr("Answer style: {style}").format(style=labels[ANSWER_STYLES.index(style)]))

    def _load(self):
        try:
            settings = self.store.load_settings()
        except (OSError, ValueError):
            settings = DEFAULT_AI_SETTINGS
            self.status.set_subtitle(tr("Could not load AI Companion settings."))
        try:
            keys = self.store.load_secrets()
        except (OSError, ValueError):
            keys = DEFAULT_KEYS
            self.status.set_subtitle(tr("Could not load AI Companion keys."))
        self._settings = settings
        self.ai_mode.set_selected(AI_MODES.index(settings["ai_mode"]))
        self.groq_key.set_text(keys["groq_api_key"])
        self.gemini_key.set_text(keys["gemini_api_key"])
        self.gemini_model.set_text(settings["gemini_model"])
        self.fallback_model.set_text(settings["fallback_gemini_model"])
        self.groq_fallback.set_active(settings["groq_fallback_enabled"])
        self.answer_style.set_selected(ANSWER_STYLES.index(settings["answer_style"]))
        self.groq_model.set_selected(STT_MODELS.index(settings["groq_stt_model"]))
        self.trigger.set_selected(TRIGGER_MODES.index(settings["trigger_mode"]))
        self.mic.set_active(settings["listen_user_mic"])
        self.auto_show.set_active(settings["auto_show_hud"])
        self.silence.set_value(settings["silence_ms"])
        self.voice_follow.set_active(settings["voice_follow_enabled"])
        self.reading_wpm.set_value(settings["reading_wpm"])
        self.reading_wpm.set_sensitive(settings["voice_follow_enabled"])
        self.context.get_buffer().set_text(settings["interview_context"])
        self._refresh_context_file()
        self._loading = False

    def _keys(self):
        return self.groq_key.get_text().strip(), self.gemini_key.get_text().strip()

    def _save_keys(self):
        try:
            self.store.save_secrets(*self._keys())
        except (OSError, ValueError):
            self.host.toast(tr("Could not save the AI Companion keys."))
        else:
            self.host.toast(tr("API keys saved locally."))

    def _choose(self, key, options, index):
        if index < len(options):
            self._save_setting(key, options[index])

    def _ai_mode_changed(self, index):
        if index >= len(AI_MODES):
            return
        mode = AI_MODES[index]
        if self._save_setting("ai_mode", mode) and not self._loading and self.service is not None:
            self.service.set_ai_mode(mode)

    def _voice_follow_changed(self, enabled):
        self.reading_wpm.set_sensitive(enabled)
        self._save_setting("voice_follow_enabled", enabled)

    def _save_setting(self, key, value):
        if self._loading:
            return True
        try:
            if self._settings[key] != value:
                self._settings = self.store.save_settings({key: value})
        except (OSError, ValueError):
            self.host.toast(tr("Could not save the AI Companion settings."))
            return False
        return True

    def _save_model(self, report=False):
        model = self.gemini_model.get_text().strip()
        if not valid_model(model):
            self.host.toast(tr("Enter a valid Gemini model ID."))
            return False
        saved = self._save_setting("gemini_model", model)
        if saved and report:
            self.host.toast(tr("Gemini model saved."))
        return saved

    def _save_fallback_model(self, report=False):
        model = self.fallback_model.get_text().strip()
        if model and not valid_model(model):
            self.host.toast(tr("Enter a valid Gemini model ID."))
            return False
        saved = self._save_setting("fallback_gemini_model", model)
        if saved and report:
            self.host.toast(tr("Fallback model saved."))
        return saved

    def _save_context(self):
        buffer = self.context.get_buffer()
        context = buffer.get_text(*buffer.get_bounds(), True).strip()
        if len(context) > MAX_CONTEXT:
            self.host.toast(tr("Interview context is limited to {count} characters.").format(count=MAX_CONTEXT))
        elif self._save_setting("interview_context", context):
            self.host.toast(tr("Interview context saved."))

    def _choose_context_file(self):
        choose_file(self.host, self._settings["context_file"], self._set_context_file,
                    tr("Choose a Context File"), ("*.md", "*.txt"))

    def _set_context_file(self, path):
        if self._save_setting("context_file", path):
            self._refresh_context_file()

    def _refresh_context_file(self):
        path = self._settings["context_file"]
        self.clear_context_file.set_sensitive(path is not None)
        self.context_file_row.set_tooltip_text(path)
        if path is None:
            subtitle = tr("No file selected")
        else:
            try:
                count = len(read_context_file(path))
            except ValueError as error:
                subtitle = f"{path}\n{error}"
            else:
                subtitle = tr("{path} · {count} characters loaded").format(path=path, count=count)
        self.context_file_row.set_subtitle(subtitle)

    def _test_connection(self):
        if self._testing:
            return
        groq_key, gemini_key = self._keys()
        model = self.gemini_model.get_text().strip()
        if not all(key and valid_key(key) for key in (groq_key, gemini_key)):
            self.host.toast(tr("Enter both API keys to test the connection."))
            return
        if not valid_model(model):
            self.host.toast(tr("Enter a valid Gemini model ID."))
            return
        self._testing = True
        self.test_connection.set_sensitive(False)

        def run():
            try:
                test_groq(groq_key)
                test_gemini(gemini_key, model)
            except AiError as error:
                message = str(error)
            except (OSError, RuntimeError, ValueError):
                message = tr("Could not test the API connections.")
            else:
                message = tr("Groq and Gemini connections succeeded.")
            GLib.idle_add(self._connection_test_finished, message)

        Thread(target=run, daemon=True).start()

    def _connection_test_finished(self, message):
        self._testing = False
        if not self._closed:
            self.test_connection.set_sensitive(True)
            self.host.toast(message)
        return GLib.SOURCE_REMOVE

    def _toggle_listening(self):
        if self.service.running:
            self.service.stop()
        elif self._save_model() and self._save_fallback_model():
            self.service.start()

    def _status_changed(self, message):
        if self._closed:
            return
        self.status.set_subtitle(message)
        running = self.service.running
        self.listen.set_label(tr("Stop Listening") if running else tr("Start Listening"))
        self.listen.remove_css_class("suggested-action" if running else "destructive-action")
        self.listen.add_css_class("destructive-action" if running else "suggested-action")
        self.answer.set_sensitive(self.service.ready)

    def _transcript_changed(self, turns):
        if self._closed:
            return
        lines = [f"{tr('Interviewer') if turn['speaker'] == 'Interviewer' else tr('You')}: {turn['text']}"
                 for turn in turns[-6:]]
        buffer = self.transcript.get_buffer()
        buffer.set_text("\n".join(lines))
        buffer.place_cursor(buffer.get_end_iter())
        self.transcript.scroll_mark_onscreen(buffer.get_insert())
        self.clear.set_sensitive(bool(turns))
        self._update_export_buttons()

    def _update_export_buttons(self):
        available = self.service.has_session_log
        if not available:
            self._review_running = False
        self.save_transcript_btn.set_sensitive(available)
        self.review_btn.set_sensitive(available and not self._review_running)

    def _save_transcript(self):
        try:
            path = self.service.save_transcript()
        except (OSError, ValueError) as error:
            self.host.toast(str(error) if isinstance(error, ValueError) else tr("Could not save the transcript."))
        else:
            self.host.toast(tr("Transcript saved."), folder=str(path.parent))

    def _review_performance(self):
        self._review_running = True
        self._update_export_buttons()
        self.status.set_subtitle(tr("Generating review…"))

        def done(text, error):
            if self._closed:
                return
            self._review_running = False
            self._update_export_buttons()
            self._status_changed(tr("Listening…") if self.service.ready else tr("Idle"))
            if error:
                self.host.toast(error)
            else:
                self._show_review(text)

        self.service.generate_review(done)

    def _show_review(self, text):
        dialog = Adw.Dialog(title=tr("Interview Review"), content_width=640, content_height=500)
        toolbar = Adw.ToolbarView()
        header = Adw.HeaderBar()
        save = button(tr("Save Review (.md)"), lambda: self._save_review(text))
        header.pack_end(save)
        toolbar.add_top_bar(header)
        view = Gtk.TextView(editable=False, cursor_visible=False, wrap_mode=Gtk.WrapMode.WORD_CHAR,
                            top_margin=16, bottom_margin=16, left_margin=16, right_margin=16)
        view.get_buffer().set_text(text)
        toolbar.set_content(Gtk.ScrolledWindow(child=view, vexpand=True))
        dialog.set_child(toolbar)
        dialog.present(self.host)

    def _save_review(self, text):
        try:
            path = self.service.save_review_markdown(text)
        except (OSError, ValueError) as error:
            self.host.toast(str(error) if isinstance(error, ValueError) else tr("Could not save the review."))
        else:
            self.host.toast(tr("Review saved."), folder=str(path.parent))

    def live_budget(self, data):
        self.service.update_budget(data)

    def daemon_disconnected(self):
        self.service.stop()
        self.live_budget({})

    def shutdown(self):
        self._closed = True
        self.service.shutdown()
