"""Thin ast-grep integration for cross-language advisory structural quality rules."""
from __future__ import annotations

import json
import os
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .adapters.base import resolve_executable
from .models import CheckDefinition, Finding, ToolIdentity

RULE_CATALOG: Dict[str, Dict[str, str]] = {
    "S2Q001": {
        "name": "empty-error-handler",
        "enforcement": "advisory",
        "languages": "python,typescript",
        "summary": "Explicitly empty error/exception handler detected.",
    },
    "S2Q002": {
        "name": "vacuous-literal-assertion",
        "enforcement": "advisory",
        "languages": "python,typescript",
        "summary": "Assertion comparing identical literals or constant truthy value detected.",
    },
    "S2Q003": {
        "name": "thin-forwarding-helper",
        "enforcement": "advisory",
        "languages": "python,typescript",
        "summary": "Single-call forwarding helper detected; review boundary/protocol value before changing.",
    },
}

SUPPORTED_STRUCTURAL_LANGUAGES = frozenset(
    lang.strip()
    for meta in RULE_CATALOG.values()
    for lang in meta.get("languages", "").split(",")
    if lang.strip()
)


def structural_rules_applicable(workspaces: Sequence[Dict[str, Any]]) -> bool:
    """Return True if at least one discovered workspace matches the shipped ast-grep rule languages."""
    return any(ws.get("language") in SUPPORTED_STRUCTURAL_LANGUAGES for ws in workspaces)


def packaged_ast_grep_config() -> str:
    """Return the absolute path to the packaged ast-grep sgconfig.yml."""
    return os.path.join(
        os.path.dirname(os.path.abspath(__file__)),
        "rules",
        "ast-grep",
        "sgconfig.yml",
    )


def resolve_ast_grep_executable(project_root: str) -> Optional[str]:
    """Locate ``ast-grep`` or ``sg`` in workspace-local bin dirs or PATH."""
    root_abs = os.path.abspath(project_root)
    search_dirs = [
        os.path.join(root_abs, "node_modules", ".bin"),
        os.path.join(root_abs, ".venv", "bin"),
        os.path.join(root_abs, "venv", "bin"),
    ]
    for name in ("ast-grep", "sg"):
        found = resolve_executable(name, search_dirs)
        if found:
            return found
    return None


def default_ast_grep_check(project_root: str) -> CheckDefinition:
    """Create the default advisory structural check backed by ast-grep."""
    exe = resolve_ast_grep_executable(project_root)
    bin_cmd = exe or "ast-grep"
    config_path = packaged_ast_grep_config()
    return CheckDefinition(
        id="structural:ast-grep",
        purpose="structural",
        language="shared",
        package_scope=".",
        command=[bin_cmd, "scan", "--config", config_path, "--json", "."],
        working_dir=".",
        config_files=[],
        tool=ToolIdentity(
            name="ast-grep",
            version_command=[bin_cmd, "--version"],
            executable=exe,
        ),
        enforcement="advisory",
        tier="fast",
        profile="structural",
        enabled=True,
        timeout_seconds=60,
        parser="ast-grep",
        source="builtin",
        metadata={"rules": list(RULE_CATALOG.keys()), "ast_grep_config": config_path},
    )


def parse_ast_grep_json(
    stdout: str,
    *,
    check_id: str,
    enforcement: str = "advisory",
    project_root: str = ".",
    working_dir: str = ".",
) -> List[Finding]:
    """Parse ``ast-grep scan --json`` output into normalized Findings."""
    text = stdout.strip()
    if not text:
        return []
    try:
        items = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValueError(f"Malformed ast-grep JSON output: {exc}") from exc
    if not isinstance(items, list):
        raise ValueError("Malformed ast-grep JSON output: expected a JSON array")

    findings: List[Finding] = []
    for item in items:
        if not isinstance(item, dict):
            raise ValueError("Malformed ast-grep diagnostic item")
        rule_id = str(item.get("ruleId") or "ast-grep")
        raw_file = str(item.get("file") or "")
        if raw_file and os.path.isabs(raw_file):
            try:
                rel_file = os.path.relpath(raw_file, project_root).replace(os.sep, "/")
            except ValueError:
                rel_file = raw_file.replace("\\", "/")
        else:
            norm = raw_file.replace("\\", "/")
            if working_dir and working_dir != "." and norm:
                rel_file = os.path.normpath(os.path.join(working_dir, norm)).replace(os.sep, "/")
            else:
                rel_file = norm.lstrip("./") if norm.startswith("./") else norm

        rng = item.get("range") or {}
        start = rng.get("start") or {}
        # ast-grep line/column are 0-based; normalize to 1-based.
        line = int(start["line"]) + 1 if "line" in start else None
        col = int(start["column"]) + 1 if "column" in start else None
        excerpt = str(item.get("text") or "").splitlines()[0].strip() if item.get("text") else ""
        findings.append(
            Finding(
                check_id=check_id,
                rule_id=rule_id,
                file=rel_file,
                line=line,
                column=col,
                symbol="",
                severity="advisory" if enforcement == "advisory" else str(item.get("severity") or "error"),
                enforcement=enforcement,
                code_excerpt=excerpt,
                message=str(item.get("message") or ""),
            )
        )
    return findings
