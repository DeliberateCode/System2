"""Built-in language adapters (Python, TypeScript, Rust, Java, and C++) plus extension registry."""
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
from .cpp import CppAdapter
from .java import JavaAdapter
from .python import PythonAdapter
from .rust import RustAdapter
from .typescript import TypeScriptAdapter

register_adapter(PythonAdapter())
register_adapter(TypeScriptAdapter())
register_adapter(RustAdapter())
register_adapter(JavaAdapter())
register_adapter(CppAdapter())

__all__ = [
    "ADAPTER_REGISTRY",
    "AdapterDiscoveryResult",
    "CppAdapter",
    "JavaAdapter",
    "LanguageAdapter",
    "PythonAdapter",
    "RustAdapter",
    "TypeScriptAdapter",
    "WorkspaceUnit",
    "discover_workspace_checks",
    "probe_tool_version",
    "register_adapter",
    "resolve_executable",
]
