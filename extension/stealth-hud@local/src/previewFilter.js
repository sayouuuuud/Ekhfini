import Clutter from 'gi://Clutter';

import * as AltTab from 'resource:///org/gnome/shell/ui/altTab.js';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import {WindowPreview} from 'resource:///org/gnome/shell/ui/windowPreview.js';
import {Workspace} from 'resource:///org/gnome/shell/ui/workspace.js';
import {WindowClone, WorkspaceThumbnail} from 'resource:///org/gnome/shell/ui/workspaceThumbnail.js';

const SWITCHERS = [
    AltTab.AppSwitcherPopup,
    AltTab.WindowSwitcherPopup,
    AltTab.WindowCyclerPopup,
    AltTab.GroupCyclerPopup,
];

function* descendants(actor) {
    if (!actor)
        return;
    for (const child of actor.get_children()) {
        yield child;
        yield* descendants(child);
    }
}

export class PreviewFilter {
    constructor(isExcluded) {
        this._isExcluded = isExcluded;
        this._active = false;
        this._hooks = [];
        this._omitted = new WeakMap();
        this._hiddenClones = new WeakMap();
        this._lastExcluded = '';
        this._install();
    }

    _override(proto, name, wrap) {
        const own = Object.getOwnPropertyDescriptor(proto, name);
        const method = proto[name];
        if (typeof method !== 'function')
            throw new Error(`GNOME Shell method ${name} is unavailable`);
        const wrapped = wrap(method);
        proto[name] = wrapped;
        this._hooks.push({proto, name, own, wrapped});
    }

    _omissions(actor) {
        let set = this._omitted.get(actor);
        if (!set) {
            set = new Set();
            this._omitted.set(actor, set);
        }
        return set;
    }

    _blocked(window) {
        return this._active && this._isExcluded(window);
    }

    _install() {
        const filter = this;
        try {
            for (const [type, name] of [
                [AltTab.WindowSwitcherPopup, '_getWindowList'],
                [AltTab.WindowCyclerPopup, '_getWindows'],
                [AltTab.GroupCyclerPopup, '_getWindows'],
            ]) {
                this._override(type.prototype, name, original => function (...args) {
                    const windows = original.apply(this, args);
                    return filter._active ? windows.filter(window => !filter._blocked(window)) : windows;
                });
            }

            // AppSwitcher builds its per-app window cache synchronously in _init().
            // Scope the tab-list filter to that call so other Shell users keep the normal list.
            this._override(AltTab.AppSwitcherPopup.prototype, '_init', original => function (...args) {
                if (!filter._active)
                    return original.apply(this, args);

                const display = global.display;
                const own = Object.getOwnPropertyDescriptor(display, 'get_tab_list');
                const getTabList = display.get_tab_list;
                display.get_tab_list = (...listArgs) => getTabList.apply(display, listArgs)
                    .filter(window => !filter._blocked(window));
                try {
                    return original.apply(this, args);
                } finally {
                    if (own)
                        Object.defineProperty(display, 'get_tab_list', own);
                    else
                        delete display.get_tab_list;
                }
            });

            for (const type of [Workspace, WorkspaceThumbnail, WindowPreview]) {
                const name = type === WindowPreview ? '_addWindow' : '_doAddWindow';
                this._override(type.prototype, name, original => function (window, ...args) {
                    if (filter._blocked(window)) {
                        filter._omissions(this).add(window);
                        return undefined;
                    }
                    return original.call(this, window, ...args);
                });
            }

            this._override(WorkspaceThumbnail.prototype, '_isOverviewWindow', original => function (actor) {
                const window = actor.get_meta_window();
                if (filter._blocked(window)) {
                    filter._omissions(this).add(window);
                    return false;
                }
                return original.call(this, actor);
            });

            this._override(WindowClone.prototype, '_doAddAttachedDialog', original => function (window, actor) {
                if (filter._blocked(window)) {
                    filter._omissions(this).add(window);
                    return undefined;
                }
                return original.call(this, window, actor);
            });
        } catch (error) {
            this._uninstall();
            throw error;
        }
    }

    sync(active, windows) {
        this._active = active;
        const live = new Set(windows);
        const blocked = new Set(windows.filter(window => this._blocked(window)));
        const signature = [...blocked].map(window => window.get_stable_sequence()).sort().join(',');
        if (signature && signature !== this._lastExcluded) {
            for (const actor of Main.uiGroup.get_children()) {
                if (SWITCHERS.some(type => actor instanceof type))
                    actor.destroy();
            }
        }
        this._lastExcluded = signature;

        for (const actor of descendants(Main.layoutManager.overviewGroup)) {
            if (actor instanceof Workspace || actor instanceof WorkspaceThumbnail)
                this._syncWorkspace(actor, blocked, live);
            else if (actor instanceof WindowPreview)
                this._syncPreview(actor, blocked, live);
            else if (actor instanceof WindowClone)
                this._syncThumbnailDialogs(actor, blocked, live);
        }
    }

    _syncWorkspace(actor, blocked, live) {
        for (const clone of [...actor._windows]) {
            const window = clone.metaWindow;
            if (blocked.has(window)) {
                this._omissions(actor).add(window);
                actor._doRemoveWindow(window);
                const signal = actor._skipTaskbarSignals?.get(window);
                if (signal) {
                    window.disconnect(signal);
                    actor._skipTaskbarSignals.delete(window);
                }
            }
        }
        this._restore(actor, blocked, live, window => actor._doAddWindow(window));
    }

    _syncPreview(actor, blocked, live) {
        const layout = actor.window_container.layout_manager;
        for (const window of layout.get_windows()) {
            if (window !== actor.metaWindow && blocked.has(window)) {
                this._omissions(actor).add(window);
                layout.remove_window(window);
            }
        }
        this._restore(actor, blocked, live, window => actor.addDialog(window));
    }

    _syncThumbnailDialogs(actor, blocked, live) {
        for (const child of descendants(actor)) {
            if (!(child instanceof Clutter.Clone))
                continue;
            const window = child.get_source()?.meta_window;
            if (blocked.has(window)) {
                if (!this._hiddenClones.has(child))
                    this._hiddenClones.set(child, child.visible);
                child.hide();
            } else if (this._hiddenClones.has(child)) {
                child.visible = this._hiddenClones.get(child);
                this._hiddenClones.delete(child);
            }
        }
        this._restore(actor, blocked, live, window => actor.addAttachedDialog(window));
    }

    _restore(actor, blocked, live, add) {
        const omitted = this._omitted.get(actor);
        if (!omitted)
            return;
        for (const window of omitted) {
            if (blocked.has(window))
                continue;
            omitted.delete(window);
            if (live.has(window))
                add(window);
        }
    }

    _uninstall() {
        for (const {proto, name, own, wrapped} of this._hooks.reverse()) {
            if (proto[name] !== wrapped)
                continue;
            if (own)
                Object.defineProperty(proto, name, own);
            else
                delete proto[name];
        }
        this._hooks.length = 0;
    }

    destroy(windows) {
        try {
            this.sync(false, windows);
        } finally {
            this._uninstall();
        }
    }
}
