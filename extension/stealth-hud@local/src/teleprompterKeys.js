import Gio from 'gi://Gio';
import Meta from 'gi://Meta';
import Shell from 'gi://Shell';

import * as Main from 'resource:///org/gnome/shell/ui/main.js';

export class TeleprompterKeys {
    constructor(settings, hud) {
        this._settings = settings;
        this._native = new Gio.Settings({schema_id: 'org.gnome.desktop.wm.keybindings'});
        this._shell = new Gio.Settings({schema_id: 'org.gnome.shell.keybindings'});
        this._bindings = [
            ['shrink-teleprompter', 'Up', () => hud.resize(-24)],
            ['expand-teleprompter', 'Down', () => hud.resize(24)],
            ['previous-teleprompter-page', 'Left', () => hud.navigate('prev_card')],
            ['next-teleprompter-page', 'Right', () => hud.navigate('next_card')],
        ];
        this._undo = [];
        this._handlers = [settings, this._native, this._shell].map(object =>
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
            const accelerator = this._settings.get_strv(key);
            const alt = `<Super><Alt>${direction}`;
            const shift = `<Super><Shift>${direction}`;
            const nativeKey = accelerator.join() === alt ?
                `switch-to-workspace-${direction.toLowerCase()}` :
                `move-to-monitor-${direction.toLowerCase()}`;
            const expected = accelerator.join() === alt ? alt : shift;
            const shellKey = `shift-overview-${direction.toLowerCase()}`;
            if (accelerator.join() === alt && ['Up', 'Down'].includes(direction) &&
                this._shell.get_strv(shellKey).includes(alt) &&
                Meta.keybindings_set_custom_handler(shellKey, callback)) {
                this._undo.push(() => Meta.keybindings_set_custom_handler(shellKey,
                    () => Main.overview._overview.controls._shiftState(Meta.MotionDirection[direction.toUpperCase()])));
                continue;
            }
            if (accelerator.join() === expected &&
                this._native.get_strv(nativeKey).includes(expected) &&
                Meta.keybindings_set_custom_handler(nativeKey, callback)) {
                const restore = nativeKey.startsWith('switch-to-workspace-') ?
                    Main.wm._showWorkspaceSwitcher.bind(Main.wm) : null;
                this._undo.push(() => Meta.keybindings_set_custom_handler(nativeKey, restore));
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
