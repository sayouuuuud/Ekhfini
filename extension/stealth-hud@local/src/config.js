import Gio from 'gi://Gio';
import GLib from 'gi://GLib';

import {DEFAULT_CAPTURE, normalizeCapture, normalizeLayout} from './phase3Config.js';

export const SELF_APP_ID = 'io.local.StealthHUD';
const DEFAULT_PROFILES = {
    Interview: {rules: [{id: 'self', type: 'app_id', pattern: SELF_APP_ID, locked: true}]},
    Work: {rules: []},
    Off: {rules: []},
};

export function defaults() {
    return {
        version: 1,
        active_profile: 'Interview',
        auto_arm_on_screencast: true,
        dnd_shield_enabled: true,
        cursor_stealth_mode: 'freeze',
        hide_from_overview_and_alttab: true,
        show_topbar_indicator: true,
        show_floating_controls: true,
        start_in_standby: false,
        cloak_topbar_indicator: true,
        local_border: {enabled: true, color: '#2ec27e', width_px: 2},
        teleprompter: normalizeLayout({}),
        screenshot: {...DEFAULT_CAPTURE},
        notes: [],
        profiles: structuredDefaults(),
    };
}

function structuredDefaults() {
    return JSON.parse(JSON.stringify(DEFAULT_PROFILES));
}

function record(value, label) {
    if (value === null || typeof value !== 'object' || Array.isArray(value))
        throw new Error(`${label} must be an object`);
    return value;
}

function validateRule(rule, profile) {
    record(rule, `rule in ${profile}`);
    const {id, type, pattern, match, ignore_case: ignoreCase} = rule;
    if (typeof id !== 'string' || !id || typeof pattern !== 'string' ||
        !pattern || pattern.length > 512 ||
        !['app_id', 'title', 'title_substring', 'title_regex'].includes(type) ||
        (match !== undefined && !['substring', 'regex'].includes(match)) ||
        (ignoreCase !== undefined && typeof ignoreCase !== 'boolean'))
        throw new Error(`Invalid rule in profile ${profile}`);

    const regex = type === 'title_regex' || (type === 'title' && match === 'regex');
    if (regex)
        GLib.Regex.new(pattern, ignoreCase ? GLib.RegexCompileFlags.CASELESS : 0, 0);
}

export function normalize(input) {
    const base = defaults();
    const data = {...base, ...record(input, 'config')};
    if (data.version !== 1)
        throw new Error(`Unsupported config version ${data.version}`);

    for (const key of Object.keys(base)) {
        if (typeof base[key] === 'boolean' && typeof data[key] !== 'boolean')
            throw new Error(`${key} must be boolean`);
    }

    data.local_border = {...base.local_border, ...record(data.local_border, 'local_border')};
    const {enabled, color, width_px: width} = data.local_border;
    if (typeof enabled !== 'boolean' || typeof color !== 'string' ||
        !/^#[\da-fA-F]{6}$/.test(color) || !Number.isInteger(width) || width < 1 || width > 12)
        throw new Error('Invalid local_border settings');

    if (!['normal', 'freeze', 'hide'].includes(data.cursor_stealth_mode))
        throw new Error('Invalid cursor_stealth_mode');

    data.teleprompter = normalizeLayout(data.teleprompter);
    data.screenshot = normalizeCapture(data.screenshot);
    if (!Array.isArray(data.notes))
        throw new Error('notes must be an array');

    data.profiles = {...base.profiles, ...record(data.profiles, 'profiles')};
    for (const [name, profile] of Object.entries(data.profiles)) {
        record(profile, `profile ${name}`);
        if (!name || name.length > 64 || !Array.isArray(profile.rules))
            throw new Error(`Invalid profile ${name}`);
        for (const rule of profile.rules)
            validateRule(rule, name);
    }

    if (typeof data.active_profile !== 'string' || !Object.hasOwn(data.profiles, data.active_profile))
        throw new Error('active_profile does not name a configured profile');
    return data;
}

export function compileRules(config) {
    const profile = config.active_profile;
    if (profile === 'Off')
        return [];

    return config.profiles[profile].rules.map(({type, pattern, id, match, ignore_case: ignoreCase}) => {
        if (type === 'app_id')
            return {id, matches: identity => identity.ids.has(pattern)};

        if (type === 'title_regex' || (type === 'title' && match === 'regex')) {
            const regex = GLib.Regex.new(pattern, ignoreCase ? GLib.RegexCompileFlags.CASELESS : 0, 0);
            return {id, matches: identity => regex.match(identity.title, 0)[0]};
        }

        const needle = ignoreCase ? pattern.toLowerCase() : pattern;
        return {
            id,
            matches: identity => (ignoreCase ? identity.title.toLowerCase() : identity.title).includes(needle),
        };
    });
}

export class ConfigStore {
    constructor(directory = GLib.build_filenamev([GLib.get_user_config_dir(), 'stealth-hud'])) {
        this.directory = directory;
        this.file = Gio.File.new_for_path(GLib.build_filenamev([directory, 'config.json']));
        this.current = defaults();
        this.error = null;
        this._etag = null;
    }

    reload() {
        try {
            const [, bytes, etag] = this.file.load_contents(null);
            const next = normalize(JSON.parse(new TextDecoder('utf-8', {fatal: true}).decode(bytes)));
            this.current = next;
            this._etag = etag;
            this.error = null;
            return true;
        } catch (error) {
            if (error.matches?.(Gio.IOErrorEnum, Gio.IOErrorEnum.NOT_FOUND)) {
                this.current = defaults();
                this.error = null;
                this._etag = null;
                return true;
            }
            this.error = error.message;
            return false;
        }
    }

    select(profile) {
        // Read the latest on-disk revision so profile switches preserve edits by other clients.
        if (!this.reload() || !Object.hasOwn(this.current.profiles, profile))
            return false;
        const next = {...this.current, active_profile: profile};
        try {
            if (GLib.mkdir_with_parents(this.directory, 0o700) !== 0)
                throw new Error('Unable to create the configuration directory');
            const [, etag] = this.file.replace_contents(
                new TextEncoder().encode(JSON.stringify(next, null, 2) + '\n'),
                this._etag, false, Gio.FileCreateFlags.PRIVATE, null);
            this.current = next;
            this._etag = etag;
            this.error = null;
            return true;
        } catch (error) {
            this.error = error.message;
            return false;
        }
    }
}
