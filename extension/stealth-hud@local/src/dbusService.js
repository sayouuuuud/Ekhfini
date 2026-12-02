import Gio from 'gi://Gio';
import GLib from 'gi://GLib';

export const BUS_NAME = 'org.stealthhud.Daemon';
export const OBJECT_PATH = '/org/stealthhud/Daemon';

export class DbusService {
    constructor(directory, controller, connection = Gio.DBus.session) {
        const file = Gio.File.new_for_path(GLib.build_filenamev([
            directory, 'src', 'org.stealthhud.Daemon.xml',
        ]));
        const [, data] = file.load_contents(null);
        const xml = new TextDecoder().decode(data);

        this._object = Gio.DBusExportedObject.wrapJSObject(xml, {
            ListWindows: () => JSON.stringify(controller.listWindows()),
            SetWindowExcluded: (id, excluded) => controller.setWindowExcluded(id, excluded),
            SetWindowPinned: (id, pinned) => controller.setWindowPinned(id, pinned),
            ToggleFocusedWindow: () => controller.toggleFocusedWindow(),
            SetProfile: profile => controller.setProfile(profile),
            ActivatePanic: () => controller.activatePanic(),
            ReloadConfig: () => controller.reloadConfig(),
            GetStatus: () => JSON.stringify(controller.getStatus()),
            SetTeleprompterVisible: visible => controller.setTeleprompterVisible(visible),
            SetTeleprompterLayout: layout => controller.setTeleprompterLayout(layout),
            SetTeleprompterContent: (...args) => controller.setTeleprompterContent(...args),
            AppendStreamChunk: (...args) => controller.appendStreamChunk(...args),
            NavigateTeleprompter: action => controller.navigateTeleprompter(action),
            SetTeleprompterProgress: (line, words) => controller.setTeleprompterProgress(line, words),
            GetViewportBudget: () => JSON.stringify(controller.getViewportBudget()),
            WakeSession: () => controller.wakeSession(),
            QuitApp: () => controller.quitApp(),
            async CaptureForAiAsync(_args, invocation) {
                const path = await controller.captureForAi();
                invocation.return_value(new GLib.Variant('(s)', [path]));
            },
            async CaptureSilentAsync(args, invocation) {
                const path = await controller.captureSilent(...args);
                invocation.return_value(new GLib.Variant('(s)', [path]));
            },
        });
        this._exported = false;
        this._owner = Gio.bus_own_name_on_connection(connection, BUS_NAME, Gio.BusNameOwnerFlags.NONE,
            () => {
                if (!this._owner || this._exported)
                    return;
                this._object.export(connection, OBJECT_PATH);
                this._exported = true;
            },
            () => this._unexport());
    }

    windowsChanged() {
        if (this._exported)
            this._object.emit_signal('WindowsChanged', null);
    }

    aiActionRequested(action) {
        if (this._exported)
            this._object.emit_signal('AiActionRequested', new GLib.Variant('(s)', [action]));
    }

    shareChanged(active) {
        if (this._exported)
            this._object.emit_signal('ScreenShareStateChanged', new GLib.Variant('(b)', [active]));
    }

    viewportChanged(budget) {
        if (this._exported)
            this._object.emit_signal('ViewportBudgetChanged', new GLib.Variant('(s)', [JSON.stringify(budget)]));
    }

    screenshotCaptured(path) {
        if (this._exported)
            this._object.emit_signal('ScreenshotCaptured', new GLib.Variant('(s)', [path]));
    }

    _unexport() {
        if (this._exported) {
            this._object.unexport();
            this._exported = false;
        }
    }

    destroy() {
        this._unexport();
        Gio.bus_unown_name(this._owner);
        this._owner = 0;
    }
}
