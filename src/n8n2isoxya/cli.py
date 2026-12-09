# -*- coding: utf-8 -*-
"""Command line entry point for the n8n extension generator."""

import argparse
from pathlib import Path

from n8n2isoxya import __version__
from n8n2isoxya.generate import build, write_archive
from n8n2isoxya.metadata import MetadataError, load


def parser():
    cli = argparse.ArgumentParser(
        prog="n8n2isoxya",
        description="Generate an Isoxya extension from n8n integration metadata.",
    )
    cli.add_argument("input", help="JSON file describing the n8n integration")
    cli.add_argument("-o", "--output", help="Output .isy path (default: <id>.isy)")
    cli.add_argument("--name", help="Extension display name")
    cli.add_argument("--id", dest="extension_id", help="Extension id (lowercase)")
    cli.add_argument("--version", default="0.1.0", help="Extension version")
    cli.add_argument("--author", default="", help="Extension author")
    cli.add_argument("--description", help="Extension description")
    cli.add_argument("--print-path", action="store_true",
                     help="Print the generated file path on success")
    cli.add_argument("--tool-version", action="version", version=__version__)
    return cli


def main(argv=None):
    args = parser().parse_args(argv)
    try:
        integration = load(args.input)
        data, default_name = build(
            integration,
            name=args.name,
            version=args.version,
            author=args.author,
            description=args.description,
            extension_id=args.extension_id,
        )
        output = Path(args.output or default_name)
        write_archive(output, data)
    except (MetadataError, OSError) as exc:
        parser().error(str(exc))
        return 2
    if args.print_path:
        print(output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
