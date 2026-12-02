import St from 'gi://St';

import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import {PopupAnimation} from 'resource:///org/gnome/shell/ui/boxpointer.js';
import * as PanelMenu from 'resource:///org/gnome/shell/ui/panelMenu.js';
import * as PopupMenu from 'resource:///org/gnome/shell/ui/popupMenu.js';

const ROLE = 'stealth-hud';

export class Indicator {
    constructor(controller, config, supported) {
        this._button = new PanelMenu.Button(0.5, 'Stealth HUD');
        this._button.add_child(new St.Icon({
            icon_name: 'view-reveal-symbolic',
            style_class: 'system-status-icon',
        }));
        this._status = new PopupMenu.PopupMenuItem('', {reactive: false});
        this._button.menu.addMenuItem(this._status);
        this._toggle = this._button.menu.addAction('Toggle focused window', () => controller.toggleFocusedWindow());
        this._button.menu.addMenuItem(new PopupMenu.PopupSeparatorMenuItem());
        this._profiles = new PopupMenu.PopupSubMenuMenuItem('Profile');
        this._button.menu.addMenuItem(this._profiles);
        this._select = name => controller.setProfile(name);
        this._supported = supported;
        this._cloakActive = false;
        const menu = this._button.menu;
        const {open, close} = menu;
        menu.open = animate => {
            // PopupMenu maps the actor before emitting open-state-changed.
            if (this._cloakActive && !menu.isOpen && !menu.isEmpty())
                menu.actor.set_exclude_from_screencast(true);
            return open.call(menu, animate);
        };
        menu.close = animate => {
            // Hide before releasing the exclusion on open-state-changed.
            return close.call(menu, this._cloakActive ? PopupAnimation.NONE : animate);
        };
        this._menuSignal = menu.connect('open-state-changed', (_menu, isOpen) => {
            menu.actor.set_exclude_from_screencast?.(this._cloakActive && isOpen);
        });
        this.update(config, controller.getStatus());
        Main.panel.addToStatusArea(ROLE, this._button, 0, 'right');
    }

    update(config, status) {
        this._cloakActive = this._supported && config.cloak_topbar_indicator &&
            config.active_profile !== 'Off';
        this._button.container.set_exclude_from_screencast?.(this._cloakActive);
        this._button.menu.actor.set_exclude_from_screencast?.(
            this._cloakActive && this._button.menu.isOpen);

        this._status.label.text = this._supported
            ? (status.screen_share_active ? 'Screen sharing active' : 'Screen sharing idle')
            : 'Mutter patch required';
        this._toggle.setSensitive(this._supported && status.focused_window_id !== null);

        const names = Object.keys(config.profiles);
        const signature = JSON.stringify(names);
        if (signature !== this._signature) {
            this._profiles.menu.removeAll();
            this._items = new Map(names.map(name => [
                name, this._profiles.menu.addAction(name, () => this._select(name)),
            ]));
            this._signature = signature;
        }
        for (const [name, item] of this._items)
            item.setOrnament(name === config.active_profile ? PopupMenu.Ornament.DOT : PopupMenu.Ornament.NONE);
    }

    destroy() {
        this._button.menu.disconnect(this._menuSignal);
        this._button.container.set_exclude_from_screencast?.(false);
        this._button.menu.actor.set_exclude_from_screencast?.(false);
        this._button.destroy();
    }
}
