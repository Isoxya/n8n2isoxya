# -*- coding: utf-8 -*-
"""Read n8n integration metadata into a small, stable shape."""

import json
import re
from pathlib import Path

RESERVED_INPUTS = frozenset({
    "id", "name", "children", "collapsed", "graph_pos", "save_to",
})
TYPE_NAMES = {
    "string": "text",
    "text": "text",
    "multiline": "text",
    "number": "number",
    "float": "number",
    "integer": "integer",
    "int": "integer",
    "boolean": "boolean",
    "bool": "boolean",
    "options": "select",
    "list": "text",
    "collection": "text",
    "object": "text",
    "json": "text",
    "dateTime": "text",
    "password": "text",
    "hidden": "text",
    "color": "text",
}


class MetadataError(ValueError):
    """The input is not usable integration metadata."""


SENSITIVE_NAME = re.compile(
    r"api[_-]?key|token|password|passwd|secret|credential|authorization|passphrase",
    re.IGNORECASE,
)


def sensitive_name(name):
    """Whether a parameter name denotes a credential rather than user data."""
    return bool(SENSITIVE_NAME.search(_text(name)))


def _text(value, default=""):
    if value is None:
        return default
    return str(value)


def _as_bool(value):
    if isinstance(value, bool):
        return value
    return str(value or "").strip().lower() in ("1", "true", "yes", "on")


def safe_input_name(name):
    """An Isoxya subflow input name that cannot collide with reserved keys."""
    key = re.sub(r"[^0-9A-Za-z_]+", "_", _text(name)).strip("_") or "value"
    if not key[0].isalpha():
        key = "n8n_" + key
    if key in RESERVED_INPUTS or key.startswith("retry_"):
        key = "n8n_" + key
    return key[:60]


def default_value(param, kind):
    """A JSON-safe default for one parameter."""
    if "default" in param:
        value = param["default"]
    elif kind == "boolean":
        value = False
    elif kind == "integer":
        value = 0
    elif kind == "number":
        value = 0.0
    elif kind == "select":
        options = param.get("options") or []
        value = options[0] if options else ""
    else:
        value = ""
    if isinstance(value, (dict, list)):
        return json.loads(json.dumps(value))
    if kind == "boolean":
        return _as_bool(value)
    if kind == "integer":
        try:
            return int(value)
        except (TypeError, ValueError):
            return 0
    if kind == "number":
        try:
            return float(value)
        except (TypeError, ValueError):
            return 0.0
    return _text(value)


def normalise_param(raw, taken):
    """Turn one n8n property into our parameter shape."""
    if not isinstance(raw, dict):
        raise MetadataError("A parameter must be an object.")
    name = _text(raw.get("name") or raw.get("id") or raw.get("key"))
    if not name.strip():
        raise MetadataError("A parameter has no name.")
    key = safe_input_name(name)
    base = key
    counter = 2
    while key in taken:
        key = f"{base}_{counter}"
        counter += 1
    taken.add(key)

    declared = _text(raw.get("type")).lower() or "text"
    kind = TYPE_NAMES.get(declared, "text")
    options = []
    for item in raw.get("options") or []:
        if isinstance(item, str):
            options.append(item)
        elif isinstance(item, dict):
            value = item.get("value")
            if value is not None:
                options.append(_text(value))
    if kind == "select" and not options:
        kind = "text"
    label = _text(raw.get("displayName") or raw.get("label") or name)
    help_text = _text(raw.get("description") or raw.get("help"))
    value = default_value(raw, kind)
    if sensitive_name(name):
        # Never carry a credential value into a generated extension.
        value = {"boolean": False, "integer": 0, "number": 0.0}.get(kind, "")
        required = True
        if "at run time" not in help_text.lower():
            help_text = (help_text + " " if help_text else "") + \
                "Provide this value at run time."
    else:
        required = _as_bool(raw.get("required"))
    return {
        "key": key,
        "source": name,
        "label": label,
        "help": help_text,
        "type": kind,
        "required": required,
        "default": value,
        "options": options,
    }


def normalise_operation(raw, taken):
    if not isinstance(raw, dict):
        raise MetadataError("An operation must be an object.")
    name = _text(raw.get("displayName") or raw.get("name") or raw.get("id"))
    if not name.strip():
        raise MetadataError("An operation has no name.")
    properties = raw.get("parameters")
    if properties is None:
        properties = raw.get("properties") or []
    if not isinstance(properties, list):
        raise MetadataError(f"Operation {name!r}: parameters must be a list.")
    params = []
    used = set()
    for item in properties:
        params.append(normalise_param(item, used))
    return {
        "name": name,
        "description": _text(raw.get("description") or raw.get("summary")),
        "endpoint": _text(raw.get("endpoint") or raw.get("url")),
        "command": _text(raw.get("command")),
        "parameters": params,
    }


def parse(data):
    """Normalise an integration description loaded from JSON."""
    if not isinstance(data, dict):
        raise MetadataError("The integration file must contain an object.")

    name = _text(data.get("name") or data.get("displayName") or data.get("id"))
    if not name.strip():
        raise MetadataError("The integration has no name.")

    operations = data.get("operations")
    if operations is None:
        operations = data.get("actions")
    if operations is None and (data.get("properties") or data.get("parameters")):
        operations = [data]
    if not isinstance(operations, list) or not operations:
        raise MetadataError("The integration has no operations.")

    taken = set()
    return {
        "normalized": True,
        "name": name,
        "description": _text(data.get("description") or data.get("summary")),
        "operations": [normalise_operation(item, taken) for item in operations],
    }


def load(path):
    """Read an integration file and return its normalised shape."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise MetadataError(f"Could not read {path}: {exc}") from exc
    return parse(data)
