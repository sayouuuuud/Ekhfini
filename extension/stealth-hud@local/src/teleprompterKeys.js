import Gio from 'gi://Gio';
import Meta from 'gi://Meta';
import Shell from 'gi://Shell';

import * as Main from 'resource:///org/gnome/shell/ui/main.js';

export class TeleprompterKeys {
    constructor(settings, hud) {
        this._settings = settings;
        this._native = new Gio.Settings({schema_id: 'org.gnome.desktop.wm.keybindings'});
        this._bindings = [
            ['shrink-teleprompter', 'Up', () => hud.resize(-24)],
            ['expand-teleprompter', 'Down', () => hud.resize(24)],
            ['previous-teleprompter-page', 'Left', () => hud.navigate('prev_card')],
            ['next-teleprompter-page', 'Right', () => hud.navigate('next_card')],
        ];
        this._undo = [];
        this._handlers = [settings, this._native].map(object =>
            [object, object.connect('changed', () => this._sync())]);
    }

    setVisible(visible) {
        if (this._visible === visible)
            return;
        this._visible = visible;
        this._sync();
    }

    _clear() {
        for (const restore of this._undo.splice(0))
            restore();
    }

    _sync() {
        this._clear();
        if (!this._visible)
            return;
        for (const [key, direction, callback] of this._bindings) {
            const nativeKey = `move-to-monitor-${direction.toLowerCase()}`;
            const defaultAccel = `<Super><Shift>${direction}`;
            // Mutter prioritizes its built-in monitor shortcuts over duplicates.
            // Route the stock binding in memory only while the HUD is visible.
            if (this._settings.get_strv(key).join() === defaultAccel &&
                this._native.get_strv(nativeKey).join() === defaultAccel &&
                Meta.keybindings_set_custom_handler(nativeKey, callback)) {
                this._undo.push(() => Meta.keybindings_set_custom_handler(nativeKey, null));
            } else if (Main.wm.addKeybinding(key, this._settings, Meta.KeyBindingFlags.NONE,
                Shell.ActionMode.NORMAL, callback) !== Meta.KeyBindingAction.NONE) {
                this._undo.push(() => Main.wm.removeKeybinding(key));
            }
        }
    }

    destroy() {
        this._clear();
        for (const [object, signal] of this._handlers)
            object.disconnect(signal);
    }
}
