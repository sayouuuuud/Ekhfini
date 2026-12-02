import Clutter from 'gi://Clutter?version=18';
import Meta from 'gi://Meta?version=18';

function checkMethods(type, names) {
    for (const name of names) {
        if (typeof type.prototype[name] !== 'function')
            throw new Error(`GJS could not load ${type.name}.${name}`);
    }
}

const exclusion = ['get_exclude_from_screencast', 'set_exclude_from_screencast'];
checkMethods(Meta.Window, exclusion);
checkMethods(Clutter.Actor, exclusion);
checkMethods(Meta.Display, [
    'get_screencast_cursor_mode',
    'set_screencast_cursor_mode',
    'get_force_freeze_screencast_cursor',
    'set_force_freeze_screencast_cursor',
]);

const modes = Meta.ScreencastCursorMode;
if (modes.NORMAL !== 0 || modes.FREEZE !== 1 || modes.HIDE !== 2)
    throw new Error('GJS did not load the expected screencast cursor enum');

print('GJS loaded Meta and Clutter from the extracted runtime RPM. All methods and modes are visible.');
