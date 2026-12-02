import Pango from 'gi://Pango';
import PangoCairo from 'gi://PangoCairo';

import {normalizeLayout} from '../../extension/stealth-hud@local/src/phase3Config.js';
import {textDimensions, wrapText} from '../../extension/stealth-hud@local/src/viewportBudget.js';
import {CursorFreeze} from '../../extension/stealth-hud@local/src/cursorFreeze.js';

const check = (condition, label) => {
    if (!condition)
        throw new Error(label);
    print('PASS ' + label);
};
const context = PangoCairo.FontMap.get_default().create_context();
const monitor = {width: 1024, height: 768};
const get = opts => textDimensions(normalizeLayout(opts), monitor, context);
const defaults = get({});
const wide = get({width_percent: 80});
check(wide.width === 819 && wide.budget.max_chars_per_line > defaults.budget.max_chars_per_line,
    'percentage width and Pango character capacity');
check(get({alignment: 'full', height_px: 900}).height === 768 &&
    get({alignment: 'full', width_percent: 5}).width === 1024, 'geometry is bounded by the monitor');
const font = get({font_size_px: 32, line_height: 1.5});
check(font.lineHeight > defaults.lineHeight && font.budget.max_visible_lines < defaults.budget.max_visible_lines &&
    font.budget.max_chars_per_line < defaults.budget.max_chars_per_line, 'font and line height update capacity');
const padded = get({width_px: 120, padding_px: {left: 80, right: 80}});
check(padded.textWidth === 0 && padded.budget.recommended_total_chars === 0 && padded.budget.max_visible_lines === 0, 'empty viewport has zero capacity');
const unicode = 'العربية 🎬 notes';
const lines = wrapText(context, defaults.font, 46, unicode);
check(lines.length > 1 && lines.join('').replaceAll(' ', '') === unicode.replaceAll(' ', ''),
    'Pango UTF-8 line offsets preserve Arabic and emoji');
let frozen = false;
const freeze = new CursorFreeze({
    get_force_freeze_screencast_cursor: () => frozen,
    set_force_freeze_screencast_cursor: value => frozen = value,
});
const a = freeze.acquire();
const b = freeze.acquire();
a();
check(frozen, 'cursor freeze stays active with a second owner');
b();
check(!frozen, 'cursor freeze restores the previous state after the final release');

const tight = get({height_px: defaults.lineHeight * 2, padding_px: {top: 0, bottom: 0}});
check(tight.budget.max_visible_lines === 1, 'the resize handle cannot cover a counted line');
