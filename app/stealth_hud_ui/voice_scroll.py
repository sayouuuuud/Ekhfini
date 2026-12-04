"""Advance and dim the teleprompter by matching recognized spoken words."""
from collections import deque
import re
import textwrap

_SKIPPABLE_STOPWORDS = frozenset({"a", "an", "the", "is", "are", "of", "to", "in", "and", "it"})
_MAX_DISAMBIG_LOOKAHEAD = 25


def normalize_word(word: str) -> str:
    return re.sub(r"[^a-z0-9']+", "", word.lower()).strip("'")


class TranscriptWordFollower:
    """Follow the candidate's live speech word-by-word against wrapped HUD lines."""

    def __init__(self, *_args, **_kwargs):
        self.reset()

    def reset(self):
        self.stream_id = None
        self._lines: list[list[str]] = []
        self._tokens: list[tuple[int, int, str]] = []
        self._cursor: int = 0
        self._top_line: int = 0
        self._last_top: int = 0
        self._recent_spoken: deque[str] = deque(maxlen=6)
        self._awaiting_top_line: int | None = None

    def update(self, stream_id, text, chars_per_line, visible_lines, live=None) -> list[str] | None:
        if stream_id != self.stream_id:
            self.reset()
            self.stream_id = stream_id

        wrapper = textwrap.TextWrapper(width=max(1, int(chars_per_line or 1)), break_on_hyphens=False)
        has_live_layout = live and live.get("stream_id") == stream_id
        cue_lines = 0
        if text.startswith("Q: "):
            cue, _, text = text.partition("\n")
            cue_lines = (live.get("cue_lines") if has_live_layout else None) or len(wrapper.wrap(cue))
        wrapped = [""] * cue_lines + [
            line
            for paragraph in text.split("\n")
            for line in (wrapper.wrap(paragraph) or [""])
        ]
        self._lines = [
            [norm for raw in line.split() if (norm := normalize_word(raw))]
            for line in wrapped
        ]
        self._tokens = [
            (li, wi + 1, norm)
            for li, line in enumerate(wrapped)
            for wi, raw in enumerate(line.split())
            if (norm := normalize_word(raw))
        ]
        self._last_top = max(0, len(wrapped) - max(1, int(visible_lines or 1)))

        if has_live_layout:
            self._last_top = live["last_top_line"]
            if self._awaiting_top_line is not None:
                if live["top_line"] >= self._awaiting_top_line:
                    self._awaiting_top_line = None
                    self._top_line = live["top_line"]
            else:
                self._top_line = live["top_line"]

        return sorted({tok[2] for tok in self._tokens})

    def _find_phrase_matches(self, phrase: list[str]) -> list[int]:
        length = len(phrase)
        limit = len(self._tokens) - length + 1
        return [
            idx
            for idx in range(self._cursor, limit)
            if [tok[2] for tok in self._tokens[idx:idx + length]] == phrase
        ]

    def _advance_cursor(self, spoken_word: str) -> bool:
        previous_cursor = self._cursor
        if self._tokens[self._cursor][2] == spoken_word:
            self._cursor += 1
            return True

        if self._cursor + 1 < len(self._tokens) and self._tokens[self._cursor + 1][2] == spoken_word:
            has_dup_near = any(
                tok[2] == spoken_word
                for tok in self._tokens[self._cursor + 2:self._cursor + 5]
            )
            prev_matched = (
                self._cursor > 0
                and len(self._recent_spoken) >= 2
                and self._recent_spoken[-2] == self._tokens[self._cursor - 1][2]
            )
            skipped_is_stopword = self._tokens[self._cursor][2] in _SKIPPABLE_STOPWORDS
            if not has_dup_near or prev_matched or skipped_is_stopword:
                self._cursor += 2
                return True

        if len(self._recent_spoken) >= 3:
            trigram = list(self._recent_spoken)[-3:]
            matches = self._find_phrase_matches(trigram)
            if len(matches) == 1:
                self._cursor = matches[0] + 3
                return self._cursor > previous_cursor
            if matches and matches[0] <= self._cursor + _MAX_DISAMBIG_LOOKAHEAD:
                self._cursor = matches[0] + 3
                return self._cursor > previous_cursor

        if len(self._recent_spoken) >= 2:
            bigram = list(self._recent_spoken)[-2:]
            matches = self._find_phrase_matches(bigram)
            if len(matches) == 1:
                self._cursor = matches[0] + 2
                return self._cursor > previous_cursor

        return False

    def on_spoken_words(self, words: list[str]) -> list[tuple]:
        actions: list[tuple] = []
        for raw in words:
            word = normalize_word(raw)
            if not word:
                continue
            if word == "unk":
                # Off-script improvisation clears the phrase buffer so unrelated words never form a false jump.
                self._recent_spoken.clear()
                continue
            self._recent_spoken.append(word)
            if self._cursor >= len(self._tokens):
                continue
            if not self._advance_cursor(word):
                continue

            matched_line, read_words, _ = self._tokens[self._cursor - 1]
            if self._cursor < len(self._tokens) and self._tokens[self._cursor][0] > matched_line:
                next_line = matched_line + 1
                next_words = 0
            else:
                next_line = matched_line
                next_words = read_words

            if next_line > self._top_line and self._top_line < self._last_top:
                steps = min(next_line, self._last_top) - self._top_line
                self._top_line += steps
                self._awaiting_top_line = self._top_line
                actions.append(("scroll", steps))
                actions.append(("progress", next_line, next_words))
            else:
                actions.append(("progress", next_line, next_words))

        return actions


VoiceFollowScroller = TranscriptWordFollower
