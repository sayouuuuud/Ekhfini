import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import {ConfigStore, compileRules, normalize} from '../../extension/stealth-hud@local/src/config.js';
import {DndShield} from '../../extension/stealth-hud@local/src/dndShield.js';

function verify(value, label) {
    if (!value)
        throw new Error(label);
    print('PASS ' + label);
}

const directory = ARGV[0];
const store = new ConfigStore(directory);
verify(store.reload() && store.current.active_profile === 'Interview', 'missing config falls back to defaults');

const config = normalize({profiles: {
    Interview: {rules: [
        {id: 'id', type: 'app_id', pattern: 'io.test.Exact'},
        {id: 'substring', type: 'title', pattern: 'speaker NOTES', ignore_case: true},
        {id: 'regexp', type: 'title', match: 'regex', pattern: '^Secret [0-9]+$'},
    ]},
}});
const rules = compileRules(config);
const matches = (rule, title, ...ids) => rules[rule].matches({title, ids: new Set(ids)});
verify(matches(0, 'Public', 'io.test.Exact') && !matches(0, 'Public', 'io.test.Exact.Other'), 'exact app ID');
verify(matches(1, 'My speaker notes') && !matches(1, 'other notes'), 'case-insensitive title substring');
verify(matches(2, 'Secret 88') && !matches(2, 'Secret label'), 'title regular expression');
verify(compileRules({...config, active_profile: 'Off'}).length === 0, 'Off profile disables user rules');

const file = GLib.build_filenamev([directory, 'config.json']);
GLib.mkdir_with_parents(directory, 0o700);
GLib.file_set_contents(file, JSON.stringify({...config, notes: [{title: 'Keep me'}]}));
verify(store.select('Work') && store.current.notes[0].title === 'Keep me', 'profile saves preserve later-phase fields');
GLib.file_set_contents(file, '{broken');
verify(!store.reload() && !store.select('Off') && store.current.active_profile === 'Work', 'bad JSON retains previous state');

const settings = new Gio.Settings({schema_id: 'org.gnome.desktop.notifications'});
const dnd = new DndShield(settings);
settings.set_boolean('show-banners', true);
dnd.setEnabled(true);
verify(dnd.engaged && !settings.get_boolean('show-banners'), 'DND hides banners');
dnd.destroy();
verify(settings.get_boolean('show-banners'), 'DND restores banners');
settings.set_boolean('show-banners', false);
dnd.setEnabled(true);
dnd.destroy();
verify(!settings.get_boolean('show-banners'), 'DND preserves an already disabled setting');
