import Clutter from 'gi://Clutter';
import Meta from 'gi://Meta';
import Shell from 'gi://Shell';

import {compileRules, SELF_APP_ID} from './config.js';

const USER_TYPES = new Set([
    Meta.WindowType.NORMAL,
    Meta.WindowType.DIALOG,
    Meta.WindowType.MODAL_DIALOG,
    Meta.WindowType.UTILITY,
]);

export function patchAvailable(display = global.display) {
    return typeof Meta.Window.prototype.get_exclude_from_screencast === 'function' &&
        typeof Meta.Window.prototype.set_exclude_from_screencast === 'function' &&
        typeof Clutter.Actor.prototype.set_exclude_from_screencast === 'function' &&
        typeof display.set_screencast_cursor_mode === 'function' &&
        typeof display.get_screencast_cursor_mode === 'function';
}

export class WindowCloaker {
    constructor(onChanged, supported, display = global.display, tracker = Shell.WindowTracker.get_default()) {
        this._display = display;
        this._tracker = tracker;
        this._changed = onChanged;
        this._supported = supported;
        this._entries = new Map();
        this._closingActors = new Map();
        this._rules = [];
        this._signals = [];
    }

    start(manager = global.window_manager) {
        this._connect(this._display, 'window-created', (_source, window) => this._track(window));
        this._connect(manager, 'map', (_source, actor) => {
            if (actor.meta_window)
                this._refresh(this._track(actor.meta_window));
        });
        this._connect(this._display, 'notify::focus-window', () => this._changed(null));
        this._connect(this._tracker, 'tracked-windows-changed', () => this._refreshAll());
        for (const window of this._display.list_all_windows())
            this._track(window);
    }

    _connect(object, name, handler) {
        this._signals.push([object, object.connect(name, handler)]);
    }

    setConfig(config) {
        this._rules = compileRules(config);
        this._refreshAll();
    }

    _identity(window) {
        const wmClass = window.get_wm_class() ?? '';
        const toolkitId = window.get_gtk_application_id() ?? '';
        const desktopId = this._tracker.get_window_app(window)?.get_id() ?? '';
        const appId = toolkitId || (desktopId.endsWith('.desktop') ? desktopId.slice(0, -8) : '') || wmClass;
        return {
            wmClass,
            appId,
            title: window.get_title() ?? '',
            ids: new Set([toolkitId, desktopId, appId, wmClass, window.get_wm_class_instance()].filter(Boolean)),
        };
    }

    _track(window) {
        const id = window.get_stable_sequence();
        const existing = this._entries.get(id);
        if (existing)
            return existing;

        const entry = {
            id,
            window,
            signals: [],
            baseline: this._supported && window.get_exclude_from_screencast(),
            override: null,
            updating: false,
            identity: null,
            ruleId: null,
            locked: false,
            pinAbove: null,
        };
        this._entries.set(id, entry);

        for (const name of ['title', 'wm-class', 'gtk-application-id', 'window-type', 'skip-taskbar']) {
            entry.signals.push(window.connect(`notify::${name}`, () => this._refresh(entry)));
        }

        if (this._supported) {
            entry.signals.push(window.connect('notify::exclude-from-screencast', () => {
                if (entry.updating)
                    return;
                entry.baseline = window.get_exclude_from_screencast();
                this._refresh(entry);
            }));
        }
        entry.signals.push(window.connect('unmanaging', () => this._remove(entry)));
        entry.signals.push(window.connect('notify::above', () => {
            if (entry.pinAbove !== null && !window.is_above()) {
                entry.pinAbove = null;
                this._changed(window);
            }
        }));
        this._refresh(entry);
        return entry;
    }

    _refreshAll() {
        for (const entry of this._entries.values())
            this._refresh(entry);
    }

    _write(entry, excluded) {
        if (!this._supported || entry.window.get_exclude_from_screencast() === excluded)
            return;
        entry.updating = true;
        try {
            entry.window.set_exclude_from_screencast(excluded);
        } finally {
            entry.updating = false;
        }
    }

    _refresh(entry) {
        entry.identity = this._identity(entry.window);
        entry.locked = entry.identity.ids.has(SELF_APP_ID) ||
            entry.identity.ids.has(`${SELF_APP_ID}.desktop`);
        let rule = null;
        for (const candidate of this._rules) {
            if (candidate.matches(entry.identity)) {
                rule = candidate.id;
                break;
            }
        }
        entry.ruleId = entry.locked ? 'self' : rule;
        const excluded = entry.locked || (entry.override ?? (rule !== null || entry.baseline));
        this._write(entry, excluded);
        if (entry.pinAbove !== null && !this.isExcluded(entry.window))
            this._unpin(entry);
        this._changed(entry.window);
    }

    isExcluded(window) {
        if (!this._supported)
            return false;
        for (let current = window; current; current = current.get_transient_for()) {
            if (current.get_exclude_from_screencast())
                return true;
            if (current.get_compositor_private()?.get_exclude_from_screencast?.())
                return true;
        }
        return false;
    }

    _isUserWindow(window) {
        return USER_TYPES.has(window.get_window_type()) && !window.is_override_redirect();
    }

    windows() {
        return [...this._entries.values()].map(entry => entry.window);
    }

    userWindows() {
        return this.windows().filter(window => this._isUserWindow(window));
    }

    list() {
        return Array.from(this._entries.values())
            .filter(({window}) => this._isUserWindow(window))
            .sort((a, b) => a.id - b.id)
            .map(({id, window, identity, ruleId, locked, pinAbove}) => ({
                id,
                wm_class: identity.wmClass,
                app_id: identity.appId,
                title: identity.title,
                is_excluded: this.isExcluded(window),
                is_focused: this._display.focus_window === window,
                rule_matched: ruleId !== null,
                rule_id: ruleId,
                locked,
                is_pinned: pinAbove !== null,
                can_pin: !locked && this.isExcluded(window),
            }));
    }

    setExcluded(id, excluded) {
        const entry = this._entries.get(id);
        if (!this._supported || !entry || !this._isUserWindow(entry.window) ||
            (entry.locked && !excluded))
            return false;
        if (!excluded && (this.isExcluded(entry.window.get_transient_for()) ||
            entry.window.get_compositor_private()?.get_exclude_from_screencast?.()))
            return false;
        entry.override = excluded;
        this._refresh(entry);
        return this.isExcluded(entry.window) === excluded;
    }

    setPinned(id, pinned) {
        const entry = this._entries.get(id);
        if (!entry || !this._isUserWindow(entry.window) || entry.locked)
            return false;
        if (pinned) {
            if (!this.isExcluded(entry.window))
                return false;
            entry.pinAbove ??= entry.window.is_above();
            if (!entry.window.is_above())
                entry.window.make_above();
            if (!entry.window.is_above()) {
                entry.pinAbove = null;
                return false;
            }
        } else {
            this._unpin(entry);
        }
        this._changed(entry.window);
        return true;
    }

    _unpin(entry) {
        const restore = entry.pinAbove === false;
        entry.pinAbove = null;
        if (restore && entry.window.is_above())
            entry.window.unmake_above();
    }

    toggleFocused() {
        const window = this._display.focus_window;
        if (!window)
            return false;
        this.setExcluded(window.get_stable_sequence(), !this.isExcluded(window));
        return this.isExcluded(window);
    }

    clearManualReveals() {
        for (const entry of this._entries.values()) {
            if (entry.override === false)
                entry.override = null;
        }
    }

    _remove(entry, restore = false) {
        this._entries.delete(entry.id);
        for (const signal of entry.signals)
            entry.window.disconnect(signal);
        if (restore) {
            this._unpin(entry);
            this._write(entry, entry.baseline);
        } else if (this._supported && entry.window.get_exclude_from_screencast()) {
            const actor = entry.window.get_compositor_private();
            if (actor) {
                const signal = actor.connect('destroy', () => {
                    actor.disconnect(signal);
                    this._closingActors.delete(actor);
                    entry.window.set_exclude_from_screencast(false);
                });
                this._closingActors.set(actor, {window: entry.window, signal});
            } else {
                entry.window.set_exclude_from_screencast(false);
            }
        }
        this._changed(entry.window);
    }

    destroy() {
        for (const [object, signal] of this._signals)
            object.disconnect(signal);
        this._signals.length = 0;
        for (const entry of this._entries.values())
            this._remove(entry, true);
        for (const [actor, {window, signal}] of this._closingActors) {
            actor.disconnect(signal);
            window.set_exclude_from_screencast(false);
        }
        this._closingActors.clear();
    }
}
