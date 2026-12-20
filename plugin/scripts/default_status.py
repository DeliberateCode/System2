"""Read-only inspection of the shared choice for the installed Claude plugin."""

import json
from pathlib import Path
import sys


def main() -> int:
    if (not sys.flags.isolated or not sys.flags.no_site or not sys.dont_write_bytecode
            or sys.argv[1:] not in (["--format", "json"], ["--format=json"])):
        raise SystemExit("Usage: python3 -ISB default_status.py --format json")

    scripts = Path(__file__).resolve().parent
    sys.path.insert(0, str(scripts / "_system2_compiler"))
    from system2_compiler.selection import inspect_default

    result = inspect_default(str(scripts.parent), "claude-code")
    print(json.dumps(result))
    return int(result["configured"]["validity"] not in ("absent", "valid"))


if __name__ == "__main__":
    raise SystemExit(main())
