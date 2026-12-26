"""Resolve the System2 release from source or the selected base."""

import json
import re
from pathlib import Path

_SEMVER_RE = re.compile(
    r"(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)"
    r"(?:-(?:0|[1-9][0-9]*|[0-9]*[A-Za-z-][0-9A-Za-z-]*)"
    r"(?:\.(?:0|[1-9][0-9]*|[0-9]*[A-Za-z-][0-9A-Za-z-]*))*)?"
    r"(?:\+[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?"
)


class _ReleaseVersionError(ValueError):
    """The canonical source release authority cannot be used."""


def _read_source_version(repo_root: Path) -> str:
    authority = repo_root / "VERSION"
    try:
        if not authority.is_file():
            raise _ReleaseVersionError("Cannot read source VERSION: expected a regular file")
        version = authority.read_text(encoding="utf-8").strip()
    except (OSError, UnicodeError):
        raise _ReleaseVersionError("Cannot read source VERSION as UTF-8 text") from None
    if not _SEMVER_RE.fullmatch(version):
        raise _ReleaseVersionError("Cannot use source VERSION: expected one valid SemVer value")
    return version


def _resolve_system2_version(base_path: str) -> str:
    base = Path(base_path)
    package = Path(__file__).resolve().parent
    compiler = package.parent
    if (
        package.name == "system2_compiler"
        and compiler.name == "compiler"
        and (compiler / "pyproject.toml").is_file()
    ):
        source_base = compiler.parent / "plugin"
        try:
            canonical_base = source_base.is_dir() and base.samefile(source_base)
        except OSError:
            canonical_base = False
        if canonical_base:
            return _read_source_version(compiler.parent)

    manifest = base / ".claude-plugin" / "plugin.json"
    try:
        if not manifest.is_file():
            return "unknown"
        metadata = json.loads(manifest.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return "unknown"
    version = metadata.get("version") if isinstance(metadata, dict) else None
    return version if isinstance(version, str) and _SEMVER_RE.fullmatch(version) else "unknown"
