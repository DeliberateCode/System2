"""Front-end assembly: build a ``System2Graph`` from validated inputs."""

import os
import re
from typing import Callable, Dict, List, Optional, Tuple

from system2_compiler.channel_version import _resolve_system2_version

from . import anchors as _anchors
from . import capabilities as _capabilities
from . import contributions as _contributions
from .anchors import AnchorTable
from .capabilities import CapabilitySet
from .graph import (
    BaseTemplate,
    Contribution,
    DelegationContract,
    GateGraph,
    GateNode,
    InquirySource,
    MaintenanceLoop,
    OrderedContributions,
    OverlayInput,
    PostExecution,
    ProfileRef,
    Role,
    SpecArtifact,
    System2Graph,
    TriggerRule,
    Warnings,
)

SCHEMA_VERSION = "system2-graph/1.0.0"

_SECTION_RE = re.compile(r"^## (.+)$")
_GATE_CHECKLIST_RE = re.compile(r"^- Gate (\d+) \(([^)]+)\): (.+)$")
_DELEGATION_RE = re.compile(r"^\d+\) (?:system2:)?([a-z0-9-]+):")

_WORKFLOW_BEGIN = "<!-- BEGIN SYSTEM2 WORKFLOW -->"
_WORKFLOW_END = "<!-- END SYSTEM2 WORKFLOW -->"

_ROLE_CONTRACT_REPLACEMENTS = (
    (
        "CLAUDE.md / .claude/rules/ / tests / evals",
        "repository instructions / repository rules / tests / evals",
    ),
    (".claude/settings.json", "harness settings"),
    (".claude/rules/*.md", "repository rule files"),
    (".claude/rules/", "repository rules/"),
    ("CLAUDE.md", "repository instructions"),
    ("Claude Code CLI", "active harness"),
    ("Claude Code", "the active harness"),
    (
        "`plugin/allowlists/*.regex` convention",
        "the repository's regex-per-line path-pattern convention",
    ),
    ("`executor.regex`", "the default executor write scope"),
    ("`attempt_completion`", "a final completion response"),
    ("attempt_completion", "a final completion response"),
)


class RoleContractError(ValueError):
    """A canonical role source cannot produce a valid neutral contract."""


# Base workflow template (loaded exclusively from plugin/skills/run/SKILL.md)

def _read_text(root: str, relative: str) -> str:
    with open(os.path.join(root, relative), "r", encoding="utf-8") as fh:
        return fh.read()


def _load_base_template(base_path: str, read_text=_read_text) -> str:
    """Read the canonical System2 workflow body from ``skills/run/SKILL.md``."""
    relative_path = "skills/run/SKILL.md"
    try:
        skill_content = read_text(base_path, relative_path)
    except (OSError, UnicodeError):
        raise RoleContractError(
            f"Canonical workflow source is missing or unreadable: {relative_path}"
        ) from None

    begin = skill_content.find(_WORKFLOW_BEGIN)
    end = skill_content.find(_WORKFLOW_END)
    if begin == -1 or end == -1 or end <= begin:
        raise RoleContractError(
            f"Canonical workflow source is missing {_WORKFLOW_BEGIN}/{_WORKFLOW_END} markers: {relative_path}"
        )

    body = skill_content[begin + len(_WORKFLOW_BEGIN):end].strip("\n")
    if not body.strip():
        raise RoleContractError(
            f"Canonical workflow source is empty: {relative_path}"
        )
    return body + "\n"


def _load_described(relative_path: str, base_path: str, read_text=_read_text) -> Tuple[str, str]:
    """Return the frontmatter description and the body of a canonical Markdown source."""
    try:
        text = read_text(base_path, relative_path)
    except (OSError, UnicodeError):
        raise RoleContractError(f"Canonical source is missing or unreadable: {relative_path}") from None
    match = re.match(r"---\n(.*?)\n---\n(.*)", text, re.DOTALL)
    # The three generated channels re-serialize this value, so accept only a plain one-line scalar.
    description = match and re.search(r"^description: ([A-Za-z].*)$", match.group(1), re.MULTILINE)
    if not description or not match.group(2).strip():
        raise RoleContractError(f"Canonical source needs a plain one-line description and a body: {relative_path}")
    return description.group(1).strip(), match.group(2).strip()


def _load_inquiry(base_path: str, read_text=_read_text) -> InquirySource:
    """Load the skill and interviewer contract that every channel shares."""
    return InquirySource(
        *_load_described("skills/deliberate-inquiry/SKILL.md", base_path, read_text),
        *_load_described("agents/deliberate-interviewer.md", base_path, read_text),
    )


def _section_offsets(text: str) -> Dict[str, int]:
    """Locate each ``## <Section>`` heading's line index in the base template."""
    offsets: Dict[str, int] = {}
    for idx, line in enumerate(text.splitlines()):
        m = _SECTION_RE.match(line)
        if m and m.group(1) not in offsets:
            offsets[m.group(1)] = idx
    return offsets


def _section_text(text: str, heading: str) -> str:
    """Return the verbatim text of the ``## <heading>`` section (heading to next
    same-or-higher level heading), or the empty string if absent."""
    lines = text.splitlines(keepends=True)
    start = None
    for idx, line in enumerate(lines):
        m = _SECTION_RE.match(line.rstrip("\n"))
        if m and m.group(1) == heading:
            start = idx
            break
    if start is None:
        return ""
    end = len(lines)
    for idx in range(start + 1, len(lines)):
        s = lines[idx]
        if s.startswith("## ") or s.startswith("# "):
            end = idx
            break
    return "".join(lines[start:end])


# Ordered contributions (lifted index + topological sort)

_ANCHOR_SCOPE_RE = re.compile(r"^agents\.([^.]+)\.prompt_sections\.(.+)$")


def _build_ordered_contributions(
    validated_manifests: List[dict],
    overlay_path_map: Dict[str, str],
    anchor_table: AnchorTable,
    *,
    strict: bool = False,
) -> Tuple[OrderedContributions, List[str]]:
    """Build the per-scope, topologically-sorted ``OrderedContributions``."""
    index = _contributions.build_contribution_index(
        validated_manifests, anchor_table.anchors_by_agent()
    )
    scopes: Dict[Tuple[str, str], List[Contribution]] = {}
    sort_warnings: List[str] = []

    for (type_path, target), entries in index.items():
        try:
            sorted_entries, sw = _contributions.topological_sort(entries, type_path)
        except ValueError:
            if strict:
                raise
            continue
        sort_warnings.extend(sw)

        anchor_ref = None
        m = _ANCHOR_SCOPE_RE.match(type_path)
        if m:
            anchor_ref = anchor_table.resolve(m.group(1), m.group(2))

        records = [
            Contribution(
                overlay_name=oname,
                contribution_type=type_path,
                raw=contrib,
                overlay_path=overlay_path_map.get(oname, ""),
                contribution_id=contrib.get("id"),
                anchor=anchor_ref,
            )
            for oname, contrib in sorted_entries
        ]
        scopes[(type_path, target)] = records

    return OrderedContributions(scopes=scopes), sort_warnings


# Structured inventory derivation

# Agent and allowlist names differ, so map them explicitly. Unmapped roles are read-only.
_ROLE_ALLOWLISTS = {
    "repo-governor": "repo-governor.regex",
    "spec-coordinator": "spec-context.regex",
    "requirements-engineer": "spec-requirements.regex",
    "design-architect": "spec-design.regex",
    "task-planner": "spec-tasks.regex",
    "executor": "executor.regex",
    "test-engineer": "test-engineer.regex",
    "security-sentinel": "spec-security.regex",
    "eval-engineer": "spec-evals.regex",
    "docs-release": "docs-release.regex",
    "postmortem-scribe": "postmortems.regex",
    "mcp-toolsmith": "mcp.regex",
}


def _load_write_scope(name: str, base_path: str, read_text=_read_text) -> str:
    """Return the path-allow regex for *name* from its mapped allowlist file."""
    filename = _ROLE_ALLOWLISTS.get(name)
    if not filename:
        return ""
    try:
        lines = read_text(base_path, f"allowlists/{filename}").splitlines()
    except OSError:
        if read_text is not _read_text:
            raise
        return ""
    patterns = [
        stripped
        for raw in lines
        if (stripped := raw.strip()) and not stripped.startswith("#")
    ]
    if not patterns:
        return ""
    if len(patterns) == 1:
        return patterns[0]
    return "|".join(f"(?:{pattern})" for pattern in patterns)


def _load_role_tools(name: str, base_path: str, read_text=_read_text) -> List[str]:
    """Load the canonical role's frontmatter tool list in source order."""
    relative_path = os.path.join("plugin", "agents", f"{name}.md")
    try:
        lines = read_text(base_path, f"agents/{name}.md").splitlines()
    except (OSError, UnicodeError):
        raise RoleContractError(
            f"Role contract {name!r} is missing or unreadable: {relative_path}"
        )
    if not lines or lines[0].strip() != "---":
        raise RoleContractError(
            f"Role contract {name!r} has no frontmatter: {relative_path}"
        )
    tools: List[str] = []
    in_tools = False
    closed = False
    for line in lines[1:]:
        if line.strip() == "---":
            closed = True
            break
        if line == "tools:":
            in_tools = True
            continue
        if in_tools:
            match = re.match(r"^\s+-\s+([A-Za-z][A-Za-z0-9_-]*)\s*$", line)
            if match:
                tools.append(match.group(1))
                continue
            if line and not line[0].isspace():
                in_tools = False
    if not closed:
        raise RoleContractError(
            f"Role contract {name!r} has unterminated frontmatter: {relative_path}"
        )
    if not tools:
        raise RoleContractError(
            f"Role contract {name!r} has no tools: {relative_path}"
        )
    return tools


def _load_role_contract(name: str, base_path: str, read_text=_read_text) -> str:
    """Load and validate a harness-neutral canonical role body."""
    relative_path = os.path.join("plugin", "agents", f"{name}.md")
    try:
        text = read_text(base_path, f"agents/{name}.md")
    except (OSError, UnicodeError):
        raise RoleContractError(
            f"Role contract {name!r} is missing or unreadable: {relative_path}"
        )

    if not text.strip():
        raise RoleContractError(f"Role contract {name!r} is empty: {relative_path}")

    lines = text.splitlines()
    if lines[0].strip() == "---":
        for idx, line in enumerate(lines[1:], start=1):
            if line.strip() == "---":
                body = "\n".join(lines[idx + 1:]).strip()
                break
        else:
            raise RoleContractError(
                f"Role contract {name!r} has unterminated frontmatter: "
                f"{relative_path}"
            )
    else:
        body = text.strip()

    if not body:
        raise RoleContractError(f"Role contract {name!r} is empty: {relative_path}")
    for source, neutral in _ROLE_CONTRACT_REPLACEMENTS:
        body = body.replace(source, neutral)
    return body


def _derive_roles(
    anchor_map: dict, capabilities: CapabilitySet, base_path: str, read_text=_read_text
) -> List[Role]:
    """Derive the 13-agent role inventory from ``anchor-map.json``."""
    names = sorted(anchor_map.get("agents", {}).keys())
    return [
        Role(
            name=name,
            gate_role="",
            write_scope=_load_write_scope(name, base_path, read_text),
            model_hint=None,
            capabilities=list(capabilities.by_agent.get(name, [])),
            pipeline=True,
            contract_text=_load_role_contract(name, base_path, read_text),
            tools=_load_role_tools(name, base_path, read_text),
        )
        for name in names
    ]


def _derive_gate_graph(
    base_text: str, ordered: OrderedContributions
) -> GateGraph:
    """Derive Gate 0->5 nodes (+ ordered edges) from the base CLAUDE.md gate
    checklist, attaching per-gate overlay consultation contributions."""
    gates: List[GateNode] = []
    for line in base_text.splitlines():
        m = _GATE_CHECKLIST_RE.match(line)
        if not m:
            continue
        number = int(m.group(1))
        scope = f"orchestrator.gates.{number}.consultation"
        consultations = ordered.scopes.get((scope, scope), [])
        gates.append(
            GateNode(
                number=number,
                name=m.group(2),
                checklist_text=m.group(3),
                consultations=list(consultations),
            )
        )
    gates.sort(key=lambda g: g.number)
    edges = [
        (gates[i].number, gates[i + 1].number)
        for i in range(len(gates) - 1)
    ]
    approval_rule = ""
    for line in _section_text(base_text, "Operating principles").splitlines():
        if line.startswith("- Quality gates."):
            approval_rule = line[2:].strip()
            break
    return GateGraph(
        gates=gates,
        edges=edges,
        approval_rule=approval_rule,
    )


def _derive_delegation_contract(
    base_text: str, ordered: OrderedContributions
) -> DelegationContract:
    """Derive delegation requirements, role order, and advisory sources."""
    required_fields: List[str] = []
    section = _section_text(base_text, "Delegation contract")
    for line in section.splitlines():
        sm = re.match(r"^- ([A-Z][A-Za-z /-]+?)(?: \(| \[|:|$)", line.strip())
        if sm:
            required_fields.append(sm.group(1).strip())

    preferred_order: List[str] = []
    for line in base_text.splitlines():
        dm = _DELEGATION_RE.match(line.strip())
        if dm:
            preferred_order.append(dm.group(1))

    advisory_sources = list(
        ordered.scopes.get(
            ("delegation.advisory_sources", "delegation.advisory_sources"), []
        )
    )
    return DelegationContract(
        required_fields=required_fields,
        preferred_order=preferred_order,
        advisory_sources=advisory_sources,
    )


def _derive_post_execution(base_text: str) -> PostExecution:
    """Derive the post-execution policy as neutral structure + opaque section text."""
    opaque = _section_text(base_text, "Post-Execution Workflow")
    boomerang_cap = 3
    cap_m = re.search(r"boomerang count[^\n]*reaches (\d+)", base_text)
    if cap_m:
        boomerang_cap = int(cap_m.group(1))
    execution_order = [
        "test-engineer",
        "code-reviewer (simplification)",
        "security-sentinel",
        "eval-engineer",
        "docs-release",
        "code-reviewer",
    ]
    trigger_rules = [
        TriggerRule(
            agent="test-engineer",
            condition="meaningful affected behavior lacks adequate verification; evidence is insufficient, contradictory, or ambiguous; consequential edge cases, integration boundaries, runtime behavior, failure diagnosis, defect consequences, or an explicit user/repository obligation warrant independent assessment",
            always=False,
        ),
        TriggerRule(
            agent="code-reviewer (simplification)",
            condition="nontrivial hand-authored complexity warrants a proportional simplification pass (not generated diff size alone)",
            always=False,
        ),
        TriggerRule(
            agent="security-sentinel",
            condition="change affects security boundary, permissions, auth, secrets, data handling, or untrusted-input surface (keyword/path matches are relevance cues)",
            always=False,
        ),
        TriggerRule(
            agent="eval-engineer",
            condition="change affects agent/LLM behavior, prompts, or tool contracts warranting evaluation (keyword/path matches are relevance cues)",
            always=False,
        ),
        TriggerRule(
            agent="docs-release",
            condition="change affects user-facing behavior, documented contracts, or maintained docs (keyword/path matches are relevance cues)",
            always=False,
        ),
        TriggerRule(
            agent="code-reviewer",
            condition="a consequential architectural decision, material risk, integration boundary, or explicit obligation warrants intermediate normal review before the final boundary",
            always=False,
        ),
        TriggerRule(
            agent="code-reviewer",
            condition="after all authorized implementation is complete and applicable required checks are current, one fresh independent read-only normal review must cover the complete authorized candidate before Gate 5",
            always=True,
        ),
    ]
    blocker_policy = {
        "boomerang_cap": boomerang_cap,
        "on_blockers": "user-gate",
        "options": ["delegate-fix", "override", "abort"],
    }
    return PostExecution(
        trigger_rules=trigger_rules,
        execution_order=execution_order,
        blocker_policy=blocker_policy,
        boomerang_cap=boomerang_cap,
        opaque_text=opaque,
    )


def _derive_maintenance_loop(base_text: str) -> MaintenanceLoop:
    """Derive the maintenance/regression loop policy as neutral structure +
    opaque section text."""
    opaque = _section_text(base_text, "Maintenance / Regression Loop")
    corrective_cap = 3
    cap_m = re.search(r"After \*\*(\d+)\*\* corrective cycles", base_text)
    if cap_m:
        corrective_cap = int(cap_m.group(1))
    regression_ledger_fields = [
        "previously passing checks now failing",
        "newly passing checks",
        "unchanged failures",
        "root-cause hypothesis",
        "changed files",
    ]
    classification = ["Implementation", "Test", "Environment", "Design", "Requirements"]
    return MaintenanceLoop(
        regression_ledger_fields=regression_ledger_fields,
        corrective_cycle_cap=corrective_cap,
        classification=classification,
        opaque_text=opaque,
    )


def _derive_capabilities(anchor_table: AnchorTable) -> CapabilitySet:
    """Derive the per-agent intent-capability set."""
    caps = list(_capabilities.INTENT_CAPABILITIES)
    by_agent = {agent: list(caps) for agent in anchor_table.by_agent}
    return CapabilitySet(by_agent=by_agent)


def _collect_declared_capabilities(validated_manifests: List[dict]) -> List[str]:
    """Collect intent capabilities an overlay explicitly declares, if any."""
    declared: List[str] = []
    for man in validated_manifests:
        for cap in man.get("capabilities", []) or []:
            if isinstance(cap, str):
                declared.append(cap)
        contribs = man.get("contributions", {})
        for cap in contribs.get("capabilities", []) or []:
            if isinstance(cap, str):
                declared.append(cap)
    return declared


def _derive_spec_artifacts(
    schema: dict, ordered: OrderedContributions
) -> List[SpecArtifact]:
    """Derive the spec-artifact inventory (context/requirements/design/tasks +
    overlay-required sections)."""
    meta = schema.get("_meta", {})
    valid_artifacts = meta.get("valid_spec_artifacts", [])
    artifacts: List[SpecArtifact] = []
    for name in valid_artifacts:
        scope = f"spec.{name}.required_sections"
        required = list(ordered.scopes.get((scope, scope), []))
        artifacts.append(SpecArtifact(name=name, required_sections=required))
    return artifacts


# Graph assembly

def build_graph(
    base_path: str,
    validated_manifests: List[dict],
    overlay_path_map: Dict[str, str],
    anchor_map: dict,
    schema: dict,
    project_path: Optional[str],
    profile: Optional[ProfileRef],
    warnings: Warnings,
    *,
    read_text: Callable[[str, str], str] = _read_text,
    system2_version: Optional[str] = None,
) -> System2Graph:
    """Assemble a ``System2Graph`` from validated inputs."""
    anchor_table = _anchors.build_anchor_table(anchor_map)
    ordered, sort_warnings = _build_ordered_contributions(
        validated_manifests, overlay_path_map, anchor_table, strict=read_text is not _read_text
    )
    for sw in sort_warnings:
        if sw not in warnings.validation:
            warnings.validation.append(sw)

    capabilities = _derive_capabilities(anchor_table)
    declared = _collect_declared_capabilities(validated_manifests)
    for cw in _capabilities.validate_declared_capabilities(declared):
        if cw not in warnings.validation:
            warnings.validation.append(cw)

    base_text = _load_base_template(base_path, read_text)
    base_template = BaseTemplate(
        text=base_text,
        section_offsets=_section_offsets(base_text),
    )
    if system2_version is None:
        system2_version = _resolve_system2_version(base_path)

    overlay_inputs = [
        OverlayInput(
            manifest=man,
            source_path=overlay_path_map.get(man.get("name", "<unknown>"), ""),
        )
        for man in validated_manifests
    ]

    return System2Graph(
        schema_version=SCHEMA_VERSION,
        system2_version=system2_version,
        roles=_derive_roles(anchor_map, capabilities, base_path, read_text),
        gate_graph=_derive_gate_graph(base_text, ordered),
        delegation_contract=_derive_delegation_contract(base_text, ordered),
        post_execution=_derive_post_execution(base_text),
        maintenance_loop=_derive_maintenance_loop(base_text),
        spec_artifacts=_derive_spec_artifacts(schema, ordered),
        contributions=ordered,
        active_profile=profile,
        anchors=anchor_table,
        capabilities=capabilities,
        blocking_semantics=_capabilities.blocking_semantics(),
        warnings=warnings,
        base_template=base_template,
        inquiry=_load_inquiry(base_path, read_text),
        overlay_sources=tuple(item.source_path for item in overlay_inputs),
        overlay_inputs=overlay_inputs,
    )
