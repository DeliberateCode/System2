"""Built-in language adapters (Python and TypeScript) plus extension registry."""
from __future__ import annotations

from .base import (
    ADAPTER_REGISTRY,
    AdapterDiscoveryResult,
    LanguageAdapter,
    WorkspaceUnit,
    discover_workspace_checks,
    probe_tool_version,
    register_adapter,
    resolve_executable,
)
from .python import PythonAdapter
from .typescript import TypeScriptAdapter

register_adapter(PythonAdapter())
register_adapter(TypeScriptAdapter())

__all__ = [
    "ADAPTER_REGISTRY",
    "AdapterDiscoveryResult",
    "LanguageAdapter",
    "PythonAdapter",
    "TypeScriptAdapter",
    "WorkspaceUnit",
    "discover_workspace_checks",
    "probe_tool_version",
    "register_adapter",
    "resolve_executable",
]
