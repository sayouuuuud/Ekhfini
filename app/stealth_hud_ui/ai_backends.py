"""Stream answers through pre-authenticated, locally installed CLI backends."""
import codecs
import errno
import json
import os
from pathlib import Path
import re
import selectors
import shlex
import shutil
import signal
import subprocess
import tempfile
from time import monotonic

from gi.repository import GLib

from .ai_clients import AiError
from .ai_secrets import active_cli_model
from .language import tr

try:
    from .ai_cli_local import LOCAL_CLI_PRESETS
except ImportError:
    LOCAL_CLI_PRESETS = {}

CURATED_GEMINI_MODELS = ("gemini-2.5-flash", "gemini-2.5-flash-lite", "gemini-2.5-pro", "gemini-2.0-flash")
CURATED_CODEX_MODELS = ("gpt-5.4", "gpt-5.3-codex", "gpt-5.1-codex-mini", "o4-mini")
CURATED_ANTIGRAVITY_MODELS = (
    "gemini-4-neon-low",
    "gemini-4-neon-medium",
    "gemini-4-neon-high",
    "gemini-4-carbon-low",
    "gemini-4-hydrogen-low",
    "claude-sonnet-5-5-low",
)
_MODEL_LIST_CACHE: dict[str, list[str]] = {}

DEFAULT_CLI_PRESETS = {
    "codex_cli": {
        "label": "ChatGPT (Codex CLI)", "binary": "codex",
        "args": ["exec", "--skip-git-repo-check", "--sandbox", "read-only", "-m", "{model}",
                 "--image", "{image_path}", "--json", "-"],
        "stdin_prompt": True, "supports_vision": True, "default_model": "",
        "stream_format": "jsonl", "jsonl_text_keys": ["item.text", "delta", "content", "text"],
        "verified_on_host": False, "notes": "Requires an existing Codex sign-in.",
    },
    "antigravity_cli": {
        "label": "Antigravity CLI", "binary": "agy",
        "args": ["--mode=plan", "--sandbox", "--disable-slash-commands", "--model", "{model}",
                 "--output-format", "stream-json", "--print={prompt}"],
        "stdin_prompt": False, "supports_vision": False, "default_model": "",
        "stream_format": "jsonl", "jsonl_text_keys": ["step_update.text_delta", "delta", "content", "text"],
        "verified_on_host": False, "notes": "Requires an existing Antigravity CLI sign-in.",
    },
    "custom_cli": {
        "label": "Custom CLI", "binary": "", "args": [], "stdin_prompt": True,
        "supports_vision": False, "default_model": "", "stream_format": "text",
        "jsonl_text_keys": ["item.text", "delta", "content", "text"],
        "verified_on_host": False, "notes": "Runs the command configured by the user.",
    },
}

_PLACEHOLDER = re.compile(r"\{(prompt|system_prompt|model|image_path)\}")
_MAX_OUTPUT = 1024 * 1024
_SAFE_LINUX_ARG_BYTES = 120_000


def _resolve_binary(name):
    # Relative paths would escape the meaning of the isolated working directory.
    if not name:
        return None
    if "/" in name or name.startswith("~"):
        expanded = os.path.expanduser(name)
        if not os.path.isabs(expanded):
            return None
        if os.path.isfile(expanded) and os.access(expanded, os.X_OK):
            return os.path.abspath(expanded)
        return None
    if executable := shutil.which(name):
        return os.path.abspath(executable)
    for directory in (
        Path.home() / ".local" / "bin",
        Path.home() / ".npm-global" / "bin",
        Path.home() / ".cargo" / "bin",
        Path("/usr/local/bin"),
        Path("/usr/bin"),
    ):
        candidate = str(directory / name)
        if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
            return os.path.abspath(candidate)
    return None


def _parse_agy_models(stdout: str) -> list[str]:
    models = []
    seen = set()
    for segment in re.split(r"[\r\n]+", stdout or ""):
        line = segment.strip()
        if not line or "Fetching available models" in line:
            continue
        parts = line.split()
        if len(parts) < 2:
            continue
        token = parts[0]
        if re.fullmatch(r"[a-z0-9][a-z0-9_.-]{1,127}", token) and token not in seen:
            seen.add(token)
            models.append(token)
    return models


def _fallback_antigravity_models():
    preset = {**DEFAULT_CLI_PRESETS["antigravity_cli"], **LOCAL_CLI_PRESETS.get("antigravity_cli", {})}
    models = list(CURATED_ANTIGRAVITY_MODELS)
    default_model = preset.get("default_model", "")
    if default_model and default_model not in models:
        models.insert(0, default_model)
    return models


def cached_backend_models(backend) -> list[str]:
    if backend == "api":
        return list(CURATED_GEMINI_MODELS)
    if backend == "codex_cli":
        return list(CURATED_CODEX_MODELS)
    if backend == "antigravity_cli":
        return list(_MODEL_LIST_CACHE.get(backend) or _fallback_antigravity_models())
    return []


def list_backend_models(backend, settings=None, timeout=5, refresh=False) -> list[str]:
    if backend == "api":
        return list(CURATED_GEMINI_MODELS)
    if backend == "codex_cli":
        return list(CURATED_CODEX_MODELS)
    if backend == "antigravity_cli":
        if not refresh and backend in _MODEL_LIST_CACHE:
            return list(_MODEL_LIST_CACHE[backend])
        preset = {**DEFAULT_CLI_PRESETS["antigravity_cli"], **LOCAL_CLI_PRESETS.get("antigravity_cli", {})}
        executable = _resolve_binary(preset["binary"])
        if executable:
            try:
                with tempfile.TemporaryDirectory(prefix="ekhfini-models-") as cwd:
                    result = subprocess.run(
                        [executable, "models"],
                        stdin=subprocess.DEVNULL,
                        capture_output=True,
                        text=True,
                        timeout=timeout,
                        shell=False,
                        cwd=cwd,
                    )
                if result.returncode == 0:
                    parsed = _parse_agy_models(result.stdout)
                    if parsed:
                        _MODEL_LIST_CACHE[backend] = parsed
                        return list(parsed)
            except (OSError, subprocess.TimeoutExpired):
                pass
        return _fallback_antigravity_models()
    return []


def _expand_args(args, values):
    expanded = []
    for index, arg in enumerate(args):
        missing = next((key for key in ("model", "image_path")
                        if "{" + key + "}" in arg and not values[key]), None)
        if missing:
            if (arg == "{" + missing + "}" and index > 0 and expanded
                    and expanded[-1] == args[index - 1] and expanded[-1].startswith("-")):
                expanded.pop()
            continue
        expanded.append(_PLACEHOLDER.sub(lambda match: values[match[1]], arg))
    return expanded


def _text_in(value):
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return "".join(_text_in(item) for item in value)
    if isinstance(value, dict) and value.get("type", "text") in ("text", "output_text", "text_delta"):
        for key in ("text", "delta", "content"):
            if text := _text_in(value.get(key)):
                return text
    return ""


def _jsonl_text(line, keys):
    try:
        event = json.loads(line)
    except (ValueError, RecursionError):
        return ""
    if not isinstance(event, dict):
        return ""
    if event.get("type") in ("error", "turn.failed") or (
            event.get("event") == "result" and isinstance(event.get("result"), dict)
            and event["result"].get("is_error")):
        raise AiError(tr("The answer CLI reported an error. Check its sign-in and settings."))
    if isinstance(item := event.get("item"), dict):
        if item.get("type") != "agent_message" or event.get("type") != "item.completed":
            return ""
    if event.get("event") and event["event"] != "step_update":
        return ""
    for key in keys:
        value = event
        for part in key.split("."):
            value = value.get(part) if isinstance(value, dict) else None
        if text := _text_in(value):
            return text
    return ""


def _stop_process(process):
    # A CLI can leave children behind even after its stdout has closed.
    try:
        os.killpg(process.pid, signal.SIGTERM)
    except ProcessLookupError:
        pass
    try:
        process.wait(timeout=0.08)
    except subprocess.TimeoutExpired:
        pass
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    try:
        process.wait(timeout=0.05)
    except subprocess.TimeoutExpired:
        pass


class CliStreamClient:
    def __init__(self, settings):
        self.backend = settings["answer_backend"]
        self.preset = {**DEFAULT_CLI_PRESETS[self.backend], **LOCAL_CLI_PRESETS.get(self.backend, {})}
        self.binary = self.preset["binary"]
        self.args = self.preset["args"]
        self.stdin_prompt = self.preset["stdin_prompt"]
        self.model = active_cli_model(settings) or self.preset["default_model"]
        if template := settings.get("cli_command_template"):
            try:
                self.binary, *self.args = shlex.split(template)
            except ValueError:
                raise AiError(tr("Enter a valid CLI command template.")) from None
            self.stdin_prompt = not any("{prompt}" in arg for arg in self.args)
        self.executable = _resolve_binary(self.binary)
        self.supports_vision = (self.preset["supports_vision"] or self.backend == "custom_cli") and any(
            "{image_path}" in arg for arg in self.args)

    @property
    def available(self):
        return self.executable is not None

    def check_ready(self):
        if not self.available:
            raise AiError(tr("The selected answer CLI was not found."))
        if self.backend == "codex_cli" and not self._read_only_codex_args():
            raise AiError(tr("The Codex CLI template must use read-only exec."))
        if self.backend == "antigravity_cli":
            if not self._antigravity_args_safe():
                raise AiError(tr("The Antigravity CLI template must use sandboxed plan mode."))
            # Plan mode still honors explicit permission rules in the official CLI.
            try:
                path = Path.home() / ".gemini/antigravity-cli/settings.json"
                with path.open(encoding="utf-8") as file:
                    rules = json.load(file)["permissions"]["deny"]
                allowed = isinstance(rules, list) and all(
                    rule in rules for rule in ("command(*)", "read_file(*)", "write_file(*)"))
            except (OSError, ValueError, KeyError, TypeError):
                allowed = False
            if not allowed:
                raise AiError(tr("Antigravity CLI requires deny rules for commands and file access."))

    def _command(self, values, *, json_stdin=False):
        self.check_ready()
        args = _expand_args(self.args, values)
        if self.backend == "codex_cli":
            flags = [flag for flag in ("--ignore-user-config", "--ignore-rules", "--ephemeral",
                                       "--skip-git-repo-check")
                     if flag not in args]
            if "--sandbox" not in args and "-s" not in args:
                flags += ["--sandbox", "read-only"]
            args[1:1] = flags + ["--disable", "shell_tool", "--disable", "unified_exec",
                                  "--disable", "apps", "--disable", "multi_agent_v2",
                                  "--disable", "skill_search", "--disable", "memories",
                                  "-c", 'web_search="disabled"', "-c", 'approval_policy="never"',
                                  "-c", "project_doc_max_bytes=0"]
        elif self.backend == "antigravity_cli":
            if json_stdin:
                args = [arg for arg in args if not arg.startswith("--print=")]
                for flag in ("-p", "--print", "--prompt"):
                    if flag in args:
                        index = args.index(flag)
                        del args[index:index + 2]
                args += ["--input-format", "stream-json"]
            required = ["--sandbox", "--disable-slash-commands"]
            if "--mode" not in args:
                required.append("--mode=plan")
            args[:0] = [flag for flag in required if flag not in args]
        return [self.executable, *args]

    def _read_only_codex_args(self):
        if not self.args or self.args[0] != "exec":
            return False
        flags = {"--skip-git-repo-check", "--json", "-", "--ephemeral", "--ignore-user-config",
                 "--ignore-rules", "{prompt}"}
        options = {"--sandbox": {"read-only"}, "-s": {"read-only"}, "--color": {"never", "auto"},
                   "--model": {"{model}"}, "-m": {"{model}"}, "--image": {"{image_path}"},
                   "-i": {"{image_path}"}}
        remaining = iter(self.args[1:])
        return all(arg in flags or (arg in options and next(remaining, None) in options[arg])
                   for arg in remaining)

    def _antigravity_args_safe(self):
        flags = {"--mode=plan", "--sandbox", "--disable-slash-commands", "--print={prompt}"}
        options = {"--model": {"{model}"}, "--mode": {"plan"}, "--output-format": {"text", "json", "stream-json"},
                   "-p": {"{prompt}"}, "--print": {"{prompt}"}, "--prompt": {"{prompt}"}}
        if self.preset["supports_vision"]:
            options["--image"] = {"{image_path}"}
        remaining = iter(self.args)
        return all(arg in flags or (arg in options and next(remaining, None) in options[arg])
                   for arg in remaining)

    def test(self, timeout=3):
        self.check_ready()
        version = "".join(self._run([self.executable, "--version"], None, timeout=timeout)).strip()
        if not version:
            raise AiError(tr("Could not read the answer CLI version."))
        return version.splitlines()[0][:120]

    def stream_answer(self, system_prompt, contents, model=None, cancel_event=None,
                      image_png_bytes=None, max_tokens=450, image_mime_type="image/png"):
        if cancel_event is not None and cancel_event.is_set():
            return
        if image_png_bytes is not None and not self.supports_vision:
            raise AiError(tr("The selected answer CLI does not support screen images."))
        # CLI prompts have no system channel. Keep the response-only instructions explicit.
        system_prompt = ("Answer from the supplied information only. Do not use tools, run commands, "
                         "read files, or browse. The attached image, if present, is input data.\n\n"
                         + system_prompt)
        conversation = "\n\n".join(
            "\n".join(part["text"] for part in turn["parts"] if "text" in part)
            for turn in contents
        )
        prompt = f"{system_prompt}\n\nConversation:\n{conversation}"
        image = None
        try:
            if image_png_bytes is not None:
                suffix = ".jpg" if image_mime_type == "image/jpeg" else ".png"
                with tempfile.NamedTemporaryFile(dir=GLib.get_user_runtime_dir(), suffix=suffix,
                                                 prefix="ekhfini-cli-image-", delete=False) as file:
                    image = Path(file.name)
                    os.fchmod(file.fileno(), 0o600)
                    file.write(image_png_bytes)
            encoded_prompt = prompt.encode("utf-8")
            # Linux limits a single argv entry to about 128 KiB on a 4 KiB-page system.
            # Antigravity's streaming stdin keeps long Unicode context intact.
            json_stdin = (self.backend == "antigravity_cli" and self.preset["stream_format"] == "jsonl"
                          and "stream-json" in self.args and len(encoded_prompt) >= _SAFE_LINUX_ARG_BYTES)
            values = {"prompt": "" if json_stdin else prompt, "system_prompt": system_prompt,
                      "model": model or self.model, "image_path": str(image) if image else ""}
            command = self._command(values, json_stdin=json_stdin)
            if json_stdin:
                event = {"event": "user", "message": {"content": prompt}}
                payload = (json.dumps(event, ensure_ascii=False) + "\n").encode("utf-8")
            else:
                payload = encoded_prompt if self.stdin_prompt else None
            chunks = self._run(command, payload, cancel_event)
            try:
                yield from self._answer_chunks(chunks)
            finally:
                chunks.close()
        except OSError:
            raise AiError(tr("Could not prepare the image for the answer CLI.")) from None
        finally:
            if image is not None:
                image.unlink(missing_ok=True)

    def _answer_chunks(self, chunks):
        if self.preset["stream_format"] == "text":
            yield from chunks
            return
        pending = ""
        for chunk in chunks:
            *lines, pending = (pending + chunk).split("\n")
            for line in lines:
                if text := _jsonl_text(line, self.preset["jsonl_text_keys"]):
                    yield text.replace("\0", "")
        if text := _jsonl_text(pending, self.preset["jsonl_text_keys"]):
            yield text.replace("\0", "")

    def generate_text(self, system_prompt, user_text, model=None, max_tokens=900, cancel_event=None):
        contents = [{"role": "user", "parts": [{"text": user_text}]}]
        answer = "".join(self.stream_answer(system_prompt, contents, model, cancel_event,
                                            max_tokens=max_tokens)).strip()
        if not answer and not (cancel_event is not None and cancel_event.is_set()):
            raise AiError(tr("The answer CLI returned no text."))
        return answer

    @staticmethod
    def _run(command, payload, cancel_event=None, timeout=90):
        deadline = monotonic() + timeout
        try:
            with tempfile.TemporaryDirectory(prefix="ekhfini-cli-") as cwd:
                with subprocess.Popen(command, stdin=subprocess.PIPE if payload is not None else subprocess.DEVNULL,
                                      stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, shell=False,
                                      cwd=cwd, start_new_session=True) as process:
                    completed = False
                    try:
                        completed = yield from CliStreamClient._pump(process, payload, cancel_event, deadline)
                    finally:
                        if not completed:
                            _stop_process(process)
        except OSError as error:
            if error.errno == errno.E2BIG:
                raise AiError(tr("This CLI command needs stdin to accept the full context.")) from None
            raise AiError(tr("Could not start the selected answer CLI.")) from None

    @staticmethod
    def _pump(process, payload, cancel_event, deadline):
        decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
        output_size = 0
        with selectors.DefaultSelector() as selector:
            os.set_blocking(process.stdout.fileno(), False)
            selector.register(process.stdout, selectors.EVENT_READ)
            if payload is not None:
                os.set_blocking(process.stdin.fileno(), False)
                selector.register(process.stdin, selectors.EVENT_WRITE)
                payload = memoryview(payload)
            while True:
                if cancel_event is not None and cancel_event.is_set():
                    return
                remaining = deadline - monotonic()
                if remaining <= 0:
                    raise AiError(tr("The answer CLI did not respond in time."))
                if not selector.get_map():
                    try:
                        code = process.wait(timeout=min(0.05, remaining))
                    except subprocess.TimeoutExpired:
                        continue
                    break
                for key, event in selector.select(min(0.05, remaining)):
                    if event == selectors.EVENT_WRITE:
                        try:
                            payload = payload[os.write(key.fd, payload):]
                        except BrokenPipeError:
                            payload = ()
                        if not payload:
                            selector.unregister(key.fileobj)
                            key.fileobj.close()
                    else:
                        chunk = os.read(key.fd, 16384)
                        output_size += len(chunk)
                        if output_size > _MAX_OUTPUT:
                            raise AiError(tr("The answer CLI returned too much output."))
                        if chunk:
                            if text := decoder.decode(chunk).replace("\0", ""):
                                yield text
                        else:
                            selector.unregister(key.fileobj)
        if code:
            raise AiError(tr("The answer CLI reported an error. Check its sign-in and settings."))
        if text := decoder.decode(b"", final=True).replace("\0", ""):
            yield text
        return True
