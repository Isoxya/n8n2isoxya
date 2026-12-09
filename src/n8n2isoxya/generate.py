# -*- coding: utf-8 -*-
"""Build an Isoxya extension from normalised n8n integration metadata."""

import ast
import hashlib
import json
import re
import time
import zipfile
from pathlib import Path

from n8n2isoxya.metadata import MetadataError, parse

PROJECT_MEMBER = "project.json"
CHAT_MEMBER = "chat.json"
MANIFEST_MEMBER = "manifest.json"
ARCHIVE_FORMAT = "isoxya-project"
ARCHIVE_VERSION = 1
SCHEMA_VERSION = 1

ID_RE = re.compile(r"^[a-z][a-z0-9_]{1,39}$")
ACTION_ID_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,59}$")


def slug(name, fallback="n8n"):
    """``example_integration`` from ``Example Integration``."""
    text = re.sub(r"[^0-9a-z]+", "_", str(name or "").lower()).strip("_")
    if not text or not text[0].isalpha():
        text = (fallback + "_" + text).strip("_")
    return text[:40].rstrip("_") or fallback


def action_id(name, taken=()):
    """``Create_Item`` from ``Create Item``, unique within an extension."""
    words = re.sub(r"[^0-9A-Za-z]+", " ", str(name or "")).split()
    base = "_".join(word[:1].upper() + word[1:] for word in words) or "Action"
    base = base[:56]
    candidate, counter = base, 2
    lowered = {item.lower() for item in taken}
    while candidate.lower() in lowered:
        candidate = f"{base}_{counter}"
        counter += 1
    return candidate


def runtime_code(parameter_keys):
    """The Run_Python_Code body for one generated operation."""
    keys = json.dumps(list(parameter_keys))
    return '''import json
import os
import shlex
import subprocess
import urllib.error
import urllib.request

payload = {key: variables.get(key) for key in ''' + keys + '''}
command = str(variables.get("command") or "").strip()
text = ""
if command:
    args = shlex.split(command)
    if os.path.exists("/.flatpak-info"):
        args = ["flatpak-spawn", "--host"] + args
    done = subprocess.run(
        args, input=json.dumps(payload).encode("utf-8"),
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60)
    text = done.stdout.decode("utf-8", "replace")
    if done.returncode:
        detail = done.stderr.decode("utf-8", "replace")[:500]
        raise RuntimeError("n8n command failed: " + detail)
else:
    endpoint = str(variables.get("endpoint") or "").strip()
    if not endpoint:
        raise RuntimeError("No n8n endpoint was configured for this action.")
    headers = {"Content-Type": "application/json"}
    api_key = str(variables.get("api_key") or "").strip()
    if api_key:
        headers["Authorization"] = "Bearer " + api_key
    request = urllib.request.Request(
        endpoint, data=json.dumps(payload).encode("utf-8"),
        headers=headers, method="POST")
    with urllib.request.urlopen(request, timeout=60) as response:
        text = response.read().decode("utf-8", "replace")
try:
    variables["response"] = json.loads(text)
except Exception:
    variables["response"] = {"text": text}
'''


def _variable_type(kind):
    return {
        "text": "text",
        "number": "number",
        "integer": "integer",
        "boolean": "boolean",
        "select": "text",
    }.get(kind, "text")


def build(integration, *, name=None, version="0.1.0", author="",
          description=None, extension_id=None, operations=None):
    """Return ``(project_data, expected_filename)`` for one integration."""
    if not integration.get("normalized"):
        integration = parse(integration)
    display_name = str(name or integration["name"])
    ext_id = slug(extension_id or display_name)
    if not ID_RE.fullmatch(ext_id):
        raise MetadataError(f"Invalid extension id: {ext_id!r}")

    records, actions = [], []
    taken = set()
    selected = integration["operations"] if operations is None else operations
    for op in selected:
        action_name = action_id(op["name"], taken)
        taken.add(action_name)
        params = op["parameters"]
        keys = [item["key"] for item in params]
        for key in ("endpoint", "api_key", "command"):
            if key in keys:
                raise MetadataError(f"Generated input {key!r} collides with a parameter.")

        defaults = {"endpoint": op["endpoint"], "api_key": "", "command": op["command"]}
        descriptions = {
            "endpoint": "n8n endpoint or webhook URL.",
            "api_key": "Optional bearer token. Use a secret variable reference.",
            "command": "Optional local command to run instead of an HTTP call.",
        }
        overrides = {}
        for item in params:
            defaults[item["key"]] = item["default"]
            descriptions[item["key"]] = item["help"]
            override = {"label": item["label"]}
            if item["help"]:
                override["help"] = item["help"]
            if item["required"]:
                override["required"] = True
            if item["type"] == "select" and item["options"]:
                override["options"] = item["options"]
            overrides[item["key"]] = override

        inputs = ["endpoint", "api_key", "command"] + keys
        records.append({
            "name": action_name,
            "actions": [
                {"name": "Run_Python_Code", "code": runtime_code(keys)},
                {"name": "Return", "variables": "response"},
            ],
            "variables": defaults,
            "inputs": inputs,
            "input_descriptions": descriptions,
            "description": op["description"] or f"Runs n8n: {op['name']}",
        })
        actions.append({
            "id": action_name,
            "title": op["name"],
            "summary": op["description"] or f"Run the n8n {op['name']} operation.",
            "subflow": action_name,
            "params": overrides,
        })

    if not actions:
        raise MetadataError("The integration produced no actions.")
    if len(actions) > 100:
        raise MetadataError("An extension can hold at most 100 actions.")

    section = {
        "id": ext_id,
        "name": display_name,
        "version": str(version),
        "author": str(author),
        "description": str(description or integration["description"] or
                           f"Generated from n8n integration {integration['name']}."),
        "actions": actions,
    }
    for action in actions:
        if not ACTION_ID_RE.fullmatch(action["id"]):
            raise MetadataError(f"Invalid action id: {action['id']!r}")

    variables = []
    used = set()
    for record in records:
        for key, value in record["variables"].items():
            if key in used:
                continue
            used.add(key)
            variables.append({
                "name": key,
                "scope": "project",
                "kind": "declared",
                "type": "any",
                "value": value,
            })

    data = {
        "schema_version": SCHEMA_VERSION,
        "actions": [],
        "view_state": {},
        "variables": variables,
        "webdriver_config": {},
        "locked": False,
        "chat": [],
        "inputs": [],
        "outputs": [],
        "local_subflows": records,
        "extension": section,
    }
    # Generated code must parse before it can be installed.
    for record in records:
        ast.parse(record["actions"][0]["code"])
    return data, f"{ext_id}.isy"


def write_archive(path, data):
    """Write a minimal, valid Isoxya project archive."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    project = dict(data)
    project.pop("chat", None)
    chat_bytes = json.dumps([], indent=4).encode("utf-8")
    manifest = {
        "format": ARCHIVE_FORMAT,
        "version": ARCHIVE_VERSION,
        "schema_version": SCHEMA_VERSION,
        "created": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "files": [],
        "has_chat": False,
        "chat_sha256": hashlib.sha256(chat_bytes).hexdigest(),
    }
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(PROJECT_MEMBER,
                         json.dumps(project, indent=4).encode("utf-8"),
                         compress_type=zipfile.ZIP_DEFLATED)
        archive.writestr(CHAT_MEMBER, chat_bytes,
                         compress_type=zipfile.ZIP_DEFLATED)
        archive.writestr(MANIFEST_MEMBER,
                         json.dumps(manifest, indent=2).encode("utf-8"),
                         compress_type=zipfile.ZIP_DEFLATED)
    return target
