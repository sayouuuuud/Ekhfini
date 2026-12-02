"""Read and update the Phase 3 config, retaining fields owned by other clients."""
from copy import deepcopy
import json
import math
import os
from pathlib import Path
import re
import tempfile

from .language import tr

from gi.repository import GLib

BUILTINS = ("Interview", "Work", "Off")
SELF = {"id": "self", "type": "app_id", "pattern": "io.local.StealthHUD", "locked": True}
CONTRACTS = Path(__file__).resolve().parents[2] / "contracts"
SCHEMA = json.loads((CONTRACTS / "config.schema.json").read_text(encoding="utf-8"))
DEFAULTS = json.loads((CONTRACTS / "config.example.json").read_text(encoding="utf-8"))
DEFAULTS["notes"] = []
DEFAULTS["profiles"]["Interview"]["rules"] = [SELF]


class ConfigError(ValueError):
    pass


def _merge(current, patch):
    result = deepcopy(current)
    for key, value in patch.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = _merge(result[key], value)
        else:
            result[key] = deepcopy(value)
    return result


def _check(value, spec, name):
    if "$ref" in spec:
        spec = SCHEMA["$defs"][spec["$ref"].split("/")[-1]]
    if "anyOf" in spec:
        for option in spec["anyOf"]:
            try:
                _check(value, option, name)
                return
            except ConfigError:
                pass
        raise ConfigError(f"Invalid value for {name}.")
    kind = spec.get("type")
    if kind:
        types = {"object": (dict,), "array": (list,), "string": (str,), "null": (type(None),),
                 "boolean": (bool,), "number": (int, float), "integer": (int,)}
        if type(value) not in types[kind]:
            raise ConfigError(f"{name} must be {kind}.")
    if "const" in spec and (type(value) is not type(spec["const"]) or value != spec["const"]):
        raise ConfigError(f"Unsupported value for {name}.")
    if "enum" in spec and value not in spec["enum"]:
        raise ConfigError(f"Unsupported value for {name}.")
    if isinstance(value, str):
        if ("\0" in value or not spec.get("minLength", 0) <= len(value) <= spec.get("maxLength", math.inf)
                or "pattern" in spec and not re.search(spec["pattern"], value)):
            raise ConfigError(f"Invalid text for {name}.")
    if type(value) in (int, float) and not spec.get("minimum", -math.inf) <= value <= spec.get("maximum", math.inf):
        raise ConfigError(f"{name} is outside the supported range.")
    if isinstance(value, dict):
        if any(key not in value for key in spec.get("required", ())):
            raise ConfigError(f"Missing required field in {name}.")
        for key, item in value.items():
            if "propertyNames" in spec:
                _check(key, spec["propertyNames"], f"{name} name")
            child = spec.get("properties", {}).get(key, spec.get("additionalProperties"))
            if isinstance(child, dict):
                _check(item, child, f"{name}.{key}")
    if isinstance(value, list) and "items" in spec:
        for item in value:
            _check(item, spec["items"], name)


def validate_rule(rule):
    _check(rule, SCHEMA["$defs"]["rule"], "rule")
    if rule["type"] == "title_regex" or (rule["type"] == "title" and rule.get("match") == "regex"):
        flags = GLib.RegexCompileFlags.CASELESS if rule.get("ignore_case") else 0
        try:
            GLib.Regex.new(rule["pattern"], flags, 0)
        except GLib.Error as error:
            raise ConfigError(tr("Invalid title regular expression.")) from error
    return rule


def normalize(data):
    _check(data, SCHEMA, "configuration")
    result = _merge(DEFAULTS, data)
    if result["active_profile"] not in result["profiles"]:
        raise ConfigError(tr("The active profile does not exist."))
    for profile in result["profiles"].values():
        for rule in profile["rules"]:
            validate_rule(rule)
    padding = result["teleprompter"]["padding_px"]
    if any(type(n) is not int or not 0 <= n <= 256 for n in padding.values()):
        raise ConfigError(tr("Invalid teleprompter padding."))
    return result


def _check_locked(before, after):
    for name, profile in before["profiles"].items():
        current_rules = after["profiles"].get(name, {}).get("rules", [])
        for rule in profile["rules"]:
            if rule.get("locked") and rule not in current_rules:
                raise ConfigError(tr("A locked rule cannot be changed or removed."))


class ConfigStore:
    def __init__(self, directory=None):
        self.directory = Path(directory or Path(GLib.get_user_config_dir()) / "stealth-hud")
        self.path = self.directory / "config.json"

    def load(self):
        try:
            with self.path.open(encoding="utf-8") as stream:
                return normalize(json.load(stream))
        except FileNotFoundError:
            return normalize({})
        except (UnicodeError, json.JSONDecodeError) as error:
            raise ConfigError(tr("The configuration file is not valid UTF-8 JSON.")) from error

    def update(self, change):
        previous = self.load()
        updated = deepcopy(previous)
        change(updated)
        if any(name not in updated["profiles"] for name in BUILTINS):
            raise ConfigError(tr("Built-in profiles cannot be removed."))
        updated = normalize(updated)
        updated["teleprompter"].pop("visible", None)
        _check_locked(previous, updated)
        self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        fd, temporary = tempfile.mkstemp(prefix=".config-", dir=self.directory)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                json.dump(updated, stream, ensure_ascii=False, indent=2, allow_nan=False)
                stream.write("\n")
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, self.path)
        finally:
            Path(temporary).unlink(missing_ok=True)
        return updated

    def patch(self, patch):
        return self.update(lambda current: current.update(_merge(current, patch)))
