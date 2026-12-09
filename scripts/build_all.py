#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Build one Isoxya extension per fetched n8n integration.

Large nodes are split into multiple extensions so each stays within Isoxya's
100-action limit. Only public metadata and generated code are written; no
credentials are embedded.
"""

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from n8n2isoxya.generate import build, slug, write_archive  # noqa: E402
from n8n2isoxya.metadata import MetadataError, load  # noqa: E402

MAX_ACTIONS = 100


def chunks(items, size):
    for start in range(0, len(items), size):
        yield items[start:start + size]


def build_one(source, destination, version, author):
    """Write one or more extension files; return their paths."""
    integration = load(source)
    base = slug(integration["name"])
    operations = integration["operations"]
    written = []
    parts = list(chunks(operations, MAX_ACTIONS))
    for index, part in enumerate(parts, 1):
        suffix = "" if len(parts) == 1 else f"_{index}"
        ext_id = base[:40 - len(suffix)].rstrip("_") + suffix
        display = integration["name"] if len(parts) == 1 else \
            f"{integration['name']} (Part {index})"
        data, filename = build(
            integration,
            name=display,
            version=version,
            author=author,
            description=integration["description"],
            extension_id=ext_id,
            operations=part,
        )
        target = Path(destination) / filename
        write_archive(target, data)
        written.append(target)
    return written


def main(argv=None):
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--integrations-dir", default="integrations")
    cli.add_argument("--output-dir", default="dist/extensions")
    cli.add_argument("--version", default="0.1.0")
    cli.add_argument("--author", default="Isoxya")
    cli.add_argument("--limit", type=int, default=0)
    args = cli.parse_args(argv)

    source_dir = Path(args.integrations_dir)
    target_dir = Path(args.output_dir)
    target_dir.mkdir(parents=True, exist_ok=True)
    files = sorted(source_dir.glob("*.json"))
    if args.limit:
        files = files[:args.limit]
    written, failed = [], []
    for source in files:
        try:
            result = build_one(source, target_dir, args.version, args.author)
        except (MetadataError, OSError, ValueError) as exc:
            failed.append(f"{source.name}: {exc}")
            continue
        written.extend(result)
    for item in failed:
        print(f"skip {item}", file=sys.stderr)
    for path in written:
        print(f"built {path.name}")
    print(f"built {len(written)} extensions from {len(files)} integrations")
    return 0 if written else 1


if __name__ == "__main__":
    raise SystemExit(main())
