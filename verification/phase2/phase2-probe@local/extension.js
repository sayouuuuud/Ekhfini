import Clutter from 'gi://Clutter';
import Gio from 'gi://Gio';
import St from 'gi://St';
import GLib from 'gi://GLib';

import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import * as AltTab from 'resource:///org/gnome/shell/ui/altTab.js';
import {PopupAnimation} from 'resource:///org/gnome/shell/ui/boxpointer.js';
import {WindowPreview} from 'resource:///org/gnome/shell/ui/windowPreview.js';
import {WindowClone} from 'resource:///org/gnome/shell/ui/workspaceThumbnail.js';

const INTERFACE = 'org.stealthhud.LabProbe';
const XML = `<node><interface name="${INTERFACE}">
    <method name="Snapshot"><arg type="s" direction="out"/></method>
    <method name="ReadSwitchers"><arg type="s" direction="out"/></method>
    <method name="SetOverview"><arg type="b" direction="in"/></method>
    <method name="SetIndicatorMenu"><arg type="b" direction="in"/></method>
    <method name="WatchWindowClose"><arg type="u" direction="in"/></method>
    <method name="ActivateWindow"><arg type="u" direction="in"/></method>
    <method name="Pointer"><arg type="i" direction="in"/><arg type="i" direction="in"/><arg type="s" direction="in"/></method>
    <method name="MoveFixture"><arg type="u" direction="in"/><arg type="i" direction="in"/><arg type="i" direction="in"/></method>
    <method name="CaptureGeometry"><arg type="u" direction="in"/><arg type="s" direction="out"/></method>
    <method name="ResizeBurst"><arg type="i" direction="in"/><arg type="i" direction="in"/><arg type="i" direction="in"/></method>
    <method name="ReadPhase3"><arg type="s" direction="out"/></method>
    <method name="ReadQuickUI"><arg type="s" direction="out"/></method>
    <method name="ClearImageClipboard"/>
    <method name="ReadClipboard"><arg type="u" direction="out"/></method>
    <method name="InstallFixture"/>
    <method name="InstallCursorFixtures"/>
    <method name="OpenNativeScreenshot"/>
    <method name="ClickScreenshotClose"><arg type="b" direction="in"/></method>
    <method name="Redraw"><arg type="s" direction="out"/></method>
    <method name="PressShortcut"><arg type="s" direction="in"/></method>
</interface></node>`;

function collect(actor, type) {
    const found = [];
    for (const child of actor.get_children()) {
        if (child instanceof type)
            found.push(child.metaWindow.get_stable_sequence());
        found.push(...collect(child, type));
    }
    return found;
}

export default class Probe extends Extension {
    enable() {
        this._map = new Map();
        this._first = new Map();
        this._created = new Map();
        this._actors = new Map();
        this._close = {};
        this._createdId = global.display.connect('window-created', (_display, window) => {
            const id = window.get_stable_sequence();
            this._created.set(id, window.get_exclude_from_screencast?.() ?? false);
            this._observeFirstFrame(window.get_compositor_private());
        });
        this._keyboard = global.stage.context.get_backend().get_default_seat().create_virtual_device(
            Clutter.InputDeviceType.KEYBOARD_DEVICE);
        this._pointer = global.stage.context.get_backend().get_default_seat().create_virtual_device(
            Clutter.InputDeviceType.POINTER_DEVICE);
        this._mapId = global.window_manager.connect('map', (_wm, actor) => {
            this._observeFirstFrame(actor);
            const window = actor.meta_window;
            this._map.set(window.get_stable_sequence(), window.get_exclude_from_screencast?.() ?? false);
        });

        this._service = Gio.DBusExportedObject.wrapJSObject(XML, this);
        this._service.export(Gio.DBus.session, '/org/stealthhud/LabProbe');
        this._owner = Gio.bus_own_name_on_connection(Gio.DBus.session, INTERFACE,
            Gio.BusNameOwnerFlags.NONE, null, null);
    }

    _observeFirstFrame(actor) {
        if (!actor || this._actors.has(actor))
            return;
        actor.connectObject('first-frame', () => {
            const window = actor.meta_window;
            this._first.set(window.get_stable_sequence(), window.get_exclude_from_screencast?.() ?? false);
        }, 'destroy', () => this._actors.delete(actor), this);
        this._actors.set(actor, true);
    }

    Snapshot() {
        const button = Main.panel.statusArea['stealth-hud'];
        const windows = global.get_window_actors().map(actor => {
            const window = actor.meta_window;
            const id = window.get_stable_sequence();
            const border = actor.get_next_sibling();
            const shadow = actor.rwcCustomData?.shadow;
            const blur = window.blur_actor;
            return {
                id,
                created_excluded: this._created.get(id) ?? null,
                map_excluded: this._map.get(id) ?? null,
                mapped: actor.mapped,
                visible: actor.visible,
                parent: actor.get_parent()?.name ?? null,
                on_workspace: window.showing_on_its_workspace(),
                shadow: !!shadow,
                shadow_cloaked: shadow?.get_exclude_from_screencast?.() ?? false,
                blur_child: blur?.get_parent() === actor,
                first_excluded: this._first.get(id) ?? null,
                excluded: window.get_exclude_from_screencast?.() ?? false,
                above: window.is_above(),
                border: border?.name === 'stealth-hud-window-border' && border.visible,
                border_cloaked: border?.name === 'stealth-hud-window-border' &&
                    border.get_exclude_from_screencast?.(),
            };
        });
        return JSON.stringify({
            windows,
            indicator: !!button?.container.get_parent(),
            indicator_cloaked: button?.container.get_exclude_from_screencast?.() ?? false,
            menu_cloaked: button?.menu.actor.get_exclude_from_screencast?.() ?? false,
            menu_mapped: button?.menu.actor.mapped ?? false,
            menu_at_map: this._menuAtMap ?? null,
            close: this._close,
            overview_visible: Main.overview.visible,
            previews: collect(Main.layoutManager.overviewGroup, WindowPreview),
            thumbnails: collect(Main.layoutManager.overviewGroup, WindowClone),
            cursor: global.display.get_screencast_cursor_mode?.() ?? null,
            extensions: Object.fromEntries([
                'stealth-hud@local',
                'blur-my-shell@aunetx',
                'rounded-window-corners@fxgn',
                'top-bar-organizer@julian.gse.jsts.xyz',
            ].map(uuid => [uuid, Main.extensionManager.lookup(uuid)?.state ?? null])),
        });
    }

    ReadSwitchers() {
        const app = new AltTab.AppSwitcherPopup();
        const window = new AltTab.WindowSwitcherPopup();
        try {
            return JSON.stringify({
                apps: app._items.flatMap(item => item.cachedWindows.map(w => w.get_stable_sequence())),
                windows: window._items.map(item => item.window.get_stable_sequence()),
            });
        } finally {
            app.destroy();
            window.destroy();
        }
    }

    SetOverview(visible) {
        if (visible)
            Main.overview.show();
        else
            Main.overview.hide();
    }

    SetIndicatorMenu(open) {
        const menu = Main.panel.statusArea['stealth-hud'].menu;
        if (open) {
            this._menuAtMap = null;
            const id = menu.actor.connect('notify::mapped', actor => {
                if (actor.mapped)
                    this._menuAtMap = actor.get_exclude_from_screencast?.() ?? false;
            });
            try {
                menu.open(PopupAnimation.FULL);
            } finally {
                menu.actor.disconnect(id);
            }
        } else {
            menu.close(PopupAnimation.FULL);
        }
    }

    WatchWindowClose(id) {
        const window = global.display.list_all_windows().find(w => w.get_stable_sequence() === id);
        this._close = {};
        window.connectObject('unmanaging', () => {
            const actor = window.get_compositor_private();
            this._close.actor_alive = !!actor;
            this._close.excluded_while_alive = window.get_exclude_from_screencast();
            actor?.connectObject('destroy', () => {
                this._close.excluded_at_destroy = window.get_exclude_from_screencast();
            }, this);
        }, this);
    }

    ActivateWindow(id) {
        const window = global.display.list_all_windows().find(w => w.get_stable_sequence() === id);
        if (window)
            Main.activateWindow(window);
    }

    Pointer(x, y, action) {
        const seat = global.stage.context.get_backend().get_default_seat();
        seat.warp_pointer(x, y);
        this._pointer.notify_absolute_motion(GLib.get_monotonic_time(), x, y);
        if (action !== 'move')
            this._pointer.notify_button(GLib.get_monotonic_time(), 1,
                action === 'down' ? Clutter.ButtonState.PRESSED : Clutter.ButtonState.RELEASED);
    }

    MoveFixture(id, x, y) {
        const window = global.display.list_all_windows().find(w => w.get_stable_sequence() === id);
        window.move_frame(true, x, y);
    }

    CaptureGeometry(id) {
        const window = global.display.list_all_windows().find(w => w.get_stable_sequence() === id);
        const actor = window.get_compositor_private();
        const rect = window.get_frame_rect();
        const indicator = Main.panel.statusArea['stealth-hud'].container;
        const [x, y] = indicator.get_transformed_position();
        const [width, height] = indicator.get_transformed_size();
        return JSON.stringify({
            window: [rect.x, rect.y, rect.width, rect.height],
            indicator: [Math.floor(x), Math.floor(y), Math.floor(width), Math.floor(height)],
            indicator_excluded: indicator.get_exclude_from_screencast(),
            border: actor.get_next_sibling()?.name === 'stealth-hud-window-border' &&
                actor.get_next_sibling().visible,
            shadow: actor.rwcCustomData?.shadow?.mapped ?? false,
            excluded: window.get_exclude_from_screencast(),
            stack: actor.get_parent().get_children().filter(child => child.meta_window)
                .map(child => child.meta_window.get_stable_sequence()),
        });
    }

    ResizeBurst(x, y, count) {
        for (let offset = 1; offset <= count; offset++) {
            const time = GLib.get_monotonic_time();
            this._pointer.notify_absolute_motion(time, x, y + offset);
        }
    }

    ReadPhase3() {
        const children = Main.layoutManager.uiGroup.get_children();
        const hud = children.find(child => child.name === 'stealth-hud-teleprompter');
        const selector = children.find(child => child.name === 'stealth-hud-region-selector');
        return JSON.stringify({
            hud: hud ? {visible: hud.visible, x: hud.x, y: hud.y, width: hud.width, height: hud.height,
                excluded: hud.get_exclude_from_screencast(), reactive: hud.reactive,
                lines: hud.get_first_child().get_children().map(actor => actor.text)} : null,
            selection: selector ? {excluded: selector.get_exclude_from_screencast(),
                outline: selector.get_first_child().visible} : null,
            freeze: global.display.get_force_freeze_screencast_cursor?.() ?? false,
            focus: global.display.focus_window?.get_stable_sequence() ?? null,
            screenshot_ui: Main.screenshotUI.visible,
            screenshot_notices: Main.messageTray.getSources().filter(source => source.icon instanceof Gio.ThemedIcon &&
                source.icon.get_names().includes('screenshooter-symbolic'))
                .flatMap(source => source.notifications.map(note => ({image: note.gicon instanceof St.ImageContent,
                    acknowledged: note.acknowledged}))),
            notifications: Main.messageTray.getSources().flatMap(source =>
                source.notifications.map(notification => notification.title)).sort(),
            pointer: global.get_pointer().slice(0, 2),
            pick: global.stage.get_actor_at_pos(Clutter.PickMode.REACTIVE,
                ...global.get_pointer().slice(0, 2))?.name,
        });
    }

    InstallCursorFixtures() {
        this._cursorFixtures = [
            [85, Clutter.CursorType.DEFAULT, false],
            [155, Clutter.CursorType.POINTER, true],
            [245, Clutter.CursorType.TEXT, true],
            [350, Clutter.CursorType.CROSSHAIR, false],
        ].map(([x, shape, excluded]) => {
            const tile = new St.Widget({x, y: 175, width: 55, height: 55, reactive: true});
            tile.set_cursor_type(shape);
            tile.set_exclude_from_screencast(excluded);
            Main.layoutManager.uiGroup.add_child(tile);
            return tile;
        });
    }

    OpenNativeScreenshot() {
        // GNOME 50's explicit screenshot-only mode also serves the portal.
        // It is deliberately still available during an active share.
        Main.screenshotUI.open(2).catch(logError);
    }

    ClickScreenshotClose(native) {
        if (native) {
            Main.screenshotUI._closeButton.emit('clicked', 1);
        } else {
            const selector = Main.layoutManager.uiGroup.get_children()
                .find(child => child.name === 'stealth-hud-region-selector');
            const panel = selector.get_children().find(child => child.name === 'stealth-hud-screenshot-panel');
            const actions = panel.get_last_child();
            actions.get_children().find(child => child.name === 'stealth-hud-cancel-capture').emit('clicked', 1);
        }
    }

    ClearImageClipboard() {
        St.Clipboard.get_default().set_text(St.ClipboardType.CLIPBOARD, 'text');
    }

    ReadClipboardAsync(_args, invocation) {
        St.Clipboard.get_default().get_content(St.ClipboardType.CLIPBOARD, 'image/png',
            (_clipboard, bytes) => invocation.return_value(new GLib.Variant('(u)', [bytes?.get_size() ?? 0])));
    }

    InstallFixture() {
        const group = Main.layoutManager.uiGroup;
        const hud = group.get_children().find(actor => actor.name === 'stealth-hud-teleprompter');
        this._fixture = [[100, 180, 245, 220], [400, 80, 240, 25]].map(([x, y, width, height]) => {
            const tile = new St.Widget({x, y, width, height, style: 'background-color: #152a3f;'});
            group.insert_child_below(tile, hud);
            return tile;
        });
    }

    Redraw() {
        if (!this._redraw) {
            this._redraw = new St.Widget({x: 980, y: 700, width: 8, height: 8});
            Main.layoutManager.uiGroup.add_child(this._redraw);
        }
        this._redrawSequence = (this._redrawSequence ?? 0) + 1;
        const color = (this._redrawSequence * 2654435761) & 0xffffff;
        this._redraw.set_style(`background-color: #${color.toString(16).padStart(6, '0')};`);
        return JSON.stringify(color);
    }

    ReadQuickUI() {
        const actors = {};
        const bounds = actor => {
            const [x, y] = actor.get_transformed_position();
            const [width, height] = actor.get_transformed_size();
            return {x: x + width / 2, y: y + height / 2, mapped: actor.mapped,
                excluded: actor.get_exclude_from_screencast()};
        };
        const visit = actor => {
            if (actor.name?.startsWith('stealth-hud-'))
                actors[actor.name] = bounds(actor);
            for (const child of actor.get_children())
                visit(child);
        };
        visit(Main.layoutManager.uiGroup);
        if (Main.screenshotUI.visible && Main.screenshotUI.opacity === 255) {
            actors['native-screenshot-capture'] = bounds(Main.screenshotUI._captureButton);
            actors['native-screenshot-close'] = bounds(Main.screenshotUI._closeButton);
        }
        const dock = Main.layoutManager.uiGroup.get_children().find(actor => actor.name === 'dashtodockContainer');
        const dash = dock?.dash;
        const icons = dash?._box.get_children().map(actor => actor.child?._delegate)
            .filter(icon => icon?.app).map(icon => [icon.app.get_id(), icon.running,
                icon.getInterestingWindows().map(window => window.get_stable_sequence())]);
        return JSON.stringify({actors, icons, dock_mapped: dock?.mapped ?? false,
            dock_state: Main.extensionManager.lookup('dash-to-dock@micxgx.gmail.com')?.state,
            desktop_starting_up: Main.layoutManager._startingUp,
            desktop_action_mode: Main.actionMode,
            freeze_key_allowed: Main.wm._allowedKeybindings['toggle-broadcast-cursor-freeze'],
            f8_action: global.display.get_keybinding_action(74, 0),
            focus: global.display.focus_window?.get_stable_sequence()});
    }

    PressShortcut(name) {
        const key = Clutter[`KEY_${name.length === 1 ? name.toUpperCase() : name}`];
        const pressed = ['Escape', 'Print', 'F8', 'F9'].includes(name) ? [key] : [Clutter.KEY_Super_L, Clutter.KEY_Shift_L, key];
        for (const key of pressed)
            this._keyboard.notify_keyval(GLib.get_monotonic_time(), key, Clutter.KeyState.PRESSED);
        for (const key of pressed.reverse())
            this._keyboard.notify_keyval(GLib.get_monotonic_time(), key, Clutter.KeyState.RELEASED);
    }

    disable() {
        this._service.unexport();
        Gio.bus_unown_name(this._owner);
        global.window_manager.disconnect(this._mapId);
        global.display.disconnect(this._createdId);
        for (const actor of this._actors.keys())
            actor.disconnectObject(this);
        this._actors.clear();
        this._first.clear();
        this._created.clear();
        this._map.clear();
        this._keyboard = this._pointer = null;
        this._fixture?.forEach(actor => actor.destroy());
        this._cursorFixtures?.forEach(actor => actor.destroy());
        this._redraw?.destroy();
        this._redraw = null;
    }
}
