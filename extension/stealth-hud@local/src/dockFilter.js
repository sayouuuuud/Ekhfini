import Gio from 'gi://Gio';
import Shell from 'gi://Shell';

import * as AppFavorites from 'resource:///org/gnome/shell/ui/appFavorites.js';
import {ExtensionState} from 'resource:///org/gnome/shell/misc/extensionUtils.js';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';

const DOCK = 'dash-to-dock@micxgx.gmail.com';

// Limit Shell's app and favorites lookups to the synchronous dock redisplay.
function override(object, name, wrap) {
    const original = object[name];
    const descriptor = Object.getOwnPropertyDescriptor(object, name);
    const wrapped = wrap(original);
    object[name] = wrapped;
    return () => {
        if (object[name] !== wrapped)
            return;
        if (descriptor)
            Object.defineProperty(object, name, descriptor);
        else
            delete object[name];
    };
}

export class DockFilter {
    constructor(isExcluded) {
        this._isExcluded = isExcluded;
        this._manager = Main.extensionManager;
        this._tracker = Shell.WindowTracker.get_default();
        this._active = false;
        this._signature = '';
        this._restore = [];
        this._stateId = this._manager.connect('extension-state-changed', (_manager, extension) => {
            if (extension.uuid === DOCK && extension.state === ExtensionState.ACTIVE)
                this._attach(extension);
        });
        const extension = this._manager.lookup(DOCK);
        if (extension?.state === ExtensionState.ACTIVE)
            this._attach(extension);
    }

    async _attach(extension) {
        if (this._loading || this._restore.length)
            return;
        this._loading = true;
        try {
            const uri = Gio.File.new_for_path(extension.path).get_uri();
            const [{DockManager}, {DockDash}, {DockAbstractAppIcon}] = await Promise.all([
                import(`${uri}/docking.js`), import(`${uri}/dash.js`), import(`${uri}/appIcons.js`),
            ]);
            if (!this._stateId)
                return;
            if (typeof DockDash?.prototype._redisplay !== 'function' ||
                typeof DockAbstractAppIcon?.prototype.getInterestingWindows !== 'function' ||
                typeof DockAbstractAppIcon?.prototype.getWindows !== 'function')
                return;

            this._dockManager = DockManager;
            const filter = this;
            for (const method of ['getWindows', 'getInterestingWindows']) {
                this._restore.push(override(DockAbstractAppIcon.prototype, method, original => function (...args) {
                    const windows = original.apply(this, args);
                    return filter._active ? windows.filter(window => !filter._isExcluded(window)) : windows;
                }));
            }
            this._restore.push(override(DockDash.prototype, '_redisplay', original => function (...args) {
                return filter._active ? filter._redisplay(this, original, args) : original.apply(this, args);
            }));
            this._refreshDocks();
        } catch (error) {
            logError(error, 'Stealth HUD could not attach to Dash to Dock');
        } finally {
            this._loading = false;
        }
    }

    _hideApp(app) {
        const appWindows = app.get_windows();
        const taskbarWindows = appWindows.filter(window => !window.skipTaskbar);
        const windows = taskbarWindows.length ? taskbarWindows : appWindows;
        return windows.length > 0 && windows.every(window => this._isExcluded(window));
    }

    _redisplay(dash, original, args) {
        if (!dash.mapped)
            return original.apply(dash, args);
        for (const item of dash._box.get_children()) {
            const app = item.child?._delegate?.app;
            if (app && this._hideApp(app))
                item.destroy();
        }

        const favorites = AppFavorites.getAppFavorites();
        const resetFavorites = override(favorites, 'getFavoriteMap', method => (...params) =>
            Object.fromEntries(Object.entries(method.apply(favorites, params))
                .filter(([, app]) => !this._hideApp(app))));
        try {
            const appSystem = dash._appSystem;
            const resetRunning = override(appSystem, 'get_running', method => (...params) =>
                method.apply(appSystem, params).filter(app => !this._hideApp(app)));
            try {
                return original.apply(dash, args);
            } finally {
                resetRunning();
            }
        } finally {
            resetFavorites();
        }
    }

    _refreshDocks() {
        if (!this._dockManager || this._manager.lookup(DOCK)?.state !== ExtensionState.ACTIVE)
            return;
        for (const {dash} of this._dockManager.allDocks) {
            if (dash.mapped)
                dash._redisplay();
            else
                dash._queueRedisplay();
            for (const item of dash._box.get_children()) {
                const icon = item.child?._delegate;
                if (icon?._menu?.isOpen)
                    icon._menu.close();
                icon?._updateWindows?.();
            }
        }
    }

    sync(active, windows) {
        const signature = active ? windows.map(window => [window.get_stable_sequence(),
            this._tracker.get_window_app(window)?.get_id(), window.skipTaskbar, this._isExcluded(window)]).join(';') : '';
        if (this._active === active && this._signature === signature)
            return;
        this._active = active;
        this._signature = signature;
        this._refreshDocks();
    }

    destroy() {
        this._manager.disconnect(this._stateId);
        this._stateId = 0;
        for (const restore of this._restore.reverse())
            restore();
        this._active = false;
        this._refreshDocks();
    }
}
