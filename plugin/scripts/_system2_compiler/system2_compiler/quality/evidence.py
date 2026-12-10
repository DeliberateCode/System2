"""Practical code-state capture and evidence freshness verification."""
from __future__ import annotations

import hashlib
import os
import subprocess
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from .models import CodeState

_IGNORED_DIRS = frozenset({
    ".git",
    "node_modules",
    ".venv",
    "venv",
    "__pycache__",
    ".pytest_cache",
    ".ruff_cache",
    ".mypy_cache",
    ".tox",
    ".nox",
    "dist",
    "build",
    "out",
    "coverage",
    ".nyc_output",
    ".stryker-tmp",
    "htmlcov",
    ".eggs",
})

_RELEVANT_EXTENSIONS = frozenset({
    ".py",
    ".pyi",
    ".ts",
    ".tsx",
    ".mts",
    ".cts",
    ".js",
    ".jsx",
    ".mjs",
    ".cjs",
    ".json",
    ".toml",
    ".yaml",
    ".yml",
    ".ini",
    ".cfg",
})

_RELEVANT_BASENAMES = frozenset({
    "pyproject.toml",
    "setup.py",
    "setup.cfg",
    "ruff.toml",
    ".ruff.toml",
    "mypy.ini",
    ".mypy.ini",
    "pyrightconfig.json",
    "pytest.ini",
    "tox.ini",
    ".coveragerc",
    "package.json",
    "package-lock.json",
    "pnpm-lock.yaml",
    "yarn.lock",
    "tsconfig.json",
    "eslint.config.js",
    "eslint.config.mjs",
    "eslint.config.cjs",
    ".eslintrc",
    ".eslintrc.json",
    ".eslintrc.js",
    ".eslintrc.cjs",
    ".eslintrc.yml",
    ".eslintrc.yaml",
    "biome.json",
    "biome.jsonc",
    ".prettierrc",
    ".prettierrc.json",
    "stryker.config.json",
    "stryker.config.mjs",
    "stryker.config.js",
    "vitest.config.ts",
    "vitest.config.js",
    "jest.config.ts",
    "jest.config.js",
    "jest.config.json",
})


def _run_git(project_root: str, args: Sequence[str]) -> Tuple[bool, str]:
    try:
        proc = subprocess.run(
            ["git", *args],
            cwd=project_root,
            capture_output=True,
            text=True,
            timeout=15,
        )
    except (OSError, subprocess.SubprocessError):
        return False, ""
    if proc.returncode != 0:
        return False, ""
    return True, proc.stdout


def _is_relevant_path(rel_posix: str, extra_relpaths: set) -> bool:
    if rel_posix in extra_relpaths:
        return True
    if rel_posix.startswith(".system2/reports/"):
        return False
    if rel_posix == ".system2/quality.json":
        return True
    basename = os.path.basename(rel_posix)
    if basename in _RELEVANT_BASENAMES:
        return True
    _, ext = os.path.splitext(basename)
    return ext.lower() in _RELEVANT_EXTENSIONS


def _iter_watched_files(
    project_root: str,
    extra_paths: Optional[Iterable[str]] = None,
) -> List[Tuple[str, str]]:
    """Return sorted ``(rel_posix, abs_path)`` pairs for relevant project files."""
    root_abs = os.path.abspath(project_root)
    extra_rel = set()
    for path in extra_paths or ():
        if not path:
            continue
        abs_p = path if os.path.isabs(path) else os.path.join(root_abs, path)
        try:
            rel = os.path.relpath(os.path.abspath(abs_p), root_abs).replace(os.sep, "/")
            if not rel.startswith(".."):
                extra_rel.add(rel)
        except ValueError:
            pass

    results: List[Tuple[str, str]] = []
    for dirpath, dirnames, filenames in os.walk(root_abs):
        rel_dir = os.path.relpath(dirpath, root_abs).replace(os.sep, "/")
        kept_dirs = []
        for dirname in sorted(dirnames):
            if dirname in _IGNORED_DIRS or dirname.endswith(".egg-info"):
                continue
            if rel_dir == ".system2" and dirname == "reports":
                continue
            child_abs = os.path.join(dirpath, dirname)
            if os.path.islink(child_abs):
                continue
            kept_dirs.append(dirname)
        dirnames[:] = kept_dirs

        for fn in sorted(filenames):
            abs_p = os.path.join(dirpath, fn)
            if os.path.islink(abs_p) or not os.path.isfile(abs_p):
                continue
            rel = os.path.relpath(abs_p, root_abs).replace(os.sep, "/")
            if _is_relevant_path(rel, extra_rel):
                results.append((rel, abs_p))

    results.sort(key=lambda item: item[0])
    return results


def _hash_files(file_pairs: Sequence[Tuple[str, str]]) -> str:
    digest = hashlib.sha256()
    for rel, abs_p in file_pairs:
        digest.update(rel.encode("utf-8"))
        digest.update(b"\0")
        try:
            with open(abs_p, "rb") as fh:
                while True:
                    chunk = fh.read(65536)
                    if not chunk:
                        break
                    digest.update(chunk)
        except OSError:
            digest.update(b"<unreadable>")
        digest.update(b"\0")
    return digest.hexdigest()


def capture_code_state(
    project_root: str,
    policy_sha256: str,
    config_files: Optional[Iterable[str]] = None,
) -> CodeState:
    """Capture current git + working-tree + relevant file + policy hashes."""
    root_abs = os.path.abspath(project_root)
    watched = _iter_watched_files(root_abs, extra_paths=config_files)
    watched_sha = _hash_files(watched)

    in_git, head_out = _run_git(root_abs, ["rev-parse", "HEAD"])
    if not in_git:
        # Check if inside a git repo without commits yet.
        is_work_tree, wt_out = _run_git(root_abs, ["rev-parse", "--is-inside-work-tree"])
        git_repo = is_work_tree and wt_out.strip() == "true"
        git_head = None
    else:
        git_repo = True
        git_head = head_out.strip() or None

    git_dirty: Optional[bool] = None
    tracked_diff_sha: Optional[str] = None
    untracked_sha: Optional[str] = None

    if git_repo:
        ok_status, status_out = _run_git(root_abs, ["status", "--porcelain"])
        if ok_status:
            status_lines = [line for line in status_out.splitlines() if line.strip()]
            git_dirty = len(status_lines) > 0

        if git_head is not None:
            ok_diff, diff_out = _run_git(root_abs, ["diff", "HEAD"])
            if ok_diff:
                tracked_diff_sha = hashlib.sha256(diff_out.encode("utf-8")).hexdigest()
        else:
            ok_diff, diff_out = _run_git(root_abs, ["diff"])
            if ok_diff:
                tracked_diff_sha = hashlib.sha256(diff_out.encode("utf-8")).hexdigest()

        ok_untracked, untracked_out = _run_git(
            root_abs, ["ls-files", "--others", "--exclude-standard"]
        )
        if ok_untracked:
            untracked_pairs: List[Tuple[str, str]] = []
            for rel in sorted(line.strip() for line in untracked_out.splitlines() if line.strip()):
                abs_p = os.path.join(root_abs, rel)
                if os.path.isfile(abs_p) and not os.path.islink(abs_p):
                    if not rel.replace("\\", "/").startswith(".system2/reports/"):
                        untracked_pairs.append((rel.replace("\\", "/"), abs_p))
            untracked_sha = _hash_files(untracked_pairs)

    return CodeState(
        git_repo=git_repo,
        git_head=git_head,
        git_dirty=git_dirty,
        tracked_diff_sha256=tracked_diff_sha,
        untracked_files_sha256=untracked_sha,
        watched_files_sha256=watched_sha,
        watched_file_count=len(watched),
        policy_sha256=policy_sha256,
    )


def verify_report_freshness(
    report: Dict[str, Any],
    project_root: str,
    current_policy_sha256: str,
    config_files: Optional[Iterable[str]] = None,
) -> Dict[str, Any]:
    """Verify whether a recorded quality report is still fresh against current code/config."""
    recorded = report.get("code_state")
    if not isinstance(recorded, dict):
        return {
            "fresh": False,
            "reasons": ["missing_code_state"],
            "recorded_code_state": None,
            "current_code_state": None,
        }

    current = capture_code_state(
        project_root,
        policy_sha256=current_policy_sha256,
        config_files=config_files,
    ).to_dict()

    reasons: List[str] = []
    if recorded.get("policy_sha256") != current.get("policy_sha256"):
        reasons.append("policy_changed")
    if recorded.get("git_head") != current.get("git_head"):
        reasons.append("git_head_changed")
    if recorded.get("tracked_diff_sha256") != current.get("tracked_diff_sha256"):
        reasons.append("tracked_working_tree_changed")
    if recorded.get("untracked_files_sha256") != current.get("untracked_files_sha256"):
        reasons.append("untracked_files_changed")
    if recorded.get("watched_files_sha256") != current.get("watched_files_sha256"):
        reasons.append("watched_files_changed")

    return {
        "fresh": len(reasons) == 0,
        "reasons": reasons,
        "recorded_code_state": recorded,
        "current_code_state": current,
    }
