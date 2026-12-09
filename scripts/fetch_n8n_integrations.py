#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Fetch official n8n integrations into this tool's metadata format.

One GitHub tree API call lists the nodes; each node's TypeScript description
is downloaded from raw.githubusercontent.com and parsed with a small,
tolerant scanner. The result is one JSON file per integration, ready for
``python -m n8n2isoxya <file>``.
"""

import argparse
import ast
import json
import re
import time
import urllib.error
import urllib.request
from pathlib import Path

DEFAULT_REPO = "n8n-io/n8n"
DEFAULT_REF = "master"
NODES_ROOT = "packages/nodes-base/nodes"
USER_AGENT = "n8n2isoxya/0.1 (metadata fetcher)"


class FetchError(RuntimeError):
    """A network or GitHub API failure."""


def request(url, token=None):
    headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=60) as response:
            return response.read().decode("utf-8", "replace")
    except (urllib.error.URLError, OSError) as exc:
        raise FetchError(f"Could not fetch {url}: {exc}") from exc


def fetch_tree(repo, ref, token=None):
    url = f"https://api.github.com/repos/{repo}/git/trees/{ref}?recursive=1"
    data = json.loads(request(url, token))
    if not isinstance(data, dict) or "tree" not in data:
        raise FetchError(f"Unexpected tree response: {str(data)[:200]}")
    return data


def raw_url(repo, ref, path):
    return f"https://raw.githubusercontent.com/{repo}/{ref}/{path}"


def matching_paths(tree, repo, ref):
    """Return ``(integration, node_name, path)`` for each official node file."""
    found = []
    pattern = re.compile(
        rf"^{re.escape(NODES_ROOT)}/([^/]+)/([A-Za-z0-9_]+\.node\.ts)$")
    for item in tree.get("tree", []):
        if item.get("type") != "blob":
            continue
        m = pattern.match(item.get("path", "").replace("\\", "/"))
        if m:
            integration, filename = m.groups()
            found.append((integration, filename[:-len(".node.ts")],
                          item["path"]))
    return sorted(set(found))


def description_object(source):
    """The text inside ``description: INodeTypeDescription = { ... }``."""
    m = re.search(r"description\s*:\s*INodeTypeDescription\s*=\s*\{", source)
    if not m:
        m = re.search(r"\bdescription\s*=\s*\{", source)
    if not m:
        return ""
    start = m.end() - 1
    return balanced(source, start, "{", "}")


def balanced(text, start, opening, closing):
    """Return the slice from ``start`` through the matching closing bracket."""
    depth = 0
    quote = None
    escaped = False
    for index in range(start, len(text)):
        char = text[index]
        if quote:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == quote:
                quote = None
            continue
        if char in ("'", '"', "`"):
            quote = char
        elif char == "/" and text[index:index + 2] == "//":
            end = text.find("\n", index)
            index = len(text) if end < 0 else end
        elif char == opening:
            depth += 1
        elif char == closing:
            depth -= 1
            if depth == 0:
                return text[start:index + 1]
    return ""


def string_value(text, key):
    for quote in ("'", '"'):
        m = re.search(rf"\b{re.escape(key)}\s*:\s*{quote}([^`{quote}]*){quote}", text)
        if m:
            return m.group(1)
    return ""


def literal_value(text):
    """Best-effort conversion of a TypeScript literal to a Python value."""
    value = text.strip().rstrip(",").strip()
    value = re.sub(r"\btrue\b", "True", value)
    value = re.sub(r"\bfalse\b", "False", value)
    value = re.sub(r"\bundefined\b", "None", value)
    value = value.replace("`", "'")
    value = re.sub(r"(\w+)\s*:", r"'\1':", value)
    value = re.sub(r",\s*([}\]])", r"\1", value)
    try:
        return ast.literal_eval(value)
    except (ValueError, SyntaxError, TypeError):
        return value.strip("'\"")


def field_value(text, key, default=None):
    m = re.search(rf"\b{re.escape(key)}\s*:\s*", text)
    if not m:
        return default
    rest = text[m.end():]
    if rest.startswith(("[", "{")):
        return literal_value(balanced(rest, 0, rest[0], "]" if rest[0] == "[" else "}"))
    quote = rest[:1]
    if quote in ("'", '"', "`"):
        end = rest.find(quote, 1)
        return rest[1:end] if end > 0 else rest[1:]
    end = len(rest)
    for marker in (",", "\n", "}"):
        found = rest.find(marker)
        if found >= 0:
            end = min(end, found)
    return literal_value(rest[:end])


def top_level_items(text, opening="[", closing="]"):
    """Top-level object or literal slices inside an array."""
    inner = balanced(text, text.find(opening), opening, closing)
    if not inner:
        return []
    inner = inner[1:-1]
    items = []
    depth = 0
    quote = None
    escaped = False
    start = 0
    for index, char in enumerate(inner):
        if quote:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == quote:
                quote = None
            continue
        if char in ("'", '"', "`"):
            quote = char
        elif char in "[{(":
            depth += 1
        elif char in "]})":
            depth -= 1
        elif char == "," and depth == 0:
            item = inner[start:index].strip()
            if item:
                items.append(item)
            start = index + 1
    last = inner[start:].strip()
    if last:
        items.append(last)
    return items


def parse_options(property_text):
    m = re.search(r"\boptions\s*:\s*\[", property_text)
    if not m:
        return []
    options = []
    for item in top_level_items(property_text[m.end() - 1:]):
        if not item.startswith("{"):
            continue
        name = string_value(item, "name")
        value = field_value(item, "value", name)
        if isinstance(value, (dict, list)) or value is None:
            continue
        options.append({"name": name or str(value), "value": str(value)})
    return options


def parse_properties(block, extras=None):
    """Parse an n8n ``properties`` array into our parameter shape."""
    m = re.search(r"\bproperties\s*:\s*\[", block)
    if not m:
        return []
    result = []
    for item in top_level_items(block[m.end() - 1:]):
        if item.startswith("..."):
            name = item[3:].strip()
            resolved = (extras or {}).get(name)
            if isinstance(resolved, list):
                result.extend(resolved)
            elif isinstance(resolved, dict):
                result.append(resolved)
            continue
        if not item.startswith("{"):
            continue
        name = string_value(item, "name")
        if not name:
            continue
        result.append({
            "name": name,
            "displayName": string_value(item, "displayName") or name,
            "type": string_value(item, "type") or "string",
            "description": string_value(item, "description"),
            "required": bool(field_value(item, "required", False)),
            "default": field_value(item, "default", ""),
            "options": parse_options(item),
        })
    return result


def parse_extras(source):
    """Exported property arrays in ``descriptions/*.ts`` files."""
    extras = {}
    for m in re.finditer(r"export\s+const\s+(\w+)\s*(?::[^=]+)?=\s*\[", source):
        name = m.group(1)
        block = m.group(0)
        items = top_level_items(source[m.start() + len(block) - 1:])
        props = []
        for item in items:
            if not item.startswith("{"):
                continue
            key = string_value(item, "name")
            if not key:
                continue
            props.append({
                "name": key,
                "displayName": string_value(item, "displayName") or key,
                "type": string_value(item, "type") or "string",
                "description": string_value(item, "description"),
                "required": bool(field_value(item, "required", False)),
                "default": field_value(item, "default", ""),
                "options": parse_options(item),
            })
        extras[name] = props
    return extras


def operations_from(properties):
    """Use n8n's operation options to make one operation per choice."""
    operations = []
    for prop in properties:
        if prop["name"] not in ("operation", "action"):
            continue
        for option in prop["options"]:
            operations.append({
                "name": option["name"],
                "description": prop["description"],
                "parameters": [
                    dict(item) for item in properties
                    if item["name"] not in ("operation", "action")
                ],
            })
    return operations


def build_metadata(integration, node_name, sources, extras):
    """Turn the fetched TypeScript sources into our metadata JSON."""
    node_source = sources.get(f"{node_name}.node.ts", "")
    block = description_object(node_source)
    if not block:
        return None
    name = string_value(block, "displayName") or node_name
    description = string_value(block, "description")
    combined_extras = {}
    for array_name, values in extras.items():
        combined_extras[array_name] = values
        for prop in values:
            combined_extras[prop["name"]] = prop
    properties = parse_properties(block, combined_extras)
    operations = operations_from(properties)
    if not operations:
        operations = [{
            "name": name,
            "description": description,
            "parameters": [dict(item) for item in properties],
        }]
    return {
        "name": name,
        "description": description,
        "source": f"{NODES_ROOT}/{integration}/{node_name}.node.ts",
        "operations": operations,
    }


def fetch_all(repo, ref, token, output_dir, limit, skip_existing, sleep):
    tree = fetch_tree(repo, ref, token)
    nodes = matching_paths(tree, repo, ref)
    if limit:
        nodes = nodes[:limit]
    written, failed = [], []
    cache = {}
    for index, (integration, node_name, path) in enumerate(nodes, 1):
        target = output_dir / f"{integration}.json"
        if skip_existing and target.exists():
            continue
        try:
            source = request(raw_url(repo, ref, path), token)
            sources = {f"{node_name}.node.ts": source}
            extras = {}
            for item in tree.get("tree", []):
                item_path = item.get("path", "")
                if (item.get("type") == "blob"
                        and item_path.startswith(f"{NODES_ROOT}/{integration}/descriptions/")
                        and item_path.endswith(".ts")):
                    key = item_path.rsplit("/", 1)[-1]
                    if key not in cache:
                        cache[key] = request(raw_url(repo, ref, item_path), token)
                    extras.update(parse_extras(cache[key]))
            metadata = build_metadata(integration, node_name, sources, extras)
            if not metadata:
                raise FetchError("No node description found")
            target.write_text(
                json.dumps(metadata, indent=2, ensure_ascii=False) + "\n",
                encoding="utf-8")
            written.append(target)
        except (FetchError, ValueError, OSError, KeyError) as exc:
            failed.append(f"{integration}: {exc}")
        if sleep:
            time.sleep(sleep)
        if index % 25 == 0:
            print(f"processed {index}/{len(nodes)}")
    return written, failed


def main(argv=None):
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("-o", "--output-dir", default="integrations",
                     help="Directory for generated JSON metadata")
    cli.add_argument("--repo", default=DEFAULT_REPO)
    cli.add_argument("--ref", default=DEFAULT_REF)
    cli.add_argument("--token", default=None,
                     help="GitHub token (or GITHUB_TOKEN env var)")
    cli.add_argument("--limit", type=int, default=0,
                     help="Only fetch the first N integrations")
    cli.add_argument("--skip-existing", action="store_true")
    cli.add_argument("--sleep", type=float, default=0.0,
                     help="Seconds to wait between files")
    args = cli.parse_args(argv)
    import os
    token = args.token or os.environ.get("GITHUB_TOKEN")
    directory = Path(args.output_dir)
    directory.mkdir(parents=True, exist_ok=True)
    try:
        written, failed = fetch_all(
            args.repo, args.ref, token, directory,
            args.limit, args.skip_existing, args.sleep)
    except (FetchError, ValueError) as exc:
        cli.error(str(exc))
        return 2
    print(f"wrote {len(written)} integrations to {directory}")
    if failed:
        # n8n contains node formats this scanner cannot read. They are skipped;
        # a partial catalog is still useful and must not fail the workflow.
        print(f"skipped: {len(failed)}")
        for item in failed[:20]:
            print(" ", item)
    return 0 if written else 1


if __name__ == "__main__":
    raise SystemExit(main())
