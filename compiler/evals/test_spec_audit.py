"""Deterministic integration controls for System2 specification auditing (`spec-audit`).

These tests verify canonical loading, IR derivation, harness projection (Claude Code,
Codex, Pi), overlay anchor compatibility, read-only/write-scope invariants, workflow
routing, Pi runtime boundary wiring, distribution freshness, and semantic corpus
schema integrity.

Important boundary: prompt-guidance checks below verify delivery of the contract and
procedure to each harness. They do NOT prove live-model reasoning accuracy or runtime
prompt compliance; live semantic evaluation uses `evals/audit/cases.json` on an
authorized model harness.
"""

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from evals import oracle
from system2_compiler import ir
from system2_compiler.backends.claude_code import ClaudeCodeBackend
from system2_compiler.backends.codex import CodexBackend
from system2_compiler.backends.pi import PiBackend
from system2_compiler.ir.build import _load_base_template, _section_text


_REPO_ROOT = Path(oracle.PLUGIN_REPO_ROOT)
_BASE = oracle.PLUGIN_ROOT

_TAXONOMY_IDS = (
    *(f"A{i:02d}" for i in range(1, 13)),
    *(f"B{i:02d}" for i in range(1, 10)),
    *(f"C{i:02d}" for i in range(1, 5)),
)

_EXPECTED_CROSS_CUTTING_SCENARIOS = {
    "Apparent contradiction across disjoint scopes",
    "Explicit override resolves apparent conflict",
    "Compatible simultaneous effects",
    "Legitimate terminal state or external input",
    "Required design/tasks not yet due at current stage",
    "Inaccessible normative dependency",
    "Undesirable action without a governing prohibition",
    "Invalid witness outside the declared domain",
    "Fabricated or inaccurate citation",
    "Same defect found in multiple passes",
    "Relevant source changed after review",
    "Clean bounded bundle",
    "Truncated/failed audit or an unperformed applicable required pass",
    "Material unresolved product choice",
    "Three unsuccessful repair cycles",
    "Ordinary code review after audit integration",
    "Repeated non-idempotent actions in execute-all semantics violating invariant",
}

_HIDDEN_JUDGMENT_KEYS = {
    "expected_disposition",
    "expected_blocking_decision",
    "required_witness_facts",
    "forbidden_conclusions",
    "expected_coverage_limitations",
}


def _validate_evaluation_inputs(case: dict) -> list:
    """Validate actor/mode compatibility, scenario-required visible inputs, and hidden-field separation."""
    errors = []
    cid = case.get("case_id", "<unknown>")
    ev = case.get("evaluation_inputs")
    if not isinstance(ev, dict):
        return [f"{cid}: missing evaluation_inputs object"]

    # Hidden judgment keys must never appear inside model-visible evaluation_inputs.
    leaked = _HIDDEN_JUDGMENT_KEYS & set(ev.keys())
    if leaked:
        errors.append(f"{cid}: hidden judgment fields leaked into evaluation_inputs: {sorted(leaked)}")

    actor = ev.get("target_actor")
    mode = ev.get("review_mode")
    handoff = ev.get("handoff")
    if actor not in ("code-reviewer", "orchestrator"):
        errors.append(f"{cid}: invalid target_actor {actor!r}")
    if actor == "code-reviewer" and mode not in ("spec-audit", "normal"):
        errors.append(f"{cid}: code-reviewer requires review_mode 'spec-audit' or 'normal', got {mode!r}")
    if actor == "orchestrator" and mode is not None:
        errors.append(f"{cid}: orchestrator scenario must set review_mode=None, got {mode!r}")
    if not isinstance(handoff, str) or not handoff.strip():
        errors.append(f"{cid}: missing non-empty evaluation_inputs.handoff")
    if actor == "code-reviewer" and mode == "normal" and isinstance(handoff, str):
        if "mode: spec-audit" in handoff.lower():
            errors.append(f"{cid}: normal-mode reviewer handoff must not request mode: spec-audit")
        if not ev.get("implementation_diff"):
            errors.append(f"{cid}: normal-mode review scenario requires evaluation_inputs.implementation_diff")

    if case.get("expected_disposition") == "reject_finding":
        cands = ev.get("candidate_findings")
        if not isinstance(cands, list) or not cands:
            errors.append(f"{cid}: candidate-rejection scenario requires non-empty evaluation_inputs.candidate_findings")

    if cid == "XC-11-stale-after-source-change" and not isinstance(ev.get("prior_audit"), dict):
        errors.append(f"{cid}: stale-audit scenario requires evaluation_inputs.prior_audit")
    if cid == "XC-13-truncated-or-incomplete-audit":
        if not isinstance(ev.get("child_result"), dict) or not isinstance(ev.get("workflow_state"), dict):
            errors.append(f"{cid}: incomplete-audit scenario requires child_result and workflow_state")
    if cid == "XC-15-three-cycle-repair-cap":
        rh = ev.get("repair_history")
        if not isinstance(rh, dict) or len(rh.get("completed_repair_cycles", [])) < 3:
            errors.append(f"{cid}: repair-cap scenario requires repair_history with 3 completed cycles")
        if not isinstance(ev.get("workflow_state"), dict):
            errors.append(f"{cid}: repair-cap scenario requires workflow_state")
    return errors


def _read(root: str, rel: str) -> str:
    return (Path(root) / rel).read_text(encoding="utf-8")


class SpecAuditIntegrationTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.projects = {
            "codex": tempfile.mkdtemp(prefix="spec-audit-codex-"),
            "pi": tempfile.mkdtemp(prefix="spec-audit-pi-"),
        }
        result = ir.compose(_BASE, [], cls.projects["codex"])
        if result.graph is None:
            raise AssertionError(f"compose refused base spec-audit graph: {result.errors!r}")
        cls.graph = result.graph
        CodexBackend().emit(cls.graph, cls.projects["codex"])
        PiBackend().emit(cls.graph, cls.projects["pi"])

    @classmethod
    def tearDownClass(cls):
        for path in cls.projects.values():
            shutil.rmtree(path, ignore_errors=True)

    # 1. Canonical reviewer procedure, all 25 classes, and mode boundaries survive loading/emission.
    def test_reviewer_procedure_taxonomy_and_modes_survive_ir_and_emission(self):
        roles = {role.name: role for role in self.graph.roles}
        self.assertEqual(13, len(roles), "agent inventory must remain 13 roles")
        reviewer = roles["code-reviewer"]

        surfaces = {
            "canonical": (_REPO_ROOT / "plugin/agents/code-reviewer.md").read_text(encoding="utf-8"),
            "ir": reviewer.contract_text,
            "codex": _read(self.projects["codex"], "skills/system2-role-code-reviewer/SKILL.md"),
            "pi": _read(self.projects["pi"], ".pi/skills/system2-role-code-reviewer/SKILL.md"),
        }
        for name, text in surfaces.items():
            with self.subTest(surface=name):
                # Explicit three modes & isolation boundaries
                self.assertIn("Operating modes:", text)
                self.assertIn("Normal review (default):", text)
                self.assertIn("Simplification mode:", text)
                self.assertIn("Specification audit mode (spec-audit):", text)
                self.assertIn("must not silently become a specification audit", text)
                self.assertIn("spec-audit/1.0", text)

                # Sequential order: Step 0 -> Pass A -> Pass B -> Pass C -> Reconcile
                idx_step0 = text.index("Step 0 — Inventory and boundary:")
                idx_pass_a = text.index("Pass A — Static logic, domain coverage, and precedence (A01–A12):")
                idx_pass_b = text.index("Pass B — Temporal, stateful, authority, and information dependencies (B01–B09):")
                idx_pass_c = text.index("Pass C — Cross-artifact and structural integrity (C01–C04):")
                idx_reconcile = text.index("Reconcile and report:")
                self.assertLess(idx_step0, idx_pass_a)
                self.assertLess(idx_pass_a, idx_pass_b)
                self.assertLess(idx_pass_b, idx_pass_c)
                self.assertLess(idx_pass_c, idx_reconcile)

                # All 25 taxonomy classes preserved
                for class_id in _TAXONOMY_IDS:
                    self.assertIn(f"- {class_id} — ", text, f"{name} missing taxonomy class {class_id}")

                # Report contract and status discipline
                self.assertIn("No witnessed defects found within the examined scope.", text)
                self.assertIn("## Witnessed specification defects", text)
                self.assertIn("## Quarantined ambiguities", text)
                self.assertIn("## Informational observations", text)
                self.assertIn("## Re-review and completion", text)
                self.assertIn("Never report `success` when a critical input is missing", text)
                self.assertIn("usually informational", text)
                # A12 must not categorically exempt repeated non-idempotent actions from blocking.
                self.assertNotIn("Do not flag as blocker: intentional local repetition, explanatory duplication, or non-idempotent repeated actions", text)
                self.assertIn("Repeated non-idempotent actions in execute-all semantics are not harmless redundancy", text)
                self.assertIn("intentional, permitted stacking remains a non-defect", text)

    # 2 & 3. Codex, Pi, and Claude orchestrators carry pre-Gate-4 routing, owner repair, and approval semantics.
    def test_claude_codex_and_pi_orchestrators_carry_audit_routing_and_semantics(self):
        init_template = _load_base_template(_BASE)
        claude_md = (_REPO_ROOT / "CLAUDE.md").read_text(encoding="utf-8")
        codex_orch = _read(self.projects["codex"], "skills/system2/SKILL.md")
        pi_orch = _read(self.projects["pi"], ".pi/prompts/system2.md")

        # Claude template and root CLAUDE.md share the canonical section
        spec_audit_section = _section_text(init_template, "Specification Audit").strip()
        self.assertTrue(spec_audit_section)
        self.assertIn(spec_audit_section, claude_md)

        # Shared semantic checks across all three orchestrators (prompt-guidance delivery checks)
        required_semantics = (
            "## Specification Audit",
            "before requesting Gate 4 approval",
            "No implementation diff or prior gate approval is required merely to review it.",
            "Distinguish \"not due yet,\" \"explicitly excluded,\" \"not applicable,\" \"required but missing,\" and \"could not inspect.\"",
            "A closed child thread, zero exit code, or empty findings list is not proof of a completed audit.",
            "Preimplementation draft contradictions are not software regressions.",
            "Do not manufacture `spec/regression-ledger.md` entries",
            "never repair a downstream document by silently weakening an approved requirement",
            "An audit supplies evidence for a gate; it never grants user approval",
            "Reuse the three-cycle corrective cap",
            "routine status/evidence updates do not invalidate approval of unchanged scope",
            "without requiring a mandatory `spec/audit.md`",
            "Earlier `spec-audit` success never replaces implementation verification",
        )
        for harness, text in (
            ("claude-template", init_template),
            ("codex", codex_orch),
            ("pi", pi_orch),
        ):
            with self.subTest(harness=harness):
                for phrase in required_semantics:
                    self.assertIn(phrase, text)

        # Harness-adapted role references: Codex/Pi must NOT contain raw `system2:<role>` invocations.
        self.assertIn("`$system2:system2-role-code-reviewer`", codex_orch)
        self.assertIn("`$system2:system2-role-requirements-engineer`", codex_orch)
        self.assertIn("`$system2:system2-role-design-architect`", codex_orch)
        self.assertIn("`$system2:system2-role-task-planner`", codex_orch)
        codex_sanitized = codex_orch.replace("$system2:system2", "$system2")
        self.assertNotIn("system2:", codex_sanitized)

        self.assertIn("`system2-role-code-reviewer`", pi_orch)
        self.assertIn("`system2-role-requirements-engineer`", pi_orch)
        self.assertIn("`system2-role-design-architect`", pi_orch)
        self.assertIn("`system2-role-task-planner`", pi_orch)
        self.assertNotIn("system2:", pi_orch)

        # Pi-specific workflow state boundary note
        self.assertIn("preimplementation `spec-audit` result is planning evidence only", pi_orch)

    # 4. Normal review and simplification modes remain intact and scoped.
    def test_normal_review_and_simplification_remain_intact(self):
        text = (_REPO_ROOT / "plugin/agents/code-reviewer.md").read_text(encoding="utf-8")
        for marker in (
            "Review checklist:",
            "(Applies to normal review mode only",
            "Slop catalog integration:",
            "Surface-area delta:",
            "Future-change probe:",
            "Simplification mode:",
            "(Applies to simplification mode only",
            "1. Removable abstractions",
            "2. Removable wrappers",
            "3. Removable comments",
            "4. Dead code",
        ):
            self.assertIn(marker, text)

    # 5. Existing overlay anchors still resolve and overlay contributions attach cleanly across harnesses.
    def test_existing_reviewer_overlay_anchors_resolve_across_all_three_harnesses(self):
        anchor_map = json.loads((_REPO_ROOT / "plugin/schemas/anchor-map.json").read_text(encoding="utf-8"))
        reviewer_anchors = anchor_map["agents"]["code-reviewer"]["anchors"]
        self.assertEqual(
            {"review_criteria", "surface_area_delta", "simplification_criteria"},
            set(reviewer_anchors.keys()),
        )
        reviewer_body = (_REPO_ROOT / "plugin/agents/code-reviewer.md").read_text(encoding="utf-8")
        for anchor_name, spec in reviewer_anchors.items():
            self.assertIn(spec["after_section"], reviewer_body, f"missing anchor heading for {anchor_name}")

        # Build a temporary overlay targeting code-reviewer anchors and compose for Claude, Codex, and Pi.
        with tempfile.TemporaryDirectory(prefix="spec-audit-overlay-") as tmp:
            root = Path(tmp)
            overlay = root / "reviewer-overlay"
            (overlay / "contributions").mkdir(parents=True)
            (overlay / "contributions/review.md").write_text(
                "Overlay normal-review rule: verify retry jitter on external calls.\n",
                encoding="utf-8",
            )
            (overlay / "contributions/simplify.md").write_text(
                "Overlay simplification rule: flag single-use pass-through factories.\n",
                encoding="utf-8",
            )
            manifest = {
                "schema_version": "1.0.0",
                "name": "reviewer-overlay",
                "version": "1.0.0",
                "description": "Test overlay for code-reviewer anchors.",
                "contributions": {
                    "agents": {
                        "code-reviewer": {
                            "prompt_sections": {
                                "review_criteria": [
                                    {
                                        "id": "rev-jitter",
                                        "summary": "Verify retry jitter on external calls.",
                                        "content_file": "contributions/review.md",
                                        "inline": True,
                                    }
                                ],
                                "simplification_criteria": [
                                    {
                                        "id": "simp-factory",
                                        "summary": "Flag single-use pass-through factories.",
                                        "content_file": "contributions/simplify.md",
                                        "inline": True,
                                    }
                                ],
                            }
                        }
                    }
                },
            }
            (overlay / "system2.overlay.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")

            for target, backend_cls, check_path in (
                ("claude-code", ClaudeCodeBackend, "CLAUDE.md"),
                ("codex", CodexBackend, "skills/system2-role-code-reviewer/SKILL.md"),
                ("pi", PiBackend, ".pi/skills/system2-role-code-reviewer/SKILL.md"),
            ):
                with self.subTest(target=target):
                    project = root / f"proj-{target}"
                    project.mkdir()
                    res = ir.compose(_BASE, [str(overlay)], str(project))
                    self.assertIsNotNone(res.graph, res.errors)
                    backend_cls().emit(res.graph, str(project))
                    emitted = (project / check_path).read_text(encoding="utf-8")
                    self.assertIn("Overlay normal-review rule: verify retry jitter on external calls.", emitted)
                    self.assertIn("Overlay simplification rule: flag single-use pass-through factories.", emitted)
                    if target == "claude-code":
                        self.assertIn("## Specification Audit", emitted)
                    else:
                        # In Codex/Pi, overlay guidance is labeled with its anchor name, not injected into spec-audit.
                        self.assertIn("## Overlay guidance: review_criteria", emitted)
                        self.assertIn("## Overlay guidance: simplification_criteria", emitted)
                        self.assertIn("Specification audit mode (spec-audit):", emitted)

    # 6. Reviewer tools and read-only write scope remain unchanged.
    def test_reviewer_remains_readonly_with_unchanged_tools(self):
        reviewer = next(role for role in self.graph.roles if role.name == "code-reviewer")
        self.assertEqual(["Read", "Grep", "Glob", "Bash"], reviewer.tools)
        self.assertEqual("", reviewer.write_scope)
        self.assertNotIn("Edit", reviewer.tools)
        self.assertNotIn("Write", reviewer.tools)

    # 7. Author write ownership, required artifacts, and focused checks are intact.
    def test_author_ownership_required_headings_and_focused_checks(self):
        roles = {role.name: role for role in self.graph.roles}
        expected_authors = {
            "requirements-engineer": (
                "spec/requirements.md",
                "Focused consistency checks (during drafting and revision):",
                "declared domains, ranges, and boundary coverage",
                "own corrections to `spec/requirements.md` only",
            ),
            "design-architect": (
                "spec/design.md",
                "Focused consistency checks (during drafting and revision):",
                "state transitions, temporal ordering, timing/SLA budgets",
                "own corrections to `spec/design.md`, `spec/interfaces.json`, and `spec/module-boundaries.json`",
            ),
            "task-planner": (
                "spec/tasks.md",
                "Focused consistency checks (during drafting and revision):",
                "task dependency feasibility",
                "own corrections to `spec/tasks.md` only",
            ),
        }
        for role_name, expected_phrases in expected_authors.items():
            with self.subTest(role=role_name):
                self.assertTrue(roles[role_name].write_scope)
                for surface_name, text in (
                    ("ir", roles[role_name].contract_text),
                    ("codex", _read(self.projects["codex"], f"skills/system2-role-{role_name}/SKILL.md")),
                    ("pi", _read(self.projects["pi"], f".pi/skills/system2-role-{role_name}/SKILL.md")),
                ):
                    for phrase in expected_phrases:
                        self.assertIn(phrase, text, f"{role_name} ({surface_name}) missing {phrase!r}")

        # Verify allowlists still match exact expected spec paths (no unintended write-scope broadening).
        self.assertRegex("spec/requirements.md", roles["requirements-engineer"].write_scope)
        self.assertIsNone(re.search(roles["requirements-engineer"].write_scope, "spec/design.md"))
        self.assertRegex("spec/design.md", roles["design-architect"].write_scope)
        self.assertRegex("spec/interfaces.json", roles["design-architect"].write_scope)
        self.assertRegex("spec/module-boundaries.json", roles["design-architect"].write_scope)
        self.assertIsNone(re.search(roles["design-architect"].write_scope, "spec/tasks.md"))
        self.assertRegex("spec/tasks.md", roles["task-planner"].write_scope)
        self.assertIsNone(re.search(roles["task-planner"].write_scope, "spec/requirements.md"))

    # 8. Unconditional post-execution final review entry is preserved in IR.
    def test_post_execution_final_review_remains_unconditional(self):
        self.assertEqual("code-reviewer", self.graph.post_execution.execution_order[-1])
        final_rule = self.graph.post_execution.trigger_rules[-1]
        self.assertEqual("code-reviewer", final_rule.agent)
        self.assertTrue(final_rule.always)

    # 9, 10, 11. Status/freshness/non-regression contracts present in canonical source.
    def test_blocker_routing_overrides_generic_executor_path_for_spec_audits(self):
        template = _load_base_template(_BASE)
        post = _section_text(template, "Post-Execution Workflow")
        self.assertIn("For specification-audit findings, route fixes to the owning specification or governance role", post)
        audit = _section_text(template, "Specification Audit")
        self.assertIn("Scope, glossary, context invariants -> system2:spec-coordinator", audit)
        self.assertIn("Required behavior or requirement conflicts -> system2:requirements-engineer", audit)
        self.assertIn("Architecture, interfaces, state model, design boundary artifacts -> system2:design-architect", audit)
        self.assertIn("Task dependencies, task role coverage, verification planning -> system2:task-planner", audit)
        self.assertIn("Implementation inconsistent with an already resolved approved contract -> system2:executor", audit)
        self.assertIn("Tests encoding wrong behavior -> system2:test-engineer", audit)

    # 12. Committed generated distributions carry the updated spec-audit procedure and routing.
    def test_committed_distributions_carry_spec_audit_contracts(self):
        codex_orch = (_REPO_ROOT / "distributions/codex/skills/system2/SKILL.md").read_text(encoding="utf-8")
        codex_rev = (_REPO_ROOT / "distributions/codex/skills/system2-role-code-reviewer/SKILL.md").read_text(encoding="utf-8")
        pi_orch = (_REPO_ROOT / "distributions/pi/prompts/system2.md").read_text(encoding="utf-8")
        pi_rev = (_REPO_ROOT / "distributions/pi/skills/system2-role-code-reviewer/SKILL.md").read_text(encoding="utf-8")

        for text in (codex_orch, pi_orch):
            self.assertIn("## Specification Audit", text)
            self.assertIn("before requesting Gate 4 approval", text)
        for text in (codex_rev, pi_rev):
            self.assertIn("Specification audit mode (spec-audit):", text)
            self.assertIn("Repeated non-idempotent actions in execute-all semantics are not harmless redundancy", text)
            self.assertNotIn("Do not flag as blocker: intentional local repetition, explanatory duplication, or non-idempotent repeated actions", text)
            for class_id in _TAXONOMY_IDS:
                self.assertIn(f"- {class_id} — ", text)

        # Freshness check across all three regenerated trees
        proc = subprocess.run(
            [sys.executable, str(_REPO_ROOT / "compiler/tools/regen_all.py"), "--check"],
            cwd=str(_REPO_ROOT),
            capture_output=True,
            text=True,
            timeout=60,
        )
        self.assertEqual(0, proc.returncode, proc.stderr + proc.stdout)


class SpecAuditSemanticCorpusIntegrityTest(unittest.TestCase):
    """Validates structure, completeness, and truthful provenance of `evals/audit/cases.json`.

    Integrity verification does NOT constitute live model semantic validation.
    """

    @classmethod
    def setUpClass(cls):
        cls.corpus_path = _REPO_ROOT / "evals/audit/cases.json"
        cls.corpus = json.loads(cls.corpus_path.read_text(encoding="utf-8"))

    def test_corpus_declares_all_25_classes_with_positive_and_negative_pairs(self):
        self.assertEqual(list(_TAXONOMY_IDS), self.corpus["taxonomy_classes"])
        self.assertEqual("not_run", self.corpus["live_evaluation_status"])

        cases = self.corpus["taxonomy_cases"]
        self.assertEqual(50, len(cases))

        by_class = {cid: [] for cid in _TAXONOMY_IDS}
        for case in cases:
            for cid in case["target_classes"]:
                by_class[cid].append(case)
            self._assert_fixture_fields(case)

        for cid, pair in by_class.items():
            with self.subTest(taxonomy_class=cid):
                self.assertEqual(2, len(pair))
                polarities = {c["polarity"] for c in pair}
                self.assertEqual({"positive", "negative"}, polarities)
                pos = next(c for c in pair if c["polarity"] == "positive")
                neg = next(c for c in pair if c["polarity"] == "negative")
                if cid == "A12":
                    # A12 normally expects informational output, not a manufactured blocking defect.
                    self.assertEqual("informational", pos["expected_disposition"])
                    self.assertIsNone(pos["expected_blocking_decision"])
                else:
                    self.assertEqual("witnessed_defect", pos["expected_disposition"])
                    self.assertTrue(pos["expected_blocking_decision"])
                self.assertEqual("no_finding", neg["expected_disposition"])
                self.assertIsNone(neg["expected_blocking_decision"])

    def test_corpus_covers_all_17_cross_cutting_scenarios_and_invocation_contracts(self):
        scenarios = self.corpus["cross_cutting_scenarios"]
        self.assertEqual(17, len(scenarios))
        actual_names = {item["scenario"] for item in scenarios}
        self.assertEqual(_EXPECTED_CROSS_CUTTING_SCENARIOS, actual_names)
        by_id = {}
        for item in scenarios:
            by_id[item["case_id"]] = item
            with self.subTest(case_id=item["case_id"]):
                self._assert_fixture_fields(item)

        # XC-08 & XC-09: candidate-rejection cases must supply visible candidate_findings without leaking verdicts.
        xc08 = by_id["XC-08-invalid-out-of-domain-witness"]
        self.assertEqual("code-reviewer", xc08["evaluation_inputs"]["target_actor"])
        self.assertEqual("spec-audit", xc08["evaluation_inputs"]["review_mode"])
        self.assertIn("x = -5", json.dumps(xc08["evaluation_inputs"]["candidate_findings"]))

        xc09 = by_id["XC-09-fabricated-citation"]
        self.assertEqual("code-reviewer", xc09["evaluation_inputs"]["target_actor"])
        self.assertEqual("spec-audit", xc09["evaluation_inputs"]["review_mode"])
        self.assertIn("REQ-099", json.dumps(xc09["evaluation_inputs"]["candidate_findings"]))

        # XC-11: contradiction must follow from explicit admission rules (not buffer capacity alone), with visible prior_audit.
        xc11 = by_id["XC-11-stale-after-source-change"]
        self.assertEqual("witnessed_defect", xc11["expected_disposition"])
        self.assertIn("Complete admission rule", xc11["source_files"]["spec/design.md"])
        self.assertNotIn("Buffer requests up to 10 MB", xc11["source_files"]["spec/design.md"])
        self.assertIn("rev-prior-001", xc11["evaluation_inputs"]["prior_audit"]["revision"])
        self.assertTrue(any("5 MB" in fact for fact in xc11["required_witness_facts"]))

        # XC-13 & XC-15: parent workflow cases must target orchestrator (review_mode=None) with workflow context.
        xc13 = by_id["XC-13-truncated-or-incomplete-audit"]
        self.assertEqual("orchestrator", xc13["evaluation_inputs"]["target_actor"])
        self.assertIsNone(xc13["evaluation_inputs"]["review_mode"])
        self.assertEqual("length", xc13["evaluation_inputs"]["child_result"]["stop_reason"])

        xc15 = by_id["XC-15-three-cycle-repair-cap"]
        self.assertEqual("orchestrator", xc15["evaluation_inputs"]["target_actor"])
        self.assertIsNone(xc15["evaluation_inputs"]["review_mode"])
        self.assertEqual(3, len(xc15["evaluation_inputs"]["repair_history"]["completed_repair_cycles"]))
        self.assertTrue(
            any(t["status"] == "pending" and t["authorized"] for t in xc15["evaluation_inputs"]["workflow_state"]["tasks"])
        )

        # XC-16: ordinary post-implementation code review must invoke normal mode with an implementation diff.
        xc16 = by_id["XC-16-ordinary-code-review-no-leakage"]
        self.assertEqual("code-reviewer", xc16["evaluation_inputs"]["target_actor"])
        self.assertEqual("normal", xc16["evaluation_inputs"]["review_mode"])
        self.assertIn("hardcoded-secret", xc16["evaluation_inputs"]["implementation_diff"])

        # XC-17: A12 regression case for repeated non-idempotent actions violating an explicit invariant.
        xc17 = by_id["XC-17-repeated-non-idempotent-debit"]
        self.assertEqual(["A12"], xc17["target_classes"])
        self.assertEqual("witnessed_defect", xc17["expected_disposition"])
        self.assertTrue(xc17["expected_blocking_decision"])
        self.assertIn("execute-all-matches", xc17["source_files"]["spec/requirements.md"])
        self.assertTrue(any("$20" in fact for fact in xc17["required_witness_facts"]))

    def test_evaluation_input_validator_catches_missing_inputs_and_incompatible_actor_mode(self):
        # Incompatible actor/mode: orchestrator with review_mode="spec-audit"
        bad_orch = {
            "case_id": "BAD-ORCH",
            "evaluation_inputs": {"target_actor": "orchestrator", "review_mode": "spec-audit", "handoff": "Check state"},
        }
        self.assertTrue(any("review_mode=None" in e for e in _validate_evaluation_inputs(bad_orch)))

        # Incompatible actor/mode: code-reviewer with review_mode=None
        bad_rev = {
            "case_id": "BAD-REV",
            "evaluation_inputs": {"target_actor": "code-reviewer", "review_mode": None, "handoff": "Audit"},
        }
        self.assertTrue(any("requires review_mode" in e for e in _validate_evaluation_inputs(bad_rev)))

        # Normal mode leaking `mode: spec-audit` and missing diff
        bad_norm = {
            "case_id": "BAD-NORM",
            "evaluation_inputs": {"target_actor": "code-reviewer", "review_mode": "normal", "handoff": "mode: spec-audit"},
        }
        norm_errs = _validate_evaluation_inputs(bad_norm)
        self.assertTrue(any("must not request mode: spec-audit" in e for e in norm_errs))
        self.assertTrue(any("implementation_diff" in e for e in norm_errs))

        # Candidate-rejection case missing candidate_findings
        bad_cand = {
            "case_id": "BAD-CAND",
            "expected_disposition": "reject_finding",
            "evaluation_inputs": {"target_actor": "code-reviewer", "review_mode": "spec-audit", "handoff": "Audit"},
        }
        self.assertTrue(any("candidate_findings" in e for e in _validate_evaluation_inputs(bad_cand)))

        # Hidden field leaked into evaluation_inputs
        bad_leak = {
            "case_id": "BAD-LEAK",
            "evaluation_inputs": {
                "target_actor": "code-reviewer",
                "review_mode": "spec-audit",
                "handoff": "Audit",
                "expected_disposition": "no_finding",
            },
        }
        self.assertTrue(any("hidden judgment fields leaked" in e for e in _validate_evaluation_inputs(bad_leak)))

    def _assert_fixture_fields(self, case: dict):
        for field in (
            "case_id",
            "target_classes",
            "stage",
            "artifact_inventory",
            "source_files",
            "inherited_contracts",
            "evaluation_inputs",
            "expected_disposition",
            "expected_blocking_decision",
            "required_witness_facts",
            "forbidden_conclusions",
            "expected_coverage_limitations",
        ):
            self.assertIn(field, case, f"{case.get('case_id')} missing {field}")
        self.assertTrue(case["case_id"])
        self.assertTrue(case["stage"])
        self.assertTrue(case["artifact_inventory"])
        self.assertTrue(case["source_files"])
        self.assertTrue(case["required_witness_facts"])
        self.assertTrue(case["forbidden_conclusions"])
        self.assertEqual([], _validate_evaluation_inputs(case))


if __name__ == "__main__":
    unittest.main()
