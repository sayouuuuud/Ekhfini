// Rounded Window Corners 25 attaches its shadow beside the window actor.
// Effects that remain children of the window follow Mutter's subtree exclusion.
export class WindowDecorations {
    constructor(stage, isExcluded) {
        this._stage = stage;
        this._isExcluded = isExcluded;
        this._windows = new Set();
        this._shadows = new Map();
        this._frameId = 0;
    }

    update(windows) {
        const excluded = new Set();
        for (const window of windows) {
            if (this._isExcluded(window))
                excluded.add(window);
            else
                this._restore(window);
        }
        // Keep a closing window's separate shadow excluded until its actor dies.
        this._windows = excluded;
        if (excluded.size && !this._frameId)
            this._frameId = this._stage.connect('prepare-frame', () => this.sync());
        else if (!excluded.size)
            this._stopWatching();
        this.sync();
    }

    sync() {
        for (const window of this._windows) {
            const shadow = window.get_compositor_private()?.rwcCustomData?.shadow;
            const existing = this._shadows.get(window);
            if (!shadow || existing?.actor === shadow)
                continue;
            this._restore(window);
            const baseline = shadow.get_exclude_from_screencast();
            const destroyId = shadow.connect('destroy', () => this._shadows.delete(window));
            this._shadows.set(window, {actor: shadow, baseline, destroyId});
            shadow.set_exclude_from_screencast(true);
        }
    }

    _restore(window) {
        const entry = this._shadows.get(window);
        if (!entry)
            return;
        this._shadows.delete(window);
        entry.actor.disconnect(entry.destroyId);
        if (entry.actor.get_exclude_from_screencast())
            entry.actor.set_exclude_from_screencast(entry.baseline);
    }

    _stopWatching() {
        if (this._frameId)
            this._stage.disconnect(this._frameId);
        this._frameId = 0;
    }

    destroy() {
        this._stopWatching();
        this._windows.clear();
        for (const window of this._shadows.keys())
            this._restore(window);
    }
}
