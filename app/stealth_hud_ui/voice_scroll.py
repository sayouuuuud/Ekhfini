"""Advance the teleprompter using speech time from the existing microphone VAD."""
import textwrap

FIRST_LINE_GRACE = 0.7
MIN_LINE_SECONDS = 1.2


class VoiceFollowScroller:
    def __init__(self, reading_wpm, vad_threshold, frame_seconds=0.1):
        self.reading_wpm = reading_wpm
        self.vad_threshold = vad_threshold
        self.frame_seconds = frame_seconds
        self.reset()

    def reset(self):
        self.stream_id = None
        self.line_index = 0
        self._spoken = 0.0
        self._text = ""
        self._width = 0
        self._word_counts = ()
        self._last_top = 0
        self._words_on_line = None

    def update(self, stream_id, text, chars_per_line, visible_lines, live=None):
        if stream_id != self.stream_id:
            self.reset()
            self.stream_id = stream_id
        if chars_per_line <= 0 or visible_lines <= 0:
            self._last_top = self.line_index
            self._words_on_line = None
            self._width = 0
            return

        if self._width != chars_per_line:
            self._spoken = 0.0
        if live and live.get("stream_id") == stream_id:
            if self.line_index != live["top_line"]:
                self._spoken = 0.0
            self.line_index = live["top_line"]
            self._last_top = live["last_top_line"]
            self._words_on_line = live["words_on_line"]
            self._word_counts = ()
            self._width = chars_per_line
            return

        if not self._word_counts or self._text != text or self._width != chars_per_line:
            self._text, self._width = text, chars_per_line
            wrapper = textwrap.TextWrapper(width=chars_per_line, break_on_hyphens=False)
            self._word_counts = tuple(len(line.split()) for paragraph in text.split("\n")
                                      for line in wrapper.wrap(paragraph) or [""])
        self._last_top = max(0, len(self._word_counts) - visible_lines)
        if self.line_index > self._last_top:
            self.line_index = self._last_top
            self._spoken = 0.0
        self._words_on_line = self._word_counts[self.line_index]

    def on_frame_rms(self, rms, voiced):
        if not voiced or rms < self.vad_threshold or self._words_on_line is None:
            return False

        duration = max(MIN_LINE_SECONDS, self._words_on_line * 60 / self.reading_wpm)
        if self.line_index == 0:
            duration += FIRST_LINE_GRACE
        # Count only voiced frames, even while waiting for more text to arrive.
        self._spoken = min(duration, self._spoken + self.frame_seconds)
        if self.line_index >= self._last_top or self._spoken + 1e-9 < duration:
            return False

        self.line_index += 1
        if self._word_counts:
            self._words_on_line = self._word_counts[self.line_index]
        self._spoken = 0.0
        return True
