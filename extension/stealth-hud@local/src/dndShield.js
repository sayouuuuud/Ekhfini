import Gio from 'gi://Gio';

const KEY = 'show-banners';

export class DndShield {
    constructor(settings = new Gio.Settings({schema_id: 'org.gnome.desktop.notifications'})) {
        this._settings = settings;
        this._engaged = false;
        this._wrote = false;
        this._userValue = null;
    }

    get engaged() {
        return this._engaged && !this._settings.get_boolean(KEY);
    }

    setEnabled(enabled) {
        if (enabled) {
            if (this._engaged)
                return;
            this._engaged = true;
            if (this._settings.get_boolean(KEY)) {
                this._userValue = this._settings.get_user_value(KEY);
                this._wrote = this._settings.set_boolean(KEY, false);
            }
            return;
        }

        // A user who re-enabled banners during the share keeps that preference.
        if (this._wrote && !this._settings.get_boolean(KEY)) {
            if (this._userValue === null)
                this._settings.reset(KEY);
            else
                this._settings.set_value(KEY, this._userValue);
        }
        this._engaged = false;
        this._wrote = false;
        this._userValue = null;
    }

    destroy() {
        this.setEnabled(false);
    }
}
