#!/usr/bin/env python3
from __future__ import annotations

import json
import os
import re
import stat
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _hook_utils import collect_paths, load_patterns, normalize_path


def _load_stock_role(allowlist_file: str) -> tuple[re.Pattern, re.Pattern]:
    marker = "(?#positive-scope)"
    try:
        lines = Path(allowlist_file).read_text(encoding="utf-8").splitlines()
        (expression,) = (
            line for raw in lines if (line := raw.strip()) and not line.startswith("#")
        )
        prefix, body = expression.split(marker)
        if not prefix.startswith("^(?!") or not body:
            raise ValueError
        # Scan tree components even across line breaks in a submitted spelling.
        return re.compile(prefix, re.DOTALL), re.compile(expression)
    except (OSError, ValueError, re.error):
        print("invalid stock allowlist policy", file=sys.stderr)
        raise SystemExit(1) from None


def _submitted_protection_view(path: str, workdir: str) -> str:
    root, *anchor = Path(workdir).parts
    if Path(path).anchor != root:
        return path

    parts = path[len(root):].split(os.sep)
    prefix = ((i, part) for i, part in enumerate(parts) if part not in ("", "."))
    end = 0
    for expected in anchor:
        i, part = next(prefix, (-1, ""))
        if part != expected:
            return path
        end = i + 1
    # Keep the spelling below the anchor intact for the exclusion scan.
    return os.sep.join(parts[end:]) or "."


def _path_views(path: str, workdir: str, resolved_workdir: str) -> tuple[list[str], list[str]]:
    if not path:
        raise ValueError
    expanded = os.path.expanduser(path)
    submitted = os.path.join(workdir, expanded)
    lexical = os.path.normpath(submitted)

    probe = submitted
    missing = []
    while True:
        try:
            # lstat distinguishes a dangling link from an absent name when walking back.
            os.lstat(probe)
            break
        except FileNotFoundError:
            probe, name = os.path.split(probe)
            if name in ("", ".", ".."):
                raise
            missing.append(name)
    if missing and not stat.S_ISDIR(os.stat(probe).st_mode):
        raise NotADirectoryError
    resolved = os.path.join(str(Path(probe).resolve(strict=True)), *reversed(missing))

    # Linux and Darwin can spell the same root with two slashes. Leave the
    # filesystem probe above on the original spelling and keep outside candidates unchanged.
    if (
        sys.platform in ("linux", "darwin")
        and lexical.startswith("//")
        and not workdir.startswith("//")
        and os.path.samefile("/", "//")
    ):
        expanded = expanded[1:]
        single_root = lexical[1:]
        if single_root == workdir or single_root.startswith(workdir.rstrip(os.sep) + os.sep):
            lexical = single_root

    protection = [_submitted_protection_view(expanded, workdir)]
    for view, anchor in ((lexical, workdir), (resolved, resolved_workdir)):
        anchor_prefix = anchor.rstrip(os.sep) + os.sep
        if view == anchor:
            protection.append(".")
        elif view.startswith(anchor_prefix):
            protection.append(view[len(anchor_prefix):])
        else:
            protection.append(view)

    candidates = list(dict.fromkeys((
        os.path.relpath(lexical, workdir), lexical,
        os.path.relpath(resolved, resolved_workdir), resolved,
    )))
    return protection, candidates


def main() -> int:
    if len(sys.argv) < 2:
        print("usage: validate-file-paths.py <allowlist-file>", file=sys.stderr)
        return 1

    allowlist_file = sys.argv[1]
    exclusion = None
    if os.path.basename(allowlist_file) in {"docs-release.regex", "executor.regex"}:
        exclusion, pattern = _load_stock_role(allowlist_file)
    else:
        pattern = load_patterns(allowlist_file)

    # Check for task-lease file in the same directory as the primary allowlist.
    # Fail open: if the lease file is malformed, log a warning and proceed
    # without lease enforcement. The lease is a scope restriction, not a
    # security boundary — the allowlist still enforces file-level security.
    lease_file = os.path.join(os.path.dirname(allowlist_file), ".task-lease.regex")
    lease_pattern = None
    if os.path.isfile(lease_file):
        try:
            lease_pattern = load_patterns(lease_file)
        except SystemExit:
            print(
                f"WARN: task-lease file could not be loaded: {lease_file}, proceeding without lease",
                file=sys.stderr,
            )
            lease_pattern = None

    tool_input = os.environ.get("TOOL_INPUT")
    if tool_input is None:
        print("TOOL_INPUT is not set", file=sys.stderr)
        return 1

    try:
        payload = json.loads(tool_input)
    except json.JSONDecodeError as exc:
        print(f"TOOL_INPUT is not valid JSON: {exc}", file=sys.stderr)
        return 1

    paths = []
    if isinstance(payload, str):
        paths.append(payload)
    else:
        collect_paths(payload, paths)

    if not paths:
        print("no file paths found in TOOL_INPUT", file=sys.stderr)
        return 1

    if exclusion is not None:
        try:
            workdir = os.getcwd()
            resolved_workdir = str(Path(workdir).resolve(strict=True))
        except (OSError, RuntimeError, ValueError):
            print("cannot resolve checker working directory", file=sys.stderr)
            return 1

    for path in paths:
        if not isinstance(path, str):
            continue
        if exclusion is None:
            candidates = normalize_path(path)
        else:
            try:
                views, candidates = _path_views(path, workdir, resolved_workdir)
            except (OSError, RuntimeError, ValueError):
                candidates = []
            else:
                if not all(
                    (match := exclusion.match(view)) is not None and match.end() == 0
                    for view in views
                ):
                    candidates = []
        allowlist_ok = False
        lease_ok = False
        # Break only when a candidate passes both gates; a candidate that
        # matches the allowlist but not the lease keeps searching for a
        # normalized form that satisfies both.
        for candidate in candidates:
            if pattern.match(candidate):
                allowlist_ok = True
                if lease_pattern is None or lease_pattern.match(candidate):
                    lease_ok = True
                    break
        if not allowlist_ok:
            print(
                f"file path not allowed: {path} (allowlist: {allowlist_file})",
                file=sys.stderr,
            )
            return 1
        if not lease_ok:
            print(
                f"file path blocked by task lease: {path} (lease: {lease_file})",
                file=sys.stderr,
            )
            return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
