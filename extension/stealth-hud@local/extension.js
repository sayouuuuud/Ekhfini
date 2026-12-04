import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import Meta from 'gi://Meta';
import Shell from 'gi://Shell';

import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';

import {ConfigStore} from './src/config.js';
import {DbusService} from './src/dbusService.js';
import {DockFilter} from './src/dockFilter.js';
import {DndShield} from './src/dndShield.js';
import {FloatingControls} from './src/floatingControls.js';
import {Indicator} from './src/indicator.js';
import {LocalBorder} from './src/localBorder.js';
import {PreviewFilter} from './src/previewFilter.js';
import {ShareTracker} from './src/shareTracker.js';
import {WindowCloaker, patchAvailable} from './src/windowCloaker.js';
import {CursorFreeze} from './src/cursorFreeze.js';
import {NativeScreenshotShield} from './src/nativeScreenshotShield.js';
import {StealthScreenshot} from './src/stealthScreenshot.js';
import {TeleprompterHud} from './src/teleprompterHud.js';
import {TeleprompterKeys} from './src/teleprompterKeys.js';
import {WindowDecorations} from './src/windowDecorations.js';

class VoiceFollowHud extends TeleprompterHud {
    get _voiceFollowActive() {
        return this._stream?.id?.startsWith('ai-follow-') ?? false;
    }

    _render(follow = false, debounce = false) {
        // Voice-follow answers advance by navigation, even while chunks are arriving.
        super._render(follow && !this._voiceFollowActive, debounce);
    }

    _publishBudget(next, debounce) {
        if (this._voiceFollowActive) {
            const line = this._lines[this._line]?.trim() ?? '';
            next = {...next, voice_follow: {
                stream_id: this._stream.id,
                top_line: this._line,
                last_top_line: Math.max(0, this._lines.length - next.budget.max_visible_lines),
                cue_lines: this._questionCueLines,
                words_on_line: this._line < this._questionCueLines || !line ? 0 : line.split(/\s+/).length,
            }};
        }
        super._publishBudget(next, debounce);
    }
}

export default class StealthHud extends Extension {
    enable() {
        this._running = true;
        this._pending = 0;
        this._panic = false;
        this._standby = false;
        this._floatingHidden = false;
        this._hudConfig = null;
        this._manualCursorRelease = null;
        this._cursorShortcut = false;
        this._overviewSignals = [];
        this._keybindings = [];

        try {
            this._start();
        } catch (error) {
            this.disable();
            throw error;
        }
    }

    _start() {
        this._store = new ConfigStore();
        this._store.reload();
        this._config = this._store.current;
        this._standby = this._config.start_in_standby;
        this._supported = patchAvailable();
        this._dnd = new DndShield();
        this._cloaker = new WindowCloaker(window => this._windowsChanged(window), this._supported);

        if (this._supported) {
            const display = global.display;
            if (typeof display.set_force_freeze_screencast_cursor === 'function' &&
                typeof display.get_force_freeze_screencast_cursor === 'function') {
                this._cursorFreeze = new CursorFreeze(display);
                this._hud = new VoiceFollowHud(this._cursorFreeze, budget => {
                    this._hudKeys?.setVisible(budget.visible);
                    this._dbus?.viewportChanged(budget);
                    this._queueUi();
                });
                this._hudKeys = new TeleprompterKeys(this.getSettings(), this._hud);
                this._screenshot = new StealthScreenshot(this._cursorFreeze, {
                    configDirectory: this._store.directory,
                    isExcluded: window => this._cloaker.isExcluded(window),
                    prepareFilteredPaint: () => this._decorations.sync(),
                    captured: path => this._dbus?.screenshotCaptured(path),
                });
                this._floating = new FloatingControls(this, this._store.directory);
                this._sessionSignal = Main.sessionMode.connect('updated', () => {
                    if (!Main.sessionMode.hasWindows)
                        this._releaseManualCursor();
                });
            }
            this._previousCursorMode = global.display.get_screencast_cursor_mode();
            this._border = new LocalBorder(global.display,
                window => this._cloaker.isExcluded(window), () => !Main.overview.visible);
            this._preview = new PreviewFilter(window => this._cloaker.isExcluded(window));
            this._dock = new DockFilter(window => this._cloaker.isExcluded(window));
            this._decorations = new WindowDecorations(global.stage, window => this._cloaker.isExcluded(window));
            for (const name of ['showing', 'hidden']) {
                this._overviewSignals.push(Main.overview.connect(name, () => this._border.refreshAll()));
            }
        }

        const controller = global.backend.get_remote_access_controller();
        this._share = new ShareTracker(controller, Main.panel.statusArea.screenSharing,
            active => this._shareChanged(active));

        if (this._screenshot)
            this._screenshotShield = new NativeScreenshotShield(
                () => this._share.active, this._cursorFreeze);
        this._applyConfig(true);
        this._cloaker.start();
        this._share.start();
        this._dbus = new DbusService(this.path, this);
        this._registerKeybindings();
    }

    _registerKeybindings() {
        const settings = this.getSettings();
        const modes = Shell.ActionMode.NORMAL | Shell.ActionMode.OVERVIEW;
        for (const [name, callback, mode = Shell.ActionMode.NORMAL] of [
            ['toggle-focused-window', () => this.toggleFocusedWindow(), modes],
            ['panic-interview-mode', () => this.activatePanic(), modes],
            ...(this._hud ? [
                ['toggle-teleprompter', () => this.toggleHud()],
                ['capture-region', () => Main.screenshotUI.open().catch(logError)],
                ['capture-full', () => this._captureDefault('full')],
                ['ai-answer-now', () => this.requestAiAction('answer_now')],
                ['ai-solve-screen', () => this.requestAiAction('solve_screen')],
                ['ai-toggle-style', () => this.requestAiAction('toggle_style')],
            ] : []),
        ]) {
            const action = Main.wm.addKeybinding(name, settings, Meta.KeyBindingFlags.NONE,
                mode, callback);
            if (action !== Meta.KeyBindingAction.NONE)
                this._keybindings.push(name);
        }
    }

    _applyConfig(initial = false) {
        this._config = this._store.current;
        if (!this._standby && this._config.show_floating_controls)
            this._floatingHidden = false;
        this._border?.setConfig(this._config.local_border);
        this._cloaker.setConfig(this._config);
        const hudConfig = JSON.stringify([this._config.teleprompter, this._config.notes]);
        if (this._hud && hudConfig !== this._hudConfig) {
            this._hud.setConfig(this._config.teleprompter, this._config.notes, this._store.directory,
                {initial: initial && !this._standby});
            this._hudConfig = hudConfig;
        }

        if (this._supported) {
            this._ourCursorMode = Meta.ScreencastCursorMode[this._config.cursor_stealth_mode.toUpperCase()];
            global.display.set_screencast_cursor_mode(this._ourCursorMode);
        }
        this._syncDnd();
        this._syncViews();
        this._syncIndicator();
        this._queueUi();
    }

    _syncIndicator() {
        if (!this._standby && this._config.show_topbar_indicator) {
            if (!this._indicator)
                this._indicator = new Indicator(this, this._config, this._supported);
            else
                this._indicator.update(this._config, this.getStatus());
        } else if (this._indicator) {
            this._indicator.destroy();
            this._indicator = null;
        }
    }

    _syncDnd() {
        const auto = this._share.active && this._config.auto_arm_on_screencast;
        this._dnd.setEnabled(this._config.active_profile !== 'Off' &&
            (this._panic || (auto && this._config.dnd_shield_enabled)));
    }

    _syncViews() {
        const windows = this._cloaker.windows();
        this._preview?.sync(this._share.active && this._config.hide_from_overview_and_alttab, windows);
        this._dock?.sync(this._share.active, windows);
    }

    _queueUi() {
        if (!this._running || this._pending)
            return;
        this._pending = GLib.idle_add_once(GLib.PRIORITY_DEFAULT_IDLE, () => {
            this._pending = 0;
            this._indicator?.update(this._config, this.getStatus());
            this._floating?.update(!this._standby && this._config.show_floating_controls);
            this._dbus?.windowsChanged();
        });
    }

    _windowsChanged(window) {
        if (!this._running)
            return;
        if (window) {
            this._decorations?.update(this._cloaker.windows());
            const live = this._cloaker.userWindows();
            if (!live.includes(window))
                this._border?.remove(window);
            for (const item of live)
                this._border?.refresh(item);
            if (this._share.active)
                this._syncViews();
        }
        this._queueUi();
    }

    _shareChanged(active) {
        if (!active) {
            this._panic = false;
            this._releaseManualCursor();
        }
        this._syncCursorShortcut(active);
        this._screenshotShield?.sync();
        this._syncDnd();
        this._syncViews();
        this._dbus?.shareChanged(active);
        this._queueUi();
    }

    _syncCursorShortcut(active) {
        const name = 'toggle-broadcast-cursor-freeze';
        if (active && this._cursorFreeze && !this._cursorShortcut) {
            this._cursorShortcut = Main.wm.addKeybinding(name, this.getSettings(),
                Meta.KeyBindingFlags.IGNORE_AUTOREPEAT, Shell.ActionMode.NORMAL | Shell.ActionMode.OVERVIEW,
                () => this.toggleManualCursor()) !== Meta.KeyBindingAction.NONE;
        } else if (!active && this._cursorShortcut) {
            Main.wm.removeKeybinding(name);
            this._cursorShortcut = false;
        }
    }

    listWindows() {
        return this._cloaker.list();
    }

    activateHiddenWindow(id) {
        const window = this._cloaker.userWindows().find(candidate => candidate.get_stable_sequence() === id);
        if (!window || !this._cloaker.isExcluded(window))
            return false;
        Main.activateWindow(window);
        return true;
    }

    isSharing() {
        return !!this._share?.active;
    }

    isHudVisible() {
        return this._hud?.visible ?? false;
    }

    isFloatingHidden() {
        return this._standby || this._floatingHidden;
    }

    wakeSession() {
        this._standby = false;
        this._floatingHidden = false;
        this._applyConfig();
        return true;
    }

    requestAiAction(action) {
        if (this._standby || !['answer_now', 'solve_screen', 'toggle_style', 'refine_shorter',
            'refine_deeper', 'refine_project_example'].includes(action))
            return false;
        this._dbus?.aiActionRequested(action);
        return true;
    }

    async captureForAi() {
        if (this._standby)
            return '';
        const screenshot = this._screenshot;
        const path = await screenshot?.captureForAi() ?? '';
        if (this._standby && path) {
            try {
                Gio.File.new_for_path(path).delete(null);
            } catch {
                // A revoked session may have already removed the file.
            }
            return '';
        }
        return path;
    }

    quitApp() {
        this._floatingHidden = true;
        this._floating?.update(false);
        if (this._config.start_in_standby) {
            this._standby = true;
            this._hud?.setLayout({visible: false});
            this._syncIndicator();
            this._releaseManualCursor();
        }
        Gio.DBus.session.call(
            'io.local.StealthHUD',
            '/io/local/StealthHUD',
            'org.gtk.Actions',
            'Activate',
            new GLib.Variant('(sava{sv})', ['quit', [], {}]),
            null,
            Gio.DBusCallFlags.NO_AUTO_START,
            3000,
            null,
            (connection, result) => {
                try {
                    connection.call_finish(result);
                } catch {
                    this._closeAppWindows();
                }
            });
        this._queueUi();
        return true;
    }

    _closeAppWindows() {
        const now = global.get_current_time();
        for (const window of this._cloaker?.userWindows() ?? []) {
            if (window.get_gtk_application_id?.() === 'io.local.StealthHUD' ||
                window.get_wm_class?.() === 'io.local.StealthHUD')
                window.delete(now);
        }
    }

    toggleHud() {
        return this.setTeleprompterVisible(!this.isHudVisible());
    }

    isCursorFrozenManually() {
        return this._manualCursorRelease !== null;
    }

    toggleManualCursor() {
        if (this.isCursorFrozenManually()) {
            this._releaseManualCursor();
            return false;
        }
        if (!this.isSharing() || !this._cursorFreeze || !Main.sessionMode.hasWindows)
            return false;
        this._manualCursorRelease = this._cursorFreeze.acquire();
        this._queueUi();
        return true;
    }

    _releaseManualCursor() {
        if (!this._manualCursorRelease)
            return;
        this._manualCursorRelease();
        this._manualCursorRelease = null;
        this._queueUi();
    }

    setWindowExcluded(id, excluded) {
        return this._cloaker.setExcluded(id, excluded);
    }

    setWindowPinned(id, pinned) {
        return this._cloaker.setPinned(id, pinned);
    }

    toggleFocusedWindow() {
        return this._cloaker.toggleFocused();
    }

    _selectProfile(profile, panic) {
        if (!this._store.select(profile))
            return false;
        this._panic = panic;
        if (panic)
            this._cloaker.clearManualReveals();
        this._applyConfig();
        return true;
    }

    setProfile(profile) {
        return this._selectProfile(profile, false);
    }

    activatePanic() {
        return this._selectProfile('Interview', true);
    }

    reloadConfig() {
        if (!this._store.reload())
            return false;
        this._hudConfig = null;
        if (this._store.current.active_profile !== 'Interview')
            this._panic = false;
        this._applyConfig();
        return true;
    }

    setTeleprompterVisible(visible) {
        if (this._standby && visible)
            return false;
        return this._hud?.setLayout({visible}) ?? false;
    }

    setTeleprompterLayout(json) {
        if (!this._hud || json.length > 16384)
            return false;
        try {
            const layout = JSON.parse(json);
            if (this._standby && layout?.visible)
                return false;
            return this._hud.setLayout(layout);
        } catch {
            return false;
        }
    }

    setTeleprompterContent(title, body, mode) {
        return this._hud?.setContent(title, body, mode) ?? false;
    }

    appendStreamChunk(id, chunk, final) {
        return this._hud?.append(id, chunk, final) ?? false;
    }

    navigateTeleprompter(action) {
        return this._hud?.navigate(action) ?? false;
    }

    setTeleprompterProgress(line, words) {
        return this._hud?.setProgress(line, words) ?? false;
    }

    getViewportBudget() {
        return this._hud?.budget ?? {};
    }

    captureSilent(mode, clean, clipboard) {
        return this._screenshot?.capture(mode, clean, clipboard, this._config.screenshot) ?? '';
    }

    _captureDefault(mode) {
        const {exclude_stealth_actors: clean, copy_to_clipboard: clipboard} = this._config.screenshot;
        return this.captureSilent(mode, clean, clipboard);
    }

    getStatus() {
        return {
            version: 1,
            mutter_patch_active: this._supported,
            active_profile: this._config.active_profile,
            screen_share_active: this._share.active,
            auto_armed: this._share.active && this._config.auto_arm_on_screencast &&
                this._config.active_profile !== 'Off',
            dnd_active: this._dnd.engaged,
            focused_window_id: global.display.focus_window?.get_stable_sequence() ?? null,
            cursor_stealth_mode: this._config.cursor_stealth_mode,
            config_error: this._store.error,
        };
    }

    disable() {
        this._running = false;
        if (this._pending)
            GLib.source_remove(this._pending);
        this._pending = 0;

        for (const clean of [
            () => this._dbus?.destroy(),
            () => this._releaseManualCursor(),
            () => this._syncCursorShortcut(false),
            () => this._share?.destroy(),
            () => this._dnd?.destroy(),
            () => this._keybindings.forEach(name => Main.wm.removeKeybinding(name)),
            () => this._overviewSignals.forEach(id => Main.overview.disconnect(id)),
            () => this._sessionSignal && Main.sessionMode.disconnect(this._sessionSignal),
            () => this._floating?.destroy(),
            () => this._screenshotShield?.destroy(),
            () => this._screenshot?.destroy(),
            () => this._hudKeys?.destroy(),
            () => this._hud?.destroy(),
            () => this._indicator?.destroy(),
            () => this._preview?.destroy(this._cloaker.windows()),
            () => this._dock?.destroy(),
            () => this._border?.destroy(),
            () => this._decorations?.destroy(),
            () => this._cloaker?.destroy(),
            () => {
                if (this._supported && this._ourCursorMode !== undefined &&
                    global.display.get_screencast_cursor_mode() === this._ourCursorMode)
                    global.display.set_screencast_cursor_mode(this._previousCursorMode);
            },
        ]) {
            try {
                clean();
            } catch (error) {
                console.error(error);
            }
        }

        this._screenshotShield = this._screenshot = this._hud = this._hudKeys = null;
        this._dbus = this._share = this._dnd = this._indicator = null;
        this._preview = this._border = this._decorations = null;
        this._dock = this._floating = this._cursorFreeze = null;
        this._floatingHidden = false;
        this._sessionSignal = 0;
        this._cloaker = this._store = this._config = null;
        this._overviewSignals = this._keybindings = [];
        this._previousCursorMode = this._ourCursorMode = undefined;
        this._supported = false;
    }
}
