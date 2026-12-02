import Clutter from 'gi://Clutter';
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import Pango from 'gi://Pango';
import St from 'gi://St';

import * as Main from 'resource:///org/gnome/shell/ui/main.js';

export class FloatingControls {
    constructor(controller, configDirectory) {
        this._controller = controller;
        this._language = Gio.File.new_for_path(GLib.build_filenamev([configDirectory, 'ui-language']));
        this._root = new St.BoxLayout({name: 'stealth-hud-floating-controls',
            style_class: 'stealth-hud-floating-controls', text_direction: Clutter.TextDirection.LTR,
            y_align: Clutter.ActorAlign.CENTER, visible: false});

        this._menu = new St.BoxLayout({name: 'stealth-hud-floating-menu',
            orientation: Clutter.Orientation.VERTICAL, style_class: 'stealth-hud-quick-menu',
            reactive: true, visible: false});
        this._root.add_child(this._menu);

        this._icon = new St.Icon({icon_name: 'preferences-system-symbolic', icon_size: 19});
        this._button = new St.Button({name: 'stealth-hud-floating-button', child: this._icon,
            style_class: 'stealth-hud-floating-button', can_focus: true, track_hover: true,
            button_mask: St.ButtonMask.ONE, y_align: Clutter.ActorAlign.CENTER});
        this._root.add_child(this._button);
        this._button.connect('clicked', () => this._menu.visible ? this.close() : this._open());
        this._root.connect('key-press-event', (_actor, event) => {
            if (event.get_key_symbol() !== Clutter.KEY_Escape || !this._menu.visible)
                return Clutter.EVENT_PROPAGATE;
            this.close();
            this._button.grab_key_focus();
            return Clutter.EVENT_STOP;
        });

        Main.layoutManager.addTopChrome(this._root);
        this._signals = [
            [Main.layoutManager, Main.layoutManager.connect('monitors-changed', () => this.update())],
            [global.display, global.display.connect('workareas-changed', () => this._place())],
            [Main.sessionMode, Main.sessionMode.connect('updated', () => this.update())],
            [Main.overview, Main.overview.connect('showing', () => this.update())],
            [Main.overview, Main.overview.connect('hidden', () => this.update())],
        ];
    }

    _text(english, arabic) {
        return this._arabic ? arabic : english;
    }

    _open() {
        try {
            const [, bytes] = this._language.load_contents(null);
            this._arabic = new TextDecoder().decode(bytes).trim() === 'ar';
        } catch {
            this._arabic = false;
        }
        this._menu.text_direction = this._arabic ? Clutter.TextDirection.RTL : Clutter.TextDirection.LTR;
        this._buildMenu();
        this._menu.show();
        this._place();
        this._firstAction.grab_key_focus();
    }

    _buildMenu() {
        this._menu.destroy_all_children();
        this._firstAction = this._action(this._menu, 'stealth-hud-quick-hud',
            this._controller.isHudVisible() ? this._text('Hide teleprompter', 'إخفاء شريط التلقين') :
                this._text('Show teleprompter', 'إظهار شريط التلقين'),
            () => this._controller.toggleHud());
        const frozen = this._controller.isCursorFrozenManually();
        this._action(this._menu, 'stealth-hud-quick-freeze', frozen ?
            this._text('Unfreeze shared pointer', 'فكّ تثبيت المؤشر في المشاركة') :
            this._text('Freeze shared pointer', 'تثبيت المؤشر في المشاركة'),
        () => this._controller.toggleManualCursor(), this._controller.isSharing());

        this._menu.add_child(new St.Label({style_class: 'stealth-hud-quick-heading',
            text: this._text('Hidden windows', 'النوافذ المخفية')}));

        const hidden = this._controller.listWindows().filter(window => window.is_excluded);
        this._windowSignature = JSON.stringify(hidden.map(({id, title, app_id, is_pinned}) => [id, title, app_id, is_pinned]));
        if (!hidden.length) {
            this._menu.add_child(new St.Label({style_class: 'stealth-hud-quick-empty',
                text: this._text('No hidden windows', 'مفيش نوافذ مخفية')}));
        } else {
            const scroll = new St.ScrollView({style_class: 'stealth-hud-quick-scroll',
                hscrollbar_policy: St.PolicyType.NEVER, vscrollbar_policy: St.PolicyType.AUTOMATIC});
            const list = new St.BoxLayout({orientation: Clutter.Orientation.VERTICAL});
            scroll.set_child(list);
            this._menu.add_child(scroll);
            for (const window of hidden) {
                const row = new St.BoxLayout();
                list.add_child(row);
                this._action(row, `stealth-hud-quick-window-${window.id}`,
                    window.title || window.app_id || this._text('Untitled window', 'نافذة بدون عنوان'),
                    () => this._controller.activateHiddenWindow(window.id));
                if (window.can_pin) {
                    const name = window.is_pinned ? this._text('Unpin', 'فك التثبيت') : this._text('Pin', 'تثبيت');
                    const pin = new St.Button({name: `stealth-hud-quick-pin-${window.id}`, label: name,
                        style_class: 'stealth-hud-quick-action', can_focus: true});
                    pin.connect('clicked', () => {
                        if (this._controller.setWindowPinned(window.id, !window.is_pinned) && !window.is_pinned)
                            this._controller.activateHiddenWindow(window.id);
                        this.close();
                    });
                    row.add_child(pin);
                }
            }
        }
        this._action(this._menu, 'stealth-hud-quick-ai-answer',
            this._text('AI: Answer Now', 'الذكاء الاصطناعي: أجب الآن'),
            () => this._controller.requestAiAction('answer_now'));
        this._action(this._menu, 'stealth-hud-quick-ai-solve',
            this._text('AI: Solve Screen', 'الذكاء الاصطناعي: حل الشاشة'),
            () => this._controller.requestAiAction('solve_screen'));
        this._action(this._menu, 'stealth-hud-quick-quit',
            this._text('Quit Ekhfini', 'إغلاق Ekhfini'),
            () => this._controller.quitApp());
    }

    _action(container, name, text, activate, sensitive = true) {
        const label = new St.Label({text, x_expand: true, x_align: Clutter.ActorAlign.START});
        label.clutter_text.ellipsize = Pango.EllipsizeMode.END;
        const button = new St.Button({name, child: label, style_class: 'stealth-hud-quick-action',
            reactive: sensitive, can_focus: sensitive, track_hover: sensitive, x_expand: true});
        button.set_accessible_name(text);
        button.connect('clicked', () => {
            this.close();
            activate();
        });
        container.add_child(button);
        return button;
    }

    _place() {
        const monitor = Main.layoutManager.primaryMonitor;
        if (!monitor || !this._root.visible)
            return;
        const area = Main.layoutManager.getWorkAreaForMonitor(monitor.index);
        if (this._menu.visible)
            this._menu.width = Math.max(1, Math.min(288, area.width - 76));
        const [, width] = this._root.get_preferred_width(-1);
        const [, height] = this._root.get_preferred_height(width);
        const offset = Math.max(0, Math.round((area.height - height) / 2));
        this._root.set_position(area.x + area.width - width - 12, area.y + offset);
    }

    close() {
        this._menu.hide();
        this._menu.destroy_all_children();
        this._place();
    }

    update(enabled = this._enabled) {
        this._enabled = enabled;
        const visible = !!enabled && !this._controller.isFloatingHidden?.() &&
            Main.sessionMode.hasWindows && !Main.overview.visible;
        if (!visible) {
            this._root.visible = false;
            this._root.set_exclude_from_screencast?.(false);
            this.close();
            return;
        }
        this._root.set_exclude_from_screencast?.(true);
        this._root.visible = true;
        const frozen = this._controller.isCursorFrozenManually();
        this._icon.icon_name = frozen ? 'changes-prevent-symbolic' : 'preferences-system-symbolic';
        this._button.set_accessible_name(this._text('Ekhfini quick controls', 'اختصارات Ekhfini'));
        if (frozen)
            this._button.add_style_class_name('frozen');
        else
            this._button.remove_style_class_name('frozen');
        if (this._menu.visible) {
            const signature = JSON.stringify(this._controller.listWindows()
                .filter(window => window.is_excluded).map(({id, title, app_id, is_pinned}) => [id, title, app_id, is_pinned]));
            if (signature !== this._windowSignature || frozen !== this._frozen ||
                this._controller.isSharing() !== this._sharing || this._controller.isHudVisible() !== this._hudVisible)
                this._buildMenu();
        }
        this._frozen = frozen;
        this._sharing = this._controller.isSharing();
        this._hudVisible = this._controller.isHudVisible();
        this._place();
    }

    destroy() {
        for (const [object, signal] of this._signals)
            object.disconnect(signal);
        this._root.visible = false;
        this._root.set_exclude_from_screencast?.(false);
        Main.layoutManager.removeChrome(this._root);
        this._root.destroy();
    }
}
