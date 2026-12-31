"""Shared plugin-root resolution and staged historical-base helpers for compiler evals."""

import json
import os
import shutil
from pathlib import Path

# evals/ -> compiler package root
_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
_COMPILER_ROOT = os.path.dirname(_THIS_DIR)


def _resolve_plugin_root() -> str:
    """Resolve the System2 plugin root portably (CI-/machine-independent)."""
    override = os.environ.get("SYSTEM2_PLUGIN_ROOT")
    if override:
        return os.path.abspath(override)
    return os.path.abspath(os.path.join(_COMPILER_ROOT, "..", "plugin"))


PLUGIN_ROOT = _resolve_plugin_root()
# The System2 repo root (parent of the plugin dir) — the anchor for read-only
# plugin fixtures/goldens the suite reuses.
PLUGIN_REPO_ROOT = os.path.dirname(PLUGIN_ROOT)


def _historical_base(parent: str) -> str:
    """Stage the live workflow inputs with the release recorded in the golden snapshots."""
    source = Path(PLUGIN_ROOT)
    base = Path(parent, "historical-base")
    (base / "skills").mkdir(parents=True)
    for name in ("agents", "allowlists", "schemas", "skills/run", "skills/deliberate-inquiry", "skills/init"):
        if (source / name).is_dir():
            shutil.copytree(source / name, base / name, ignore=shutil.ignore_patterns(".task-lease.regex"))
    if (source.parent / "CLAUDE.md").is_file():
        shutil.copyfile(source.parent / "CLAUDE.md", base.parent / "CLAUDE.md")
    manifest = ".claude-plugin/plugin.json"
    metadata = json.loads((source / manifest).read_text(encoding="utf-8"))
    metadata["version"] = "1.2.0"
    (base / manifest).parent.mkdir()
    (base / manifest).write_text(json.dumps(metadata, indent=2) + "\n", encoding="utf-8")
    return str(base)
