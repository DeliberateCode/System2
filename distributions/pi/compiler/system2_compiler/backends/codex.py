"""Codex plugin backend: workflow skills, role skills, and an honest lock."""

import json
import os
from typing import List, Tuple

from system2_compiler.ir.graph import System2Graph

from . import _degradation, _yaml
from ._generated import GeneratedArtifactBackend
from ._guidance import (
    overlay_commands,
    overlay_doctor_guidance,
    render_deliberate_inquiry_body,
    render_orchestrator_guidance,
    render_role_guidance,
    role_contracts,
    use_workspace_overlay,
    workflow_status,
)

__all__ = ["CodexBackend"]

_DESCRIPTOR_PATH = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "capabilities", "codex.json"
)
_CODEX_LOCK = "system2.codex.lock.json"

_RUNTIME_BOUNDARY = (
    "System2 supplies workflow and role guidance through Codex skills and delegates "
    "through Codex's native subagent tools. Codex's sandbox, approval policy, and "
    "tool permissions remain authoritative. A separate agent thread is not a "
    "separate permission boundary."
)
_DISPATCH = (
    "Use Codex's native `spawn_agent` tool to start a fresh subagent thread. Do not "
    "fork the parent conversation. For pipeline roles use the verified installed "
    "skill. Send the handoff and any full inherited additions as text and attach the "
    "resolved role `SKILL.md` path as a skill item when the tool accepts `items`; "
    "otherwise require the child to read the absolute path first or supply the full "
    "verified skill text. For an inherited auxiliary send its full verified contract "
    "as text instead of a skill item. "
    "Wait for the result and close the completed thread once its evidence is collected. "
    "If the tools are unavailable, ask the user to enable subagents (`agents.enabled`) and start "
    "a new session; do not emulate them in the parent."
)


_ROUTING = (
    " This skill explicitly requests the specialist routing below. On `spawn_agent` "
    "set `fork_turns: \"none\"` and pass `reasoning_effort` and `model` as native "
    "arguments where supported. Check the live schema and `list_agent_models` when "
    "available. Pin the exact current model for inheritance if child defaults differ; "
    "omit inherited fields only when they follow the lead. Do not set service tiers."
)


def _load_descriptor() -> dict:
    with open(_DESCRIPTOR_PATH, "r", encoding="utf-8") as stream:
        return json.load(stream)


def _build_manifest(version: str) -> dict:
    return {
        "name": "system2",
        "version": version,
        "description": "Deliberate, outcome-driven engineering workflows for Codex.",
        "publisher": {
            "name": "DeliberateCode",
            "url": "https://github.com/DeliberateCode/System2",
        },
        "interface": {"displayName": "System2"},
        "skills": "./skills",
    }


def _frontmatter(name: str, description: str) -> List[str]:
    yaml = _yaml.dump({"name": name, "description": description}).rstrip("\n")
    return ["---", *yaml.splitlines(), "---", ""]


def _openai_yaml(display_name: str, short_description: str) -> str:
    return _yaml.dump({
        "interface": {
            "display_name": display_name,
            "short_description": short_description,
        },
        "policy": {
            "allow_implicit_invocation": False,
        },
    })


def _build_orchestrator_skill(ir: System2Graph, workspace: bool, content=None) -> str:
    lines = _frontmatter(
        "system2",
        "Explicitly run the System2 gate workflow and role contracts in Codex when invoked with $system2:system2.",
    )
    lines.extend([
        "# System2 orchestrator (Codex)",
        "",
        "## Runtime boundary",
        "",
        _RUNTIME_BOUNDARY,
        "System2 bundles opt-in monitoring hooks without modifying Codex configuration.",
        "",
    ])
    if workspace:
        lines.extend(render_orchestrator_guidance(
            ir, lambda name: f"`.system2/codex/skills/system2-role-{name}/SKILL.md`",
            "Delegate using Codex's native `spawn_agent` with fresh context. "
            "Use the exact composed role file below, not the installed base skill. "
            "Read it and pass its full guidance and the task handoff in the spawn message; "
            "these project files are not registered Codex skills. Wait for the result "
            "and close the completed thread after collecting evidence. If delegation "
            "is unavailable, report it and stop." + _ROUTING, content,
        ))
    else:
        lines.extend(use_workspace_overlay(
            "codex", f".system2/codex/{_CODEX_LOCK}", ".system2/codex/skills/system2/SKILL.md",
            "`$system2:system2-compose`",
        ))
        lines.extend(render_orchestrator_guidance(
            ir, lambda name: f"`$system2:system2-role-{name}`", _DISPATCH + _ROUTING, content
        ))
    lines.extend([
        "",
        "Use `$system2:system2-doctor` for a read-only summary of project workflow state.",
    ])
    return "\n".join(lines).rstrip() + "\n"


def _build_doctor_skill() -> str:
    lines = _frontmatter(
        "system2-doctor",
        "Read-only summary of System2 workflow and overlay state in the current project without starting an engineering workflow.",
    )
    lines.extend([
        "# System2 doctor (Codex)",
        "",
        *overlay_doctor_guidance("codex", f".system2/codex/{_CODEX_LOCK}"),
        *workflow_status(), "",
        _RUNTIME_BOUNDARY,
    ])
    return "\n".join(lines).rstrip() + "\n"


def _build_role_skill(ir: System2Graph, name: str, contract: str, content=None) -> str:
    lines = _frontmatter(
        f"system2-role-{name}",
        f"System2 {name} specialist role for Codex. Use only during an active System2 workflow or when explicitly requested for this specialist.",
    )
    lines.extend([
        f"# System2 role: {name} (Codex)",
        "",
        f"You are the System2 {name} specialist. Use this role only during an "
        "active System2 workflow handoff or when explicitly requested for this "
        "specialist. Follow the contract below in the current session, and if "
        "invoked directly outside an active System2 workflow complete only the "
        "bounded assignment without starting the full workflow. This skill "
        "supplies guidance only; Codex controls permissions and approvals.",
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
        "backend": "codex",
        "codex_plugin_version": ir.system2_version,
        "enforcement": "host-managed",
        "subagent_isolation": "separate-thread-context",
        "delegation_mode": "native-subagents",
        "FIDELITY": (
            _RUNTIME_BOUNDARY
            + " System2's role scopes, dangerous-command guidance, sensitive-path "
            "guidance, formatting, type-checking, budget reporting, and deliberate-inquiry "
            "interviewer restrictions are advisory (instructions-guided, not host-locked)."
        ),
        "capabilities": capabilities,
    }


def _build_deliberate_inquiry_skill(ir: System2Graph) -> str:
    lines = _frontmatter("deliberate-inquiry", ir.inquiry.skill_description)
    lines.append(render_deliberate_inquiry_body(ir, {
        "command": "$system2:deliberate-inquiry",
        "launch": (
            "start **one** separate Codex subagent thread via `spawn_agent` with "
            "`fork_turns: \"none\"` (so it does not inherit parent conversation history) and keep using that "
            "**exact same** interviewer across rounds. Pass the interviewer contract below alongside the actual "
            "request, constraints, relevant evidence, and open questions."
        ),
        "boundary": (
            "**Codex runtime boundary (instructions-guided, not host-locked):** Codex 0.179.0 plugins cannot bundle "
            "custom agent TOMLs, and Codex does not host-enforce full tool removal on subagents—even under read-only "
            "role configs, non-questioning tools (including web, image read, patch, MCP resource tools, and subagent "
            "tools) can remain declared. Unlike Pi, Claude Code, and Antigravity, Codex interviewer restrictions are "
            "**advisory / instructions-guided**, not host-enforced. Codex's own sandbox, approval policy, and tool "
            "permissions remain authoritative.\n\n"
            "- **Mandatory fallback when host-locked isolation is required:** If caller limits, confidentiality rules, "
            "or risk boundaries require host-enforced zero-tool isolation (strict no-web, no-file-read, no-MCP, or "
            "no-spawn guarantees), do **not** spawn an unrestricted Codex interviewer. Disclose this host limitation "
            "plainly and, where permitted, provide a grounded countercase labeled **self-critique** instead.\n\n"
            "**Interviewer contract (pass verbatim in the initial `spawn_agent` prompt):**\n\n"
            f"> {ir.inquiry.interviewer_contract}"
        ),
        "start": "Call `spawn_agent` with `fork_turns: \"none\"`, passing the interviewer contract above plus",
        "record": "Wait for its response with `wait_agent` and record the returned agent ID / path.",
        "reply": "Re-engage that exact same interviewer across rounds with",
        "same": "Continue on the same interviewer",
        "resume": (
            "Leave the interviewer thread open across owner turns and continue with `followup_task` (or "
            "`send_input`) once the owner answers. If a session reload or unavailable thread ID breaks "
            "continuity, disclose that honestly"
        ),
        "close": (
            "- When stopping or cancelling an open interview, close the interviewer thread with `close_agent` if the "
            "active Codex runtime exposes it; if no close verb is exposed (as observed on Codex 0.179.0's "
            "`collaboration.*` surface), leave it idle and disclose honestly that it could not be explicitly closed.\n"
        ),
    }, {
        r" It questions you privately, .*$": "",
        "never forward unrelated parent history": "never fork parent history",
        "After each interviewer response": "After each interviewer reply",
        r"(?<=not a full recap)\. ": (
            ":\n"
            "   - On Codex's `collaboration.*` surface (verified on Codex 0.179.0), use `followup_task` + `wait_agent` "
            "to wake an idle interviewer and run the next turn (do not rely on `send_message` alone to trigger a new turn).\n"
            "   - On legacy multi-agent tool surfaces that expose `send_input` / `resume_agent`, use `send_input` + "
            "`wait_agent` (and `resume_agent` if the thread was previously closed).\n"
            "   - "
        ),
    }))
    return "\n".join(lines).rstrip() + "\n"


def _planned_files(ir: System2Graph, workspace: bool, content=None) -> List[Tuple[str, str]]:
    planned = [("skills/system2/SKILL.md", _build_orchestrator_skill(ir, workspace, content))]
    if not workspace:
        planned.extend([
            (
                "skills/system2/agents/openai.yaml",
                _openai_yaml("System2", "Explicitly start the System2 engineering workflow."),
            ),
            (".codex-plugin/plugin.json", json.dumps(_build_manifest(ir.system2_version), indent=2) + "\n"),
            ("skills/system2-doctor/SKILL.md", _build_doctor_skill()),
            (
                "skills/system2-doctor/agents/openai.yaml",
                _openai_yaml("System2 Doctor", "Read-only System2 workflow and overlay status check."),
            ),
            ("skills/deliberate-inquiry/SKILL.md", _build_deliberate_inquiry_skill(ir)),
            (
                "skills/deliberate-inquiry/agents/openai.yaml",
                _openai_yaml("Deliberate Inquiry", ir.inquiry.skill_description),
            ),
        ])
        for name, display_name, description, profiles in (
            (
                "system2-compose",
                "System2 Compose",
                "Preview and manage System2 project overlays and profiles without starting an engineering workflow.",
                False,
            ),
            (
                "system2-profile",
                "System2 Profile",
                "Read-only listing and inspection of saved System2 overlay profiles without starting an engineering workflow.",
                True,
            ),
        ):
            lines = _frontmatter(name, description)
            lines.extend([f"# {description}", "", *overlay_commands("codex", profiles=profiles)])
            planned.append((f"skills/{name}/SKILL.md", "\n".join(lines).rstrip() + "\n"))
            planned.append((
                f"skills/{name}/agents/openai.yaml",
                _openai_yaml(display_name, description),
            ))
    for name, contract in role_contracts(ir, content):
        planned.append((
            os.path.join("skills", f"system2-role-{name}", "SKILL.md"),
            _build_role_skill(ir, name, contract, content),
        ))
        if not workspace:
            planned.append((
                os.path.join("skills", f"system2-role-{name}", "agents", "openai.yaml"),
                _openai_yaml(
                    f"System2 Role: {name}",
                    f"Bounded System2 {name} specialist role for explicit handoffs or direct requests.",
                ),
            ))

    return planned


class CodexBackend(GeneratedArtifactBackend):
    """Project a ``System2Graph`` onto a Codex plugin and capability lock."""

    name = "codex"
    lock_name = _CODEX_LOCK
    version_key = "codex_plugin_version"
    runtime_boundary = _RUNTIME_BOUNDARY

    def _planned_files(self, ir: System2Graph, content=None) -> List[Tuple[str, str]]:
        return _planned_files(ir, bool(self._prefix), content)

    def _lock_details(self, ir: System2Graph) -> dict:
        return _build_degradation_report(ir)
