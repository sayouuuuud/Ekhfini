import GLib from 'gi://GLib';

const DIM_HEX = '#7c8899';
const BRIGHT_HEX = '#f5f7fa';
const CUE_HEX = '#a7f3d0';
const OPENING_HEX = '#bae6fd';
const TERM_HEX = '#fcd34d';
const TERM = /\bO\((?:[^()\n]|\([^()\n]+\))+\)|(?<![\p{L}\p{N}_])\p{Nd}+(?:[.٫]\p{Nd}+)?(?:[ \t]?(?:ms|kHz|GB|MB)\b|[%٪])?|\b(?:ms|kHz|GB|MB|Wayland|PipeWire|[A-Z]{2,}[0-9]*|[A-Za-z][a-z]+[A-Z][A-Za-z0-9]*)\b/gu;
const escape = text => GLib.markup_escape_text(text, -1);

export function openingLength(text) {
    const end = /[.!?؟…]+["'”’)]*(?=\s|$)/u.exec(text);
    return end ? end.index + end[0].length : text.length;
}

export function wrapMarkup(text, opening) {
    return `<span weight="semibold">${escape(text.slice(0, opening))}</span>${escape(text.slice(opening))}`;
}

export function splitQuestionCue(text) {
    if (!text.startsWith('Q: '))
        return {cue: '', answer: text};
    const end = text.indexOf('\n');
    return end === -1 ? {cue: text, answer: ''} :
        {cue: text.slice(0, end), answer: text.slice(end + 1)};
}

export function answerLineMarkup(line, opening, readWords, highlights, questionCue = false) {
    if (questionCue)
        return `<span foreground="${CUE_HEX}" style="italic">${escape(line)}</span>`;
    const words = readWords ? [...line.matchAll(/\S+\s*/g)] : [];
    const lastRead = words[Math.min(readWords, words.length) - 1];
    let offset = lastRead ? lastRead.index + lastRead[0].length : 0;
    if (!highlights && offset === 0)
        return null;

    let markup = offset ? `<span foreground="${DIM_HEX}">${escape(line.slice(0, offset))}</span>` : '';
    if (!highlights)
        return markup + `<span foreground="${BRIGHT_HEX}">${escape(line.slice(offset))}</span>`;

    // Split spans at the sentence boundary while recognizing terms in the original line.
    const append = (end, term = false) => {
        while (offset < end) {
            const first = offset < opening;
            const stop = first ? Math.min(end, opening) : end;
            const text = escape(line.slice(offset, stop));
            const color = term ? TERM_HEX : first ? OPENING_HEX : BRIGHT_HEX;
            markup += `<span foreground="${color}"${first ? ' weight="semibold"' : ''}>${text}</span>`;
            offset = stop;
        }
    };
    for (const match of line.matchAll(TERM)) {
        if (offset > match.index)
            continue;
        append(match.index);
        append(match.index + match[0].length, true);
    }
    append(line.length);
    return markup;
}
