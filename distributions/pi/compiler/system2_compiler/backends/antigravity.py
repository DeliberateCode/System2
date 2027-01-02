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
    render_deliberate_inquiry_body,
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


_ROUTING = (
    " On `invoke_subagent` use `Model: \"inherit\"` if offered, or verified native "
    "inheritance. Use only an explicitly requested, advertised model option for "
    "overrides. Model tiers are not effort. Unless this invocation exposes a separate "
    "effort control, report effort unsupported; never change session settings."
)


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


_MAX_SKILL_BODY_BYTES = 24000

_REFERENCE_GROUPS = (
    (
        "human-communication.md",
        "Human communication policy",
        "Apply to explanations, progress updates, approval requests, and specialist synthesis.",
        ("## Human communication policy",),
    ),
    (
        "quality-and-spec-audit.md",
        "Shared quality policy & specification audit",
        "Read before running repository quality checks or an optional `spec-audit`.",
        ("## Shared Quality Policy", "## Specification Audit"),
    ),
    (
        "post-execution.md",
        "Task scope, post-execution workflow, and regression loop",
        "Read the delegation contract before any handoff and the applicable verification rules before execution.",
        (
            "## Delegation contract",
            "## Task scope and change budget",
            "## Post-Execution Workflow",
            "## Maintenance / Regression Loop",
        ),
    ),
)

_LOGO_SVG = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 180 180" width="180" height="180" role="img" aria-label="Deliberate Code System2">
  <rect x="0" y="0" width="180" height="180" rx="32" fill="#FFFFFF"/>
  <path d="M56 60 L28 90 L56 120" fill="none" stroke="#002B6B" stroke-width="14" stroke-linecap="round" stroke-linejoin="round"/>
  <path d="M124 60 L152 90 L124 120" fill="none" stroke="#002B6B" stroke-width="14" stroke-linecap="round" stroke-linejoin="round"/>
  <path d="M70 91 L84 105 L112 75" fill="none" stroke="#009E9A" stroke-width="14" stroke-linecap="round" stroke-linejoin="round"/>
</svg>
"""


def _build_plugin_readme(version: str) -> str:
    return "\n".join([
        f"# System2 for Antigravity (v{version})",
        "",
        "Deliberate, outcome-driven, verification-first engineering workflows for Antigravity.",
        "",
        "## What this plugin provides",
        "",
        "- **5 opt-in skills** extending Antigravity's base orchestrator without touching repository `AGENTS.md` or `CLAUDE.md`:",
        "  - `/system2 <task>` — Start or resume a System2 gate workflow (Gates 0–5).",
        "  - `/deliberate-inquiry <request>` — Test assumptions and refine an assignment with a host-restricted questioning-only interviewer.",
        "  - `/system2-doctor` — Read-only status summary of `spec/` artifacts, diff, and overlay state.",
        "  - `/system2-compose` — Preview and apply optional project overlays or shared default profiles.",
        "  - `/system2-profile` — Read-only listing and inspection of saved overlay profiles.",
        "- **13 native pipeline specialist subagents** plus **1 dedicated `deliberate-interviewer` subagent** (`subagent: true`, `mainAgent: false`) with least-privilege native tool allowlists (`deliberate-interviewer` restricts tools to `send_message` with `inheritMcp: false`; `code-reviewer` is read-only; spec/doc roles omit shell execution).",
        "- **Bundled compiler & quality CLI** (`compiler/run.py`) for overlays, profiles, and `system2 quality` (requires Python 3.11+).",
        "",
        "## Usage",
        "",
        "Invoke `/system2 <your task>` explicitly when you want the gated workflow. Ordinary conversations remain outside System2.",
        "",
        "For full documentation, see https://github.com/DeliberateCode/System2/blob/main/docs/installation/antigravity.md.",
        "",
    ])


def _split_reference_sections(
    guidance_lines: List[str],
) -> Tuple[List[str], List[Tuple[str, str]]]:
    """Extract bulky reference sections into skills/system2/references/*.md."""
    heading_to_group = {
        heading: filename
        for filename, _title, _when, headings in _REFERENCE_GROUPS
        for heading in headings
    }
    inline: List[str] = []
    buckets: Dict[str, List[str]] = {filename: [] for filename, *_ in _REFERENCE_GROUPS}
    current_bucket = None

    for line in guidance_lines:
        if line.startswith("## "):
            current_bucket = heading_to_group.get(line.strip())
        if current_bucket is not None:
            buckets[current_bucket].append(line)
        else:
            inline.append(line)

    references: List[Tuple[str, str]] = []
    pointer_lines: List[str] = [
        "",
        "## Reference policies (read on demand)",
        "",
        "Read the bundled reference files under `./references/` relative to this skill when entering each phase:",
        "",
    ]
    for filename, title, when, _headings in _REFERENCE_GROUPS:
        body = "\n".join(buckets[filename]).strip()
        if not body:
            continue
        references.append((f"skills/system2/references/{filename}", body + "\n"))
        pointer_lines.append(f"- [{title}](./references/{filename}): {when}")

    if references:
        inline.extend(pointer_lines)
    return inline, references


def _build_manifest(version: str) -> dict:
    return {
        "name": "system2",
        "displayName": "System2",
        "version": version,
        "description": "Deliberate, outcome-driven engineering workflows for Antigravity.",
        "logo": "assets/logo.svg",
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


def _build_orchestrator_files(
    ir: System2Graph, workspace: bool, content=None
) -> List[Tuple[str, str]]:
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
        "System2 bundles opt-in monitoring hooks without modifying Antigravity configuration.",
        "",
    ])
    extra_files: List[Tuple[str, str]] = []
    if workspace:
        lines.extend(render_orchestrator_guidance(
            ir,
            lambda name: f"`.system2/antigravity/agents/{name}.md`",
            _WORKSPACE_DISPATCH + _ROUTING,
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
        guidance = render_orchestrator_guidance(
            ir,
            lambda name: f"`{name}`",
            _DISPATCH + _ROUTING,
            content,
            role_heading=(
                "Available specialist subagents (listed in workflow order; "
                "invoke via `invoke_subagent` with the matching `TypeName`; "
                "use only when relevant):"
            ),
        )
        inline, extra_files = _split_reference_sections(guidance)
        lines.extend(inline)
    lines.extend([
        "",
        "Use `/system2-doctor` for a read-only summary of project workflow state.",
    ])
    return [("skills/system2/SKILL.md", "\n".join(lines).rstrip() + "\n"), *extra_files]


def _build_orchestrator_skill(ir: System2Graph, workspace: bool, content=None) -> str:
    return _build_orchestrator_files(ir, workspace, content)[0][1]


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


def _build_deliberate_interviewer_agent(ir: System2Graph) -> str:
    lines = _frontmatter({
        "name": "deliberate-interviewer",
        "description": ir.inquiry.interviewer_description,
        "subagent": True,
        "mainAgent": False,
        "inheritMcp": False,
        "tools": ["send_message"],
    })
    lines.extend([
        "# Deliberate Interviewer (Antigravity)",
        "",
        ir.inquiry.interviewer_contract,
        "",
        "Reply to the parent agent via `send_message` and wait for follow-up messages.",
    ])
    return "\n".join(lines).rstrip() + "\n"


def _build_deliberate_inquiry_skill(ir: System2Graph) -> str:
    lines = _frontmatter({
        "name": "deliberate-inquiry",
        "description": ir.inquiry.skill_description,
    })
    lines.append(render_deliberate_inquiry_body(ir, {
        "command": "/deliberate-inquiry",
        "launch": (
            "launch **one** separate interviewer via "
            "`invoke_subagent(TypeName=\"deliberate-interviewer\", Role=\"Deliberate Interviewer\", Prompt=...)` "
            "and keep using that **exact same** interviewer across rounds."
        ),
        "boundary": (
            "In Antigravity, `deliberate-interviewer` is host-restricted via native plugin frontmatter "
            "(`subagent: true`, `mainAgent: false`, `inheritMcp: false`, `tools: [send_message]`), verified on "
            "Antigravity 1.6.4 to expose only `send_message` and `manage_task`—with no file-read, file-write, "
            "shell, web, subagent-spawn, or MCP tools. It cannot research, implement, delegate, or contact the owner."
        ),
        "start": "Call `invoke_subagent(TypeName=\"deliberate-interviewer\", ...)` with",
        "record": "Record the returned `conversationId` and wait for its message.",
        "reply": (
            "Re-engage the exact same idle interviewer using "
            "`send_message(Recipient=<conversationId>, Message=...)` with"
        ),
        "same": "Continue on the same `conversationId`",
        "resume": (
            "Keep the interviewer alive across owner turns and re-engage the same `conversationId` via "
            "`send_message` once the owner answers. If a session reload or server restart drops the active "
            "subagent `conversationId`, disclose that limitation honestly"
        ),
        "close": (
            "- When stopping or cancelling an open interview, terminate the interviewer cleanly with "
            "`manage_subagents(Action=\"kill\", ConversationIds=[<conversationId>])`.\n"
        ),
    }, {
        "After each interviewer response": "After each interviewer reply",
        "spawning a replacement pretending to be the same interviewer":
            "launching a fresh interviewer pretending to be the same one",
    }))
    return "\n".join(lines).rstrip() + "\n"


def _planned_files(
    ir: System2Graph, workspace: bool, content=None
) -> List[Tuple[str, str]]:
    planned = _build_orchestrator_files(ir, workspace, content)
    if not workspace:
        planned.extend([
            (
                "plugin.json",
                json.dumps(_build_manifest(ir.system2_version), indent=2) + "\n",
            ),
            ("README.md", _build_plugin_readme(ir.system2_version)),
            ("assets/logo.svg", _LOGO_SVG),
            ("skills/system2-doctor/SKILL.md", _build_doctor_skill()),
            ("skills/deliberate-inquiry/SKILL.md", _build_deliberate_inquiry_skill(ir)),
            ("agents/deliberate-interviewer.md", _build_deliberate_interviewer_agent(ir)),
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
