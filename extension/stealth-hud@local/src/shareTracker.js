export class ShareTracker {
    constructor(controller, sharingIndicator, onChanged) {
        this._controller = controller;
        this._indicator = sharingIndicator;
        this._changed = onChanged;
        this._handles = new Map();
        this._active = false;
        this._signal = 0;
        this._indicatorSignal = 0;
    }

    get active() {
        return this._active;
    }

    start() {
        if (this._controller) {
            this._signal = this._controller.connect('new-handle', (_controller, handle) => {
                if (!handle.is_recording && !handle.isRecording)
                    this._add(handle);
            });
        }

        // GNOME 50's sharing indicator retains handles from before enable().
        // Its visible flag alone can linger for five seconds after the last stop.
        if (this._indicator?._handles instanceof Set) {
            for (const handle of this._indicator._handles)
                this._add(handle);
        } else if (this._indicator) {
            this._indicatorSignal = this._indicator.connect('notify::visible', () => this._sync());
        }
        this._sync();
    }

    _add(handle) {
        if (this._handles.has(handle))
            return;
        this._handles.set(handle, handle.connect('stopped', () => {
            handle.disconnect(this._handles.get(handle));
            this._handles.delete(handle);
            this._sync();
        }));
        this._sync();
    }

    _sync() {
        const active = this._handles.size > 0 || (!!this._indicatorSignal && this._indicator.visible);
        if (this._active !== active) {
            this._active = active;
            this._changed(active);
        }
    }

    destroy() {
        if (this._signal)
            this._controller.disconnect(this._signal);
        if (this._indicatorSignal)
            this._indicator.disconnect(this._indicatorSignal);
        for (const [handle, signal] of this._handles)
            handle.disconnect(signal);
        this._handles.clear();
        this._active = false;
    }
}
