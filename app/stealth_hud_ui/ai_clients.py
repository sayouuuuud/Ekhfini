"""Groq transcription and the Gemini streaming REST API."""
import base64
from io import BytesIO
import json
import re
import wave
from copy import deepcopy

from .ai_secrets import GROQ_RATE_HEADERS, valid_groq_chat_model, valid_model
from .language import tr

GROQ_API = "https://api.groq.com/openai/v1"
GEMINI_MODELS = "https://generativelanguage.googleapis.com/v1beta/models"


class AiError(RuntimeError):
    """An error safe to display without request data or credentials."""
    def __init__(self, message, *, retryable=False):
        super().__init__(message)
        self.retryable = retryable


def _httpx():
    try:
        import httpx
    except ImportError:
        raise AiError(tr("The system Python httpx package is unavailable.")) from None
    return httpx


def _sse_data(lines, cancel_event):
    data = []
    for line in lines:
        if cancel_event is not None and cancel_event.is_set():
            return
        if not line:
            if data:
                yield "\n".join(data)
                data.clear()
            continue
        field, separator, value = line.partition(":")
        if field == "data" and separator:
            data.append(value.removeprefix(" "))
    if data:
        yield "\n".join(data)


class _Provider:
    def __init__(self, key, *, on_usage=None, timeout=None):
        self._on_usage = on_usage
        self._httpx = _httpx()
        self._client = self._httpx.Client(
            headers=self._headers(key),
            timeout=timeout if timeout is not None else self._httpx.Timeout(connect=5, read=30, write=10, pool=5),
        )

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self._client.close()

    def _usage(self, **fields):
        if self._on_usage is not None:
            self._on_usage(self.name, **fields)

    def _check(self, response):
        status = response.status_code
        fields = {}
        if self.name == "Groq":
            fields["headers"] = {}
            for name in GROQ_RATE_HEADERS:
                value = response.headers.get(name, "")
                pattern = r"[0-9]{1,16}" if "-reset-" not in name else r"[0-9a-zA-Z .:+,-]{1,64}"
                if re.fullmatch(pattern, value):
                    fields["headers"][name] = value
        if status == 429:
            value = response.headers.get("retry-after", "")
            fields["retry_after"] = value if re.fullmatch(r"[0-9a-zA-Z :,+-]{1,64}", value) else ""
        if fields.get("headers") or "retry_after" in fields:
            self._usage(**fields)
        if 200 <= status < 300:
            return
        if status in (401, 403):
            message = tr("{provider} rejected the API key or access to the model.")
        elif status == 429:
            retry = response.headers.get("retry-after", "")
            if retry.isascii() and retry.isdecimal() and len(retry) <= 8:
                raise AiError(tr("{provider} rate limit reached. Try again in {seconds} seconds.")
                              .format(provider=self.name, seconds=int(retry)), retryable=True)
            message = tr("{provider} rate limit reached. Try again shortly.")
        else:
            message = tr("{provider} returned HTTP {status}.")
        raise AiError(message.format(provider=self.name, status=status),
                      retryable=status in (404, 429) or 500 <= status <= 599)

    def _network_error(self, error):
        message = (tr("{provider} did not respond in time.") if isinstance(error, self._httpx.TimeoutException)
                   else tr("Could not connect to {provider}."))
        return AiError(message.format(provider=self.name), retryable=True)

    def _request(self, method, url, **kwargs):
        try:
            if self.name == "Gemini":
                self._usage(requested=True)
            response = self._client.request(method, url, **kwargs)
            self._check(response)
            return response
        except self._httpx.RequestError as error:
            raise self._network_error(error) from None


class GroqSttClient(_Provider):
    name = "Groq"

    def _headers(self, key):
        return {"Authorization": f"Bearer {key}"}

    def transcribe(self, wav_bytes, model="whisper-large-v3-turbo", language="en"):
        response = self._request("POST", f"{GROQ_API}/audio/transcriptions",
                                 files={"file": ("clip.wav", wav_bytes, "audio/wav")},
                                 data={"model": model, "language": language, "response_format": "json"})
        try:
            text = response.json()["text"]
            if isinstance(text, str):
                try:
                    with wave.open(BytesIO(wav_bytes)) as wav:
                        self._usage(audio_seconds=wav.getnframes() / wav.getframerate())
                except (EOFError, wave.Error):
                    pass
                return text.strip()
        except (ValueError, KeyError, TypeError):
            pass
        raise AiError(tr("Groq returned an invalid transcript."))

    def test(self):
        self._request("GET", f"{GROQ_API}/models")


def _thinking_config(model: str) -> dict | None:
    m = (model or "").lower()
    if m.startswith("gemini-2.5-flash"):
        return {"thinkingBudget": 0}
    if m.startswith(("gemini-3.", "gemini-3-")):
        return {"thinkingLevel": "LOW"}
    return None


class GeminiStreamClient(_Provider):
    name = "Gemini"

    def _headers(self, key):
        return {"x-goog-api-key": key}

    def _model_url(self, model):
        if not valid_model(model):
            raise AiError(tr("Enter a valid Gemini model ID."))
        return f"{GEMINI_MODELS}/{model}"

    def stream_answer(self, system_prompt, contents, model="gemini-2.5-flash", cancel_event=None,
                      image_png_bytes=None, max_tokens=450, image_mime_type="image/png"):
        if cancel_event is not None and cancel_event.is_set():
            return
        url = f"{self._model_url(model)}:streamGenerateContent"
        contents = deepcopy(contents)
        if image_png_bytes is not None:
            user_turn = next((turn for turn in reversed(contents) if turn.get("role") == "user"), None)
            if user_turn is None:
                raise AiError(tr("Could not prepare the screen for Gemini."))
            user_turn["parts"].append({"inline_data": {
                "mime_type": image_mime_type, "data": base64.b64encode(image_png_bytes).decode("ascii")}})
        generation_config = {"temperature": 0.4, "maxOutputTokens": max_tokens}
        if (tc := _thinking_config(model)) is not None:
            generation_config["thinkingConfig"] = tc
        payload = {
            "system_instruction": {"parts": [{"text": system_prompt}]},
            "contents": contents,
            "generationConfig": generation_config,
        }
        try:
            self._usage(requested=True)
            with self._client.stream("POST", url, params={"alt": "sse"}, json=payload) as response:
                self._check(response)
                for data in _sse_data(response.iter_lines(), cancel_event):
                    data = data.strip()
                    if data == "[DONE]":
                        return
                    if not data:
                        continue
                    for text in self._answer_parts(data):
                        if cancel_event is not None and cancel_event.is_set():
                            return
                        yield text
        except self._httpx.RequestError as error:
            raise self._network_error(error) from None

    @staticmethod
    def _answer_parts(data):
        try:
            candidates = json.loads(data).get("candidates", [])
            for part in candidates[0].get("content", {}).get("parts", []) if candidates else []:
                text = part.get("text")
                if isinstance(text, str) and text and part.get("thought") is not True:
                    yield text.replace("\0", "")
        except (ValueError, AttributeError, TypeError, KeyError, IndexError):
            raise AiError(tr("Gemini returned an invalid answer stream.")) from None

    def test(self, model):
        self._request("GET", self._model_url(model))

    def generate_text(self, system_prompt, user_text, model="gemini-2.5-flash", max_tokens=900):
        payload = {
            "system_instruction": {"parts": [{"text": system_prompt}]},
            "contents": [{"role": "user", "parts": [{"text": user_text}]}],
            "generationConfig": {"temperature": 0.4, "maxOutputTokens": max_tokens},
        }
        response = self._request("POST", f"{self._model_url(model)}:generateContent", json=payload)
        try:
            text = "".join(self._answer_parts(response.text)).strip()
        except AiError:
            raise AiError(tr("Gemini returned an invalid review.")) from None
        if not text:
            raise AiError(tr("Gemini returned no review."))
        return text


class GroqChatClient(_Provider):
    name = "Groq"

    def _headers(self, key):
        return {"Authorization": f"Bearer {key}"}

    def stream_answer(self, messages, model="openai/gpt-oss-20b", cancel_event=None, max_tokens=450):
        if not valid_groq_chat_model(model):
            raise AiError(tr("Enter a valid Groq model ID."))
        if cancel_event is not None and cancel_event.is_set():
            return
        payload = {"model": model, "messages": messages, "temperature": 0.4,
                   "max_tokens": max_tokens, "stream": True}
        try:
            with self._client.stream("POST", f"{GROQ_API}/chat/completions", json=payload) as response:
                self._check(response)
                for data in _sse_data(response.iter_lines(), cancel_event):
                    if data.strip() == "[DONE]":
                        return
                    try:
                        choices = json.loads(data).get("choices", [])
                        content = choices[0].get("delta", {}).get("content") if choices else None
                        if isinstance(content, str) and content:
                            yield content.replace("\0", "")
                    except (ValueError, AttributeError, TypeError, IndexError):
                        raise AiError(tr("Groq returned an invalid answer stream.")) from None
        except self._httpx.RequestError as error:
            raise self._network_error(error) from None


def test_groq(api_key):
    with GroqSttClient(api_key) as client:
        client.test()


def test_gemini(api_key, model):
    with GeminiStreamClient(api_key) as client:
        client.test(model)
