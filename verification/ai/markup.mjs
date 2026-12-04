import Pango from 'gi://Pango';
import PangoCairo from 'gi://PangoCairo';

import {answerLineMarkup, openingLength, splitQuestionCue, wrapMarkup} from '../../extension/stealth-hud@local/src/answerMarkup.js';
import {normalizeLayout} from '../../extension/stealth-hud@local/src/phase3Config.js';
import {wrapText} from '../../extension/stealth-hud@local/src/viewportBudget.js';

function check(condition, label) {
    if (!condition)
        throw new Error(label);
    print(`PASS ${label}`);
}

const first = 'أعمل مع API عند 1.5 ms و O(n)؟';
const text = first + ' ثم Wayland و PipeWire و CamelCase و SQL بنسبة 50% <a&b>.';
const opening = openingLength(text);
check(opening === first.length, 'Arabic sentence boundary skips decimal points');
const markup = answerLineMarkup(text, opening, 0, true);
const [valid, , plain] = Pango.parse_markup(markup, -1, '\0');
check(valid && plain === text && markup.includes('&lt;a&amp;b&gt;'), 'Pango markup escapes answer input losslessly');
check(markup.includes('#bae6fd') && markup.includes('weight="semibold"') &&
    ['API', '1.5 ms', 'O(n)', 'Wayland', 'PipeWire', 'CamelCase', 'SQL', '50%'].every(
        word => markup.includes(`#fcd34d"${first.includes(word) ? ' weight="semibold"' : ''}>${word}</span>`)),
'Opening and terms render with their respective colors');
const partial = answerLineMarkup('API <text> and SQL', 18, 2, true);
check(partial.includes('foreground="#7c8899">API &lt;text&gt; </span>') &&
    partial.includes('#fcd34d" weight="semibold">SQL'), 'Read text stays dim while unread terms stay highlighted');
check(!answerLineMarkup('API <text>', 10, Infinity, true).includes('#fcd34d') &&
    answerLineMarkup('API', 3, 0, false) === null, 'Past lines stay entirely dim and highlights can be disabled');
const context = PangoCairo.FontMap.get_default().create_context();
const font = Pango.FontDescription.from_string('Cantarell 15');
const lines = wrapText(context, font, 100, text, wrapMarkup(text, opening));
check(lines.length > 2 && lines.join('').replaceAll(' ', '') === text.replaceAll(' ', ''),
    'Wrapped semibold text preserves Arabic, terms, and punctuation');
check(normalizeLayout({}).highlight_keywords && !normalizeLayout({highlight_keywords: false}).highlight_keywords,
    'Highlighting defaults on and can be disabled');
let rejected = false;
try {
    normalizeLayout({highlight_keywords: 'true'});
} catch {
    rejected = true;
}
check(rejected, 'Layout rejects non-boolean highlighting settings');

const {cue, answer} = splitQuestionCue('Q: إزاي أراجع <المحتوى>؟\nI check the first lesson.');
const cueMarkup = answerLineMarkup(cue, 0, Infinity, true, true);
const [cueValid, , plainCue] = Pango.parse_markup(cueMarkup, -1, '\0');
check(cueValid && plainCue === cue && cueMarkup.includes('#a7f3d0') &&
    cueMarkup.includes('style="italic"') && !cueMarkup.includes('#7c8899'),
'The Q: cue is escaped and stays mint even after the answer advances');
check(answerLineMarkup(answer, openingLength(answer), 2, true).includes('#7c8899') &&
    splitQuestionCue('I check it.\nQ: later').cue === '' && splitQuestionCue('q: lower case').cue === '',
'Only an uppercase first-line cue bypasses the answer read-progress dimming');
const wrappedCue = wrapText(context, font, 60, cue, cueMarkup);
check(wrappedCue.length > 1 && wrappedCue.join('').replaceAll(' ', '') === cue.replaceAll(' ', ''),
    'Wrapped Arabic cue preserves every word');
