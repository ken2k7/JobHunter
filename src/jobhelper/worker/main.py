"""Entry point for the worker on the Helper's laptop."""

from __future__ import annotations

import argparse
from collections.abc import Sequence

from jobhelper import __version__


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="jobhelper-worker", description="Job Helper Worker")
    parser.add_argument("--version", action="version", version=__version__)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    build_parser().parse_args(argv)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
