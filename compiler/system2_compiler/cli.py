"""The ``system2`` CLI — full lifecycle parity with the frozen ``composer.py``."""

import argparse
import json
import os
import shutil
import sys
import tempfile
from contextlib import ExitStack
from typing import List, Optional, Tuple

from system2_compiler import ir, selection
from system2_compiler.channel_version import _ReleaseVersionError
from system2_compiler.ir import manifest, profiles as ir_profiles
from system2_compiler.ir.graph import System2Graph
from system2_compiler.backends._guidance import supports_overlay_scope
from system2_compiler.backends.base import Backend, DoctorReport, UninstallResult, validate_project_target
from system2_compiler.backends.claude_code import ClaudeCodeBackend
from system2_compiler.backends.pi import PiBackend
from system2_compiler.backends.codex import CodexBackend
from system2_compiler.backends.antigravity import AntigravityBackend

__all__ = ["main"]

_TARGETS = ("claude-code", "pi", "codex", "antigravity")
_VERBS = ("compile", "uninstall", "doctor", "from-lock", "profile", "quality")

# These declared contribution types are deferred by the CLI report.
_DEFERRED_SUFFIXES = (".tools", ".hooks")


def _backend_for(target: str, base_path: str, *, workspace: bool = False) -> Backend:
    """Construct the active backend, injecting ``base_path``/``compose_fn``."""
    if target == "claude-code":
        if workspace:
            raise ValueError("--workspace is only available for Codex, Pi, and Antigravity")
        return ClaudeCodeBackend(base_path=base_path, compose_fn=ir.compose)
    if target == "pi":
        return PiBackend(base_path=base_path, compose_fn=ir.compose, workspace=workspace)
    if target == "codex":
        return CodexBackend(base_path=base_path, compose_fn=ir.compose, workspace=workspace)
    if target == "antigravity":
        return AntigravityBackend(base_path=base_path, compose_fn=ir.compose, workspace=workspace)
    raise ValueError(f"unknown target {target!r}")


# Oracle-shaped report reconstruction (byte-parity with composer.py)

def _scope_applied(scope: str, target: str) -> bool:
    if target != "claude-code":
        return supports_overlay_scope(scope)
    return not scope.endswith(_DEFERRED_SUFFIXES)


def _contributions_applied(graph: System2Graph, target: str) -> dict:
    """Report only contributions lowered by the selected backend."""
    applied: dict = {}
    for (type_path, _target), records in graph.contributions.scopes.items():
        if not _scope_applied(type_path, target):
            continue
        ids = []
        for rec in records:
            contrib = rec.raw
            cid = (
                contrib.get("id")
                or contrib.get("name")
                or contrib.get("tool")
                or ""
            )
            if cid:
                ids.append(cid)
        if ids:
            if target == "claude-code":
                applied[type_path] = ids  # Preserve the frozen oracle's report shape.
            else:
                applied.setdefault(type_path, []).extend(ids)
    return applied


def _deferred(graph: System2Graph, target: str) -> dict:
    """Reconstruct ``report.deferred`` (per deferred scope, contribution count)."""
    deferred: dict = {}
    for (type_path, _target), records in graph.contributions.scopes.items():
        if not _scope_applied(type_path, target):
            deferred[type_path] = deferred.get(type_path, 0) + len(records)
    return deferred


def _composed_lines(claude_md_text: str) -> int:
    return claude_md_text.count("\n") + 1


def _build_compose_report(
    result,
    claude_md_text: str,
    *,
    target: str = "claude-code",
    files_to_write: Optional[List[str]] = None,
) -> dict:
    """Build a Claude-oracle report or a truthful target-native report."""
    graph = result.graph
    report = {
        "overlays": [
            {"name": ov["name"], "version": ov["version"]}
            for ov in result.report.get("overlays", [])
        ],
        "contributions_applied": _contributions_applied(graph, target),
        "deferred": _deferred(graph, target),
        "injection_warnings": list(result.warnings.injection),
        "validation_warnings": list(result.warnings.validation),
        "conflicts": result.report.get("conflicts", {}),
    }
    if target == "claude-code":
        composed_lines = _composed_lines(claude_md_text)
        report["composed_lines"] = composed_lines
    else:
        report["target"] = target
        if report["deferred"]:
            report["validation_warnings"].append(
                f"{target} does not apply these overlay contributions: "
                + ", ".join(sorted(report["deferred"]))
            )
    report["files_to_write"] = list(
        result.files_to_write if files_to_write is None else files_to_write
    )
    if target == "claude-code" and composed_lines > 500:
        report["size_warning"] = (
            f"Composed orchestrator (.system2/claude-code/orchestrator.md) is {composed_lines} lines "
            f"(exceeds 500-line threshold)."
        )
    if "profile" in result.report:
        report["profile"] = result.report["profile"]
    return report


def _render_composed_text(graph: System2Graph, backend: Backend) -> str:
    """Render the composed Claude orchestrator text without writing into the project."""
    if backend.name != "claude-code":
        return ""
    tmp = tempfile.mkdtemp(prefix="system2-render-")
    try:
        backend.emit(graph, tmp)
        orchestrator_path = os.path.join(tmp, ".system2", "claude-code", "orchestrator.md")
        if os.path.isfile(orchestrator_path):
            with open(orchestrator_path, "r", encoding="utf-8") as fh:
                return fh.read()
        return ""
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# Preserve the frozen oracle's warning order.

def _emit_stderr_warnings(report: dict) -> None:
    """Emit all warning categories to stderr (verbatim from ``composer._emit_stderr_warnings``)."""
    if "size_warning" in report:
        sys.stderr.write(f"  WARNING: {report['size_warning']}\n")
    for vw in report.get("validation_warnings", []):
        sys.stderr.write(f"  WARNING: {vw}\n")
    for iw in report.get("injection_warnings", []):
        sys.stderr.write(f"  WARNING: {iw}\n")
    conflicts = report.get("conflicts", {})
    if conflicts.get("semantic_tensions"):
        sys.stderr.write("Semantic tensions (warnings):\n")
        for st in conflicts["semantic_tensions"]:
            sys.stderr.write(f"  WARNING: {st['message']}\n")


def _emit_error(msg: str, fmt: str) -> None:
    """Emit a single error (verbatim from ``composer._emit_error``)."""
    if fmt == "json":
        sys.stdout.write(json.dumps({"status": "error", "message": msg}) + "\n")
    else:
        sys.stderr.write(f"ERROR: {msg}\n")


def _classify_exit(errors: List[str]) -> int:
    """Classify a refusal's exit code (verbatim from the oracle's classifier)."""
    if any("Structural conflict" in e for e in errors):
        return 2
    if any("Cannot" in e or "I/O" in e for e in errors):
        return 3
    return 1


def _emit_refusal(errors: List[str], report: dict, fmt: str) -> int:
    """Render a compose/uninstall/from-lock refusal exactly as the oracle does."""
    exit_code = _classify_exit(errors)
    if fmt == "json":
        sys.stdout.write(json.dumps({
            "status": "error",
            "errors": errors,
            "report": report,
        }, indent=2) + "\n")
    else:
        for err in errors:
            sys.stderr.write(f"ERROR: {err}\n")
    return exit_code


# compose / from-lock (shared write pipeline)

def _resolve_overlay_paths(
    target: str, base_path: str, project_path: str,
    overlays: str, from_lock: bool, profile: Optional[str], fmt: str,
    workspace: bool = False,
) -> Tuple[Optional[List[str]], Optional[int]]:
    """Resolve the overlay source set for a write verb."""
    if from_lock:
        backend = _backend_for(target, base_path, workspace=workspace)
        try:
            paths = backend.read_lock_overlay_sources(project_path)
        except FileNotFoundError:
            _emit_error(
                "No lock file found at spec/overlay-manifest.lock; "
                "cannot use --from-lock"
                if target == "claude-code"
                else f"No {os.path.basename(backend.lock_path(project_path))} "
                f"found; cannot use --from-lock",
                fmt,
            )
            return None, 1
        except (OSError, json.JSONDecodeError) as exc:
            _emit_error(f"Cannot read lock file: {exc}", fmt)
            return None, 1
        except ValueError as exc:
            _emit_error(str(exc), fmt)
            return None, 1
        if not paths:
            _emit_error("Lock file contains no overlay source paths", fmt)
            return None, 1
        return paths, None

    if overlays:
        paths = [os.path.abspath(p.strip()) for p in overlays.split(",") if p.strip()]
        if workspace and not paths:
            _emit_error("Provide at least one overlay path", fmt)
            return None, 1
        return paths, None

    if profile:
        # Profile activation resolves its own paths inside ir.compose.
        return [], None

    if workspace:
        try:
            config = validate_project_target(project_path, ".system2/overlays.json")
            if os.path.lexists(config):
                if not os.path.isfile(config):
                    raise ValueError("expected a regular file")
                with open(config, encoding="utf-8") as stream:
                    data = json.load(stream)
                paths = data.get("overlays") if isinstance(data, dict) else None
                if not isinstance(paths, list) or not paths or any(
                    not isinstance(path, str) or not path.strip() for path in paths
                ):
                    raise ValueError("expected a non-empty 'overlays' array of path strings")
                return [os.path.abspath(os.path.join(project_path, path)) for path in paths], None
        except (OSError, ValueError) as exc:
            _emit_error(f"Cannot read .system2/overlays.json: {exc}", fmt)
            return None, 1
    _emit_error("Either --overlays or --from-lock is required", fmt)
    return None, 1


def _do_compose(args, target: str, from_lock_verb: bool = False) -> int:
    """Run the compose→emit pipeline (shared by ``compile`` and ``from-lock``)."""
    project = os.path.abspath(args.project)
    if os.name != "nt" or not (target == "claude-code" or args.workspace):
        return _compose_project(args, target, project, from_lock_verb)

    try:
        original = manifest._checked_stat(project, directory=True)
        root = os.path.realpath(project, strict=True)
        if args.dry_run:
            return _compose_project(args, target, root, from_lock_verb)
        with selection._project_guard(root) as fd:
            def check_project():
                held = os.fstat(fd)
                if (not os.path.samestat(original, held)
                        or not os.path.samestat(manifest._checked_stat(project, directory=True), held)
                        or not os.path.samestat(manifest._checked_stat(root, directory=True), held)):
                    raise ir_profiles.ProfileError("Project changed. Preview composition again.", 2)

            check_project()
            return _compose_project(args, target, root, from_lock_verb, check_project)
    except ir_profiles.ProfileError as exc:
        _emit_error(exc.message, args.format)
        return exc.exit_code
    except (OSError, ValueError, RuntimeError) as exc:
        _emit_error(f"Cannot safely compose at {project}: {exc}", args.format)
        return 3


def _compose_project(args, target, project_path, from_lock_verb, check_project=None):
    base_path = os.path.abspath(args.base)
    fmt = args.format
    profile = getattr(args, "profile", "") or None
    from_lock = from_lock_verb or getattr(args, "from_lock", False)

    overlay_paths, refusal = _resolve_overlay_paths(
        target, base_path, project_path,
        getattr(args, "overlays", ""), from_lock, profile, fmt, args.workspace,
    )
    if refusal is not None:
        return refusal

    result = ir.compose(
        base_path,
        overlay_paths,
        project_path,
        profile=profile,
        dry_run=args.dry_run,
        allow_newer_schema=args.allow_newer_schema,
    )

    if result.graph is None:
        # Profile activation carries an authoritative exit code.
        report = result.report or {}
        if profile is not None and "exit_code" in report:
            if fmt == "json":
                sys.stdout.write(json.dumps({
                    "status": "error",
                    "errors": result.errors,
                    "report": {},
                }, indent=2) + "\n")
            else:
                for err in result.errors:
                    sys.stderr.write(f"ERROR: {err}\n")
            return report["exit_code"]
        return _emit_refusal(result.errors, report, fmt)

    backend = _backend_for(target, base_path, workspace=args.workspace)

    # Profile activation note (text mode), then the report.
    if profile is not None and fmt == "text":
        prof = result.report.get("profile", {})
        sys.stdout.write(
            f"Activating profile '{prof.get('activated', profile)}' "
            f"({len(prof.get('source_paths', []))} overlay(s)).\n"
        )

    claude_text = _render_composed_text(result.graph, backend)
    target_files = result.files_to_write
    if target != "claude-code":
        try:
            target_files = backend.plan(result.graph, project_path)
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            _emit_error(f"Cannot plan/write {target} artifacts: {exc}", fmt)
            return 3
    report = _build_compose_report(
        result,
        claude_text,
        target=target,
        files_to_write=target_files,
    )

    _emit_stderr_warnings(report)

    if fmt == "text":
        sys.stdout.write("Composition Report\n")
        sys.stdout.write("=" * 40 + "\n")
        for ov in report.get("overlays", []):
            sys.stdout.write(f"  Overlay: {ov['name']}@{ov['version']}\n")
        if target == "claude-code":
            sys.stdout.write(
                f"\nComposed orchestrator (.system2/claude-code/orchestrator.md): "
                f"{report.get('composed_lines', 0)} lines\n"
            )
        else:
            sys.stdout.write(
                f"\nPlanned {target} artifacts: "
                f"{len(report['files_to_write'])} files\n"
            )
        sys.stdout.write("\nContributions applied:\n")
        for scope, ids in report.get("contributions_applied", {}).items():
            sys.stdout.write(f"  {scope}: {ids}\n")
        deferred_report = report.get("deferred", {})
        if deferred_report:
            sys.stdout.write(
                "\nDeferred (declared but not applied in this phase):\n"
            )
            for scope, count in deferred_report.items():
                sys.stdout.write(f"  {scope}: {count}\n")
        conflicts = report.get("conflicts", {})
        if conflicts.get("additive_overlaps"):
            sys.stdout.write("\nAdditive overlaps (deterministic order):\n")
            for ao in conflicts["additive_overlaps"]:
                sys.stdout.write(f"  {ao['scope']}: {ao['order']}\n")

    if args.dry_run:
        if fmt == "json":
            sys.stdout.write(json.dumps({
                "status": "success",
                "report": report,
            }, indent=2) + "\n")
        else:
            if target == "claude-code":
                sys.stdout.write(
                    "\n--- Composed orchestrator (.system2/claude-code/orchestrator.md preview) ---\n"
                )
                preview_lines = claude_text.split("\n")[:20]
                for pl in preview_lines:
                    sys.stdout.write(pl + "\n")
                if len(claude_text.split("\n")) > 20:
                    sys.stdout.write("... (truncated)\n")
            else:
                sys.stdout.write(f"\n--- {target} target plan ---\n")
            sys.stdout.write("\nFiles that would be written:\n")
            for fp in report["files_to_write"]:
                sys.stdout.write(f"  {fp}\n")
        return 0

    injection_warns = report.get("injection_warnings", [])
    if injection_warns and not args.allow_injection:
        if fmt == "json":
            sys.stdout.write(json.dumps({
                "status": "injection_blocked",
                "injection_warnings": injection_warns,
                "report": report,
                "message": (
                    "Prompt injection warnings detected. "
                    "Re-run with --allow-injection to proceed."
                ),
            }, indent=2) + "\n")
        else:
            sys.stderr.write(
                "\nERROR: Prompt injection warnings detected in overlay "
                "content files. Composition blocked in write mode. Review "
                "the warnings above, then re-run with --allow-injection to "
                "proceed, or fix the overlay content files.\n"
            )
        return 4

    if check_project is not None:
        check_project()
    try:
        written = backend.emit(result.graph, project_path)
    except OSError as exc:
        _emit_error(f"I/O error writing outputs: {exc}", fmt)
        return 3
    except (ValueError, json.JSONDecodeError) as exc:
        _emit_error(f"Cannot plan/write {target} artifacts: {exc}", fmt)
        return 3

    if fmt == "json":
        report["files_written"] = written
        sys.stdout.write(json.dumps({
            "status": "success",
            "report": report,
        }, indent=2) + "\n")
    else:
        sys.stdout.write("\nFiles written:\n")
        for fp in written:
            sys.stdout.write(f"  {fp}\n")
    return 0


# uninstall

def _remaining_source_paths(backend: Backend, project_path: str, target_name: str):
    """Read the lock's overlay source paths for the overlays OTHER than *target_name*."""
    if backend.name != "claude-code":
        return [record["source_path"] for record in backend.read_lock_overlays(project_path)
                if record["name"] != target_name]
    try:
        lp = backend.lock_path(project_path)
        with open(lp, "r", encoding="utf-8") as fh:
            lock_data = json.load(fh)
    except (OSError, json.JSONDecodeError):
        return None
    paths = [
        ov.get("source_path", "")
        for ov in lock_data.get("overlays", [])
        if ov.get("name") != target_name and ov.get("source_path")
    ]
    return paths or None


def _uninstall_report(
    args, target: str, base_path: str, project_path: str, backend: Backend,
    result: UninstallResult,
) -> Tuple[dict, str]:
    """Reconstruct the oracle's uninstall ``report`` dict + the composed CLAUDE.md text."""
    uninstall_meta = {
        "removed": result.removed,
        "remaining": result.remaining,
        "artifacts_removed": result.artifacts_removed,
    }

    if result.is_last_overlay:
        report = {
            "uninstall": uninstall_meta,
            "overlays": [],
            "contributions_applied": {},
        }
        if target == "claude-code":
            report["files_to_write"] = list(result.files_written)
        else:
            report["target"] = target
            report["files_to_write"] = list(result.files_written)
        return report, ""

    remaining_paths = _remaining_source_paths(backend, project_path, args.name)
    recomposed = ir.compose(
        base_path, remaining_paths or [], project_path,
        dry_run=args.dry_run, allow_newer_schema=args.allow_newer_schema,
    )
    claude_text = ""
    if recomposed.graph is not None:
        render_backend = _backend_for(target, base_path)
        claude_text = _render_composed_text(recomposed.graph, render_backend)
    report = _build_compose_report(
        recomposed,
        claude_text,
        target=target,
        files_to_write=(
            None if target == "claude-code" else list(result.files_written)
        ),
    )
    # The oracle inserts `uninstall` AFTER files_to_write (preserving the compose
    # report key order), then `files_written` last.
    report["uninstall"] = uninstall_meta
    return report, claude_text


def _consumer_uninstall(args, base, project, backend, options):
    def lock_revision():
        try:
            if os.name == "nt":
                root = manifest._identity(manifest._checked_stat(project, directory=True))
                lock = selection._project_file(project, selection._PROJECT_FILES[backend.name][0])
                return (root, lock) if lock is not None else None
            name = os.path.relpath(backend.lock_path(project), project).replace(os.sep, "/")
            return manifest._revision(os.lstat(validate_project_target(project, name)))
        except (OSError, ValueError):
            return None  # Preserve backend diagnostics, but never apply an uncertain plan.

    revision = None if args.dry_run else lock_revision()
    preview = backend.uninstall(project, args.name, dry_run=True, **options)
    if preview.errors:
        return preview

    windows_write = os.name == "nt" and not args.dry_run
    review_required = (
        "A default is configured. Preview uninstall with --review --dry-run "
        "--format json, then use --apply-reviewed only after confirmation."
    )
    with ExitStack() as guards:
        if not args.dry_run and not windows_write:
            guards.enter_context(selection._project_guard(project))
        if preview.is_last_overlay and not windows_write:
            if not args.dry_run:
                guards.enter_context(ir_profiles.user_state_guard(exclusive=False))
            if ir_profiles.read_default() is not None:
                if not args.dry_run:
                    raise ir_profiles.ProfileError(review_required)
                plan = selection.review_change(base, project, backend, "uninstall", {"name": args.name})
                report = plan["report"]
                if not plan["review_id"]:
                    raise ir_profiles.ProfileError("; ".join(report["errors"]), report["exit_code"])
                if not report["is_last_overlay"] or not report["default"]:
                    raise ir_profiles.ProfileError("Removal plan changed. Preview uninstall again.", 2)
                preview.files_written.extend(plan["writes"])

        def verify_claude():
            try:
                lock, agents, removed = selection._verify_claude_removal(base, project, args.name)
            except selection._READ_ERRORS as exc:
                raise selection._change_error("uninstall", exc, {}) from exc
            remaining = [entry for entry in lock["overlays"] if entry["name"] != args.name]
            if (preview.is_last_overlay != (not remaining)
                    or not args.dry_run and revision != lock_revision()):
                raise selection._changed()
            if remaining:
                preview.artifacts_removed[:] = removed
            return lock, agents, remaining

        preview_only = args.dry_run or (preview.injection_warnings and not args.allow_injection)
        if windows_write and not preview_only:
            # Publish only the guarded inventory; backend redispatch could switch locks.
            plan = selection._plan("uninstall")
            report = plan["report"]
            try:
                publish = selection._prepare_change(
                    base, project, backend, "uninstall", {"name": args.name}, plan, guards,
                )
                if (revision is None or revision != lock_revision()
                        or preview.removed != report["removed"]
                        or [entry["name"] for entry in preview.remaining] != plan["proposed"]
                        or preview.is_last_overlay != report["is_last_overlay"]
                        or preview.injection_warnings != report["injection_warnings"]):
                    raise selection._changed()
                if preview.is_last_overlay and report["default"] is not None:
                    message = selection._MISSING_SUPPRESSION if plan["writes"] else review_required
                    raise ir_profiles.ProfileError(message)
                changes = publish()
            except ir_profiles.ProfileError:
                raise
            except selection._READ_ERRORS as exc:
                raise selection._change_error("uninstall", exc, report) from exc
            if backend.name == "claude-code" and not preview.is_last_overlay:
                # Use deployed names from the committed inventory, under the caller's project path.
                preview.artifacts_removed[:] = [os.path.join(project, ".system2", "overlays", args.name)]
                preview.artifacts_removed.extend(
                    os.path.join(project, *path.split("/")) for path, text in changes.items()
                    if text is None and path.startswith(".claude/agents/")
                )
            preview.files_written[:] = plan["writes"]
            return preview

        if backend.name == "claude-code" and (preview_only or preview.is_last_overlay):
            verify_claude()
        if preview_only:
            return preview
        # Another removal must not turn a partial plan into an unprotected last removal.
        if revision is None or revision != lock_revision():
            raise ir_profiles.ProfileError("Removal plan changed. Preview uninstall again.", 2)
        if backend.name == "claude-code" and not preview.is_last_overlay:
            sources = _remaining_source_paths(backend, project, args.name)
            if not sources:
                raise selection._changed()
            result = ir.compose(base, sources, project, **options)
            if (result.errors or result.graph is None or revision != lock_revision()
                    or result.report["injection_warnings"] != preview.injection_warnings):
                raise selection._changed()
            preview.files_written[:] = backend._emit_graph(
                result.graph, project, dry_run=False, verify_previous=verify_claude,
            )
            return preview
        return backend.uninstall(project, args.name, dry_run=False, **options)


def _do_uninstall(args, target: str) -> int:
    """Run the uninstall pipeline (ports ``composer.main()``'s ``--uninstall`` block)."""
    base_path = os.path.abspath(args.base)
    project_path = os.path.abspath(args.project)
    fmt = args.format

    backend = _backend_for(target, base_path, workspace=args.workspace)
    options = {"allow_newer_schema": args.allow_newer_schema}
    if target != "claude-code":
        options["allow_injection"] = args.allow_injection
    try:
        if target == "claude-code" or args.workspace:
            result = _consumer_uninstall(args, base_path, project_path, backend, options)
        else:
            result = backend.uninstall(project_path, args.name, dry_run=args.dry_run, **options)
    except ir_profiles.ProfileError as exc:
        _emit_error(exc.message, fmt)
        return exc.exit_code
    except OSError as exc:
        _emit_error(f"I/O error during uninstall: {exc}", fmt)
        return 3
    except ValueError as exc:
        _emit_error(f"Lock file is malformed: {exc}", fmt)
        return 3

    if result.errors:
        return _emit_refusal(result.errors, {}, fmt)

    removed = result.removed
    remaining = result.remaining
    artifacts = result.artifacts_removed
    report, claude_text = _uninstall_report(
        args, target, base_path, project_path, backend, result,
    )

    _emit_stderr_warnings(report)

    if args.dry_run:
        if fmt == "json":
            report["files_to_write"] = list(result.files_written)
            sys.stdout.write(json.dumps({
                "status": "success",
                "report": report,
            }, indent=2) + "\n")
        else:
            sys.stdout.write("Composition Report\n")
            sys.stdout.write("=" * 40 + "\n")
            for ov in report.get("overlays", []):
                sys.stdout.write(f"  Overlay: {ov['name']}@{ov['version']}\n")
            if target == "claude-code" and not result.is_last_overlay:
                sys.stdout.write(
                    f"\nComposed orchestrator (.system2/claude-code/orchestrator.md): "
                    f"{report.get('composed_lines', 0)} lines\n"
                )
            elif target == "claude-code":
                sys.stdout.write(
                    "\nRemoving the last overlay removes System2-owned composition artifacts "
                    "and returns to the base workflow.\n"
                )
            else:
                sys.stdout.write(
                    f"\nPlanned {target} artifacts: "
                    f"{len(result.files_written)} files\n"
                )
            contribs = report.get("contributions_applied", {})
            if contribs:
                sys.stdout.write("\nContributions applied:\n")
                for scope, ids in contribs.items():
                    sys.stdout.write(f"  {scope}: {ids}\n")
            sys.stdout.write(
                f"\nUninstall: {removed.get('name', '')}@"
                f"{removed.get('version', '')}\n"
            )
            if remaining:
                remaining_str = ", ".join(
                    f"{r['name']}@{r.get('version', '')}" for r in remaining
                )
                sys.stdout.write(f"Remaining overlays: {remaining_str}\n")
            else:
                sys.stdout.write("Remaining overlays: (none)\n")
            if artifacts:
                sys.stdout.write("Files/directories to remove:\n")
                for a in artifacts:
                    sys.stdout.write(f"  {a}\n")
            if target == "claude-code" and claude_text:
                sys.stdout.write(
                    "\n--- Composed orchestrator (.system2/claude-code/orchestrator.md preview) ---\n"
                )
                preview_lines = claude_text.split("\n")[:20]
                for pl in preview_lines:
                    sys.stdout.write(pl + "\n")
                if len(claude_text.split("\n")) > 20:
                    sys.stdout.write("... (truncated)\n")
            elif target != "claude-code":
                sys.stdout.write(f"\n--- {target} target plan ---\n")
            sys.stdout.write("\nFiles that would be written:\n")
            for fp in result.files_written:
                sys.stdout.write(f"  {fp}\n")
        return 0

    if result.injection_warnings and not args.allow_injection:
        if fmt == "json":
            sys.stdout.write(json.dumps({
                "status": "injection_blocked",
                "injection_warnings": result.injection_warnings,
                "report": report,
                "message": (
                    "Prompt injection warnings detected. "
                    "Re-run with --allow-injection to proceed."
                ),
            }, indent=2) + "\n")
        else:
            sys.stderr.write(
                "\nERROR: Prompt injection warnings detected in overlay "
                "content files. Composition blocked in write mode. Review "
                "the warnings above, then re-run with --allow-injection to "
                "proceed, or fix the overlay content files.\n"
            )
        return 4

    written = result.files_written

    if fmt == "json":
        report["files_written"] = written
        sys.stdout.write(json.dumps({
            "status": "success",
            "report": report,
        }, indent=2) + "\n")
    else:
        sys.stdout.write("Uninstall complete.\n")
        sys.stdout.write(
            f"  Removed: {removed.get('name', '')}@"
            f"{removed.get('version', '')}\n"
        )
        if remaining:
            remaining_str = ", ".join(
                f"{r['name']}@{r.get('version', '')}" for r in remaining
            )
            sys.stdout.write(f"  Remaining: {remaining_str}\n")
        else:
            sys.stdout.write("  Remaining: (none)\n")
        if written:
            sys.stdout.write("  Files written:\n")
            for fp in written:
                sys.stdout.write(f"    {fp}\n")
        if artifacts:
            sys.stdout.write("  Files/directories removed:\n")
            for a in artifacts:
                sys.stdout.write(f"    {a}\n")
    return 0


# doctor

def _doctor_result_dict(rpt: DoctorReport) -> dict:
    """Reconstruct the Claude doctor result dict from a ``DoctorReport``."""
    return {
        "status": rpt.status,
        "details": rpt.details,
        "system2_version": rpt.system2_version,
        "overlays": rpt.overlays,
        "orchestrator_composed": rpt.composed,
    }


def _print_doctor_report(result: dict) -> None:
    """Print the human-readable drift report."""
    status = result["status"]
    version_info = result["system2_version"]
    overlays = result["overlays"]

    status_labels = {
        "current": "Current",
        "stale_base": "Stale base",
        "stale_overlay": "Stale overlay",
        "broken": "Broken",
        "no_lock": "No lock file",
    }
    sys.stdout.write(f"Status: {status_labels.get(status, status)}\n")
    sys.stdout.write(
        f"System2 version: installed={version_info['installed']}, "
        f"locked={version_info['locked']}\n"
    )
    sys.stdout.write(
        "Composed orchestrator (.system2/claude-code/orchestrator.md): "
        f"{'yes' if result['orchestrator_composed'] else 'no'}\n"
    )

    if overlays:
        sys.stdout.write(f"\nOverlays ({len(overlays)}):\n")
        for ov in overlays:
            src_ok = "ok" if ov["source_exists"] else "MISSING"
            local_ok = "ok" if ov["local_exists"] else "MISSING"
            manifest_ok = (
                "ok" if ov["manifest_match"] is True
                else "CHANGED" if ov["manifest_match"] is False
                else "n/a"
            )
            content_ok = (
                "ok" if ov["content_match"] is True
                else "CHANGED" if ov["content_match"] is False
                else "n/a"
            )
            local_content_ok = (
                "ok" if ov.get("local_match") is True
                else "CHANGED" if ov.get("local_match") is False
                else "n/a"
            )
            sys.stdout.write(
                f"  {ov['name']}: source={src_ok}, local={local_ok}, "
                f"manifest={manifest_ok}, content={content_ok}, "
                f"local_content={local_content_ok}\n"
            )

    if result["details"]:
        sys.stdout.write("\nFindings:\n")
        for d in result["details"]:
            sys.stdout.write(f"  - {d['message']}\n")

    if status == "current":
        sys.stdout.write(
            "\nAll overlays match the lock file. No action needed.\n"
        )
    elif status in ("stale_base", "stale_overlay"):
        sys.stdout.write(
            "\nRun /system2:compose --from-lock to refresh composition.\n"
        )
    elif status == "broken":
        sys.stdout.write(
            "\nOverlay source paths or local copies are missing. "
            "Fix the paths, then run /system2:compose --from-lock.\n"
        )


def _do_doctor(args, target: str) -> int:
    """Run the read-only drift check (ports ``composer.main()``'s ``--doctor`` block)."""
    base_path = os.path.abspath(args.base)
    project_path = os.path.abspath(args.project)
    fmt = args.format

    backend = _backend_for(target, base_path, workspace=args.workspace)
    try:
        rpt = backend.doctor(project_path)
    except _ReleaseVersionError as exc:
        _emit_error(str(exc), fmt)
        return 3

    if target == "claude-code":
        result = _doctor_result_dict(rpt)
        if fmt == "json":
            sys.stdout.write(json.dumps(result, indent=2) + "\n")
        else:
            _print_doctor_report(result)
        return rpt.exit_code

    # Pi/Codex: surface the neutral report shape (incl. validator availability).
    if fmt == "json":
        sys.stdout.write(json.dumps({
            "status": rpt.status,
            "details": rpt.details,
            "system2_version": rpt.system2_version,
            "overlays": rpt.overlays,
            "validator_available": rpt.validator_available,
        }, indent=2) + "\n")
    else:
        sys.stdout.write(f"Status: {rpt.status}\n")
        if not rpt.validator_available:
            sys.stdout.write(
                "  WARNING: validator_unavailable "
                f"(the {target} validator is not on PATH; structural checks "
                "ran, validity could not be confirmed)\n"
            )
        if rpt.details:
            sys.stdout.write("\nFindings:\n")
            for d in rpt.details:
                sys.stdout.write(f"  - {d.get('message', d)}\n")
    return rpt.exit_code


# profile (harness-neutral; no --target)

def _reject_inapplicable_subflags(args, mode: str, offenders, fmt: str) -> Optional[int]:
    """Return exit 1 if any profile sub-flag in *offenders* is present for *mode*."""
    present = {
        "--profile-name": bool(getattr(args, "profile_name", "")),
        "--profile-paths": bool(getattr(args, "paths", "")),
        "--profile-add": bool(getattr(args, "add", None)),
        "--profile-remove": bool(getattr(args, "remove", None)),
        "--force": bool(getattr(args, "force", False)),
    }
    bad = [flag for flag in offenders if present.get(flag)]
    if bad:
        _emit_error(
            f"{', '.join(bad)} {'is' if len(bad) == 1 else 'are'} not "
            f"applicable to {mode}.",
            fmt,
        )
        return 1
    return None


def _run_profile_mutation(
    project_path: str, op: str, name: str,
    paths=None, adds=None, removes=None, force=False, lock_file=None, *, lock_name=None,
) -> dict:
    """Dispatch a profile mutation to ``ir.profiles`` (ports ``composer._run_profile_mutation``)."""
    base_cwd = os.getcwd()
    try:
        # The guarded writer repeats this check against the latest choice.
        ir_profiles._assert_mutable(name, ir_profiles.read_default())
        if lock_name is not None:
            lock_file = validate_project_target(project_path, lock_name)
            if os.path.lexists(lock_file) and not os.path.isfile(lock_file):
                raise ValueError("target lock is not a regular file")
        was_active = (
            False if op == "delete"
            else ir_profiles.active_profile_for_lock(project_path, name, lock_file=lock_file)
        )
        if op == "save":
            summary = ir_profiles.save_profile_from_lock(
                name, project_path, force=force, lock_file=lock_file,
            )
        elif op == "create":
            summary = ir_profiles.create_profile(
                name, paths or [], base_cwd, force=force,
            )
        elif op == "edit":
            if not (adds or removes):
                raise ir_profiles.ProfileError(
                    "Nothing to do: --profile-op edit requires at least one "
                    "--profile-add or --profile-remove.",
                    exit_code=1,
                )
            summary = ir_profiles.edit_profile(
                name, adds or [], removes or [], base_cwd,
            )
        elif op == "delete":
            summary = ir_profiles.delete_profile(name)
        else:
            raise ir_profiles.ProfileError(
                f"Unknown profile operation {op!r}.", exit_code=1,
            )
    except ir_profiles.ProfileError as exc:
        return {"errors": [exc.message], "exit_code": exc.exit_code}

    return {"errors": [], "summary": summary, "active_in_project": was_active}


def _do_profile_mutation(args, op: str, name: str) -> int:
    """Run a profile mutation (save/create/edit/delete) and render the summary."""
    fmt = args.format
    project_path = os.path.abspath(args.project) if args.project else os.getcwd()

    if getattr(args, "dry_run", False):
        _emit_error(
            "--dry-run is not supported with profile mutations "
            "(--save-profile / --profile-op); these never write project "
            "artifacts and apply immediately.",
            fmt,
        )
        return 1

    paths = [p.strip() for p in (args.paths or "").split(",") if p.strip()]
    try:
        lock_name = None
        if args.target != "claude-code":
            lock_name = _backend_for(args.target, "", workspace=args.workspace).lock_name
        result = _run_profile_mutation(
            project_path, op, name,
            paths=paths, adds=args.add or [], removes=args.remove or [],
            force=args.force, lock_name=lock_name,
        )
    except (OSError, ValueError) as exc:
        _emit_error(str(exc), fmt)
        return 3 if isinstance(exc, OSError) else 1

    if result["errors"]:
        exit_code = result.get("exit_code", 1)
        if fmt == "json":
            sys.stdout.write(json.dumps({
                "status": "error",
                "errors": result["errors"],
            }, indent=2) + "\n")
        else:
            for err in result["errors"]:
                sys.stderr.write(f"ERROR: {err}\n")
        return exit_code

    summary = result["summary"]
    active = result["active_in_project"]
    if fmt == "json":
        sys.stdout.write(json.dumps({
            "status": "success",
            "operation": op,
            "summary": summary,
            "active_in_project": active,
        }, indent=2) + "\n")
    else:
        sys.stdout.write(f"Profile '{summary['name']}' {op} complete.\n")
        sys.stdout.write(f"  Stored in: {summary['store_path']}\n")
        for overlay in summary["overlays"]:
            label = overlay.get("name") or "(unresolved)"
            sys.stdout.write(f"  {overlay['path']} -- {label}\n")
        if active:
            sys.stdout.write(
                f"Profile {summary['name']} is currently active in this "
                "project.\n"
            )
    return 0


def _do_profile_list(args) -> int:
    """List profile names (ports the ``profiles.py --list`` shape)."""
    fmt = args.format
    names = ir_profiles.list_profiles()
    if fmt == "json":
        sys.stdout.write(json.dumps({"profiles": names}) + "\n")
    elif names:
        sys.stdout.write("\n".join(names) + "\n")
    else:
        sys.stdout.write("No profiles are defined yet.\n")
    return 0


def _do_profile_inspect(args, name: str) -> int:
    """Inspect one profile (ports the ``profiles.py --inspect`` shape)."""
    fmt = args.format
    try:
        result = ir_profiles.inspect_profile(name)
    except ir_profiles.ProfileError as exc:
        if fmt == "json":
            sys.stdout.write(
                json.dumps({"status": "error", "message": exc.message}) + "\n"
            )
        else:
            sys.stderr.write(exc.message + "\n")
        return exc.exit_code

    if fmt == "json":
        sys.stdout.write(json.dumps(result, indent=2) + "\n")
    else:
        sys.stdout.write(f"Profile '{result['name']}':\n")
        for record in result["overlays"]:
            if record["stale"]:
                sys.stdout.write(
                    f"  {record['path']} -- {record['annotation']}\n"
                )
            else:
                sys.stdout.write(
                    f"  {record['path']} -- {record['resolved_name']} "
                    f"v{record['resolved_version']}\n"
                )
    return 0


def _do_profile(argv: List[str]) -> int:
    """Dispatch the harness-neutral ``profile`` verb."""
    parser = argparse.ArgumentParser(
        prog="system2 profile",
        description="Harness-neutral overlay-profile management.",
    )
    parser.add_argument(
        "op",
        choices=["list", "inspect", "save", "create", "edit", "delete"],
        help="Profile operation.",
    )
    parser.add_argument("name", nargs="?", default="", help="Profile name.")
    # Preserve the separate --profile-name signal used to reject invalid save flags.
    parser.add_argument("--profile-name", dest="profile_name", default="", help=argparse.SUPPRESS)
    parser.add_argument("--paths", default="", help="Comma-separated overlay paths (create).")
    parser.add_argument("--add", action="append", default=None, help="Overlay path to add (edit); repeatable.")
    parser.add_argument("--remove", action="append", default=None, help="Overlay NAME to remove (edit); repeatable.")
    parser.add_argument("--force", action="store_true", help="Overwrite an existing profile (save/create).")
    parser.add_argument("--project", default="", help="Project root for save/active composition.")
    parser.add_argument("--target", choices=_TARGETS, default="claude-code", help="Composition lock to use for profile capture and active status.")
    parser.add_argument("--workspace", action="store_true", help="Use the project-local Codex, Pi, or Antigravity composition.")
    parser.add_argument("--dry-run", action="store_true", help="Rejected for mutations.")
    parser.add_argument("--format", choices=["text", "json"], default="text")
    args = parser.parse_args(argv)

    op = args.op
    fmt = args.format
    if args.workspace and args.target == "claude-code":
        parser.error("--workspace is only available for Codex, Pi, and Antigravity")

    if op == "list":
        return _do_profile_list(args)

    if op == "inspect":
        if not args.name:
            _emit_error("profile inspect requires a NAME argument.", fmt)
            return 1
        return _do_profile_inspect(args, args.name)

    # Mutations: enforce the oracle's sub-flag matrix verbatim (mode + offender
    # names in composer-flag vocabulary, so the relayed error is byte-identical).
    if op == "save":
        rej = _reject_inapplicable_subflags(
            args, "--save-profile",
            ["--profile-name", "--profile-paths", "--profile-add", "--profile-remove"],
            fmt,
        )
    elif op == "create":
        rej = _reject_inapplicable_subflags(
            args, "--profile-op create", ["--profile-add", "--profile-remove"], fmt,
        )
    elif op == "edit":
        rej = _reject_inapplicable_subflags(
            args, "--profile-op edit", ["--profile-paths", "--force"], fmt,
        )
    elif op == "delete":
        rej = _reject_inapplicable_subflags(
            args, "--profile-op delete",
            ["--profile-paths", "--profile-add", "--profile-remove", "--force"],
            fmt,
        )
    else:
        rej = None
    if rej is not None:
        return rej

    return _do_profile_mutation(args, op, args.name)


# Argument parsing for the write/lifecycle verbs

def _add_common(parser: argparse.ArgumentParser, *, require_base: bool = True) -> None:
    parser.add_argument(
        "--target", required=True, choices=sorted(_TARGETS),
        help="Backend to lower onto (claude-code, pi, codex, or antigravity).",
    )
    parser.add_argument(
        "--base", required=require_base, help="Path to the System2 plugin root.",
    )
    parser.add_argument(
        "--project", required=True, help="Path to the target project root.",
    )
    parser.add_argument("--workspace", action="store_true", help="Store project-local guidance under .system2/<target>/ (Codex, Pi, and Antigravity).")
    parser.add_argument(
        "--format", choices=["text", "json"], default="text",
        help="Output format (default: text).",
    )


# Keep the installed selection protocol disjoint from legacy compose/config fallback.
_SELECTION_FLAGS = (
    "--set-default", "--clear-default", "--opt-out-default", "--enable-default",
    "--default", "--no-default", "--workflow", "--pin", "--role", "--review", "--apply-reviewed",
)


def _uses_selection(argv):
    # Reserve prefixes too: e.g. --work must not become legacy --workspace.
    for arg in argv:
        key = arg.partition("=")[0]
        if key.startswith("--") and key != "--" and any(flag.startswith(key) for flag in _SELECTION_FLAGS):
            return True
    return False


class _SelectionParser(argparse.ArgumentParser):
    def error(self, message):
        raise ValueError(message)


def _parse_selection(verb, argv):
    parser = _SelectionParser(allow_abbrev=False, add_help=False)
    _add_common(parser)
    keys = [arg.partition("=")[0] for arg in argv if arg.startswith("--")]
    if len(keys) != len(set(keys)):
        raise ValueError("Repeated options are not allowed on default or workflow commands.")
    if verb == "doctor":
        parser.add_argument("--default", action="store_true", required=True)
        parser.add_argument("--no-default", action="store_true")
    elif verb == "compile" and "--workflow" in keys:
        parser.add_argument("--workflow", action="store_true")
        reuse = parser.add_mutually_exclusive_group()
        reuse.add_argument("--no-default", action="store_true")
        reuse.add_argument("--pin")
        parser.add_argument("--role")
    elif verb in ("compile", "uninstall"):
        if verb == "compile":
            operation = parser.add_mutually_exclusive_group(required=True)
            operation.add_argument("--set-default", metavar="NAME")
            operation.add_argument("--clear-default", action="store_true")
            operation.add_argument("--opt-out-default", action="store_true")
            operation.add_argument("--enable-default", choices=["project", "here"])
        else:
            parser.add_argument("--name", required=True)
        mode = parser.add_mutually_exclusive_group(required=True)
        mode.add_argument("--review", action="store_true")
        mode.add_argument("--apply-reviewed", action="store_true")
        parser.add_argument("--dry-run", action="store_true")
    elif verb != "profile":
        raise ValueError(f"Default operations do not apply to {verb}.")
    args = parser.parse_args(argv)
    if any(isinstance(value, str) and not value.strip() for value in vars(args).values()):
        raise ValueError("Option values must not be empty.")
    if args.format != "json" or args.workspace != (args.target != "claude-code"):
        raise ValueError("Use --format json with Claude Code or a Codex/Pi/Antigravity --workspace.")
    if getattr(args, "role", None) and not args.pin:
        raise ValueError("--role requires the original workflow --pin.")
    if hasattr(args, "review") and args.review != args.dry_run:
        raise ValueError("Use --review --dry-run for preview or --apply-reviewed for confirmed changes.")
    return args


def _do_selection(verb, argv):
    try:
        args = _parse_selection(verb, argv)
        base = os.path.abspath(args.base)
        if verb == "profile":
            result = selection.inspect_default(base, args.target)
            print(json.dumps(result))
            return int(result["configured"]["validity"] not in ("absent", "valid"))

        project = os.path.abspath(args.project)
        backend = _backend_for(args.target, base, workspace=args.workspace)
        if verb == "doctor":
            result = selection.predict_default(base, project, backend, bypass=args.no_default)
        elif getattr(args, "workflow", False):
            result = selection.resolve(
                base, project, backend, bypass=args.no_default, pin=args.pin, role=args.role,
            )
        else:
            if verb == "uninstall":
                operation, operands = "uninstall", {"name": args.name}
            elif args.set_default:
                operation, operands = "set-default", {"name": args.set_default}
            elif args.enable_default:
                operation, operands = "enable-default", {"scope": args.enable_default}
            else:
                operation, operands = ("clear-default" if args.clear_default else "opt-out-default"), {}
            if args.review:
                result = selection.review_change(base, project, backend, operation, operands)
            else:
                if sys.stdin.isatty():
                    raise ValueError("Provide the reviewed consent references as JSON on stdin.")
                consent = manifest._json_object(sys.stdin.read().encode("utf-8"), "Consent on stdin")
                result = selection.apply_reviewed(base, project, backend, operation, operands, consent)
        print(json.dumps(result))
        if result.get("effective", result).get("source") == "blocked":
            return 1
        return result.get("report", {}).get("exit_code", 0)
    except ir_profiles.ProfileError as exc:
        _emit_error(exc.message, "json")
        return exc.exit_code
    except (ValueError, OSError) as exc:
        _emit_error(str(exc), "json")
        return 3 if isinstance(exc, OSError) else 1


def _build_compile_parser(prog: str) -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog=prog,
        description="Compose System2 + overlays for a target backend.",
    )
    _add_common(parser)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--profile", metavar="NAME", default="", help="Activate the named profile's overlay set.")
    group.add_argument("--overlays", default="", help="Comma-separated overlay source paths.")
    group.add_argument("--from-lock", action="store_true", help="Recompose from the existing lock's overlay sources.")
    parser.add_argument("--dry-run", action="store_true", help="Compute the would-write set; write nothing.")
    parser.add_argument("--allow-newer-schema", action="store_true", help="Accept overlays with an unsupported schema_version.")
    parser.add_argument("--allow-injection", action="store_true", help="Proceed despite prompt-injection warnings.")
    return parser


def _parse_target_args(parser: argparse.ArgumentParser, argv: List[str]):
    args = parser.parse_args(argv)
    if args.workspace and args.target == "claude-code":
        parser.error("--workspace is only available for Codex, Pi, and Antigravity")
    return args


def main(argv: Optional[List[str]] = None) -> int:
    """Dispatch a ``system2`` subcommand."""
    if argv is None:
        argv = sys.argv[1:]

    # Back-compat: a leading flag (or empty argv) means the implicit `compile`.
    if not argv or argv[0].startswith("-"):
        verb = "compile"
        rest = argv
    elif argv[0] in _VERBS:
        verb = argv[0]
        rest = argv[1:]
    else:
        # Unknown leading token: let the compile parser raise the usage error.
        verb = "compile"
        rest = argv

    if verb == "profile":
        if rest and rest[0] == "default":
            return _do_selection(verb, rest[1:])
        return _do_profile(rest)

    if verb == "quality":
        from system2_compiler.quality.cli import run_quality_cli

        return run_quality_cli(rest)

    if _uses_selection(rest):
        return _do_selection(verb, rest)

    if verb == "compile":
        parser = _build_compile_parser("system2 compile")
        args = _parse_target_args(parser, rest)
        return _do_compose(args, args.target)

    if verb == "from-lock":
        parser = argparse.ArgumentParser(
            prog="system2 from-lock",
            description="Recompose from the existing lock's overlay sources.",
        )
        _add_common(parser)
        parser.add_argument("--dry-run", action="store_true")
        parser.add_argument("--allow-newer-schema", action="store_true")
        parser.add_argument("--allow-injection", action="store_true")
        args = _parse_target_args(parser, rest)
        args.overlays = ""
        args.profile = ""
        args.from_lock = True
        return _do_compose(args, args.target, from_lock_verb=True)

    if verb == "uninstall":
        parser = argparse.ArgumentParser(
            prog="system2 uninstall",
            description="Remove a named overlay from the composition.",
        )
        _add_common(parser)
        parser.add_argument("--name", required=True, metavar="OVERLAY", help="Overlay to remove.")
        parser.add_argument("--dry-run", action="store_true")
        parser.add_argument("--allow-newer-schema", action="store_true")
        parser.add_argument("--allow-injection", action="store_true")
        args = _parse_target_args(parser, rest)
        return _do_uninstall(args, args.target)

    if verb == "doctor":
        parser = argparse.ArgumentParser(
            prog="system2 doctor",
            description="Read-only drift/status check.",
        )
        _add_common(parser)
        args = _parse_target_args(parser, rest)
        return _do_doctor(args, args.target)

    raise AssertionError(f"unreachable verb {verb!r}")


if __name__ == "__main__":
    raise SystemExit(main())
