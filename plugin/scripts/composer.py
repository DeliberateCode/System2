"""Production entry point and compatibility facade for the vendored System2 compiler."""

import argparse
import os
import sys
from typing import Dict, List, Optional, Tuple

_SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
_BUNDLE_DIR = os.path.join(_SCRIPT_DIR, "_system2_compiler")

if _BUNDLE_DIR not in sys.path:
    sys.path.insert(0, _BUNDLE_DIR)

from system2_compiler import cli as _cli  # noqa: E402
from system2_compiler import ir as _ir  # noqa: E402
from system2_compiler import plugin_adapter as _plugin_adapter  # noqa: E402
from system2_compiler.backends import claude_code as _claude  # noqa: E402
from system2_compiler.ir.conflicts import detect_conflicts  # noqa: E402

ORCHESTRATOR_RELPATH = _claude.ORCHESTRATOR_RELPATH
_copy_overlay_content = _claude._copy_overlay_content
_generate_lock = _claude._generate_lock
_makedirs_tracked = _claude._makedirs_tracked
_compute_stale_artifacts = _claude._compute_stale_artifacts
_run_profile_mutation = _cli._run_profile_mutation
drift_check = _claude._drift_check


def main(argv: Optional[List[str]] = None) -> int:
    if argv is None:
        argv = sys.argv[1:]
    if _cli._uses_selection(argv):
        if not sys.flags.isolated or not sys.flags.no_site or not sys.dont_write_bytecode:
            raise SystemExit("Run the installed composer with python3 -ISB.")
        parser = argparse.ArgumentParser(add_help=False, allow_abbrev=False)
        parser.add_argument("--base", required=True)
        parser.add_argument("--project", required=True)
        roots, _ = parser.parse_known_args(argv)
        if (os.path.abspath(roots.base) != os.path.dirname(_SCRIPT_DIR)
                or os.path.abspath(roots.project) != os.getcwd()):
            raise SystemExit("Use the installed plugin as --base and the current project as --project.")
    return _plugin_adapter.main_composer_contract(argv)


def _activate_profile(
    base_path: str,
    project_path: str,
    profile_name: str,
    *,
    dry_run: bool = False,
    allow_newer_schema: bool = False,
) -> dict:
    """Activate a saved profile through the vendored compiler without mutating CLAUDE.md."""
    result = compose(
        base_path,
        [],
        project_path,
        dry_run=dry_run,
        allow_newer_schema=allow_newer_schema,
        profile=profile_name,
    )
    if result["errors"]:
        result["exit_code"] = _cli._classify_exit(result["errors"])
    else:
        result["exit_code"] = 0
    return result


def _write_outputs(
    project_path: str,
    orchestrator_md: str,
    lock: dict,
    auxiliary_agents: List[dict],
    overlay_content_dirs: Optional[dict] = None,
    *,
    pending_content_copies: Optional[List[Tuple[str, str, dict]]] = None,
    overlay_info_for_lock: Optional[List[dict]] = None,
    valid_anchors_by_agent: Optional[Dict[str, List[str]]] = None,
) -> List[str]:
    """Write composed Claude artifacts atomically into System2-owned storage."""
    del overlay_content_dirs
    return _claude._write_outputs(
        project_path,
        orchestrator_md,
        lock,
        auxiliary_agents,
        pending_content_copies=pending_content_copies,
        overlay_info_for_lock=overlay_info_for_lock,
        valid_anchors_by_agent=valid_anchors_by_agent,
    )


def compose(
    base_path: str,
    overlay_paths: List[str],
    project_path: str,
    *,
    dry_run: bool = False,
    allow_newer_schema: bool = False,
    profile: Optional[str] = None,
) -> dict:
    """Compose overlays through the vendored compiler without mutating CLAUDE.md."""
    result = _ir.compose(
        base_path,
        overlay_paths,
        project_path,
        profile=profile,
        dry_run=dry_run,
        allow_newer_schema=allow_newer_schema,
    )
    if result.graph is None:
        return {
            "composed_orchestrator": "",
            "lock": {},
            "auxiliary_agents": [],
            "overlay_content_dirs": {},
            "pending_content_copies": [],
            "overlay_info_for_lock": [],
            "valid_anchors_by_agent": {},
            "files_to_write": [],
            "report": result.report,
            "errors": list(result.errors),
        }

    prepared = _claude._prepare_emit(result.graph, project_path, dry_run=dry_run)
    report = _cli._build_compose_report(
        result,
        prepared["composed_orchestrator"],
        target="claude-code",
        files_to_write=result.files_to_write,
    )
    return {
        **prepared,
        "files_to_write": list(result.files_to_write),
        "report": report,
        "errors": [],
    }


def _uninstall(
    base_path: str,
    project_path: str,
    overlay_name: str,
    *,
    dry_run: bool = False,
    allow_newer_schema: bool = False,
) -> dict:
    """Remove a named overlay through the vendored Claude backend."""
    backend = _claude.ClaudeCodeBackend(base_path=base_path, compose_fn=_ir.compose)
    res = backend.uninstall(
        project_path,
        overlay_name,
        dry_run=dry_run,
        allow_newer_schema=allow_newer_schema,
    )
    return {
        "composed_orchestrator": res.preview,
        "lock": {},
        "auxiliary_agents": [],
        "removed": res.removed,
        "remaining": res.remaining,
        "artifacts_removed": res.artifacts_removed,
        "files_written": res.files_written,
        "files_to_write": res.files_written,
        "is_last_overlay": res.is_last_overlay,
        "injection_warnings": res.injection_warnings,
        "preview": res.preview,
        "report": {
            "uninstall": {
                "removed": res.removed,
                "remaining": res.remaining,
                "artifacts_removed": res.artifacts_removed,
            },
        },
        "errors": res.errors,
    }


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
