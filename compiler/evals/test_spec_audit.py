"""Deterministic integration controls for System2 specification auditing (`spec-audit`).

These tests verify canonical loading, IR derivation, harness projection (Claude Code,
Codex, Pi), overlay anchor compatibility, read-only/write-scope invariants, workflow
routing, Pi runtime boundary wiring, distribution freshness, and semantic corpus
schema integrity.

Important boundary: prompt-guidance checks below verify delivery of the contract and
procedure to each harness. They do NOT prove live-model reasoning accuracy or runtime
prompt compliance; live semantic evaluation uses `evals/spec_audit/cases.json` on an
authorized model harness using `evals/audit/cases.json`.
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
}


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

    def test_corpus_covers_all_16_cross_cutting_scenarios(self):
        scenarios = self.corpus["cross_cutting_scenarios"]
        self.assertEqual(16, len(scenarios))
        actual_names = {item["scenario"] for item in scenarios}
        self.assertEqual(_EXPECTED_CROSS_CUTTING_SCENARIOS, actual_names)
        for item in scenarios:
            with self.subTest(case_id=item["case_id"]):
                self._assert_fixture_fields(item)

    def _assert_fixture_fields(self, case: dict):
        for field in (
            "case_id",
            "target_classes",
            "stage",
            "artifact_inventory",
            "source_files",
            "inherited_contracts",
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


if __name__ == "__main__":
    unittest.main()
