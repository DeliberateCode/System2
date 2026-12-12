"""Production entry point and compatibility facade for the vendored System2 compiler."""

import contextlib
import hashlib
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
from system2_compiler.ir import profiles as _ir_profiles  # noqa: E402
from system2_compiler.ir.conflicts import detect_conflicts  # noqa: E402

ORCHESTRATOR_RELPATH = _claude.ORCHESTRATOR_RELPATH
_copy_overlay_content = _claude._copy_overlay_content
_generate_lock = _claude._generate_lock
_makedirs_tracked = _claude._makedirs_tracked
_compute_stale_artifacts = _claude._compute_stale_artifacts
drift_check = _claude._drift_check
main = _plugin_adapter.main_composer_contract

_PROFILE_STORE_FNS = (
    "resolve_profile",
    "active_profile_for_lock",
    "create_profile",
    "edit_profile",
    "delete_profile",
    "save_profile_from_lock",
    "load_store",
    "unknown_profile_message",
)


@contextlib.contextmanager
def _sync_profile_store_defaults():
    """Bridge test-patched ``profiles.<fn>`` default store paths into ``_ir_profiles``."""
    profiles_mod = sys.modules.get("profiles")
    if profiles_mod is None or not hasattr(profiles_mod, "DEFAULT_STORE_PATH"):
        yield
        return
    saved = []
    try:
        for fn_name in _PROFILE_STORE_FNS:
            src_fn = getattr(profiles_mod, fn_name, None)
            dst_fn = getattr(_ir_profiles, fn_name, None)
            if src_fn is None or dst_fn is None or not dst_fn.__defaults__:
                continue
            src_defaults = src_fn.__defaults__ or ()
            dst_defaults = list(dst_fn.__defaults__)
            if len(src_defaults) == len(dst_defaults) and src_defaults != tuple(dst_defaults):
                saved.append((dst_fn, dst_fn.__defaults__))
                dst_fn.__defaults__ = tuple(src_defaults)
        yield
    finally:
        for dst_fn, orig_defaults in saved:
            dst_fn.__defaults__ = orig_defaults


def _run_profile_mutation(
    project_path: str,
    op: str,
    name: str,
    paths=None,
    adds=None,
    removes=None,
    force=False,
    lock_file=None,
) -> dict:
    with _sync_profile_store_defaults():
        return _cli._run_profile_mutation(
            project_path,
            op,
            name,
            paths=paths,
            adds=adds,
            removes=removes,
            force=force,
            lock_file=lock_file,
        )


def _activate_profile(
    base_path: str,
    project_path: str,
    profile_name: str,
    *,
    dry_run: bool = False,
    allow_newer_schema: bool = False,
) -> dict:
    """Activate a saved profile through the vendored compiler without mutating CLAUDE.md."""
    with _sync_profile_store_defaults():
        result = compose(
            base_path,
            [],
            project_path,
            dry_run=dry_run,
            allow_newer_schema=allow_newer_schema,
            profile=profile_name,
        )
    if result["errors"]:
        exit_code = _cli._classify_exit(result["errors"])
        result["exit_code"] = exit_code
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

    graph = result.graph
    overlay_info_for_lock: List[dict] = []
    pending_content_copies: List[Tuple[str, str, dict]] = []
    overlay_local_paths: Dict[str, str] = {}
    for oi in graph.overlay_inputs:
        manifest = oi.manifest
        name = manifest.get("name", "<unknown>")
        version = manifest.get("version", "")
        source_path = oi.source_path
        manifest_file = os.path.join(source_path, "system2.overlay.json")
        with open(manifest_file, "rb") as fh:
            manifest_hash = f"sha256:{hashlib.sha256(fh.read()).hexdigest()}"
        pending_content_copies.append((source_path, name, manifest))
        overlay_local_paths[name] = (
            source_path if dry_run else os.path.join(project_path, ".system2", "overlays", name)
        )
        overlay_info_for_lock.append({
            "name": name,
            "version": version,
            "source_path": source_path,
            "local_path": f".system2/overlays/{name}/",
            "manifest_hash": manifest_hash,
            "content_hash": "",
        })

    content_fingerprint, timestamp = _claude._compute_idempotency(
        graph, overlay_info_for_lock, project_path
    )
    ordered = _claude._ordered_from_ir(graph)
    contributions_applied = _claude._contributions_applied_from_ir(graph)
    overlay_info = [
        (
            oi.manifest.get("name", ""),
            oi.manifest.get("version", ""),
            overlay_local_paths.get(oi.manifest.get("name", ""), ""),
        )
        for oi in graph.overlay_inputs
    ]
    composed_orchestrator, _deferred = _claude._generate_claude_md(
        graph.base_template.text, ordered, overlay_info, timestamp=timestamp
    )
    lock = _claude._generate_lock(
        overlay_info_for_lock,
        contributions_applied,
        list(graph.warnings.semantic_tensions),
        graph.system2_version,
        timestamp=timestamp,
        content_fingerprint=content_fingerprint,
        degradation_report=_claude._build_degradation_report(graph),
    )
    auxiliary_agents: List[dict] = []
    for oi in graph.overlay_inputs:
        for aux in oi.manifest.get("contributions", {}).get("auxiliary_agents", []):
            auxiliary_agents.append({
                "name": aux.get("name", ""),
                "source_file": os.path.join(oi.source_path, aux.get("agent_file", "")),
            })

    report = _cli._build_compose_report(
        result,
        composed_orchestrator,
        target="claude-code",
        files_to_write=result.files_to_write,
    )
    return {
        "composed_orchestrator": composed_orchestrator,
        "lock": lock,
        "auxiliary_agents": auxiliary_agents,
        "overlay_content_dirs": overlay_local_paths,
        "pending_content_copies": pending_content_copies,
        "overlay_info_for_lock": overlay_info_for_lock,
        "valid_anchors_by_agent": graph.anchors.anchors_by_agent(),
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
