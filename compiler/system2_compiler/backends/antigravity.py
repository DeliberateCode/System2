"""Antigravity plugin backend: workflow skills, native subagents, and an honest lock."""

import json
import os
import re
from typing import Dict, List, Sequence, Tuple

from system2_compiler.ir.graph import System2Graph

from . import _degradation, _yaml
from ._generated import GeneratedArtifactBackend
from ._guidance import (
    _template_section,
    overlay_commands,
    overlay_doctor_guidance,
    render_orchestrator_guidance,
    render_role_guidance,
    role_contracts,
    use_workspace_overlay,
    workflow_status,
)

__all__ = ["AntigravityBackend"]

_DESCRIPTOR_PATH = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "capabilities", "antigravity.json"
)
_ANTIGRAVITY_LOCK = "system2.antigravity.lock.json"

_TOOL_MAP = {
    "Read": ("read_file",),
    "Glob": ("read_file",),
    "Grep": ("read_file",),
    "Edit": ("edit_file",),
    "MultiEdit": ("edit_file",),
    "Write": ("write_file",),
    "Bash": ("run_command", "manage_task"),
    "WebSearch": ("search_web",),
    "WebFetch": ("search_web",),
}

_RUNTIME_BOUNDARY = (
    "System2 extends Antigravity's base orchestrator through plugin skills and "
    "delegates specialist work through Antigravity's native subagent tools "
    "(`invoke_subagent` and `send_message`). Antigravity's sandbox, approval "
    "policy, and tool permissions remain authoritative. A separate subagent is "
    "not a separate permission boundary."
)
_DISPATCH = (
    "Use Antigravity's native `invoke_subagent` tool with the matching "
    "specialist `TypeName` (for example `executor` or `code-reviewer`) to start "
    "a fresh subagent context. Do not fork the parent conversation. Pass the "
    "full task handoff and any verified inherited additions in `Prompt`, and "
    "use `send_message` only to continue or recover evidence from that same "
    "subagent. Wait for the subagent's completion message before advancing. For "
    "an inherited auxiliary role without a registered subagent, send its full "
    "verified contract and bounded read-only assignment to a compatible "
    "read-only subagent (`research`) rather than a pipeline reviewer. If "
    "subagent invocation is unavailable, report the blocker and stop; do not "
    "emulate specialist roles in the parent."
)
_WORKSPACE_DISPATCH = (
    "Delegate using Antigravity's native `invoke_subagent` with fresh context "
    "(`TypeName: \"self\"`, or `research` for read-only roles). Use the exact "
    "composed role file below, not the installed base agent. Read it and pass "
    "its full guidance and the task handoff in `Prompt`; these project-local "
    "files are not registered plugin subagents. Wait for the result before "
    "advancing. If delegation is unavailable, report it and stop."
)


def _load_descriptor() -> dict:
    with open(_DESCRIPTOR_PATH, "r", encoding="utf-8") as stream:
        return json.load(stream)


def _map_tools(source_tools: Sequence[str]) -> List[str]:
    mapped: List[str] = []
    for tool in source_tools:
        for native in _TOOL_MAP.get(tool, ()):
            if native not in mapped:
                mapped.append(native)
    return mapped or ["read_file"]


def _role_responsibilities(ir: System2Graph) -> Dict[str, str]:
    responsibilities: Dict[str, str] = {}
    for line in _template_section(ir, "Delegation map (preferred order)").splitlines():
        match = re.fullmatch(r"\d+\) (?:system2:)?([a-z0-9-]+): (.+)", line)
        if match:
            responsibilities[match[1]] = match[2]
    return responsibilities


def _build_manifest(version: str) -> dict:
    return {
        "name": "system2",
        "displayName": "System2",
        "version": version,
        "description": "Deliberate, spec-driven engineering workflows for Antigravity.",
        "author": {
            "name": "DeliberateCode",
            "url": "https://github.com/DeliberateCode",
        },
        "repository": "https://github.com/DeliberateCode/System2",
        "suggestedPrompts": [
            "Run /system2 to plan and implement a feature with spec gates",
            "Run /system2-doctor to inspect spec/ state and workflow status",
            "Use code-reviewer in spec-audit mode to audit spec/",
        ],
    }


def _frontmatter(fields: dict) -> List[str]:
    yaml = _yaml.dump(fields).rstrip("\n")
    return ["---", *yaml.splitlines(), "---", ""]


def _build_orchestrator_skill(ir: System2Graph, workspace: bool, content=None) -> str:
    lines = _frontmatter({
        "name": "system2",
        "description": (
            "Explicitly run the System2 gate workflow and specialist subagents "
            "in Antigravity when invoked with /system2."
        ),
    })
    lines.extend([
        "# System2 orchestrator (Antigravity)",
        "",
        "## Runtime boundary",
        "",
        _RUNTIME_BOUNDARY,
        "System2 does not install hooks or modify Antigravity configuration.",
        "",
    ])
    if workspace:
        lines.extend(render_orchestrator_guidance(
            ir,
            lambda name: f"`.system2/antigravity/agents/{name}.md`",
            _WORKSPACE_DISPATCH,
            content,
            role_heading=(
                "Available composed specialist definitions (listed in workflow "
                "order; use only when relevant):"
            ),
        ))
    else:
        lines.extend(use_workspace_overlay(
            "antigravity",
            f".system2/antigravity/{_ANTIGRAVITY_LOCK}",
            ".system2/antigravity/skills/system2/SKILL.md",
            "`/system2-compose`",
        ))
        lines.extend(render_orchestrator_guidance(
            ir,
            lambda name: f"`{name}`",
            _DISPATCH,
            content,
            role_heading=(
                "Available specialist subagents (listed in workflow order; "
                "invoke via `invoke_subagent` with the matching `TypeName`; "
                "use only when relevant):"
            ),
        ))
    lines.extend([
        "",
        "Use `/system2-doctor` for a read-only summary of project workflow state.",
    ])
    return "\n".join(lines).rstrip() + "\n"


def _build_doctor_skill() -> str:
    lines = _frontmatter({
        "name": "system2-doctor",
        "description": (
            "Read-only summary of System2 workflow and overlay state in the "
            "current project without starting an engineering workflow."
        ),
    })
    lines.extend([
        "# System2 doctor (Antigravity)",
        "",
        *overlay_doctor_guidance(
            "antigravity", f".system2/antigravity/{_ANTIGRAVITY_LOCK}"
        ),
        *workflow_status(),
        "",
        _RUNTIME_BOUNDARY,
    ])
    return "\n".join(lines).rstrip() + "\n"


def _build_role_skill(
    ir: System2Graph, name: str, contract: str, content=None
) -> str:
    role_tools = {role.name: _map_tools(role.tools) for role in ir.roles}
    responsibilities = _role_responsibilities(ir)
    tools = role_tools.get(name, ["read_file"])
    responsibility = responsibilities.get(name, "")
    summary = f" ({responsibility})" if responsibility else ""
    description = (
        f"System2 {name} specialist subagent{summary}. Use only during an "
        "active System2 workflow or when explicitly requested for this specialist."
    )
    lines = _frontmatter({
        "name": name,
        "description": description,
        "subagent": True,
        "mainAgent": False,
        "tools": tools,
    })
    lines.extend([
        f"# System2 specialist: {name} (Antigravity)",
        "",
        f"You are the System2 {name} specialist subagent. Use this role only "
        "during an active System2 workflow handoff or when explicitly requested "
        "for this specialist. Follow the contract below, and if invoked directly "
        "outside an active System2 workflow complete only the bounded assignment "
        "without starting the full workflow. Never hand-edit System2-generated "
        f"`{_ANTIGRAVITY_LOCK}` files. This definition supplies guidance only; "
        "Antigravity controls sandboxing, permissions, and approvals.",
        "",
        *render_role_guidance(ir, name, contract, content),
    ])
    return "\n".join(lines).rstrip() + "\n"


def _build_degradation_report(ir: System2Graph) -> dict:
    capabilities = _degradation.build_capability_records(
        _load_descriptor(),
        _degradation.ir_capability_union(ir.capabilities.by_agent),
        fields=("status", "mechanism", "enforced", "gated"),
        allow_native=False,
    )
    return {
        "backend": "antigravity",
        "antigravity_plugin_version": ir.system2_version,
        "enforcement": "host-managed",
        "subagent_isolation": "native-plugin-subagents",
        "delegation_mode": "native-subagents",
        "FIDELITY": (
            _RUNTIME_BOUNDARY
            + " System2's role scopes, dangerous-command guidance, sensitive-path "
            "guidance, formatting, type-checking, and budget reporting are advisory."
        ),
        "capabilities": capabilities,
    }


def _planned_files(
    ir: System2Graph, workspace: bool, content=None
) -> List[Tuple[str, str]]:
    planned = [
        ("skills/system2/SKILL.md", _build_orchestrator_skill(ir, workspace, content))
    ]
    if not workspace:
        planned.extend([
            (
                "plugin.json",
                json.dumps(_build_manifest(ir.system2_version), indent=2) + "\n",
            ),
            ("skills/system2-doctor/SKILL.md", _build_doctor_skill()),
        ])
        for name, description, profiles in (
            (
                "system2-compose",
                "Preview and manage System2 project overlays and profiles without starting an engineering workflow.",
                False,
            ),
            (
                "system2-profile",
                "Read-only listing and inspection of saved System2 overlay profiles without starting an engineering workflow.",
                True,
            ),
        ):
            lines = _frontmatter({"name": name, "description": description})
            lines.extend([
                f"# {description}",
                "",
                *overlay_commands("antigravity", profiles=profiles),
            ])
            planned.append((f"skills/{name}/SKILL.md", "\n".join(lines).rstrip() + "\n"))

    for name, contract in role_contracts(ir, content):
        planned.append((
            os.path.join("agents", f"{name}.md"),
            _build_role_skill(ir, name, contract, content),
        ))

    return planned


class AntigravityBackend(GeneratedArtifactBackend):
    """Project a ``System2Graph`` onto an Antigravity plugin and capability lock."""

    name = "antigravity"
    lock_name = _ANTIGRAVITY_LOCK
    version_key = "antigravity_plugin_version"
    runtime_boundary = _RUNTIME_BOUNDARY

    def _planned_files(
        self, ir: System2Graph, content=None
    ) -> List[Tuple[str, str]]:
        return _planned_files(ir, bool(self._prefix), content)

    def _lock_details(self, ir: System2Graph) -> dict:
        return _build_degradation_report(ir)
