"""GTK controls for the opt-in AI Companion session."""
from pathlib import Path
from threading import Thread

from gi.repository import Adw, Gio, GLib, Gtk

from .ai_backends import CliStreamClient, DEFAULT_CLI_PRESETS, cached_backend_models, list_backend_models
from .ai_clients import AiError, GeminiStreamClient, GroqSttClient
from .ai_companion import AiCompanionService
from .ai_preflight import run_preflight
from .ai_prompts import REFINE_MODES, context_budget_status
from .ai_secrets import (
    AI_MODES, ANSWER_BACKENDS, ANSWER_STYLES, AiStore, DEFAULT_AI_SETTINGS, DEFAULT_KEYS,
    ENGLISH_LEVELS, MAX_PROFILE_CHARS, MAX_ROLE_NOTES_CHARS, SIMPLIFIER_LANGUAGES,
    active_cli_model, valid_key, valid_model,
)
from .language import tr
from .widgets import button, button_row, choices, choose_file, group, spin, toggle

STT_MODELS = ("whisper-large-v3-turbo", "whisper-large-v3")
TRIGGER_MODES = ("auto", "manual")
ANSWER_STYLE_LABELS = ("Speakable Cues (3 Lines)", "Concise Spoken", "STAR (Behavioral)", "Technical Deep Dive")


class AiPage(Adw.PreferencesPage):
    def __init__(self, host):
        super().__init__()
        self.host = host
        self.store = AiStore(host.store.directory)
        self.service = None
        self._closed = self._testing = self._preflight_running = False
        self._refreshing_cli_models = False
        self._auto_queried_backends = set()
        self._cli_model_options = []
        self._gemini_model_options = [*cached_backend_models("api"), "__custom__"]
        self._fallback_model_options = ["", *cached_backend_models("api"), "__custom__"]
        self._quota_timer = 0
        self._loading = True
        self._context_monitors = []
        self._context_counts = None

        live = group(self, tr("Live AI Companion"),
                     tr("Audio from the selected sources goes to Groq for transcription. "
                        "Transcripts and interview context go to the selected answer backend."))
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
        refine = Adw.ActionRow(title=tr("Quick Refine"))
        self.refine_buttons = []
        for label, mode in zip((tr("Shorter"), tr("Deeper"), tr("My Project")), REFINE_MODES, strict=True):
            control = button(label, lambda mode=mode: self.service.refine_last_answer(mode))
            control.set_sensitive(False)
            refine.add_suffix(control)
            self.refine_buttons.append(control)
        live.add(refine)
        export = Adw.ActionRow(title=tr("Session Export & Review"),
                               subtitle=tr("Review sends the transcript to the selected answer backend."), use_markup=False)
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
        self.quota_row = Adw.ActionRow(title=tr("Daily Provider Usage (UTC)"), use_markup=False)
        credentials.add(self.quota_row)
        _, self.preflight_button = button_row(credentials, tr("Pre-Flight"), tr("Run Pre-Flight Check"),
                                              self._run_preflight)
        self.preflight_button.set_sensitive(False)

        models = group(self, tr("Model & Trigger Settings"),
                       tr("Settings changes apply the next time you start listening."))
        backend_labels = (tr("API (Gemini / Groq)"),) + tuple(
            tr(preset["label"]) for preset in DEFAULT_CLI_PRESETS.values())
        self.backend = choices(models, tr("Answer Backend"), backend_labels, self._backend_changed)
        self.backend_status = Gtk.Label(valign=Gtk.Align.CENTER)
        self.backend_status.add_css_class("dim-label")
        self.backend.add_suffix(self.backend_status)
        self.cli_model_choice = choices(models, tr("CLI Model"), (), self._cli_model_choice_changed)
        self.cli_models_refresh = Gtk.Button(
            icon_name="view-refresh-symbolic",
            valign=Gtk.Align.CENTER,
            tooltip_text=tr("Refresh Models"),
        )
        self.cli_models_refresh.connect("clicked", lambda *_: self._refresh_cli_models_async(silent=False))
        self.cli_model_choice.add_suffix(self.cli_models_refresh)
        self.cli_model = Adw.EntryRow(title=tr("Custom CLI Model"), show_apply_button=True)
        self.cli_model.connect("apply", lambda *_: self._save_cli_model_entry(report=True))
        models.add(self.cli_model)
        self.cli_template = Adw.EntryRow(title=tr("CLI Command Template (Optional Override)"), show_apply_button=True)
        self.cli_template.connect("apply", lambda *_: self._save_cli_field("cli_command_template", self.cli_template))
        models.add(self.cli_template)
        self.gemini_model_choice = choices(
            models,
            tr("Gemini Model"),
            tuple(cached_backend_models("api")) + (tr("Custom…"),),
            self._gemini_model_choice_changed,
        )
        self.gemini_model = Adw.EntryRow(title=tr("Custom Gemini Model"), show_apply_button=True)
        self.gemini_model.connect("apply", lambda *_: self._save_model(report=True))
        models.add(self.gemini_model)
        self.fallback_model_choice = choices(
            models,
            tr("Fallback Gemini Model"),
            (tr("None (Disabled)"), *cached_backend_models("api"), tr("Custom…")),
            self._fallback_model_choice_changed,
        )
        self.fallback_model = Adw.EntryRow(title=tr("Custom Fallback Gemini Model"), show_apply_button=True)
        self.fallback_model.connect("apply", lambda *_: self._save_fallback_model(report=True))
        models.add(self.fallback_model)
        self.groq_fallback = toggle(models, tr("Use Groq Backup on Rate Limit"),
                                    lambda value: self._save_setting("groq_fallback_enabled", value))
        self.answer_style = choices(models, tr("Answer Style"),
                                    tuple(map(tr, ANSWER_STYLE_LABELS)),
                                    lambda index: self._choose("answer_style", ANSWER_STYLES, index))
        self.english_level = choices(models, tr("English Level"),
                                     (tr("B1/B2 Plain Spoken"), tr("Natural C1")),
                                     lambda index: self._choose("english_level", ENGLISH_LEVELS, index))
        self.show_question_simplifier = toggle(models, tr("Show 1-Line Question Simplifier"),
                                               self._question_simplifier_changed)
        self.simplifier_language = choices(models, tr("Simplifier Language"),
                                            (tr("English"), tr("Arabic")),
                                            lambda index: self._choose("simplifier_language", SIMPLIFIER_LANGUAGES, index))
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

        context = group(self, tr("Interview Context"))
        self.context_file_row, self.clear_context_file = self._add_context_file_row(
            context, "context_file", tr("Candidate Profile / CV (.md / .txt)"),
            tr("Choose Candidate Profile File"))
        self.role_notes_file_row, self.clear_role_notes_file = self._add_context_file_row(
            context, "role_notes_file", tr("Role & Interview Notes (.md / .txt)"),
            tr("Choose Role & Interview Notes File"))
        self.context_budget = Adw.ActionRow(title=tr("Context Budget"), use_markup=False)
        context.add(self.context_budget)
        self.context = self._text_area(context, tr("Inline Role & Interview Notes"), 100)
        self.context.get_buffer().connect("changed", lambda *_: self._update_context_budget())
        button_row(context, tr("Inline Notes"), tr("Save Context"), self._save_context)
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
        self.service = AiCompanionService(dbus_client, self.store, self._status_changed,
                                          self._transcript_changed, self._update_quota)
        self._update_quota(self.service.get_quota_summary())
        self._quota_timer = GLib.timeout_add_seconds(60, self._refresh_quota)
        self.preflight_button.set_sensitive(True)

    def connection_changed(self, connected):
        self.solve.set_sensitive(connected)
        self._update_refine_buttons()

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
            label = tr(ANSWER_STYLE_LABELS[ANSWER_STYLES.index(style)])
            self.host.toast(tr("Answer style: {style}").format(style=label))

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
        self.backend.set_selected(ANSWER_BACKENDS.index(settings["answer_backend"]))
        self.cli_template.set_text(settings["cli_command_template"])
        self._sync_api_model_controls()
        self._refresh_backend()
        self.groq_key.set_text(keys["groq_api_key"])
        self.gemini_key.set_text(keys["gemini_api_key"])
        self.groq_fallback.set_active(settings["groq_fallback_enabled"])
        self.answer_style.set_selected(ANSWER_STYLES.index(settings["answer_style"]))
        self.english_level.set_selected(ENGLISH_LEVELS.index(settings["english_level"]))
        self.show_question_simplifier.set_active(settings["show_question_simplifier"])
        self.simplifier_language.set_selected(SIMPLIFIER_LANGUAGES.index(settings["simplifier_language"]))
        self.simplifier_language.set_sensitive(settings["show_question_simplifier"])
        self.groq_model.set_selected(STT_MODELS.index(settings["groq_stt_model"]))
        self.trigger.set_selected(TRIGGER_MODES.index(settings["trigger_mode"]))
        self.mic.set_active(settings["listen_user_mic"])
        self.auto_show.set_active(settings["auto_show_hud"])
        self.silence.set_value(settings["silence_ms"])
        self.voice_follow.set_active(settings["voice_follow_enabled"])
        self.reading_wpm.set_value(settings["reading_wpm"])
        self.reading_wpm.set_sensitive(settings["voice_follow_enabled"])
        self.context.get_buffer().set_text(settings["interview_context"])
        self._refresh_context_files()
        self._watch_context_files()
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

    def _question_simplifier_changed(self, enabled):
        self.simplifier_language.set_sensitive(enabled)
        self._save_setting("show_question_simplifier", enabled)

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

    def _selected_gemini_model(self):
        if self.gemini_model.get_visible():
            return self.gemini_model.get_text().strip()
        return self._settings["gemini_model"]

    def _save_model(self, report=False):
        model = self._selected_gemini_model()
        if not valid_model(model):
            self.host.toast(tr("Enter a valid Gemini model ID."))
            return False
        saved = self._save_setting("gemini_model", model)
        if saved and report:
            self.host.toast(tr("Gemini model saved."))
        return saved

    def _save_fallback_model(self, report=False):
        model = self.fallback_model.get_text().strip() if self.fallback_model.get_visible() else self._settings["fallback_gemini_model"]
        if model and not valid_model(model):
            self.host.toast(tr("Enter a valid Gemini model ID."))
            return False
        saved = self._save_setting("fallback_gemini_model", model)
        if saved and report:
            self.host.toast(tr("Fallback model saved."))
        return saved

    def _sync_api_model_controls(self):
        was_loading = self._loading
        self._loading = True
        try:
            gem = self._settings["gemini_model"]
            if gem in self._gemini_model_options[:-1]:
                self.gemini_model_choice.set_selected(self._gemini_model_options.index(gem))
            else:
                self.gemini_model_choice.set_selected(len(self._gemini_model_options) - 1)
            self.gemini_model.set_text(gem)

            fb = self._settings["fallback_gemini_model"]
            if fb in self._fallback_model_options[:-1]:
                self.fallback_model_choice.set_selected(self._fallback_model_options.index(fb))
            else:
                self.fallback_model_choice.set_selected(len(self._fallback_model_options) - 1)
            self.fallback_model.set_text(fb)
        finally:
            self._loading = was_loading

    def _gemini_model_choice_changed(self, index):
        if self._loading or index >= len(self._gemini_model_options):
            return
        choice = self._gemini_model_options[index]
        if choice == "__custom__":
            self.gemini_model.set_text(self._settings["gemini_model"])
            self._refresh_backend_visibility()
            return
        if self._save_setting("gemini_model", choice):
            self.gemini_model.set_text(choice)
        self._refresh_backend_visibility()

    def _fallback_model_choice_changed(self, index):
        if self._loading or index >= len(self._fallback_model_options):
            return
        choice = self._fallback_model_options[index]
        if choice == "__custom__":
            self.fallback_model.set_text(self._settings["fallback_gemini_model"])
            self._refresh_backend_visibility()
            return
        if self._save_setting("fallback_gemini_model", choice):
            self.fallback_model.set_text(choice)
        self._refresh_backend_visibility()

    def _inline_context(self):
        buffer = self.context.get_buffer()
        return buffer.get_text(*buffer.get_bounds(), True)

    def _save_context(self):
        context = self._inline_context()
        if len(context) > MAX_ROLE_NOTES_CHARS:
            self.host.toast(tr("Interview context is limited to {count} characters.").format(
                count=MAX_ROLE_NOTES_CHARS))
        elif self._save_setting("interview_context", context):
            self._update_context_budget()
            self.host.toast(tr("Interview context saved."))

    def _add_context_file_row(self, container, key, title, chooser_title):
        row, _ = button_row(container, title, tr("Choose File…"),
                            lambda: self._choose_context_file(key, chooser_title))
        clear_btn = button(tr("Clear"), lambda: self._set_context_file(key, None))
        row.add_suffix(clear_btn)
        return row, clear_btn

    def _choose_context_file(self, key, title):
        choose_file(self.host, self._settings[key], lambda path: self._set_context_file(key, path),
                    title, ("*.md", "*.txt"))

    def _set_context_file(self, key, path):
        if self._save_setting(key, path):
            self._refresh_context_files()
            self._watch_context_files()

    def _watch_context_files(self):
        for monitor in self._context_monitors:
            monitor.cancel()
        self._context_monitors = []
        for key in ("context_file", "role_notes_file"):
            if path := self._settings[key]:
                try:
                    monitor = Gio.File.new_for_path(str(Path(path).expanduser())).monitor_file(
                        Gio.FileMonitorFlags.WATCH_MOVES, None)
                except (GLib.Error, RuntimeError):
                    continue
                monitor.connect("changed", lambda *_: self._refresh_context_files())
                self._context_monitors.append(monitor)

    def _refresh_context_files(self):
        try:
            self._context_counts = context_budget_status(self._settings)
            error = None
        except ValueError as exc:
            self._context_counts = None
            error = str(exc)
        for key, row, clear_btn, count_key in (
            ("context_file", self.context_file_row, self.clear_context_file, "profile_len"),
            ("role_notes_file", self.role_notes_file_row, self.clear_role_notes_file, "role_file_len"),
        ):
            path = self._settings[key]
            clear_btn.set_sensitive(path is not None)
            row.set_tooltip_text(path)
            if path is None:
                subtitle = tr("No file selected")
            elif self._context_counts is not None:
                subtitle = tr("{path} · {count} characters").format(path=path, count=self._context_counts[count_key])
            else:
                subtitle = path
            row.set_subtitle(subtitle)
        if error:
            self.context_budget.set_subtitle(error)
            self.context_budget.add_css_class("warning")
        else:
            self._update_context_budget()

    def _update_context_budget(self):
        if self._context_counts is None:
            return
        counts = self._context_counts
        inline_len = len(self._inline_context())
        file_len = counts["role_file_len"]
        role_len = file_len + inline_len + (2 if file_len and inline_len else 0)
        profile_len = counts["profile_len"]
        profile_budget = tr("Profile: {count} / {limit}").format(
            count=f"{profile_len:,}", limit=f"{MAX_PROFILE_CHARS:,}")
        role_budget = tr("Role Notes: {count} / {limit}").format(
            count=f"{role_len:,}", limit=f"{MAX_ROLE_NOTES_CHARS:,}")
        budget = f"{profile_budget} | {role_budget}"
        if counts["profile_truncated"] or role_len > MAX_ROLE_NOTES_CHARS:
            self.context_budget.add_css_class("warning")
            budget += "\n" + tr("Context exceeds the limit. Only text within the listed limits is sent.")
        else:
            self.context_budget.remove_css_class("warning")
        self.context_budget.set_subtitle(budget)

    def _backend_changed(self, index):
        if self._loading or index >= len(ANSWER_BACKENDS):
            return
        previous = self._settings["answer_backend"]
        if not self._save_setting("answer_backend", ANSWER_BACKENDS[index]):
            self._loading = True
            self.backend.set_selected(ANSWER_BACKENDS.index(previous))
            self._loading = False
        self._refresh_backend()

    def _save_cli_field(self, key, row):
        if not self._save_setting(key, row.get_text().strip()):
            row.set_text(self._settings[key])
        self._refresh_backend()

    def _save_cli_model_value(self, backend, value):
        try:
            self._settings = self.store.save_settings({"cli_models": {backend: value}, "cli_model": ""})
        except (OSError, ValueError):
            self.host.toast(tr("Enter a valid CLI model ID."))
            return False
        return True

    def _save_cli_model_entry(self, report=False):
        backend = self._settings["answer_backend"]
        if backend == "api":
            return True
        value = self.cli_model.get_text().strip()
        if not self._save_cli_model_value(backend, value):
            self.cli_model.set_text(active_cli_model(self._settings))
            return False
        if report:
            self.host.toast(tr("CLI model saved."))
        self._refresh_backend_status()
        return True

    def _cli_model_choice_changed(self, index):
        if self._loading or index >= len(self._cli_model_options):
            return
        backend = self._settings["answer_backend"]
        if backend == "api":
            return
        choice = self._cli_model_options[index]
        if choice == "__custom__":
            self.cli_model.set_text(active_cli_model(self._settings))
            self.cli_model.set_visible(True)
            return
        if self._save_cli_model_value(backend, choice):
            self.cli_model.set_text(choice)
            self.cli_model.set_visible(False)
        self._refresh_backend_status()

    def _populate_cli_models(self, models=None):
        backend = self._settings["answer_backend"]
        if backend in ("api", "custom_cli"):
            self._cli_model_options = []
            self.cli_model.set_text(active_cli_model(self._settings))
            return
        discovered = list(models) if models is not None else cached_backend_models(backend)
        saved = active_cli_model(self._settings)
        self._cli_model_options = ["", *discovered, "__custom__"]
        labels = [tr("Default (CLI Config)"), *discovered, tr("Custom…")]
        was_loading = self._loading
        self._loading = True
        try:
            self.cli_model_choice.set_model(Gtk.StringList.new(labels))
            if not saved:
                self.cli_model_choice.set_selected(0)
            elif saved in discovered:
                self.cli_model_choice.set_selected(self._cli_model_options.index(saved))
            else:
                self.cli_model_choice.set_selected(len(self._cli_model_options) - 1)
            self.cli_model.set_text(saved)
        finally:
            self._loading = was_loading

    def _refresh_cli_models_async(self, *, silent=False):
        backend = self._settings["answer_backend"]
        if backend != "antigravity_cli" or self._refreshing_cli_models:
            return
        self._refreshing_cli_models = True
        self.cli_models_refresh.set_sensitive(False)
        settings_snapshot = self._settings.copy()
        if not silent:
            self.backend_status.set_label(tr("Refreshing models…"))

        def worker():
            models = list_backend_models(backend, settings_snapshot, refresh=not silent)
            GLib.idle_add(self._cli_models_refreshed, backend, models, silent)

        Thread(target=worker, daemon=True).start()

    def _cli_models_refreshed(self, backend, models, silent):
        self._refreshing_cli_models = False
        if self._closed:
            return GLib.SOURCE_REMOVE
        self.cli_models_refresh.set_sensitive(True)
        if self._settings["answer_backend"] == backend:
            self._populate_cli_models(models)
            self._refresh_backend_visibility()
            self._refresh_backend_status()
            if not silent and not models:
                self.host.toast(tr("Could not refresh CLI models."))
        return GLib.SOURCE_REMOVE

    def _refresh_backend_visibility(self):
        backend = self._settings["answer_backend"]
        api = backend == "api"
        self.gemini_model_choice.set_visible(api)
        self.fallback_model_choice.set_visible(api)
        self.groq_fallback.set_visible(api)
        gemini_custom = api and self.gemini_model_choice.get_selected() == len(self._gemini_model_options) - 1
        fallback_custom = api and self.fallback_model_choice.get_selected() == len(self._fallback_model_options) - 1
        self.gemini_model.set_visible(gemini_custom)
        self.fallback_model.set_visible(fallback_custom)

        has_cli_dropdown = backend in ("codex_cli", "antigravity_cli")
        self.cli_model_choice.set_visible(has_cli_dropdown)
        self.cli_models_refresh.set_visible(backend == "antigravity_cli")
        cli_custom = (
            backend == "custom_cli"
            or (has_cli_dropdown and self.cli_model_choice.get_selected() == len(self._cli_model_options) - 1)
        )
        self.cli_model.set_visible(cli_custom)
        self.cli_template.set_visible(not api)
        self.backend_status.set_visible(not api)

    def _refresh_backend_status(self):
        self.backend_status.set_tooltip_text(None)
        if self._settings["answer_backend"] == "api":
            return
        try:
            CliStreamClient(self._settings).check_ready()
        except AiError as error:
            message = str(error)
            self.backend_status.set_label(tr("Not found") if message == tr("The selected answer CLI was not found.")
                                          else tr("Check setup"))
            self.backend_status.set_tooltip_text(message)
        else:
            self.backend_status.set_label(tr("Ready"))

    def _refresh_backend(self):
        backend = self._settings["answer_backend"]
        if backend == "api":
            self._sync_api_model_controls()
        else:
            self._populate_cli_models()
            if backend == "antigravity_cli" and backend not in self._auto_queried_backends:
                self._auto_queried_backends.add(backend)
                self._refresh_cli_models_async(silent=True)
        self._refresh_backend_visibility()
        self._refresh_backend_status()

    def _refresh_quota(self):
        self._update_quota(self.service.get_quota_summary())
        return GLib.SOURCE_CONTINUE

    def _update_quota(self, data):
        headers = data["groq_headers"]
        unknown = tr("Unavailable")
        requests = headers.get("x-ratelimit-remaining-requests", unknown)
        tokens = headers.get("x-ratelimit-remaining-tokens", unknown)
        text = tr("Groq remaining: {requests} requests, {tokens} tokens. Audio: {seconds:.1f} s. "
                  "Gemini: {count} local requests.").format(
            requests=requests, tokens=tokens,
            seconds=data["groq_audio_seconds"], count=data["gemini_requests"])
        self.quota_row.set_subtitle(text)

    def _run_preflight(self):
        if self._preflight_running:
            return
        self._preflight_running = True
        self.preflight_button.set_sensitive(False)
        dialog = Adw.Dialog(title=tr("Pre-Flight Check"), content_width=560, content_height=490)
        toolbar = Adw.ToolbarView()
        toolbar.add_top_bar(Adw.HeaderBar())
        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, margin_top=16, margin_bottom=16,
                          margin_start=16, margin_end=16)
        status = Gtk.Label(label=tr("Running checks…"), xalign=0)
        content.append(status)
        checks = Adw.PreferencesGroup()
        content.append(checks)
        toolbar.set_content(Gtk.ScrolledWindow(child=content, vexpand=True,
                                               hscrollbar_policy=Gtk.PolicyType.NEVER))
        dialog.set_child(toolbar)
        dialog.present(self.host)
        closed = False

        def dialog_closed(_dialog):
            nonlocal closed
            closed = True

        def step(title, result, detail):
            if not closed and not self._closed:
                row = Adw.ActionRow(title=title, subtitle=detail, use_markup=False, subtitle_lines=3)
                row.add_suffix(Gtk.Label(label=result, valign=Gtk.Align.CENTER))
                checks.add(row)

        def done():
            self._preflight_running = False
            if not self._closed:
                self.preflight_button.set_sensitive(True)
                self._refresh_backend()
                if not closed:
                    status.set_label(tr("Checks complete."))

        dialog.connect("closed", dialog_closed)
        run_preflight(self.service.bus, self.store, step, done, on_usage=self.service.record_usage)

    def _test_connection(self):
        if self._testing:
            return
        settings = self._settings
        groq_key, gemini_key = self._keys()
        model = self._selected_gemini_model()
        api = settings["answer_backend"] == "api"
        if not groq_key or not valid_key(groq_key) or (api and (not gemini_key or not valid_key(gemini_key))):
            message = "Enter both API keys to test the connection." if api else "Enter a Groq API key to test the connection."
            self.host.toast(tr(message))
            return
        if api and not valid_model(model):
            self.host.toast(tr("Enter a valid Gemini model ID."))
            return
        self._testing = True
        self.test_connection.set_sensitive(False)

        def run():
            try:
                with GroqSttClient(groq_key, on_usage=self.service.record_usage) as client:
                    client.test()
                if api:
                    with GeminiStreamClient(gemini_key, on_usage=self.service.record_usage) as client:
                        client.test(model)
                else:
                    CliStreamClient(settings).test()
            except AiError as error:
                message = str(error)
            except (OSError, RuntimeError, ValueError):
                message = tr("Could not test the AI provider connections.")
            else:
                message = tr("Groq and Gemini connections succeeded." if api else "Groq and the answer CLI checks succeeded.")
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
        elif self._settings["answer_backend"] == "api":
            if self._save_model() and self._save_fallback_model():
                self.service.start()
        elif not self.cli_model.get_visible() or self._save_cli_model_entry():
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
        self._update_refine_buttons()

    def _update_refine_buttons(self):
        available = bool(self.service and self.service.bus.connected and self.service.latest_answer)
        for control in self.refine_buttons:
            control.set_sensitive(available)

    def _transcript_changed(self, turns):
        if self._closed:
            return
        lines = [f"{tr('Interviewer') if turn['speaker'] == 'Interviewer' else tr('You')}: {turn['text']}"
                 for turn in turns[-6:]]
        buffer = self.transcript.get_buffer()
        buffer.set_text("\n".join(lines))
        buffer.place_cursor(buffer.get_end_iter())
        self.transcript.scroll_mark_onscreen(buffer.get_insert())
        self.clear.set_sensitive(bool(turns) or self.service.has_session_log or bool(self.service.latest_answer))
        self._update_refine_buttons()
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
        self._update_refine_buttons()

    def daemon_disconnected(self):
        self.service.stop()
        self.live_budget({})

    def shutdown(self):
        self._closed = True
        for monitor in self._context_monitors:
            monitor.cancel()
        self._context_monitors.clear()
        if self._quota_timer:
            GLib.source_remove(self._quota_timer)
            self._quota_timer = 0
        self.service.shutdown()
