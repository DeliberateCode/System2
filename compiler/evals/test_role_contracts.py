"""Semantic controls for canonical role and workflow projection."""

import json
import os
import shutil
import tempfile
import unittest

from evals import matrix, oracle
from system2_compiler import ir
from system2_compiler.backends import antigravity, codex, pi
from system2_compiler.backends.codex import CodexBackend
from system2_compiler.backends.pi import PiBackend

_BASE = oracle.PLUGIN_ROOT
_TEST_OVERLAY = matrix.TEST_OVERLAY

_ROLE_EXCERPTS = {
    "requirements-engineer": (
        "Use EARS-style statements.",
        "Each requirement gets an ID: REQ-001, REQ-002",
        "Traceability Matrix (Requirement -> Design Section -> Task IDs, when those artifacts exist)",
        "withdraw unnecessary self-generated requirements",
    ),
    "task-planner": (
        "Task ID: TASK-001, TASK-002",
        "Traceability (REQ IDs -> TASK IDs, when `spec/requirements.md` exists)",
        "atomicity does not require a separate executor assignment, verification cycle, or review",
        "Identify coherent executor batches in the Task Graph Overview or Execution Notes",
        "Declare `dependsOn` only when dependent implementation genuinely needs the upstream output",
        "final-integration-only needs belong in Verification or Execution Notes, not `dependsOn`",
    ),
    "executor": (
        "## Implementation and Verification Loop",
        "do not require `spec/tasks.md` or other planning documents",
        "bias toward small, reviewable changes and strong tests",
        "without requesting a corrective requirements packet",
        "system2 quality check --tier fast",
        "When assigned a coherent batch of related authorized tasks",
        "Keep each task's implementation and verification state distinct",
        "do not return merely because one atomic task ended",
        "Never hand-edit System2-generated `system2.pi.lock.json` or `system2.codex.lock.json` files "
        "at any depth, even with an approved task lease; use the existing compiler workflows to "
        "regenerate them when needed.",
    ),
    "docs-release": (
        "Leave repository instructions and `AGENTS.md` files at any depth to the user/repository owner "
        "under a separately authorized operation, even with an approved task lease.",
    ),
    "test-engineer": (
        "First assess whether fresh executor results, applicable required checks, existing tests, "
        "and valid inspection or reasoning sufficiently support the affected behavior.",
        "return a clean assessment without running another command or creating tests",
        "Classify: flaky vs deterministic vs environment.",
        "Verification summary:",
    ),
    "eval-engineer": (
        "Golden Dataset strategy (case authoring, review, versioning)",
        "corrective cycle count (should remain under the cap of 3)",
    ),
    "security-sentinel": (
        "Abuse Cases (applicable concrete misuse scenarios relevant to the change, without a fixed count quota)",
        "Require human-in-the-loop gates for irreversible actions.",
    ),
    "code-reviewer": (
        "a final-review assignment covers the complete authorized candidate and all current "
        "implementation and verification evidence",
        "An intermediate assignment is bounded to the stated consequential decision, material risk, "
        "integration boundary, or explicit obligation and never substitutes for final review.",
        "revisit affected findings and changed assumptions without restarting unrelated review",
        "treat the original requested outcome, explicit user decisions, and binding constraints as the primary reference",
        "A technically correct implementation of an unnecessary or counterproductive requirement is still a legitimate engineering finding.",
        "Distinguish unresolved prerequisites for future work from defects requiring correction now",
        "do not require downstream design or implementation completeness unless necessary",
        "Surface-area delta:",
        "Future-change probe:",
        "Specification audit mode (spec-audit):",
        "Repeated non-idempotent actions in execute-all semantics are not harmless redundancy",
    ),
}

_ORCHESTRATOR_EXCERPTS = (
    "Pause for explicit user approval at each applicable gate unless waived",
    "Default implementation path",
    "Conditional planning",
    "Early working behavior",
    "Optional planning never activates an approval gate by itself.",
    "never infer implementation authorization from an investigation, recommendation, design, or specification request",
    "Scheduling or delegating a subset never narrows user authorization.",
    "existence alone is not approval",
    "routine status and evidence updates never invalidate approval of unchanged scope",
    "A completed tool call, zero exit code, or closed thread alone does not prove success",
    "Authorized Execution Loop",
    "Completion of a child assignment, implementation batch, or review cycle is an internal checkpoint",
    "If executor status is not success, or if the child output was truncated, empty, or otherwise incomplete",
    "first recover it from the specialist or repository artifacts",
    "test-engineer: Trigger when meaningful affected behavior lacks adequate verification",
    "security-sentinel: Trigger when the change actually affects a security boundary",
    "Routine verification and triggered reviews are quality checks required under the authorized implementation mandate",
    "proceed directly to execute triggered intermediate agents sequentially",
    "test-engineer -> simplification (code-reviewer in simplification mode) -> "
    "security-sentinel -> eval-engineer -> docs-release -> code-reviewer",
    "Treat a conditional specialist that is not triggered as a completed internal checkpoint",
    "mandatory even when no intermediate test-engineer or reviewer was triggered",
    "Append completion summary to `spec/post-execution-log.md`",
    "write approved entries to `.claude/slop-catalog.md`",
    "Scope every blocker strictly to the action and dependent tasks it actually blocks.",
    "delegate bounded fixes with blocker context to the owner determined by demonstrated cause",
    "Override and proceed to next agent",
    "Abort or defer the blocked work",
    "A completion summary is not an approval request.",
    "Track boomerang count per agent; if count reaches 3 without resolution, stop automatic retries",
    "Enter Gate 5 only when all applicable authorized tasks and required post-execution checks are complete",
    "Read `spec/post-execution-log.md` to aggregate completion summaries",
    "agents run, agents skipped, user overrides, boomerang cycles, timing",
    "Do not proceed to merge or deploy without approval",
    "A failure's location, number of affected modules, or exhaustion of executor retries does not independently establish a requirements or design defect.",
    "Route correction according to the demonstrated cause:",
    "Do not automatically generate a corrective requirements packet or restart planning.",
    "After **3** corrective cycles without convergence",
    "Do not reset the counter unless the user explicitly approves a scope change or the verification suite passes cleanly",
    "## Shared Quality Policy",
    "**Requirement authority**",
    "**Ambiguity resolution**",
    "**Withdrawal of unnecessary commitments**",
    ".system2/quality.json",
    "stop discretionary verification when acceptance criteria have sufficient support",
    "record it as inspection/reasoning, never as an executed test",
    "select checks from affected components, shared dependencies, applicable repository policy, and actual scope",
    "heuristic structural rules are advisory by default",
    "## Specification Audit",
    "`spec-audit` is optional—not a universal prerequisite for implementation.",
)

_FORBIDDEN_NEUTRAL_MECHANICS = (
    "CLAUDE_PLUGIN_ROOT",
    "SubagentStop",
    "plugin/allowlists/",
    ".task-budget.json",
    "change-budget-reporter.py",
    "system2:",
    "attempt_completion",
)

_CLAUDE_ROLE_REFERENCES = (
    "CLAUDE.md",
    ".claude/settings.json",
    ".claude/rules",
    "executor.regex",
    "Claude Code",
)

_REPO_GOVERNOR_NEUTRAL_SECURITY_POLICY = (
    "discover",
    "using the active harness's documented native mechanism",
    "without guessing configuration syntax",
    "when native access controls are unsupported",
    "Never create, modify, or synchronize repository instructions, AGENTS.md, harness settings, repository rule files",
)

_REPO_GOVERNOR_CLAUDE_PERMISSION_RESIDUE = (
    "Claude Code",
    "permissions.deny",
    "Read(",
    "Edit(",
    "create/sync AGENTS.md",
    "Only edit repository instructions",
)


def _missing(text, excerpts):
    return [excerpt for excerpt in excerpts if excerpt not in text]


def _read(root, relative):
    with open(os.path.join(root, relative), encoding="utf-8") as fh:
        return fh.read()


class CanonicalRoleContractTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.projects = {
            "codex": tempfile.mkdtemp(prefix="role-contract-codex-"),
            "pi": tempfile.mkdtemp(prefix="role-contract-pi-"),
        }
        result = ir.compose(_BASE, [], cls.projects["codex"])
        if result.graph is None:
            raise AssertionError(f"compose refused role-contract cell: {result.errors!r}")
        cls.graph = result.graph
        CodexBackend().emit(cls.graph, cls.projects["codex"])
        PiBackend().emit(cls.graph, cls.projects["pi"])

    @classmethod
    def tearDownClass(cls):
        for project in cls.projects.values():
            shutil.rmtree(project, ignore_errors=True)

    def test_specialist_routing_is_workflow_only_and_survives_composition(self):
        source = _read(_BASE, "skills/run/SKILL.md")
        self.assertIn("native `Agent` `subagent_type`", source)
        self.assertIn("set `effort` on that call", source)
        self.assertIn("## Specialist routing", source)
        policy = source.split("## Specialist routing\n", 1)[1].split("\n## ", 1)[0].strip()
        for rule in ("low: repo-governor, docs-release", "high: security-sentinel",
                     "medium:", "consequential independent final review", "materially complex",
                     "@route(", "unsupported", "observed"):
            self.assertIn(rule, policy)
        graph = ir.compose(_BASE, [_TEST_OVERLAY], self.projects["codex"]).graph
        for workspace in (False, True):
            for render, field in (
                (codex._build_orchestrator_skill, "reasoning_effort"),
                (pi._build_orchestrator_prompt, "--thinking"),
                (antigravity._build_orchestrator_skill, "Model tiers are not effort"),
            ):
                with self.subTest(workspace=workspace, host=render.__module__):
                    text = render(graph, workspace)
                    self.assertEqual(text.count(policy), 1)
                    self.assertIn(field, text)
                    self.assertNotIn("subagent_type", text)
        for role in self.graph.roles:
            with self.subTest(role=role.name):
                self.assertNotIn("@route(", role.contract_text)
                self.assertNotIn("effort:", _read(_BASE, f"agents/{role.name}.md").split("---", 2)[1])

    def test_ir_carries_frontmatter_free_serializable_contracts(self):
        roles = {role.name: role for role in self.graph.roles}
        self.assertEqual(set(_ROLE_EXCERPTS), set(_ROLE_EXCERPTS) & set(roles))
        for name, role in roles.items():
            with self.subTest(role=name, control="frontmatter"):
                contract = role.contract_text
                self.assertTrue(contract)
                self.assertFalse(contract.startswith("---"))
                self.assertNotIn("\ntools:\n", contract)
                self.assertNotIn("\nhooks:\n", contract)
                self.assertNotIn("\nmodel:", contract)
                for forbidden in (
                    *_FORBIDDEN_NEUTRAL_MECHANICS,
                    *_CLAUDE_ROLE_REFERENCES,
                ):
                    self.assertNotIn(forbidden, contract)
        for name, excerpts in _ROLE_EXCERPTS.items():
            with self.subTest(role=name, control="semantics"):
                self.assertEqual([], _missing(roles[name].contract_text, excerpts))
        serialized = json.loads(self.graph.to_json())
        self.assertTrue(all(role["contract_text"] for role in serialized["roles"]))
        self.assertIn(
            "Pause for explicit user approval at each applicable gate",
            serialized["gate_graph"]["approval_rule"],
        )
        neutral_workflow = json.dumps(
            {
                "post_execution": {
                    key: value
                    for key, value in serialized["post_execution"].items()
                    if key != "opaque_text"
                },
                "maintenance_loop": {
                    key: value
                    for key, value in serialized["maintenance_loop"].items()
                    if key != "opaque_text"
                },
            }
        )
        for forbidden in _FORBIDDEN_NEUTRAL_MECHANICS:
            self.assertNotIn(forbidden, neutral_workflow)

    def test_codex_and_pi_roles_preserve_distinctive_semantics(self):
        role_paths = {
            "codex": lambda name: os.path.join(
                "skills", f"system2-role-{name}", "SKILL.md"
            ),
            "pi": lambda name: os.path.join(
                ".pi", "skills", f"system2-role-{name}", "SKILL.md"
            ),
        }
        for target, path_for in role_paths.items():
            for name, excerpts in _ROLE_EXCERPTS.items():
                with self.subTest(target=target, role=name):
                    artifact = _read(self.projects[target], path_for(name))
                    self.assertEqual([], _missing(artifact, excerpts))
                    self.assertIn("final completion response", artifact)
                    self.assertIn("## Shared Quality Policy", artifact)
                    self.assertIn("Do not spawn another subagent, approve gates", artifact)

    def test_emitted_role_inventories_are_exactly_thirteen(self):
        expected = set(self.graph.delegation_contract.preferred_order)
        self.assertEqual(13, len(expected))

        codex_skills = os.listdir(os.path.join(self.projects["codex"], "skills"))
        codex_prefix = "system2-role-"
        codex_roles = {
            name[len(codex_prefix) :]
            for name in codex_skills
            if name.startswith(codex_prefix)
        }
        pi_skills = os.listdir(os.path.join(self.projects["pi"], ".pi", "skills"))
        pi_prefix = "system2-role-"
        pi_roles = {
            name[len(pi_prefix) :]
            for name in pi_skills
            if name.startswith(pi_prefix)
        }
        self.assertEqual(expected, codex_roles)
        self.assertEqual(expected, pi_roles)
        for target, root, path_for in (
            (
                "codex",
                self.projects["codex"],
                lambda name: os.path.join(
                    "skills", f"system2-role-{name}", "SKILL.md"
                ),
            ),
            (
                "pi",
                self.projects["pi"],
                lambda name: os.path.join(
                    ".pi", "skills", f"system2-role-{name}", "SKILL.md"
                ),
            ),
        ):
            for name in expected:
                with self.subTest(target=target, role=name, control="neutrality"):
                    artifact = _read(root, path_for(name))
                    for forbidden in (
                        *_FORBIDDEN_NEUTRAL_MECHANICS,
                        *_CLAUDE_ROLE_REFERENCES,
                    ):
                        self.assertNotIn(forbidden, artifact)
                    self.assertEqual(1, artifact.count("# System2 role:"))
                    self.assertNotIn("## Canonical role contract\n\n\n", artifact)

    def test_repo_governor_uses_harness_neutral_security_policy(self):
        artifacts = {
            "codex": _read(
                self.projects["codex"],
                os.path.join(
                    "skills", "system2-role-repo-governor", "SKILL.md"
                ),
            ),
            "pi": _read(
                self.projects["pi"],
                os.path.join(
                    ".pi", "skills", "system2-role-repo-governor", "SKILL.md"
                ),
            ),
        }
        for target, artifact in artifacts.items():
            with self.subTest(target=target):
                self.assertEqual(
                    [], _missing(artifact, _REPO_GOVERNOR_NEUTRAL_SECURITY_POLICY)
                )
                for residue in _REPO_GOVERNOR_CLAUDE_PERMISSION_RESIDUE:
                    self.assertNotIn(residue, artifact)

    def test_generic_role_stub_fails_the_semantic_control(self):
        generic_stub = (
            "You are the System2 requirements-engineer agent. "
            "Operate within your gate role and write scope."
        )
        self.assertEqual(
            list(_ROLE_EXCERPTS["requirements-engineer"]),
            _missing(generic_stub, _ROLE_EXCERPTS["requirements-engineer"]),
        )

    def test_orchestrators_render_complete_canonical_workflow(self):
        def correction_passages(text):
            principles = text.partition("\n## Operating principles\n")[2].partition("\n## ")[0]
            audit = text.partition("\n## Specification Audit\n")[2].partition("\n## ")[0]
            return (principles.partition("\n### User corrections\n")[2].partition("\n### ")[0].strip(),
                    audit.partition("\n- **Correction ownership**: ")[2].partition("\n- ")[0].strip())

        rule, owners = correction_passages(self.graph.base_template.text)
        self.assertEqual([], _missing(rule, (
            "demonstrated cause", "earliest mistaken commitment", "triggers no audit",
            "Only material changes to explicit user decisions, authorized outcomes, or binding scope require renewed approval",
        )))
        self.assertEqual([], _missing(owners, (
            "audit findings and direct user corrections", "Explanation only → the orchestrator",
            "glossary → system2:spec-coordinator (`spec/context.md`, when present)",
            "acceptance criteria → system2:requirements-engineer (`spec/requirements.md`, when present)",
            "module boundaries → system2:design-architect (`spec/design.md` and affected "
            "`spec/interfaces.json` or `spec/module-boundaries.json`, when present)",
            "verification plan → system2:task-planner (`spec/tasks.md`, when present)",
            "approved contract or authorized outcome → system2:executor", "Incorrect tests → system2:test-engineer",
            "MCP contracts → their existing owners",
        )))

        artifacts = {
            "codex": _read(
                self.projects["codex"],
                os.path.join("skills", "system2", "SKILL.md"),
            ),
            "pi": _read(
                self.projects["pi"], os.path.join(".pi", "prompts", "system2.md")
            ),
        }
        for target, artifact in artifacts.items():
            with self.subTest(target=target):
                self.assertEqual([], _missing(artifact, _ORCHESTRATOR_EXCERPTS))
                self.assertIn("Allow `executor` to own discovery, ordinary reversible design decisions", artifact)
                self.assertIn("Ordinary implementation uncertainty is resolved by `executor`", artifact)
                self.assertNotIn("test-engineer: Always trigger", artifact)
                self.assertNotIn("**Non-local**: regression is in files not touched", artifact)
                self.assertLess(
                    artifact.index("### Final Review Boundary"),
                    artifact.index("### Gate 5 Summary Aggregation"),
                )
                self.assertIn(
                    "Do not proceed to merge or deploy without approval", artifact
                )
                prefix = "$system2:" if target == "codex" else ""
                expected_owners = owners
                for role in self.graph.delegation_contract.preferred_order:
                    expected_owners = expected_owners.replace(f"system2:{role}", f"`{prefix}system2-role-{role}`")
                self.assertEqual((rule, expected_owners), correction_passages(artifact))
                self.assertIn("Keep gate decisions and user communication in the parent session", artifact)
                self.assertIn("before dispatching the next dependent role", artifact)
                self.assertNotIn("Wait for user approval or override", artifact)
                self.assertLess(artifact.index("### Authorized Execution Loop"),
                                artifact.index("### Gate 5 Summary Aggregation"))
                self.assertLess(artifact.index("return to the Authorized Execution Loop"),
                                artifact.index("### Gate 5 Summary Aggregation"))
                for field in self.graph.maintenance_loop.regression_ledger_fields:
                    self.assertIn(field, artifact)
                # Codex qualifies plugin skills with its own namespace, not the
                # unqualified Claude subagent references in the source template.
                body = artifact.replace("$system2:system2", "$system2")
                for forbidden in _FORBIDDEN_NEUTRAL_MECHANICS:
                    self.assertNotIn(forbidden, body)
                self.assertEqual(1, artifact.count("# System2 orchestrator"))
        self.assertIn("## Runtime boundary", artifacts["codex"])
        self.assertIn("## Runtime boundary", artifacts["pi"])
        self.assertIn("System2 adds no custom enforcement or permission layer", artifacts["pi"])

    def test_gate_responsibilities_and_full_handoff_match_the_canonical_template(self):
        canonical = self.graph.base_template.text
        contract = canonical[canonical.index("## Delegation contract"):canonical.index("## Post-Execution Workflow")].strip()
        for target, prompt, prefix, role_ref in (
            ("codex", "skills/system2/SKILL.md", "skills", "$system2:system2-role-"),
            ("pi", ".pi/prompts/system2.md", ".pi/skills", "system2-role-"),
        ):
            with self.subTest(target=target):
                artifact = _read(self.projects[target], prompt)
                self.assertIn(contract, artifact)
                for gate, spec, role in (
                    (1, "context", "spec-coordinator"),
                    (2, "requirements", "requirements-engineer"),
                    (3, "design", "design-architect"),
                    (4, "tasks", "task-planner"),
                ):
                    path = f"spec/{spec}.md"
                    self.assertIn(
                        f"- Gate {gate} ({spec}): approve {path} only when required by the user "
                        "or a binding obligation\n"
                        f"  - Optional: when `{path}` is requested or warranted, delegate drafting "
                        f"or revision to `{role_ref}{role}`; pause for approval only when required "
                        "by the user or a binding obligation.", artifact,
                    )
                self.assertIn(
                    "never infer implementation authorization from analysis or planning requests",
                    artifact,
                )
                self.assertIn("`: final review", artifact[artifact.index("Available role skills"):])
                executor = _read(self.projects[target], f"{prefix}/system2-role-executor/SKILL.md")
                for field in ("status: success", "status: blockers", "status: failure",
                              "files_changed", "tests_added", "test_outcomes"):
                    self.assertIn(f"`{field}`", executor)
                scope = next(role.write_scope for role in self.graph.roles if role.name == "executor")
                self.assertTrue(scope)
                self.assertIn(f"```regex\n{scope}\n```", executor)
                for role in ("code-reviewer", "executor"):
                    skill = _read(self.projects[target], f"{prefix}/system2-role-{role}/SKILL.md")
                    self.assertIn("`.claude/slop-catalog.md`", skill)
                self.assertLess(artifact.index("Before dispatching an authorized assignment or task"),
                                artifact.index("## Post-Execution Workflow"))
                self.assertIn("check the actual changes against the delegated scope", artifact)
                self.assertIn("do not revert caller changes", artifact)

    def test_simplified_core_instruction_contracts_cover_all_eight_target_cases(self):
        """Instruction-contract verification across Claude Code, Codex, Pi, and Antigravity.

        Note: This verifies emitted instruction contracts and absence of contradictory
        prerequisites across all four harnesses; it is not a claim of live model behavior.
        """
        from system2_compiler.backends.antigravity import AntigravityBackend

        with tempfile.TemporaryDirectory(prefix="role-contract-ag-") as ag_dir:
            AntigravityBackend().emit(self.graph, ag_dir)
            ag_orch = "\n".join([
                _read(ag_dir, "skills/system2/SKILL.md"),
                _read(ag_dir, "skills/system2/references/quality-and-spec-audit.md"),
                _read(ag_dir, "skills/system2/references/post-execution.md"),
            ])
            surfaces = {
                "claude-code": self.graph.base_template.text,
                "codex": _read(self.projects["codex"], "skills/system2/SKILL.md"),
                "pi": _read(self.projects["pi"], ".pi/prompts/system2.md"),
                "antigravity": ag_orch,
            }
            role_surfaces = {
                "claude-code": {r.name: r.contract_text for r in self.graph.roles},
                "codex": {
                    r.name: _read(self.projects["codex"], f"skills/system2-role-{r.name}/SKILL.md")
                    for r in self.graph.roles
                },
                "pi": {
                    r.name: _read(self.projects["pi"], f".pi/skills/system2-role-{r.name}/SKILL.md")
                    for r in self.graph.roles
                },
                "antigravity": {
                    r.name: _read(ag_dir, f"agents/{r.name}.md")
                    for r in self.graph.roles
                },
            }

            for target, orch in surfaces.items():
                with self.subTest(target=target):
                    # Case 1 & 8: direct implementation without formal spec chain or spec/tasks.md.
                    self.assertIn("Default implementation path", orch)
                    self.assertIn("without requiring `spec/tasks.md`", orch)
                    self.assertNotIn("Dispatch `executor` only after Gate 4 approval", orch)
                    # Case 2: early working behavior & executor resolves ordinary uncertainty.
                    self.assertIn("Early working behavior", orch)
                    self.assertIn("earliest safe, representative demonstration", orch)
                    self.assertIn(
                        "When repeated work fails to produce the primary capability, reconsider the "
                        "approach and remove unnecessary dependencies before adding supporting infrastructure.",
                        orch,
                    )
                    self.assertIn("Ordinary implementation uncertainty is resolved by `executor`", orch)
                    # Case 3: requirement authority & no dev-env restrictions copied into app rules.
                    self.assertIn("**Requirement authority**", orch)
                    self.assertIn("Do not translate restrictions governing the coding agent or development environment into application-level restrictions", orch)
                    # Case 4: cause-based correction without mandatory corrective requirements packet.
                    self.assertIn("Route correction according to the demonstrated cause:", orch)
                    self.assertIn("Do not automatically generate a corrective requirements packet or restart planning.", orch)
                    # Case 5: withdrawal of unnecessary commitments while preserving outcome & evidence.
                    self.assertIn("**Withdrawal of unnecessary commitments**", orch)
                    self.assertIn("discard valid adverse evidence", orch)
                    # Case 6: consequential boundaries retain warranted planning, approval, and final review.
                    self.assertIn("authorization boundary, irreversible migration", orch)
                    self.assertIn("### Final Review Boundary", orch)
                    # Case 7: optional formal planning & spec-audit remain supported without activating pipeline/gates.
                    self.assertIn("intermediate planning gates (Gates 1–4) apply only when required by the user or a binding obligation", orch)
                    self.assertNotIn("required by the user, a consequential decision, or a binding obligation", orch)
                    self.assertIn("Optional planning never activates an approval gate by itself.", orch)
                    self.assertIn("requiring one never activates the rest of the planning pipeline", orch)
                    self.assertIn("`spec-audit` is optional—not a universal prerequisite for implementation.", orch)

                    # Specialist contracts: no stale mandatory prerequisites.
                    executor_text = role_surfaces[target]["executor"]
                    self.assertIn("do not require `spec/tasks.md`", executor_text)
                    self.assertIn("without requesting a corrective requirements packet", executor_text)
                    architect_text = role_surfaces[target]["design-architect"]
                    self.assertIn("Do not create them by default when no consumer or independent justification exists.", architect_text)
                    reviewer_text = role_surfaces[target]["code-reviewer"]
                    self.assertIn("A technically correct implementation of an unnecessary or counterproductive requirement is still a legitimate engineering finding.", reviewer_text)
                    req_text = role_surfaces[target]["requirements-engineer"]
                    self.assertNotIn("required in baseline mode", req_text)
                    self.assertNotIn("required in corrective mode", req_text)

    def test_ambiguity_resolution_replaces_assumptions_first_across_all_four_harnesses(self):
        """Proportionate ambiguity resolution and outcome-driven wording across all four targets."""
        from system2_compiler.backends.antigravity import AntigravityBackend

        with tempfile.TemporaryDirectory(prefix="role-contract-ambig-ag-") as ag_dir:
            AntigravityBackend().emit(self.graph, ag_dir)
            orch_surfaces = {
                "claude-code": self.graph.base_template.text,
                "codex": _read(self.projects["codex"], "skills/system2/SKILL.md"),
                "pi": _read(self.projects["pi"], ".pi/prompts/system2.md"),
                "antigravity": "\n".join([
                    _read(ag_dir, "skills/system2/SKILL.md"),
                    _read(ag_dir, "skills/system2/references/quality-and-spec-audit.md"),
                ]),
            }
            executor_surfaces = {
                "claude-code": next(r.contract_text for r in self.graph.roles if r.name == "executor"),
                "codex": _read(self.projects["codex"], "skills/system2-role-executor/SKILL.md"),
                "pi": _read(self.projects["pi"], ".pi/skills/system2-role-executor/SKILL.md"),
                "antigravity": _read(ag_dir, "agents/executor.md"),
            }
            req_surfaces = {
                "claude-code": next(r.contract_text for r in self.graph.roles if r.name == "requirements-engineer"),
                "codex": _read(self.projects["codex"], "skills/system2-role-requirements-engineer/SKILL.md"),
                "pi": _read(self.projects["pi"], ".pi/skills/system2-role-requirements-engineer/SKILL.md"),
                "antigravity": _read(ag_dir, "agents/requirements-engineer.md"),
            }

            policy_excerpts = (
                "**Ambiguity resolution**",
                "distinguish uncertainty about the requested outcome from uncertainty about the means of achieving it",
                "choose the simplest reasonable interpretation using available context and evidence",
                "Do not convert tentative assumptions into binding requirements or defensive verification obligations.",
                "Clarify with the user only when materially different outcomes, binding constraints, consequential risks, or authority decisions cannot responsibly be resolved otherwise.",
                "Uncertainty should reduce commitment to an assumption, not increase the effort spent defending it.",
            )
            executor_excerpts = (
                "Ambiguity resolution:",
                "For ordinary reversible engineering decisions, choose the simplest reasonable interpretation using available context and evidence",
                "do not convert tentative assumptions into binding requirements or defensive verification obligations",
                "Return to the parent (for deliberate inquiry or user clarification) only when materially different outcomes, binding constraints, consequential risks, or authority decisions cannot responsibly be resolved within your assignment.",
                "Uncertainty should reduce commitment to an assumption, not increase the effort spent defending it.",
            )

            for target in ("claude-code", "codex", "pi", "antigravity"):
                with self.subTest(target=target):
                    self.assertEqual([], _missing(orch_surfaces[target], policy_excerpts))
                    self.assertNotIn("spec-driven", orch_surfaces[target].lower())
                    self.assertEqual([], _missing(executor_surfaces[target], executor_excerpts))
                    self.assertNotIn("Assumptions-first protocol", executor_surfaces[target])
                    self.assertIn("outcome-driven development", req_surfaces[target])
                    self.assertNotIn("spec-driven", req_surfaces[target].lower())

    def test_doctors_check_approval_and_verification_evidence_without_mutation(self):
        for target, prompt in (
            ("codex", "skills/system2-doctor/SKILL.md"),
            ("pi", ".pi/prompts/system2-doctor.md"),
        ):
            with self.subTest(target=target):
                artifact = _read(self.projects[target], prompt)
                for excerpt in (
                    "without editing it or starting a specialist",
                    "approved in their current form",
                    "spec/post-execution-log.md",
                    "spec/regression-ledger.md",
                    "Do not infer missing approvals",
                ):
                    self.assertIn(excerpt, artifact)


class InvalidRoleContractTest(unittest.TestCase):
    def _compose_with_executor_source(self, mutation):
        source_parent = tempfile.mkdtemp(prefix="invalid-role-source-")
        project = tempfile.mkdtemp(prefix="invalid-role-project-")
        base = os.path.join(source_parent, "plugin")
        shutil.copytree(_BASE, base)
        role_path = os.path.join(base, "agents", "executor.md")
        mutation(role_path)
        try:
            result = ir.compose(base, [_TEST_OVERLAY], project)
            self.assertIsNone(result.graph)
            self.assertEqual([], result.files_to_write)
            self.assertTrue(result.errors)
            self.assertIn("executor", result.errors[0])
            self.assertEqual([], os.listdir(project))
            return result
        finally:
            shutil.rmtree(source_parent, ignore_errors=True)
            shutil.rmtree(project, ignore_errors=True)

    def test_missing_role_source_refuses_without_a_graph_or_write_plan(self):
        result = self._compose_with_executor_source(os.remove)
        self.assertIn("missing or unreadable", result.errors[0])

    def test_unreadable_role_source_refuses_without_a_raw_decode_error(self):
        def make_unreadable(path):
            with open(path, "wb") as fh:
                fh.write(b"\xff\xfe\x00")

        result = self._compose_with_executor_source(make_unreadable)
        self.assertIn("missing or unreadable", result.errors[0])
        self.assertNotIn("UnicodeDecodeError", result.errors[0])

    def test_empty_role_source_refuses_without_a_graph_or_write_plan(self):
        def empty(path):
            with open(path, "w", encoding="utf-8"):
                pass

        result = self._compose_with_executor_source(empty)
        self.assertIn("empty", result.errors[0])

    def test_unterminated_frontmatter_refuses_without_a_graph_or_write_plan(self):
        def unterminate(path):
            with open(path, "w", encoding="utf-8") as fh:
                fh.write("---\nname: executor\n")

        result = self._compose_with_executor_source(unterminate)
        self.assertIn("unterminated frontmatter", result.errors[0])


if __name__ == "__main__":
    unittest.main()
