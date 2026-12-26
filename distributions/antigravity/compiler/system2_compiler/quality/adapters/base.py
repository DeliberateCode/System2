"""Extensible language adapter interface and registry for System2 quality checks."""
from __future__ import annotations

import os
import shutil
import subprocess
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence

from ..models import CheckDefinition


@dataclass
class WorkspaceUnit:
    """One discovered language package or workspace boundary inside a repository."""

    language: str
    scope: str  # Repo-relative POSIX path, e.g. "." or "packages/web"
    root_abs: str
    package_manager: str = ""
    config_files: List[str] = field(default_factory=list)
    metadata: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "language": self.language,
            "scope": self.scope,
            "package_manager": self.package_manager,
            "config_files": list(self.config_files),
            "metadata": dict(self.metadata),
        }


@dataclass
class AdapterDiscoveryResult:
    """Checks, skipped/unavailable capabilities, and warnings from one adapter."""

    workspaces: List[WorkspaceUnit] = field(default_factory=list)
    checks: List[CheckDefinition] = field(default_factory=list)
    skipped_capabilities: List[Dict[str, Any]] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)


class LanguageAdapter:
    """Base contract for small language-specific quality adapters."""

    name: str = "generic"

    def detect_workspaces(self, project_root: str) -> List[WorkspaceUnit]:
        raise NotImplementedError

    def discover(self, project_root: str) -> AdapterDiscoveryResult:
        raise NotImplementedError


def probe_tool_version(command: Sequence[str], cwd: str) -> Optional[str]:
    """Run a version command safely and return its first non-empty output line."""
    try:
        proc = subprocess.run(
            list(command),
            cwd=cwd,
            capture_output=True,
            text=True,
            timeout=10,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    output = (proc.stdout or proc.stderr or "").strip()
    if not output:
        return None
    for raw_line in output.splitlines():
        line = raw_line.strip()
        if line and not all(ch in "-=*_ " for ch in line):
            return line[:120]
    return output.splitlines()[0].strip()[:120]


def resolve_executable(name: str, search_dirs: Sequence[str] = ()) -> Optional[str]:
    """Locate an executable in workspace-local bin dirs first, then PATH."""
    for directory in search_dirs:
        if not directory:
            continue
        candidate = os.path.join(directory, name)
        if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
            return candidate
    return shutil.which(name)


def scope_prefix(language: str, scope: str) -> str:
    """Build a readable, stable check ID prefix for a workspace scope."""
    norm = scope.strip("/").replace("\\", "/")
    if not norm or norm == ".":
        return language
    safe = norm.replace("/", "-").replace(" ", "_")
    return f"{language}:{safe}"


ADAPTER_REGISTRY: List[LanguageAdapter] = []


def register_adapter(adapter: LanguageAdapter) -> None:
    """Register a language adapter (replacing any existing adapter with the same name)."""
    for idx, existing in enumerate(ADAPTER_REGISTRY):
        if existing.name == adapter.name:
            ADAPTER_REGISTRY[idx] = adapter
            return
    ADAPTER_REGISTRY.append(adapter)


def discover_workspace_checks(project_root: str) -> Dict[str, Any]:
    """Run all registered language adapters over *project_root*."""
    workspaces: List[Dict[str, Any]] = []
    checks: List[CheckDefinition] = []
    skipped: List[Dict[str, Any]] = []
    warnings: List[str] = []

    for adapter in ADAPTER_REGISTRY:
        res = adapter.discover(project_root)
        workspaces.extend(unit.to_dict() for unit in res.workspaces)
        checks.extend(res.checks)
        skipped.extend(res.skipped_capabilities)
        warnings.extend(res.warnings)

    return {
        "workspaces": workspaces,
        "checks": checks,
        "skipped_capabilities": skipped,
        "warnings": warnings,
    }
