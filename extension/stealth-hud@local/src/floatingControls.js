import Clutter from 'gi://Clutter';
import Cogl from 'gi://Cogl';
import GdkPixbuf from 'gi://GdkPixbuf';
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import Pango from 'gi://Pango';
import St from 'gi://St';

import * as Main from 'resource:///org/gnome/shell/ui/main.js';

const BALL_SIZE = 68;
const DRAG_THRESHOLD_PX = 6;
const EDGE_MARGIN_PX = 8;
const MENU_GAP_PX = 10;

const clamp = (value, min, max) => Math.max(min, Math.min(value, max));

export class FloatingControls {
    constructor(controller, configDirectory) {
        this._controller = controller;
        this._language = Gio.File.new_for_path(GLib.build_filenamev([configDirectory, 'ui-language']));
        this._userPos = null;
        this._drag = null;
        this._root = new St.BoxLayout({name: 'stealth-hud-floating-controls',
            style_class: 'stealth-hud-floating-controls', text_direction: Clutter.TextDirection.LTR,
            y_align: Clutter.ActorAlign.CENTER, visible: false});

        this._menu = new St.BoxLayout({name: 'stealth-hud-floating-menu',
            orientation: Clutter.Orientation.VERTICAL, style_class: 'stealth-hud-quick-menu',
            reactive: true, visible: false});
        Main.layoutManager.addTopChrome(this._menu);

        this._anim = null;
        this._animIter = null;
        this._animTimer = 0;
        this._image = null;
        this._icon = null;
        let child = null;
        try {
            const assetPath = Gio.File.new_for_uri(import.meta.url)
                .get_parent().get_parent().get_child('assets').get_child('floating-ball.gif').get_path();
            this._anim = GdkPixbuf.PixbufAnimation.new_from_file(assetPath);
            this._animIter = this._anim.get_iter(null);
            this._image = new St.ImageContent({preferred_width: BALL_SIZE, preferred_height: BALL_SIZE});
            child = new St.Widget({
                width: BALL_SIZE, height: BALL_SIZE,
                content: this._image, content_gravity: Clutter.ContentGravity.RESIZE_ASPECT,
            });
        } catch {
            this._icon = new St.Icon({icon_name: 'preferences-system-symbolic', icon_size: 24});
            child = this._icon;
        }
        this._button = new St.Button({name: 'stealth-hud-floating-button', child,
            style_class: 'stealth-hud-floating-button', can_focus: true, track_hover: true,
            button_mask: St.ButtonMask.ONE, y_align: Clutter.ActorAlign.CENTER});
        this._root.add_child(this._button);
        this._button.connect('button-press-event', (_actor, event) => this._beginDrag(event));
        this._button.connect('motion-event', (_actor, event) => this._moveDrag(event));
        this._button.connect('button-release-event', (_actor, event) => this._finishDrag(event));
        this._button.connect('key-press-event', (_actor, event) => {
            const symbol = event.get_key_symbol();
            if (symbol === Clutter.KEY_Return || symbol === Clutter.KEY_KP_Enter || symbol === Clutter.KEY_space) {
                this._menu.visible ? this.close() : this._open();
                return Clutter.EVENT_STOP;
            }
            return Clutter.EVENT_PROPAGATE;
        });

        const handleEscape = (_actor, event) => {
            if (event.get_key_symbol() !== Clutter.KEY_Escape || !this._menu.visible)
                return Clutter.EVENT_PROPAGATE;
            this.close();
            this._button.grab_key_focus();
            return Clutter.EVENT_STOP;
        };
        this._root.connect('key-press-event', handleEscape);
        this._menu.connect('key-press-event', handleEscape);

        Main.layoutManager.addTopChrome(this._root);
        this._signals = [
            [Main.layoutManager, Main.layoutManager.connect('monitors-changed', () => {
                this._cancelDrag();
                this.update();
            })],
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
        this._menu.set_exclude_from_screencast?.(true);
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
        if (this._controller.requestAiAction) {
            this._action(this._menu, 'stealth-hud-quick-ai-answer',
                this._text('AI: Answer Now', 'الذكاء الاصطناعي: أجب الآن'),
                () => this._controller.requestAiAction('answer_now'));
            this._action(this._menu, 'stealth-hud-quick-ai-solve',
                this._text('AI: Solve Screen', 'الذكاء الاصطناعي: حل الشاشة'),
                () => this._controller.requestAiAction('solve_screen'));
            for (const [mode, english, arabic] of [
                ['shorter', 'Shorter', 'اختصر'],
                ['deeper', 'Deeper', 'تفاصيل أكثر'],
                ['project_example', 'My Project', 'مثال من مشروعي'],
            ])
                this._action(this._menu, `stealth-hud-quick-refine-${mode}`, this._text(english, arabic),
                    () => this._controller.requestAiAction(`refine_${mode}`));
        }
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

    _workAreaForPoint(cx, cy) {
        const monitors = Main.layoutManager.monitors ?? [];
        let best = Main.layoutManager.primaryMonitor;
        let bestDist = Infinity;
        for (const monitor of monitors) {
            const dx = cx < monitor.x ? monitor.x - cx : cx > monitor.x + monitor.width ? cx - (monitor.x + monitor.width) : 0;
            const dy = cy < monitor.y ? monitor.y - cy : cy > monitor.y + monitor.height ? cy - (monitor.y + monitor.height) : 0;
            const dist = dx * dx + dy * dy;
            if (dist < bestDist) {
                bestDist = dist;
                best = monitor;
            }
        }
        if (!best)
            return null;
        return Main.layoutManager.getWorkAreaForMonitor(best.index);
    }

    _ballSize() {
        const [, width] = this._root.get_preferred_width(-1);
        const [, height] = this._root.get_preferred_height(width);
        return [Math.max(1, Math.round(width)), Math.max(1, Math.round(height))];
    }

    _beginDrag(event) {
        if (event.get_button() !== 1 || this._drag)
            return Clutter.EVENT_PROPAGATE;
        const grab = global.stage.grab(this._button);
        if (grab.is_revoked()) {
            grab.dismiss();
            return Clutter.EVENT_PROPAGATE;
        }
        const [startX, startY] = event.get_coords();
        const [originX, originY] = this._root.get_position();
        const [ballW, ballH] = this._ballSize();
        this._drag = {
            grab,
            startX,
            startY,
            originX,
            originY,
            ballW,
            ballH,
            dragged: false,
            revoked: grab.connect('notify::revoked', () => {
                if (grab.is_revoked())
                    this._cancelDrag();
            }),
        };
        return Clutter.EVENT_STOP;
    }

    _moveDrag(event) {
        if (!this._drag)
            return Clutter.EVENT_PROPAGATE;
        const [x, y] = event.get_coords();
        const dx = x - this._drag.startX;
        const dy = y - this._drag.startY;
        if (!this._drag.dragged && Math.hypot(dx, dy) < DRAG_THRESHOLD_PX)
            return Clutter.EVENT_STOP;
        if (!this._drag.dragged) {
            this._drag.dragged = true;
            if (this._menu.visible)
                this.close();
        }
        const rawX = Math.round(this._drag.originX + dx);
        const rawY = Math.round(this._drag.originY + dy);
        const area = this._workAreaForPoint(rawX + this._drag.ballW / 2, rawY + this._drag.ballH / 2);
        const clampedX = area
            ? clamp(rawX, area.x + EDGE_MARGIN_PX, Math.max(area.x + EDGE_MARGIN_PX, area.x + area.width - this._drag.ballW - EDGE_MARGIN_PX))
            : rawX;
        const clampedY = area
            ? clamp(rawY, area.y + EDGE_MARGIN_PX, Math.max(area.y + EDGE_MARGIN_PX, area.y + area.height - this._drag.ballH - EDGE_MARGIN_PX))
            : rawY;
        this._userPos = {x: clampedX, y: clampedY};
        this._root.set_position(clampedX, clampedY);
        return Clutter.EVENT_STOP;
    }

    _finishDrag(event) {
        if (!this._drag || event.get_button() !== 1)
            return Clutter.EVENT_PROPAGATE;
        const wasDragged = this._drag.dragged;
        this._cancelDrag();
        if (!wasDragged)
            this._menu.visible ? this.close() : this._open();
        return Clutter.EVENT_STOP;
    }

    _cancelDrag() {
        if (!this._drag)
            return;
        const {grab, revoked} = this._drag;
        this._drag = null;
        grab.disconnect(revoked);
        grab.dismiss();
    }

    _place() {
        if (!this._root.visible)
            return;
        const [width, height] = this._ballSize();
        const area = this._userPos
            ? this._workAreaForPoint(this._userPos.x + width / 2, this._userPos.y + height / 2)
            : this._workAreaForPoint(0, 0);
        if (!area)
            return;

        const maxX = Math.max(area.x + EDGE_MARGIN_PX, area.x + area.width - width - EDGE_MARGIN_PX);
        const maxY = Math.max(area.y + EDGE_MARGIN_PX, area.y + area.height - height - EDGE_MARGIN_PX);
        const bx = this._userPos
            ? clamp(this._userPos.x, area.x + EDGE_MARGIN_PX, maxX)
            : area.x + area.width - width - 12;
        const by = this._userPos
            ? clamp(this._userPos.y, area.y + EDGE_MARGIN_PX, maxY)
            : area.y + Math.max(0, Math.round((area.height - height) / 2));

        if (this._userPos)
            this._userPos = {x: bx, y: by};
        this._root.set_position(bx, by);
        this._placeMenu(area, bx, by, width, height);
    }

    _placeMenu(area, bx, by, bw, bh) {
        if (!this._menu.visible)
            return;
        const spaceLeft = bx - area.x - MENU_GAP_PX - EDGE_MARGIN_PX;
        const spaceRight = (area.x + area.width) - (bx + bw) - MENU_GAP_PX - EDGE_MARGIN_PX;
        const maxAvail = Math.max(120, Math.max(spaceLeft, spaceRight));
        const menuW = Math.max(1, Math.min(288, maxAvail, area.width - 2 * EDGE_MARGIN_PX));
        this._menu.width = menuW;

        const [, prefH] = this._menu.get_preferred_height(menuW);
        const menuH = Math.max(1, Math.round(prefH));
        const openLeft = spaceLeft >= menuW || (spaceLeft >= spaceRight && spaceRight < menuW);
        const rawX = openLeft ? bx - MENU_GAP_PX - menuW : bx + bw + MENU_GAP_PX;
        const mx = clamp(rawX, area.x + EDGE_MARGIN_PX,
            Math.max(area.x + EDGE_MARGIN_PX, area.x + area.width - menuW - EDGE_MARGIN_PX));
        const rawY = by + Math.round((bh - menuH) / 2);
        const my = clamp(rawY, area.y + EDGE_MARGIN_PX,
            Math.max(area.y + EDGE_MARGIN_PX, area.y + area.height - menuH - EDGE_MARGIN_PX));
        this._menu.set_position(mx, my);
    }

    close() {
        this._menu.hide();
        this._menu.set_exclude_from_screencast?.(false);
        this._menu.destroy_all_children();
    }

    _renderFrame() {
        if (!this._animIter || !this._image)
            return;
        const pixbuf = this._animIter.get_pixbuf();
        const coglContext = global.stage?.context?.get_backend?.()?.get_cogl_context?.();
        if (!pixbuf || !coglContext)
            return;
        const format = pixbuf.get_has_alpha() ? Cogl.PixelFormat.RGBA_8888 : Cogl.PixelFormat.RGB_888;
        this._image.set_bytes(
            coglContext, pixbuf.read_pixel_bytes(), format,
            pixbuf.get_width(), pixbuf.get_height(), pixbuf.get_rowstride());
    }

    _startAnimation() {
        if (this._animTimer || !this._animIter)
            return;
        this._renderFrame();
        if (this._anim.is_static_image())
            return;
        const scheduleNext = () => {
            const delay = Math.max(40, this._animIter.get_delay_time());
            this._animTimer = GLib.timeout_add(GLib.PRIORITY_DEFAULT, delay, () => {
                this._animTimer = 0;
                if (!this._root?.visible)
                    return GLib.SOURCE_REMOVE;
                this._animIter.advance(null);
                this._renderFrame();
                scheduleNext();
                return GLib.SOURCE_REMOVE;
            });
        };
        scheduleNext();
    }

    _stopAnimation() {
        if (this._animTimer) {
            GLib.source_remove(this._animTimer);
            this._animTimer = 0;
        }
    }

    update(enabled = this._enabled) {
        this._enabled = enabled;
        const visible = !!enabled && !this._controller.isFloatingHidden?.() &&
            Main.sessionMode.hasWindows && !Main.overview.visible;
        if (!visible) {
            this._cancelDrag();
            this._stopAnimation();
            this._root.visible = false;
            this._root.set_exclude_from_screencast?.(false);
            this.close();
            return;
        }
        this._root.set_exclude_from_screencast?.(true);
        this._root.visible = true;
        this._startAnimation();
        const frozen = this._controller.isCursorFrozenManually();
        if (this._icon)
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
        this._cancelDrag();
        this._stopAnimation();
        for (const [object, signal] of this._signals)
            object.disconnect(signal);
        this._menu.visible = false;
        this._menu.set_exclude_from_screencast?.(false);
        Main.layoutManager.removeChrome(this._menu);
        this._menu.destroy();
        this._root.visible = false;
        this._root.set_exclude_from_screencast?.(false);
        Main.layoutManager.removeChrome(this._root);
        this._root.destroy();
    }
}
