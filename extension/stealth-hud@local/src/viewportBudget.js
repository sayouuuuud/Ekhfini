import Pango from 'gi://Pango';

export const FONT_FAMILY = 'Cantarell';
export const HANDLE_HEIGHT = 7;

export function textDimensions(settings, monitor, context) {
    const {width_percent: percent, width_px: pixels, padding_px: padding,
        font_size_px: size, line_height: multiplier} = settings;
    const width = Math.min(monitor.width, settings.alignment === 'full' ? monitor.width :
        percent === null ? pixels : Math.round(monitor.width * percent / 100));
    const height = Math.min(monitor.height, settings.height_px);
    const textWidth = Math.max(0, width - padding.left - padding.right);
    const textHeight = Math.max(0, height - padding.top - Math.max(HANDLE_HEIGHT, padding.bottom));
    const font = new Pango.FontDescription();
    font.set_family(FONT_FAMILY);
    font.set_absolute_size(size * Pango.SCALE);
    const metrics = context.get_metrics(font, context.get_language());
    const charWidth = Math.max(1, metrics.get_approximate_char_width()) / Pango.SCALE;
    const lineHeight = Math.max(1, Math.ceil(Math.max(
        metrics.get_height(), metrics.get_ascent() + metrics.get_descent()) * multiplier / Pango.SCALE));
    const chars = Math.floor(textWidth / charWidth);
    const rows = textWidth > 0 ? Math.floor(textHeight / lineHeight) : 0;
    return {font, width, height, textWidth, textHeight, lineHeight, budget: {
        max_chars_per_line: chars,
        max_visible_lines: rows,
        recommended_total_chars: chars * rows,
    }};
}

// Pango line offsets are UTF-8 bytes. Using JS string offsets here would split Arabic and emoji.
export function wrapText(context, font, width, text, markup = null) {
    if (!text || width <= 0)
        return [];
    const layout = Pango.Layout.new(context);
    layout.set_font_description(font);
    layout.set_width(width * Pango.SCALE);
    layout.set_wrap(Pango.WrapMode.WORD_CHAR);
    if (markup === null)
        layout.set_text(text, -1);
    else
        layout.set_markup(markup, -1);
    const bytes = new TextEncoder().encode(text);
    const decoder = new TextDecoder();
    return layout.get_lines_readonly().map(line =>
        decoder.decode(bytes.subarray(line.start_index, line.start_index + line.length)));
}
