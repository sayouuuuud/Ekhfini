"""Advance the teleprompter using adaptive speech detection and word progress."""
from collections import deque
import textwrap

FIRST_LINE_GRACE = 0.35
MIN_LINE_SECONDS = 0.9
SEED_FRAMES = 5
MIN_SPEECH_RMS = 0.0085
FLOOR_RATIO = 1.85
FLOOR_MARGIN = 0.0025
ONSET_FRAMES = 2
HANGOVER_FRAMES = 3


class VoiceFollowScroller:
    def __init__(self, reading_wpm, vad_threshold=0.015, frame_seconds=0.1):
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
        self._recent_rms = deque(maxlen=30)
        self._onset_count = 0
        self._hangover_frames = 0
        self._awaiting_top_line = None
        self._last_read_words = 0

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
            self._last_read_words = 0
        if live and live.get("stream_id") == stream_id:
            if self._awaiting_top_line is not None:
                if live["top_line"] < self._awaiting_top_line:
                    self._last_top = live["last_top_line"]
                    self._width = chars_per_line
                    return
                self._awaiting_top_line = None
            if self.line_index != live["top_line"]:
                self._spoken = 0.0
                self._last_read_words = 0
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
            self._last_read_words = 0
        self._words_on_line = self._word_counts[self.line_index]

    def _is_speaking(self, rms):
        if len(self._recent_rms) < SEED_FRAMES:
            self._recent_rms.append(rms)
            return False

        sorted_rms = sorted(self._recent_rms)
        ambient_floor = sorted_rms[max(0, len(sorted_rms) // 5)]
        threshold = max(MIN_SPEECH_RMS, ambient_floor * FLOOR_RATIO + FLOOR_MARGIN)
        self._recent_rms.append(rms)

        if rms >= threshold:
            self._onset_count += 1
            if self._onset_count >= ONSET_FRAMES:
                self._hangover_frames = HANGOVER_FRAMES
                return True
            return self._hangover_frames > 0

        if self._hangover_frames > 0:
            self._hangover_frames -= 1
            return True

        self._onset_count = 0
        return False

    def on_frame_rms(self, rms, _voiced=None):
        if self._words_on_line is None or not self._is_speaking(rms):
            return None

        self._spoken += self.frame_seconds
        words = max(1, self._words_on_line)
        line_duration = max(MIN_LINE_SECONDS, words * 60.0 / self.reading_wpm)
        if self.line_index == 0:
            line_duration += FIRST_LINE_GRACE
        read_words = min(words, int((self._spoken / line_duration) * words))

        if self._spoken + 1e-9 >= line_duration:
            if self.line_index < self._last_top:
                self.line_index += 1
                if self._word_counts:
                    self._words_on_line = self._word_counts[self.line_index]
                self._awaiting_top_line = self.line_index
                self._spoken = 0.0
                self._last_read_words = 0
                return ("scroll", self.line_index, 0)
            if self._last_read_words < words:
                self._last_read_words = words
                return ("progress", self.line_index, words)
            return None

        if read_words > self._last_read_words:
            self._last_read_words = read_words
            return ("progress", self.line_index, read_words)
        return None
