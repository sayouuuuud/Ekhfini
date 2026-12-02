import Clutter from 'gi://Clutter';
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import Mtk from 'gi://Mtk';
import Shell from 'gi://Shell';
import St from 'gi://St';

import * as Main from 'resource:///org/gnome/shell/ui/main.js';

import {expandPath} from './phase3Config.js';

Gio._promisify(Gio.File.prototype, 'replace_contents_bytes_async', 'replace_contents_finish');

const rectangle = ([x1, y1], [x2, y2]) => ({
    x: Math.min(x1, x2), y: Math.min(y1, y2),
    width: Math.abs(x2 - x1), height: Math.abs(y2 - y1),
});

export class StealthScreenshot {
    constructor(freeze, {isExcluded, prepareFilteredPaint, captured, configDirectory}) {
        this._freeze = freeze;
        this._isExcluded = isExcluded;
        this._prepareFilteredPaint = prepareFilteredPaint;
        this._captured = captured;
        this._language = Gio.File.new_for_path(GLib.build_filenamev([configDirectory, 'ui-language']));
        this._cancellable = new Gio.Cancellable();
        this._lockdown = new Gio.Settings({schema_id: 'org.gnome.desktop.lockdown'});
        this._monitorId = Main.layoutManager.connect('monitors-changed', () => this._cancelSelection());
        this._sessionId = Main.sessionMode.connect('updated', () => {
            if (this._blocked())
                this._cancelSelection();
        });
    }

    _blocked() {
        return this._cancellable.is_cancelled() || Main.sessionMode.isLocked || Main.sessionMode.isGreeter;
    }

    get selecting() {
        return !!this._selection;
    }

    _cancelSelection() {
        this._selection?.finish(null);
    }

    _capturePanel(finish, selection) {
        let arabic = false;
        try {
            const [, bytes] = this._language.load_contents(null);
            arabic = new TextDecoder().decode(bytes).trim() === 'ar';
        } catch {
            // A missing language preference uses English.
        }
        const tr = (en, ar) => arabic ? ar : en;
        const panel = new St.BoxLayout({name: 'stealth-hud-screenshot-panel',
            orientation: Clutter.Orientation.VERTICAL, reactive: true,
            text_direction: arabic ? Clutter.TextDirection.RTL : Clutter.TextDirection.LTR,
            style_class: 'stealth-hud-screenshot-panel'});
        panel.add_child(new St.Label({text: tr('Screenshot', 'لقطة شاشة'),
            style_class: 'stealth-hud-screenshot-title'}));
        panel.add_child(new St.Label({text: tr('Drag to capture a new area, or use the selection below.',
            'اسحب لتصوير منطقة جديدة أو التقط المنطقة المحددة.'),
            style_class: 'stealth-hud-screenshot-hint'}));
        const actions = new St.BoxLayout({style_class: 'stealth-hud-screenshot-actions'});
        const capture = new St.Button({name: 'stealth-hud-capture-selection',
            label: tr('Capture Selection', 'التقاط المنطقة'), can_focus: true,
            style_class: 'stealth-hud-screenshot-action capture'});
        const close = new St.Button({name: 'stealth-hud-cancel-capture',
            accessible_name: tr('Cancel screenshot', 'إلغاء لقطة الشاشة'), can_focus: true,
            style_class: 'stealth-hud-screenshot-action',
            child: new St.Icon({icon_name: 'window-close-symbolic', icon_size: 16})});
        capture.connect('clicked', () => finish(selection()));
        close.connect('clicked', () => finish(null));
        actions.add_child(capture);
        actions.add_child(close);
        panel.add_child(actions);
        return {panel, buttons: [capture, close]};
    }

    _selectRegion() {
        return new Promise(resolve => {
            const {width, height} = global.stage;
            const actor = new St.Widget({
                name: 'stealth-hud-region-selector', reactive: true, can_focus: true,
                visible: false, x: 0, y: 0, width, height,
            });
            actor.set_cursor_type(Clutter.CursorType.CROSSHAIR);
            const monitor = Main.layoutManager.primaryMonitor ?? {x: 0, y: 0, width, height};
            const initial = {x: monitor.x + Math.round(monitor.width * 0.2),
                y: monitor.y + Math.round(monitor.height * 0.19),
                width: Math.round(monitor.width * 0.6), height: Math.round(monitor.height * 0.5)};
            const outline = new St.Widget({
                name: 'stealth-hud-region-outline', reactive: false,
                style_class: 'stealth-hud-screenshot-outline',
            });
            actor.add_child(outline);
            const draw = ({x, y, width, height}) => {
                outline.set_position(x, y);
                outline.set_size(width, height);
            };
            draw(initial);
            const release = this._freeze.acquire();
            let grab = null;
            let revoked = 0;
            let start = null;
            let timeout = 0;
            const finish = area => {
                if (this._selection?.actor !== actor)
                    return;
                this._selection = null;
                if (timeout)
                    GLib.source_remove(timeout);
                if (grab) {
                    if (revoked)
                        grab.disconnect(revoked);
                    Main.popModal(grab);
                }
                actor.hide();
                actor.set_exclude_from_screencast(false);
                actor.destroy();
                release();
                resolve(area);
            };
            this._selection = {actor, finish};
            const {panel, buttons} = this._capturePanel(finish, () => initial);
            actor.add_child(panel);
            let pressedButton = null;
            const point = event => {
                const [x, y] = event.get_coords();
                return [Math.round(Math.max(0, Math.min(x, width))),
                    Math.round(Math.max(0, Math.min(y, height)))];
            };
            // Route both pointer buttons and the selection through the modal actor.
            // This also handles releases after the pointer has crossed the panel.
            actor.connect('captured-event', (_actor, event) => {
                const type = event.type();
                if (type !== Clutter.EventType.BUTTON_PRESS && type !== Clutter.EventType.BUTTON_RELEASE)
                    return Clutter.EVENT_PROPAGATE;
                if (type === Clutter.EventType.BUTTON_PRESS && event.get_button() === 3) {
                    finish(null);
                    return Clutter.EVENT_STOP;
                }
                if (event.get_button() !== 1)
                    return Clutter.EVENT_PROPAGATE;
                const target = global.stage.get_actor_at_pos(Clutter.PickMode.REACTIVE, ...event.get_coords());
                const button = target && buttons.find(control => control === target || control.contains(target));
                if (type === Clutter.EventType.BUTTON_PRESS) {
                    pressedButton = button;
                    if (!start && (!target || (target !== panel && !panel.contains(target))))
                        start = point(event);
                } else if (pressedButton) {
                    if (pressedButton === button)
                        button.emit('clicked', 1);
                    pressedButton = null;
                } else if (start) {
                    const r = rectangle(start, point(event));
                    if (r.width >= 2 && r.height >= 2)
                        finish(r);
                    else {
                        start = null;
                        draw(initial);
                    }
                }
                return Clutter.EVENT_STOP;
            });
            actor.connect('motion-event', (_actor, event) => {
                if (start)
                    draw(rectangle(start, point(event)));
                return Clutter.EVENT_STOP;
            });
            actor.connect('key-press-event', (_actor, event) => {
                if (event.get_key_symbol() === Clutter.KEY_Escape)
                    finish(null);
                else if (event.get_key_symbol() === Clutter.KEY_Return ||
                    event.get_key_symbol() === Clutter.KEY_KP_Enter)
                    finish(initial);
                return Clutter.EVENT_STOP;
            });
            try {
                actor.set_exclude_from_screencast(true);
                Main.layoutManager.uiGroup.add_child(actor);
                Main.layoutManager.uiGroup.set_child_above_sibling(actor, null);
                actor.show();
                const [, panelWidth] = panel.get_preferred_width(-1);
                const [, panelHeight] = panel.get_preferred_height(panelWidth);
                panel.set_position(Math.round(monitor.x + (monitor.width - panelWidth) / 2),
                    Math.round(monitor.y + monitor.height - panelHeight - 32));
                grab = Main.pushModal(actor);
                if (grab.is_revoked()) {
                    finish(null);
                    return;
                }
                revoked = grab.connect('notify::revoked', () => {
                    if (grab.is_revoked())
                        GLib.idle_add_once(GLib.PRIORITY_DEFAULT_IDLE, () => finish(null));
                });
                timeout = GLib.timeout_add_seconds_once(GLib.PRIORITY_DEFAULT, 45, () => {
                    timeout = 0;
                    finish(null);
                });
            } catch (error) {
                finish(null);
                console.warn(`Stealth HUD region selection: ${error.message}`);
            }
        });
    }

    async _snapshot(mode, area, clean) {
        const stream = Gio.MemoryOutputStream.new_resizable();
        if (mode === 'active') {
            const [ok] = await new Shell.Screenshot().screenshot_window(true, false, stream);
            if (!ok)
                throw new Error('Shell could not read the focused window');
        } else if (!clean) {
            const [ok] = await new Shell.Screenshot().screenshot_area(
                area.x, area.y, area.width, area.height, stream);
            if (!ok)
                throw new Error('Shell could not read the screenshot area');
        } else {
            const exclude = Clutter.PaintFlag.SCREEN_CAST_EXCLUDE;
            if (exclude === undefined)
                throw new Error('Mutter does not support filtered screenshots');
            const {x, y, width, height} = area;
            const rect = new Mtk.Rectangle({x, y, width, height});
            const stage = global.stage;
            const [ok, , , scale] = stage.get_capture_final_size(rect);
            if (!ok)
                throw new Error('The screenshot area is outside the display');

            // The paint flag filters the scene without mutating the live actors.
            this._prepareFilteredPaint();
            const content = stage.paint_to_content(rect, scale, null,
                Clutter.PaintFlag.NO_CURSORS | exclude);
            await Shell.Screenshot.composite_to_stream(content.get_texture(), 0, 0, -1, -1,
                scale, null, 0, 0, 1, stream);
        }
        stream.close(null);
        return stream.steal_as_bytes();
    }

    async capture(mode, clean, clipboard, settings) {
        if (this._busy || this._blocked() || !['full', 'active', 'region'].includes(mode))
            return '';
        if (!clipboard && !this._maySave(settings))
            return '';
        this._busy = true;
        try {
            let area;
            if (mode === 'region') {
                area = await this._selectRegion();
                if (!area || this._blocked())
                    return '';
            } else if (mode === 'active') {
                const window = global.display.focus_window;
                if (!window?.get_compositor_private()?.mapped || this._isExcluded(window))
                    return '';
            } else {
                area = Main.layoutManager.primaryMonitor;
                if (!area)
                    return '';
            }

            const bytes = await this._snapshot(mode, area, clean);
            if (this._blocked())
                return '';
            let path = '';
            if (this._maySave(settings)) {
                path = await this._save(bytes, settings.save_dir);
                if (this._blocked())
                    return '';
            }
            if (clipboard)
                St.Clipboard.get_default().set_content(St.ClipboardType.CLIPBOARD, 'image/png', bytes);
            if (path || clipboard)
                this._captured(path);
            return path;
        } catch (error) {
            if (!this._blocked())
                console.warn(`Stealth HUD screenshot: ${error.message}`);
            return '';
        } finally {
            this._busy = false;
        }
    }

    _maySave(settings) {
        return settings.save_to_disk && !this._lockdown.get_boolean('disable-save-to-disk');
    }

    async captureForAi() {
        if (this._busy || this._blocked() || this._lockdown.get_boolean('disable-save-to-disk'))
            return '';
        const monitor = Main.layoutManager.primaryMonitor;
        if (!monitor)
            return '';
        this._busy = true;
        let file = null;
        try {
            const bytes = await this._snapshot('full', monitor, true);
            if (this._blocked())
                return '';
            const name = `ekhfini-ai-screen-${GLib.uuid_string_random()}.png`;
            file = Gio.File.new_for_path(GLib.build_filenamev([GLib.get_user_runtime_dir(), name]));
            await file.replace_contents_bytes_async(bytes, null, false,
                Gio.FileCreateFlags.PRIVATE, this._cancellable);
            if (this._blocked()) {
                file.delete(null);
                return '';
            }
            // Remove an abandoned capture if its D-Bus caller exits before reading it.
            GLib.timeout_add_seconds_once(GLib.PRIORITY_DEFAULT, 60, () => {
                try {
                    file.delete(null);
                } catch {
                    // The app normally removes it immediately.
                }
            });
            return file.get_path();
        } catch (error) {
            try {
                file?.delete(null);
            } catch {
                // The temporary file may not have been created.
            }
            return '';
        } finally {
            this._busy = false;
        }
    }

    async _save(bytes, saveDir) {
        const directory = expandPath(saveDir);
        if (GLib.mkdir_with_parents(directory, 0o700) !== 0)
            throw new Error('Cannot create the screenshot folder');
        const date = GLib.DateTime.new_now_local().format('%Y-%m-%d_%H-%M-%S_%f');
        const name = `StealthCapture-${date}-${GLib.uuid_string_random().slice(0, 8)}.png`;
        const file = Gio.File.new_for_path(GLib.build_filenamev([directory, name]));
        await file.replace_contents_bytes_async(bytes, null, false,
            Gio.FileCreateFlags.PRIVATE, this._cancellable);
        return file.get_path();
    }

    destroy() {
        this._cancellable.cancel();
        this._cancelSelection();
        Main.layoutManager.disconnect(this._monitorId);
        Main.sessionMode.disconnect(this._sessionId);
    }
}
