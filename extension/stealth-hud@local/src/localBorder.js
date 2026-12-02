import GLib from 'gi://GLib';
import St from 'gi://St';

export class LocalBorder {
    constructor(display, isExcluded, mayShow) {
        this._display = display;
        this._isExcluded = isExcluded;
        this._mayShow = mayShow;
        this._entries = new Map();
        this._redrawId = 0;
        this._style = '';
        this._enabled = false;
        this._restackId = display.connect('restacked', () => this.refreshAll());
    }

    setConfig({enabled, color, width_px: width}) {
        this._enabled = enabled;
        this._style = `border: ${width}px solid ${color};`;
        if (!enabled) {
            for (const window of this._entries.keys())
                this.remove(window);
        } else {
            for (const entry of this._entries.values())
                entry.border.set_style(this._style);
        }
    }

    refresh(window) {
        if (!this._enabled || !this._isExcluded(window)) {
            this.remove(window);
            return;
        }

        const actor = window.get_compositor_private();
        if (!actor || !actor.get_parent()) {
            this.remove(window);
            return;
        }

        let entry = this._entries.get(window);
        if (!entry) {
            const border = new St.Widget({
                name: 'stealth-hud-window-border', style: this._style, reactive: false, visible: false,
            });
            entry = {
                actor,
                border,
                actorSignals: [],
                windowSignals: [],
            };
            this._entries.set(window, entry);
            entry.actorSignals.push(actor.connect('destroy', () => this.remove(window)));
            for (const name of ['notify::mapped', 'notify::visible', 'notify::parent'])
                entry.actorSignals.push(actor.connect(name, () => this._queue()));
            for (const name of ['position-changed', 'size-changed', 'workspace-changed', 'notify::minimized'])
                entry.windowSignals.push(window.connect(name, () => this._queue()));
            entry.windowSignals.push(window.connect('unmanaging', () => this.remove(window)));
        }

        this._sync(window, entry);
    }

    _queue() {
        if (this._redrawId)
            return;
        this._redrawId = GLib.idle_add_once(GLib.PRIORITY_DEFAULT_IDLE, () => {
            this._redrawId = 0;
            this.refreshAll();
        });
    }

    _sync(window, {actor, border}) {
        const parent = actor.get_parent();
        const visible = !!parent && actor.mapped && !window.minimized &&
            window.showing_on_its_workspace() && this._mayShow();
        if (!visible) {
            border.hide();
            border.set_exclude_from_screencast(false);
            return;
        }

        if (border.get_parent() !== parent) {
            border.get_parent()?.remove_child(border);
            parent.insert_child_above(border, actor);
        } else if (actor.get_next_sibling() !== border) {
            parent.set_child_above_sibling(border, actor);
        }

        const rect = window.get_frame_rect();
        border.set_position(rect.x, rect.y);
        border.set_size(rect.width, rect.height);
        border.set_exclude_from_screencast(true);
        border.show();
    }

    refreshAll() {
        for (const [window, entry] of this._entries)
            this._sync(window, entry);
    }

    remove(window) {
        const entry = this._entries.get(window);
        if (!entry)
            return;
        this._entries.delete(window);
        for (const signal of entry.windowSignals)
            window.disconnect(signal);
        for (const signal of entry.actorSignals)
            entry.actor.disconnect(signal);
        entry.border.destroy();
    }

    destroy() {
        this._display.disconnect(this._restackId);
        if (this._redrawId)
            GLib.source_remove(this._redrawId);
        this._redrawId = 0;
        for (const window of this._entries.keys())
            this.remove(window);
    }
}
