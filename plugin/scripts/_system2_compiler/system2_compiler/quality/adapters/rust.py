"""Rust / Cargo quality adapter preserving native workspace, toolchain, and lockfile behavior."""
from __future__ import annotations

import json
import os
import re
import subprocess
from typing import Any, Dict, List, Optional, Sequence, Tuple

from ..evidence import is_ignored_output_dir
from ..models import CheckDefinition, ToolIdentity
from .base import (
    AdapterDiscoveryResult,
    LanguageAdapter,
    WorkspaceUnit,
    resolve_executable,
    scope_prefix,
)

_RUST_CONFIG_FILES = (
    "Cargo.toml",
    "Cargo.lock",
    "rust-toolchain.toml",
    "rust-toolchain",
    "rustfmt.toml",
    ".rustfmt.toml",
    "clippy.toml",
    ".clippy.toml",
    os.path.join(".cargo", "config.toml"),
    os.path.join(".cargo", "config"),
)

_CLIPPY_LINT_SECTION_RE = re.compile(
    r"(?m)^\s*\[(?:workspace\.)?lints\.clippy(?:\.[^\]]+)?\]\s*$"
)


def _read_text_safe(path: str) -> str:
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            return fh.read()
    except OSError:
        return ""


def _find_cargo_manifests(project_root: str) -> List[str]:
    """Return all Cargo.toml paths under *project_root*, shallowest first."""
    root_abs = os.path.abspath(project_root)
    manifests: List[str] = []
    for dirpath, dirnames, filenames in os.walk(root_abs):
        rel_dir = os.path.relpath(dirpath, root_abs).replace(os.sep, "/")
        dirnames[:] = [
            d
            for d in sorted(dirnames)
            if not is_ignored_output_dir(dirpath, d, rel_dir)
            and not os.path.islink(os.path.join(dirpath, d))
        ]
        if "Cargo.toml" in filenames:
            manifests.append(os.path.join(dirpath, "Cargo.toml"))
    manifests.sort(key=lambda p: (len(os.path.relpath(p, root_abs).split(os.sep)), p))
    return manifests


def _query_cargo_metadata(cargo_bin: str, manifest_path: str) -> Optional[Dict[str, Any]]:
    """Query Cargo for authoritative workspace/package boundaries without creating a lockfile."""
    try:
        proc = subprocess.run(
            [
                cargo_bin,
                "metadata",
                "--format-version",
                "1",
                "--no-deps",
                "--manifest-path",
                manifest_path,
            ],
            cwd=os.path.dirname(manifest_path),
            capture_output=True,
            text=True,
            timeout=15,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0 or not proc.stdout.strip():
        return None
    try:
        data = json.loads(proc.stdout)
    except json.JSONDecodeError:
        return None
    return data if isinstance(data, dict) else None


def _probe_cargo_subcommand(cargo_bin: str, subcmd: str, cwd: str) -> Tuple[bool, Optional[str]]:
    """Return ``(available, version_line)`` for a Cargo component like ``fmt`` or ``clippy``."""
    try:
        proc = subprocess.run(
            [cargo_bin, subcmd, "--version"],
            cwd=cwd,
            capture_output=True,
            text=True,
            timeout=10,
        )
    except (OSError, subprocess.SubprocessError):
        return False, None
    if proc.returncode != 0:
        return False, None
    output = (proc.stdout or proc.stderr or "").strip()
    line = output.splitlines()[0].strip()[:120] if output else None
    return True, line


def _is_within(child_abs: str, parent_abs: str) -> bool:
    try:
        common = os.path.commonpath([os.path.realpath(parent_abs), os.path.realpath(child_abs)])
        return common == os.path.realpath(parent_abs)
    except ValueError:
        return False


def _unit_configs(unit_root: str, scope: str) -> List[str]:
    configs: List[str] = []
    for rel in _RUST_CONFIG_FILES:
        if os.path.isfile(os.path.join(unit_root, rel)):
            posix_rel = rel.replace(os.sep, "/")
            configs.append(posix_rel if scope == "." else f"{scope}/{posix_rel}")
    return configs


def _has_clippy_selection(unit_root: str, project_root: str, member_manifests: Sequence[str]) -> bool:
    for base in (unit_root, project_root):
        if os.path.isfile(os.path.join(base, "clippy.toml")) or os.path.isfile(
            os.path.join(base, ".clippy.toml")
        ):
            return True
    manifests = [
        m if os.path.isabs(m) else os.path.join(project_root, m)
        for m in member_manifests
    ] or [os.path.join(unit_root, "Cargo.toml")]
    for mpath in manifests:
        if _CLIPPY_LINT_SECTION_RE.search(_read_text_safe(mpath)):
            return True
    return False


class RustAdapter(LanguageAdapter):
    """Discover native Rust/Cargo checks while preserving workspace, toolchain, and lockfile settings."""

    name = "rust"

    def detect_workspaces(self, project_root: str) -> List[WorkspaceUnit]:
        root_abs = os.path.abspath(project_root)
        manifests = _find_cargo_manifests(root_abs)
        if not manifests:
            return []

        cargo_bin = resolve_executable("cargo")
        units: List[WorkspaceUnit] = []
        covered_manifests = set()
        seen_roots: List[str] = []

        for manifest_abs in manifests:
            manifest_real = os.path.realpath(manifest_abs)
            manifest_dir = os.path.dirname(manifest_abs)
            if manifest_real in covered_manifests:
                continue

            meta = _query_cargo_metadata(cargo_bin, manifest_abs) if cargo_bin else None
            if meta is not None:
                ws_root_raw = str(meta.get("workspace_root") or manifest_dir)
                ws_root_abs = os.path.abspath(ws_root_raw)
                if not _is_within(ws_root_abs, root_abs):
                    ws_root_abs = manifest_dir
                ws_root_real = os.path.realpath(ws_root_abs)

                member_ids = set(meta.get("workspace_members") or [])
                member_manifests: List[str] = []
                for pkg in meta.get("packages") or []:
                    if not isinstance(pkg, dict):
                        continue
                    pm = pkg.get("manifest_path")
                    if not isinstance(pm, str) or not pm:
                        continue
                    if not member_ids or pkg.get("id") in member_ids:
                        covered_manifests.add(os.path.realpath(pm))
                        rel_pm = os.path.relpath(os.path.abspath(pm), root_abs).replace(os.sep, "/")
                        member_manifests.append(rel_pm)
                covered_manifests.add(manifest_real)

                if ws_root_real in seen_roots:
                    continue
                seen_roots.append(ws_root_real)

                rel_scope = os.path.relpath(ws_root_abs, root_abs).replace(os.sep, "/")
                if rel_scope == "":
                    rel_scope = "."
                units.append(
                    WorkspaceUnit(
                        language="rust",
                        scope=rel_scope,
                        root_abs=ws_root_abs,
                        package_manager="cargo",
                        config_files=_unit_configs(ws_root_abs, rel_scope),
                        metadata={
                            "metadata_resolved": True,
                            "cargo_available": True,
                            "member_count": len(member_ids) or len(member_manifests) or 1,
                            "has_default_members": bool(meta.get("workspace_default_members")),
                            "has_lockfile": os.path.isfile(os.path.join(ws_root_abs, "Cargo.lock")),
                            "member_manifests": sorted(set(member_manifests)),
                        },
                    )
                )
            else:
                # Cargo unavailable or metadata failed: still identify the Rust project,
                # avoiding duplicate member units nested inside an already-discovered root.
                if any(_is_within(manifest_dir, prev_root) for prev_root in seen_roots):
                    covered_manifests.add(manifest_real)
                    continue
                ws_root_real = os.path.realpath(manifest_dir)
                seen_roots.append(ws_root_real)
                covered_manifests.add(manifest_real)

                rel_scope = os.path.relpath(manifest_dir, root_abs).replace(os.sep, "/")
                if rel_scope == "":
                    rel_scope = "."
                units.append(
                    WorkspaceUnit(
                        language="rust",
                        scope=rel_scope,
                        root_abs=manifest_dir,
                        package_manager="cargo",
                        config_files=_unit_configs(manifest_dir, rel_scope),
                        metadata={
                            "metadata_resolved": False,
                            "cargo_available": bool(cargo_bin),
                            "has_lockfile": os.path.isfile(os.path.join(manifest_dir, "Cargo.lock")),
                            "member_manifests": [
                                os.path.relpath(manifest_abs, root_abs).replace(os.sep, "/")
                            ],
                        },
                    )
                )

        units.sort(key=lambda u: u.scope)
        return units

    def discover(self, project_root: str) -> AdapterDiscoveryResult:
        root_abs = os.path.abspath(project_root)
        units = self.detect_workspaces(root_abs)
        result = AdapterDiscoveryResult(workspaces=units)
        if not units:
            return result

        for unit in units:
            self._discover_unit(root_abs, unit, result)
        return result

    def _discover_unit(
        self,
        project_root: str,
        unit: WorkspaceUnit,
        result: AdapterDiscoveryResult,
    ) -> None:
        unit_root = unit.root_abs
        prefix = scope_prefix("rust", unit.scope)
        conflict_group = f"rust:{unit.scope}"

        cargo_bin = resolve_executable("cargo")
        cargo_exe = cargo_bin or "cargo"

        has_rustfmt_cfg = any(
            os.path.isfile(os.path.join(base, fn))
            for base in (unit_root, project_root)
            for fn in ("rustfmt.toml", ".rustfmt.toml")
        )
        member_manifests = list(unit.metadata.get("member_manifests") or [])
        has_clippy_cfg = _has_clippy_selection(unit_root, project_root, member_manifests)

        rustfmt_available, rustfmt_ver = (
            _probe_cargo_subcommand(cargo_bin, "fmt", unit_root) if cargo_bin else (False, None)
        )
        clippy_available, clippy_ver = (
            _probe_cargo_subcommand(cargo_bin, "clippy", unit_root) if cargo_bin else (False, None)
        )

        unit_rel_configs = [
            rel.replace(os.sep, "/")
            for rel in _RUST_CONFIG_FILES
            if os.path.isfile(os.path.join(unit_root, rel))
        ]

        if not unit.metadata.get("has_lockfile"):
            result.warnings.append(
                f"Rust workspace '{unit.scope}' has no Cargo.lock; discovered Cargo checks pass --locked "
                "so check mode will not silently generate a lockfile."
            )

        # 1. Formatting (rustfmt via cargo fmt -- --check; fix via explicit cargo fmt).
        # A Cargo manifest alone does not make optional rustfmt mandatory unless rustfmt config exists.
        fmt_configs = [
            f for f in ("rustfmt.toml", ".rustfmt.toml", "Cargo.toml", "rust-toolchain.toml", "rust-toolchain")
            if os.path.isfile(os.path.join(unit_root, f))
        ]
        fmt_meta: Dict[str, Any] = {"diagnostic_granularity": "command"}
        if cargo_bin and not rustfmt_available:
            fmt_meta["unresolved_status"] = "unavailable"
            fmt_meta["unresolved_reason"] = (
                "Cargo component 'rustfmt' is not installed for the active Rust toolchain"
            )
        result.checks.append(
            CheckDefinition(
                id=f"{prefix}:fmt",
                purpose="format",
                language="rust",
                package_scope=unit.scope,
                command=[cargo_exe, "fmt", "--", "--check"],
                fix_command=[cargo_exe, "fmt"],
                working_dir=unit.scope,
                config_files=fmt_configs,
                tool=ToolIdentity(
                    name="rustfmt",
                    version_command=[cargo_exe, "fmt", "--version"],
                    version=rustfmt_ver,
                    executable=cargo_bin if rustfmt_available else None,
                ),
                enforcement="required" if has_rustfmt_cfg else "advisory",
                tier="fast",
                parser="command",
                write_conflict_group=conflict_group,
                metadata=fmt_meta,
            )
        )

        # 2. Compiler check (cargo check) OR Clippy (cargo clippy) when Clippy is configured.
        # Avoid running both for the same scope without an explicit policy requirement.
        if has_clippy_cfg:
            clippy_meta: Dict[str, Any] = {}
            if cargo_bin and not clippy_available:
                clippy_meta["unresolved_status"] = "unavailable"
                clippy_meta["unresolved_reason"] = (
                    "Cargo component 'clippy' is not installed for the active Rust toolchain"
                )
            result.checks.append(
                CheckDefinition(
                    id=f"{prefix}:clippy",
                    purpose="lint",
                    language="rust",
                    package_scope=unit.scope,
                    command=[cargo_exe, "clippy", "--locked", "--message-format=json"],
                    working_dir=unit.scope,
                    config_files=unit_rel_configs,
                    tool=ToolIdentity(
                        name="clippy",
                        version_command=[cargo_exe, "clippy", "--version"],
                        version=clippy_ver,
                        executable=cargo_bin if clippy_available else None,
                    ),
                    enforcement="required",
                    tier="fast",
                    parser="cargo-json",
                    timeout_seconds=180,
                    metadata=clippy_meta,
                )
            )
        else:
            result.checks.append(
                CheckDefinition(
                    id=f"{prefix}:check",
                    purpose="check",
                    language="rust",
                    package_scope=unit.scope,
                    command=[cargo_exe, "check", "--locked", "--message-format=json"],
                    working_dir=unit.scope,
                    config_files=unit_rel_configs,
                    tool=ToolIdentity(
                        name="cargo",
                        version_command=[cargo_exe, "--version"],
                        executable=cargo_bin,
                    ),
                    enforcement="required",
                    tier="fast",
                    parser="cargo-json",
                    timeout_seconds=180,
                )
            )
            result.skipped_capabilities.append({
                "capability": f"{prefix}:clippy",
                "status": "not_applicable" if (not cargo_bin or clippy_available) else "unavailable",
                "reason": (
                    "Clippy is not selected by repository configuration (no clippy.toml/.clippy.toml "
                    "or [lints.clippy]); configure Clippy natively or add an explicit check in .system2/quality.json."
                ),
            })

        # 3. Tests (cargo test --locked, preserving native doc-test and default-member behavior).
        result.checks.append(
            CheckDefinition(
                id=f"{prefix}:test",
                purpose="test",
                language="rust",
                package_scope=unit.scope,
                command=[cargo_exe, "test", "--locked"],
                working_dir=unit.scope,
                config_files=unit_rel_configs,
                tool=ToolIdentity(
                    name="cargo",
                    version_command=[cargo_exe, "--version"],
                    executable=cargo_bin,
                ),
                enforcement="required",
                tier="task",
                parser="command",
                timeout_seconds=300,
                metadata={"diagnostic_granularity": "command"},
            )
        )
