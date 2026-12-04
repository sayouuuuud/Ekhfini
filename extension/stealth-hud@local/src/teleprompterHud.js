import Clutter from 'gi://Clutter';
import Cogl from 'gi://Cogl';
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import St from 'gi://St';

import * as Main from 'resource:///org/gnome/shell/ui/main.js';

import {answerLineMarkup, openingLength, splitQuestionCue, wrapMarkup} from './answerMarkup.js';
import {expandPath, MAX_TEXT, normalizeLayout} from './phase3Config.js';
import {FONT_FAMILY, textDimensions, wrapText} from './viewportBudget.js';

const BUDGET_DEBOUNCE_MS = 60;
const MOVE_HANDLE_HEIGHT = 18;
const RESIZE_HANDLE_HEIGHT = 12;
const POSITION_KEYS = ['position_mode', 'x_px', 'y_px'];
const INK = new Cogl.Color({red: 245, green: 247, blue: 250, alpha: 255});
const clamp = (n, min, max) => Math.max(min, Math.min(n, max));

function readCards(directory) {
    const cards = [];
    try {
        const root = Gio.File.new_for_path(directory);
        const list = root.enumerate_children('standard::name,standard::type,standard::size',
            Gio.FileQueryInfoFlags.NOFOLLOW_SYMLINKS, null);
        const names = [];
        try {
            for (let info; (info = list.next_file(null)) && names.length < 256;) {
                const name = info.get_name();
                if (info.get_file_type() === Gio.FileType.REGULAR &&
                    info.get_size() <= 65536 && /\.(txt|md)$/i.test(name))
                    names.push(name);
            }
        } finally {
            list.close(null);
        }
        for (const name of names.sort()) {
            try {
                const [, bytes] = root.get_child(name).load_contents(null);
                const body = new TextDecoder('utf-8', {fatal: true}).decode(bytes);
                cards.push({title: name.replace(/\.(txt|md)$/i, ''), body});
            } catch {
                // An unreadable card does not prevent other cards from loading.
            }
        }
    } catch (error) {
        if (!error.matches?.(Gio.IOErrorEnum, Gio.IOErrorEnum.NOT_FOUND))
            console.warn(`Stealth HUD notes: ${error.message}`);
    }
    return cards;
}

export class TeleprompterHud {
    constructor(freeze, changed) {
        this._freeze = freeze;
        this._changed = changed;
        this._layout = normalizeLayout({});
        this._visible = false;
        this._index = 0;
        this._line = 0;
        this._readProgress = null;
        this._cards = [];
        this._mode = 'notes';
        this._actor = new St.Widget({
            name: 'stealth-hud-teleprompter', visible: false, can_focus: false,
            clip_to_allocation: true, accessible_name: 'Stealth HUD teleprompter',
        });
        this._text = new Clutter.Actor({clip_to_allocation: true});
        this._handle = new St.Widget({
            name: 'stealth-hud-resize-handle', reactive: true, can_focus: false, track_hover: true,
            accessible_name: 'Resize teleprompter',
        });
        this._moveHandle = new St.Widget({
            name: 'stealth-hud-move-handle', reactive: true, can_focus: false, track_hover: true,
            accessible_name: 'Move teleprompter',
        });
        this._resizePill = new St.Widget({name: 'stealth-hud-resize-pill', reactive: false});
        this._movePill = new St.Widget({name: 'stealth-hud-move-pill', reactive: false});
        this._handle.add_child(this._resizePill);
        this._moveHandle.add_child(this._movePill);
        this._handle.connect('notify::hover', () => this._styleHandles());
        this._moveHandle.connect('notify::hover', () => this._styleHandles());
        this._styleHandles();
        this._actor.add_child(this._text);
        this._actor.add_child(this._handle);
        this._actor.add_child(this._moveHandle);
        Main.layoutManager.uiGroup.add_child(this._actor);

        this._handle.connect('button-press-event', (_actor, event) => this._beginResize(event));
        this._handle.connect('motion-event', (_actor, event) => this._moveResize(event));
        this._handle.connect('button-release-event', (_actor, event) => {
            if (event.get_button() !== 1 || !this._drag)
                return Clutter.EVENT_PROPAGATE;
            this.cancelResize();
            return Clutter.EVENT_STOP;
        });
        this._moveHandle.connect('button-press-event', (_actor, event) => this._beginMove(event));
        this._moveHandle.connect('motion-event', (_actor, event) => this._moveDrag(event));
        this._moveHandle.connect('button-release-event', (_actor, event) => {
            if (event.get_button() !== 1 || !this._move)
                return Clutter.EVENT_PROPAGATE;
            this.cancelMove();
            return Clutter.EVENT_STOP;
        });
        this._actor.connect('scroll-event', (_actor, event) => {
            if (this._layout.click_through)
                return Clutter.EVENT_PROPAGATE;
            const direction = event.get_scroll_direction();
            const dy = direction === Clutter.ScrollDirection.SMOOTH ? event.get_scroll_delta()[1] :
                direction === Clutter.ScrollDirection.UP ? -1 :
                    direction === Clutter.ScrollDirection.DOWN ? 1 : 0;
            if (dy === 0)
                return Clutter.EVENT_PROPAGATE;
            this.navigate(dy < 0 ? 'scroll_up' : 'scroll_down');
            return Clutter.EVENT_STOP;
        });
        this._monitorId = Main.layoutManager.connect('monitors-changed', () => {
            this.cancelResize();
            this.cancelMove();
            this._render();
        });
        this._sessionId = Main.sessionMode.connect('updated', () => this._render());
    }

    setConfig(layout, cards, directory, {initial = false} = {}) {
        this._configuredCards = cards;
        this._directory = directory;
        const previous = this._configuredLayout;
        this._configuredLayout = layout;
        // Reloading notes or appearance must not discard an unsaved drag.
        const position = previous && POSITION_KEYS.every(key => previous[key] === layout[key])
            ? Object.fromEntries(POSITION_KEYS.map(key => [key, this._layout[key]])) : {};
        this._layout = {...layout, ...position};
        if (initial)
            this._visible = Boolean(layout.show_on_login);
        this._loadCards();
        this._selectConfiguredIndex();
        if (this._mode === 'notes')
            this._returnToNotes();
        this._render();
    }

    _loadCards() {
        const layout = this._layout;
        const dir = layout.notes_dir ? expandPath(layout.notes_dir) :
            GLib.build_filenamev([this._directory, 'notes']);
        this._cards = [...this._configuredCards, ...readCards(dir)].slice(0, 256)
            .filter(card => card && typeof card.title === 'string')
            .map(({title, body}) => ({
                title: title.slice(0, 512),
                body: typeof body === 'string' ? body.slice(0, MAX_TEXT) : '',
            }));
    }

    _selectConfiguredIndex() {
        this._index = clamp(this._layout.active_note_index, 0, Math.max(0, this._cards.length - 1));
    }

    _returnToNotes() {
        this._line = 0;
        this._readProgress = null;
        this._mode = 'notes';
        this._override = null;
        this._stream = null;
    }

    get visible() {
        return this._visible;
    }

    get budget() {
        return this._budget;
    }

    setLayout(value, debounce = false) {
        const previousDir = this._layout.notes_dir;
        this._layout = normalizeLayout(value, this._layout);
        if (Object.hasOwn(value, 'visible'))
            this._visible = this._layout.visible;
        const directoryChanged = this._layout.notes_dir !== previousDir;
        if (directoryChanged)
            this._loadCards();
        if (directoryChanged || Object.hasOwn(value, 'active_note_index'))
            this._selectConfiguredIndex();
        if (Object.hasOwn(value, 'active_note_index') || (directoryChanged && this._mode === 'notes'))
            this._returnToNotes();
        this._render(false, debounce);
        return true;
    }

    resize(delta) {
        const limit = Math.max(1, Main.layoutManager.primaryMonitor?.height ?? 8192);
        return this.setLayout({height_px: clamp(Math.min(this._layout.height_px, limit) + delta, 1, limit)});
    }

    setContent(title, body, mode) {
        if (!['notes', 'stream'].includes(mode) || title.length > 512 || body.length > MAX_TEXT)
            return false;
        this._mode = mode;
        this._override = {title, body};
        this._stream = mode === 'stream' ? {id: null, final: false, title, body} : null;
        this._line = 0;
        this._readProgress = null;
        this._render();
        return true;
    }

    append(id, chunk, final) {
        if (!id || id.length > 128 || chunk.length > MAX_TEXT)
            return false;
        const current = this._mode === 'stream' ? this._stream : null;
        const same = current?.id === id || current?.id === null;
        if (same && (current.final || current.body.length + chunk.length > MAX_TEXT))
            return false;
        const lastPage = this._line + (this._budget?.budget.max_visible_lines ?? 0) >= this._lines.length;
        this._stream = {
            id, final, title: same ? current.title : '',
            body: (same ? current.body : '') + chunk,
        };
        this._mode = 'stream';
        this._override = this._stream;
        if (!same) {
            this._line = 0;
            this._readProgress = null;
        }
        this._render(!same || lastPage);
        return true;
    }

    setProgress(lineIndex, readWords) {
        if (!Number.isInteger(lineIndex) || lineIndex < 0 ||
            !Number.isInteger(readWords) || readWords < 0)
            return false;
        if (this._readProgress?.line === lineIndex && this._readProgress?.words === readWords)
            return true;
        this._readProgress = {line: lineIndex, words: readWords};
        this._render();
        return true;
    }

    _formatLineMarkup(line, absLine, opening, highlights, questionCue) {
        const progress = this._readProgress;
        const readWords = !progress || absLine > progress.line ? 0 :
            absLine === progress.line ? progress.words : Infinity;
        return answerLineMarkup(line, opening, readWords, highlights, questionCue);
    }

    navigate(action) {
        if (action === 'return_to_notes') {
            this._returnToNotes();
            this._render();
            return true;
        }
        const rows = Math.max(1, this._budget?.budget.max_visible_lines ?? 0);
        const last = Math.max(0, this._lines.length - rows);
        if (action === 'scroll_up' || action === 'scroll_down') {
            this._line = clamp(this._line + (action === 'scroll_up' ? -1 : 1), 0, last);
        } else if (action === 'next_card' || action === 'prev_card') {
            const step = action === 'next_card' ? 1 : -1;
            const page = this._line + step * rows;
            if (this._mode === 'stream' || (step > 0 ? this._line < last : this._line > 0)) {
                this._line = clamp(page, 0, last);
            } else if (this._cards.length) {
                this._index = (this._index + step + this._cards.length) % this._cards.length;
                this._override = null;
                this._line = 0;
            } else {
                return false;
            }
        } else {
            return false;
        }
        this._render();
        return true;
    }

    _beginResize(event) {
        if (event.get_button() !== 1 || this._drag || this._move)
            return Clutter.EVENT_PROPAGATE;
        const grab = global.stage.grab(this._handle);
        if (grab.is_revoked()) {
            grab.dismiss();
            return Clutter.EVENT_PROPAGATE;
        }
        this._drag = {
            grab, release: this._freeze.acquire(), y: event.get_coords()[1],
            height: this._actor.height,
            revoked: grab.connect('notify::revoked', () => {
                if (grab.is_revoked())
                    this.cancelResize();
            }),
        };
        this._styleHandles();
        return Clutter.EVENT_STOP;
    }

    _moveResize(event) {
        if (!this._drag)
            return Clutter.EVENT_PROPAGATE;
        const limit = Main.layoutManager.primaryMonitor?.height ?? 8192;
        const height = Math.round(this._drag.height + event.get_coords()[1] - this._drag.y);
        this.setLayout({height_px: clamp(height, 1, limit)}, true);
        return Clutter.EVENT_STOP;
    }

    cancelResize(publish = true) {
        if (!this._drag)
            return;
        const {grab, release, revoked} = this._drag;
        this._drag = null;
        this._styleHandles();
        grab.disconnect(revoked);
        grab.dismiss();
        release();
        if (this._clearBudgetTimer() && publish)
            this._changed(this._budget);
    }

    _beginMove(event) {
        const monitor = Main.layoutManager.primaryMonitor;
        if (event.get_button() !== 1 || this._move || this._drag || !monitor)
            return Clutter.EVENT_PROPAGATE;
        const grab = global.stage.grab(this._moveHandle);
        if (grab.is_revoked()) {
            grab.dismiss();
            return Clutter.EVENT_PROPAGATE;
        }
        const [px, py] = event.get_coords();
        this._move = {
            grab, release: this._freeze.acquire(), px, py,
            originX: this._actor.x - monitor.x,
            originY: this._actor.y - monitor.y,
            revoked: grab.connect('notify::revoked', () => {
                if (grab.is_revoked())
                    this.cancelMove();
            }),
        };
        this._styleHandles();
        return Clutter.EVENT_STOP;
    }

    _moveDrag(event) {
        if (!this._move)
            return Clutter.EVENT_PROPAGATE;
        const [px, py] = event.get_coords();
        const x_px = clamp(Math.round(this._move.originX + px - this._move.px), 0, 8192);
        const y_px = clamp(Math.round(this._move.originY + py - this._move.py), 0, 8192);
        const monitor = Main.layoutManager.primaryMonitor;
        if (!monitor)
            return Clutter.EVENT_PROPAGATE;
        if (this._layout.position_mode === 'top') {
            this.setLayout({position_mode: 'custom', x_px, y_px}, true);
        } else {
            const x = clamp(x_px, 0, Math.max(0, monitor.width - this._actor.width));
            const y = clamp(y_px, 0, Math.max(0, monitor.height - this._actor.height));
            this._layout = {...this._layout, position_mode: 'custom', x_px: x, y_px: y};
            this._actor.set_position(monitor.x + x, monitor.y + y);
            this._publishBudget({...this._budget, position_mode: 'custom', position_px: {x, y}}, true);
        }
        return Clutter.EVENT_STOP;
    }

    cancelMove(publish = true) {
        if (!this._move)
            return;
        const {grab, release, revoked} = this._move;
        this._move = null;
        this._styleHandles();
        grab.disconnect(revoked);
        grab.dismiss();
        release();
        if (this._clearBudgetTimer() && publish)
            this._changed(this._budget);
    }

    _syncVisibility() {
        const visible = this._visible && !!Main.layoutManager.primaryMonitor &&
            !Main.sessionMode.isLocked && !Main.sessionMode.isGreeter;
        if (!visible) {
            this.cancelResize();
            this.cancelMove();
            this._actor.hide();
            this._actor.set_exclude_from_screencast(false);
        } else {
            this._actor.set_exclude_from_screencast(true);
            this._actor.show();
        }
        return visible;
    }

    _styleHandles() {
        const idle = 'rgba(205, 220, 240, 0.48)';
        const active = 'rgba(235, 243, 255, 0.90)';
        this._resizePill.set_style(`background-color: ${this._drag || this._handle.hover ? active : idle}; border-radius: 999px;`);
        this._movePill.set_style(`background-color: ${this._move || this._moveHandle.hover ? active : idle}; border-radius: 999px;`);
    }

    _render(follow = false, debounce = false) {
        const monitor = Main.layoutManager.primaryMonitor ?? {x: 0, y: 0, width: 0, height: 0};
        const layout = this._layout;
        const pad = {...layout.padding_px, top: Math.max(layout.padding_px.top, 14),
            bottom: Math.max(layout.padding_px.bottom, RESIZE_HANDLE_HEIGHT)};
        const context = this._actor.get_pango_context();
        const custom = layout.position_mode === 'custom';
        const size = textDimensions({...layout, padding_px: pad,
            alignment: custom ? 'center' : layout.alignment}, monitor, context);
        const inset = layout.alignment === 'right' ? monitor.width - size.width :
            layout.alignment === 'center' ? Math.floor((monitor.width - size.width) / 2) : 0;
        const pinned = custom && layout.x_px !== null && layout.y_px !== null;
        const x = pinned ? clamp(layout.x_px, 0, monitor.width - size.width) : inset;
        const y = pinned ? clamp(layout.y_px, 0, monitor.height - size.height) : 0;
        this._actor.set_position(monitor.x + x, monitor.y + y);
        this._actor.set_size(size.width, size.height);
        this._actor.reactive = !layout.click_through;
        const radius = custom ? '14px' : '0 0 14px 14px';
        this._actor.set_style(`background-color: rgba(18, 21, 28, ${layout.opacity}); border: 1px solid rgba(255, 255, 255, 0.14); border-radius: ${radius}; box-shadow: 0 10px 28px rgba(0, 0, 0, 0.45);`);
        this._text.set_position(pad.left, pad.top);
        this._text.set_size(size.textWidth, size.textHeight);
        const handleWidth = Math.min(160, size.width);
        const handleHeight = Math.min(RESIZE_HANDLE_HEIGHT, size.height);
        this._handle.set_position(Math.floor((size.width - handleWidth) / 2), size.height - handleHeight);
        this._handle.set_size(handleWidth, handleHeight);
        this._handle.visible = handleHeight > 0;
        this._resizePill.set_size(Math.min(44, handleWidth), Math.min(4, handleHeight));
        this._resizePill.set_position(Math.floor((handleWidth - this._resizePill.width) / 2),
            Math.floor((handleHeight - this._resizePill.height) / 2));
        const moveWidth = Math.min(220, size.width);
        const moveHeight = Math.min(MOVE_HANDLE_HEIGHT, size.height);
        this._moveHandle.set_position(Math.floor((size.width - moveWidth) / 2), 0);
        this._moveHandle.set_size(moveWidth, moveHeight);
        this._moveHandle.visible = moveWidth > 0 && moveHeight > 0;
        this._movePill.set_size(Math.min(56, moveWidth), Math.min(5, moveHeight));
        this._movePill.set_position(Math.floor((moveWidth - this._movePill.width) / 2),
            Math.floor((moveHeight - this._movePill.height) / 2));
        const card = this._override ?? this._cards[this._index] ?? {title: '', body: ''};
        const text = card.body.replace(/^[ \t]*[-*] +/gm, '• ');
        const stream = this._mode === 'stream';
        const highlights = stream && layout.highlight_keywords;
        const {cue, answer} = stream ? splitQuestionCue(text) : {cue: '', answer: text};
        const titleLines = wrapText(context, size.font, size.textWidth, card.title);
        const cueLines = cue ? wrapText(context, size.font, size.textWidth, cue,
            answerLineMarkup(cue, 0, 0, false, true)) : [];
        this._questionCueLines = cueLines.length;
        const opening = highlights ? openingLength(answer) : 0;
        const bodyLines = wrapText(context, size.font, size.textWidth, answer,
            opening ? wrapMarkup(answer, opening) : null);
        this._lines = [...titleLines, ...cueLines, ...bodyLines];
        let offset = 0;
        const openings = bodyLines.map(line => {
            const start = answer.indexOf(line, offset);
            offset = start + line.length;
            return clamp(opening - start, 0, line.length);
        });
        const rows = size.budget.max_visible_lines;
        const last = Math.max(0, this._lines.length - rows);
        this._line = follow && (!cueLines.length || this._line > 0) ? last : clamp(this._line, 0, last);
        this._text.destroy_all_children();
        for (const [index, line] of this._lines.slice(this._line, this._line + rows).entries()) {
            const actor = new Clutter.Text({text: line, color: INK, single_line_mode: true});
            actor.set_font_description(size.font);
            const absLine = this._line + index;
            const cueIndex = absLine - titleLines.length;
            const bodyIndex = cueIndex - cueLines.length;
            const questionCue = cueIndex >= 0 && bodyIndex < 0;
            const markup = this._formatLineMarkup(line, absLine, openings[bodyIndex] ?? 0,
                highlights && bodyIndex >= 0, questionCue);
            if (markup !== null)
                actor.set_markup(markup);
            actor.set_position(0, index * size.lineHeight);
            actor.set_size(size.textWidth, size.lineHeight);
            this._text.add_child(actor);
        }
        const next = {
            mode: this._mode, visible: this._syncVisibility(),
            box_px: {width: size.width, height: size.height},
            padding_px: pad, font_family: FONT_FAMILY, font_size_px: layout.font_size_px,
            line_height_px: size.lineHeight, alignment: layout.alignment, budget: size.budget,
            position_mode: layout.position_mode, position_px: {x, y},
        };
        this._publishBudget(next, debounce);
    }

    _publishBudget(next, debounce) {
        if (JSON.stringify(next) !== JSON.stringify(this._budget)) {
            this._budget = next;
            if (debounce && (this._drag || this._move)) {
                if (this._drag)
                    this._clearBudgetTimer();
                if (!this._budgetTimer) {
                    this._budgetTimer = GLib.timeout_add_once(GLib.PRIORITY_DEFAULT, BUDGET_DEBOUNCE_MS, () => {
                        this._budgetTimer = 0;
                        this._changed(this._budget);
                    });
                }
            } else {
                this._clearBudgetTimer();
                this._changed(next);
            }
        }
    }

    _clearBudgetTimer() {
        if (!this._budgetTimer)
            return false;
        GLib.source_remove(this._budgetTimer);
        this._budgetTimer = 0;
        return true;
    }

    destroy() {
        this.cancelResize(false);
        this.cancelMove(false);
        this._clearBudgetTimer();
        Main.layoutManager.disconnect(this._monitorId);
        Main.sessionMode.disconnect(this._sessionId);
        this._actor.hide();
        this._actor.set_exclude_from_screencast(false);
        this._actor.destroy();
    }
}
