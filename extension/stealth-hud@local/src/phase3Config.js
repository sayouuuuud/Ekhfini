import GLib from 'gi://GLib';

export const MAX_TEXT = 32768;
export const DEFAULT_LAYOUT = {
    visible: false, show_on_login: false, width_px: 680, width_percent: null, height_px: 120,
    alignment: 'center', position_mode: 'top', x_px: null, y_px: null,
    padding_px: {top: 8, bottom: 10, left: 16, right: 16},
    font_size_px: 15, line_height: 1.2, opacity: 0.88, click_through: true,
    active_note_index: 0, notes_dir: null, highlight_keywords: true,
};
export const DEFAULT_CAPTURE = {
    save_dir: '~/Pictures/StealthCaptures',
    save_to_disk: true,
    copy_to_clipboard: true,
    exclude_stealth_actors: true,
};

function object(value, name) {
    if (!value || typeof value !== 'object' || Array.isArray(value))
        throw new Error(`${name} must be an object`);
    return value;
}

const between = (value, min, max) => Number.isFinite(value) && value >= min && value <= max;
const integer = (value, min, max) => Number.isInteger(value) && between(value, min, max);
const path = value => typeof value === 'string' && value.length > 0 &&
    value.length <= 4096 && !value.includes('\0') &&
    (GLib.path_is_absolute(value) || value.startsWith('~/'));

export function normalizeLayout(value, base = DEFAULT_LAYOUT) {
    const result = {...base, ...object(value, 'teleprompter')};
    result.padding_px = {...base.padding_px, ...object(result.padding_px, 'padding_px')};
    if (Object.hasOwn(value, 'width_px') && !Object.hasOwn(value, 'width_percent'))
        result.width_percent = null;
    if (!integer(result.width_px, 1, 8192) ||
        (result.width_percent !== null && !between(result.width_percent, 1, 100)) ||
        !integer(result.height_px, 1, 8192) ||
        !['center', 'full', 'left', 'right'].includes(result.alignment) ||
        !['top', 'custom'].includes(result.position_mode) ||
        (result.x_px !== null && !integer(result.x_px, 0, 8192)) ||
        (result.y_px !== null && !integer(result.y_px, 0, 8192)) ||
        !Object.values(result.padding_px).every(n => integer(n, 0, 256)) ||
        !integer(result.font_size_px, 6, 128) || !between(result.line_height, 1, 4) ||
        !between(result.opacity, 0, 1) || typeof result.visible !== 'boolean' ||
        typeof result.show_on_login !== 'boolean' || typeof result.highlight_keywords !== 'boolean' ||
        typeof result.click_through !== 'boolean' || !integer(result.active_note_index, 0, 100000) ||
        (result.notes_dir !== null && !path(result.notes_dir)))
        throw new Error('Invalid teleprompter layout');
    return result;
}

export function normalizeCapture(value) {
    const result = {...DEFAULT_CAPTURE, ...object(value, 'screenshot')};
    if (!path(result.save_dir) || typeof result.save_to_disk !== 'boolean' ||
        typeof result.copy_to_clipboard !== 'boolean' ||
        typeof result.exclude_stealth_actors !== 'boolean')
        throw new Error('Invalid screenshot settings');
    return result;
}

export function expandPath(value) {
    return value.startsWith('~/')
        ? GLib.build_filenamev([GLib.get_home_dir(), value.slice(2)]) : value;
}
