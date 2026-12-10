#!/usr/bin/env python3
"""Thin entrypoint to run System2 shared quality checks via the vendored compiler bundle."""
from __future__ import annotations

import os
import sys

_SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
_BUNDLE_DIR = os.path.join(_SCRIPT_DIR, "_system2_compiler")


def main(argv=None) -> int:
    if _BUNDLE_DIR not in sys.path:
        sys.path.insert(0, _BUNDLE_DIR)
    from system2_compiler.quality.cli import run_quality_cli

    return run_quality_cli(sys.argv[1:] if argv is None else argv)


if __name__ == "__main__":
    raise SystemExit(main())
