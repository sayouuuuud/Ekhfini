import Gio from 'gi://Gio';
import St from 'gi://St';

import * as Main from 'resource:///org/gnome/shell/ui/main.js';

// GNOME paints a frozen copy of the whole desktop as a separate actor while
// opening and closing its screenshot UI. Window exclusions cannot reach it.
export class NativeScreenshotShield {
    constructor(isSharing, freeze) {
        const ui = Main.screenshotUI;
        this._group = Main.layoutManager.screenshotUIGroup;
        this._baseline = this._group.get_exclude_from_screencast();
        this._isSharing = isSharing;
        this._freeze = freeze;
        this._actors = [ui, ui._stageScreenshotContainer].filter(Boolean);
        this._signals = this._actors.map(actor =>
            actor.connect('notify::visible', () => this.sync()));
        this._tray = Main.messageTray;
        this._tray.connectObject('source-added', (_tray, source) => this._watch(source),
            'source-removed', (_tray, source) => source.disconnectObject(this), this);
        this._tray.getSources().forEach(source => this._watch(source));
        this.sync();
    }

    _watch(source) {
        if (!(source.icon instanceof Gio.ThemedIcon) || !source.icon.get_names().includes('screenshooter-symbolic'))
            return;
        source.connectObject('notification-added', (_source, notification) => {
            if (this._isSharing() && notification.gicon instanceof St.ImageContent) {
                notification.gicon = null;
                notification.acknowledged = true;
            }
        }, this);
    }

    sync() {
        const visible = this._actors.some(actor => actor.visible);
        this._group.set_exclude_from_screencast(this._baseline || visible);
        if (visible && this._isSharing()) {
            this._release ??= this._freeze.acquire();
        } else {
            this._release?.();
            this._release = null;
        }
    }

    destroy() {
        this._actors.forEach((actor, i) => actor.disconnect(this._signals[i]));
        this._group.set_exclude_from_screencast(this._baseline);
        this._release?.();
        this._tray.disconnectObject(this);
        this._tray.getSources().forEach(source => source.disconnectObject(this));
    }
}
