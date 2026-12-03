"""Pure ctypes bindings for user-space Vosk streaming word recognition."""
import ctypes
from ctypes import c_char_p, c_float, c_int, c_void_p
import json
from pathlib import Path
import re

DEFAULT_VOSK_DIR = Path.home() / ".local" / "share" / "stealth-hud" / "vosk"
DEFAULT_LIB_PATH = DEFAULT_VOSK_DIR / "libvosk.so"
DEFAULT_MODEL_PATH = DEFAULT_VOSK_DIR / "vosk-model-small-en-us-0.15"


def vosk_available(lib_path=DEFAULT_LIB_PATH, model_path=DEFAULT_MODEL_PATH) -> bool:
    return Path(lib_path).is_file() and Path(model_path).is_dir()


def _clean_grammar_word(word: str) -> str:
    return re.sub(r"[^a-z0-9']+", "", word.lower()).strip("'")


def _common_prefix_len(previous: list[str], current: list[str]) -> int:
    limit = min(len(previous), len(current))
    index = 0
    while index < limit and previous[index] == current[index]:
        index += 1
    return index


class VoskWordStream:
    """Stream 16 kHz s16 mono PCM into a grammar-constrained Vosk recognizer."""

    def __init__(self, sample_rate=16000.0, lib_path=DEFAULT_LIB_PATH, model_path=DEFAULT_MODEL_PATH):
        self.sample_rate = float(sample_rate)
        lib = ctypes.CDLL(str(lib_path))
        lib.vosk_set_log_level.argtypes = [c_int]
        lib.vosk_set_log_level.restype = None
        lib.vosk_model_new.argtypes = [c_char_p]
        lib.vosk_model_new.restype = c_void_p
        lib.vosk_model_free.argtypes = [c_void_p]
        lib.vosk_model_free.restype = None
        lib.vosk_recognizer_new.argtypes = [c_void_p, c_float]
        lib.vosk_recognizer_new.restype = c_void_p
        lib.vosk_recognizer_new_grm.argtypes = [c_void_p, c_float, c_char_p]
        lib.vosk_recognizer_new_grm.restype = c_void_p
        lib.vosk_recognizer_set_grm.argtypes = [c_void_p, c_char_p]
        lib.vosk_recognizer_set_grm.restype = None
        lib.vosk_recognizer_free.argtypes = [c_void_p]
        lib.vosk_recognizer_free.restype = None
        lib.vosk_recognizer_accept_waveform.argtypes = [c_void_p, c_char_p, c_int]
        lib.vosk_recognizer_accept_waveform.restype = c_int
        lib.vosk_recognizer_partial_result.argtypes = [c_void_p]
        lib.vosk_recognizer_partial_result.restype = c_char_p
        lib.vosk_recognizer_result.argtypes = [c_void_p]
        lib.vosk_recognizer_result.restype = c_char_p
        lib.vosk_recognizer_reset.argtypes = [c_void_p]
        lib.vosk_recognizer_reset.restype = None

        lib.vosk_set_log_level(-1)
        self._lib = lib
        self._model = lib.vosk_model_new(str(model_path).encode("utf-8"))
        if not self._model:
            raise RuntimeError("Could not load Vosk model.")
        self._rec = None
        self._last_partial_words: list[str] = []
        self._grammar_json: str | None = None

    def set_grammar(self, words: list[str]):
        cleaned = {w for raw in words if (w := _clean_grammar_word(raw))}
        vocab = sorted(cleaned)
        if "[unk]" not in vocab:
            vocab.append("[unk]")
        grammar_json = json.dumps(vocab, ensure_ascii=True)
        if grammar_json == self._grammar_json and self._rec:
            return
        grammar_bytes = grammar_json.encode("utf-8")
        rec = self._lib.vosk_recognizer_new_grm(self._model, c_float(self.sample_rate), grammar_bytes)
        if not rec:
            raise RuntimeError("Could not create Vosk grammar recognizer.")
        old_rec, self._rec = self._rec, rec
        if old_rec:
            self._lib.vosk_recognizer_free(old_rec)
        self._grammar_json = grammar_json
        self._last_partial_words = []

    def reset(self):
        if self._rec:
            self._lib.vosk_recognizer_reset(self._rec)
        self._last_partial_words = []

    def accept_pcm(self, pcm_bytes: bytes) -> list[str]:
        if not self._rec or not pcm_bytes:
            return []
        is_final = self._lib.vosk_recognizer_accept_waveform(self._rec, pcm_bytes, len(pcm_bytes))
        if is_final:
            raw = self._lib.vosk_recognizer_result(self._rec)
            text = json.loads(raw.decode("utf-8")).get("text", "") if raw else ""
            words = text.split()
            prefix = _common_prefix_len(self._last_partial_words, words)
            self._last_partial_words = []
            return [w for w in words[prefix:] if w != "[unk]"]

        raw = self._lib.vosk_recognizer_partial_result(self._rec)
        partial = json.loads(raw.decode("utf-8")).get("partial", "") if raw else ""
        words = partial.split()
        prefix = _common_prefix_len(self._last_partial_words, words)
        self._last_partial_words = words
        return [w for w in words[prefix:] if w != "[unk]"]

    def close(self):
        rec, self._rec = self._rec, None
        if rec and self._lib:
            self._lib.vosk_recognizer_free(rec)
        model, self._model = self._model, None
        if model and self._lib:
            self._lib.vosk_model_free(model)
        self._last_partial_words = []
        self._grammar_json = None
