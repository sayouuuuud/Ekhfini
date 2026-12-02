export class CursorFreeze {
    constructor(display) {
        this._display = display;
        this._owners = new Set();
    }

    acquire() {
        const token = {};
        if (this._owners.size === 0) {
            this._previous = this._display.get_force_freeze_screencast_cursor();
            this._display.set_force_freeze_screencast_cursor(true);
        }
        this._owners.add(token);
        return () => {
            if (this._owners.delete(token) && this._owners.size === 0)
                this._display.set_force_freeze_screencast_cursor(this._previous);
        };
    }
}
