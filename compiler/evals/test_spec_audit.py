"""Focused integration controls for specification auditing (`spec-audit`).

Covers genuinely new integration risks not already tested by `test_role_contracts.py`,
`test_pi_continuation_guard.py`, `evals/run_evals.py`, or CI freshness guards:
1. All 25 taxonomy classes, A12 non-idempotent repeated-effect rule, and read-only
   tool/write-scope boundaries on `code-reviewer` across Claude Code, Codex, and Pi.
2. Harness-adapted role references in `## Specification Audit` (no raw `system2:` leakage).
3. Reviewer-specific overlay anchors (`review_criteria`, `simplification_criteria`)
   composing cleanly across all three harnesses.
4. Structural input validity and hidden-judgment separation in `evals/audit/cases.json`.

These are deterministic integration and schema controls, not live model evaluations.
"""

import json
import shutil
import tempfile
import unittest
from pathlib import Path

from evals import oracle
from system2_compiler import ir
from system2_compiler.backends.claude_code import ClaudeCodeBackend
from system2_compiler.backends.codex import CodexBackend
from system2_compiler.backends.pi import PiBackend


_REPO_ROOT = Path(oracle.PLUGIN_REPO_ROOT)
_BASE = oracle.PLUGIN_ROOT
_TAXONOMY_IDS = (
    *(f"A{i:02d}" for i in range(1, 13)),
    *(f"B{i:02d}" for i in range(1, 10)),
    *(f"C{i:02d}" for i in range(1, 5)),
)
_HIDDEN_KEYS = {"disposition", "blocks", "facts", "forbidden", "expected"}


def _validate_case(case: dict) -> list:
    """Validate actor/mode compatibility, required scenario inputs, and hidden-judgment separation."""
    errors = []
    cid = case.get("id", "<unknown>")
    inp = case.get("inputs")
    exp = case.get("expected")
    if not isinstance(inp, dict) or not isinstance(exp, dict):
        return [f"{cid}: requires dict 'inputs' and 'expected'"]

    leaked = _HIDDEN_KEYS & set(inp.keys())
    if leaked:
        errors.append(f"{cid}: hidden judgment keys leaked into inputs: {sorted(leaked)}")

    actor = inp.get("actor")
    mode = inp.get("mode")
    handoff = inp.get("handoff")
    if actor not in ("code-reviewer", "orchestrator"):
        errors.append(f"{cid}: invalid actor {actor!r}")
    if actor == "code-reviewer" and mode not in ("spec-audit", "normal"):
        errors.append(f"{cid}: code-reviewer requires mode 'spec-audit' or 'normal', got {mode!r}")
    if actor == "orchestrator" and mode is not None:
        errors.append(f"{cid}: orchestrator requires mode=None, got {mode!r}")
    if not isinstance(handoff, str) or not handoff.strip():
        errors.append(f"{cid}: missing non-empty inputs.handoff")
    if actor == "code-reviewer" and mode == "normal":
        if isinstance(handoff, str) and "mode: spec-audit" in handoff.lower():
            errors.append(f"{cid}: normal-mode handoff must not request mode: spec-audit")
        if not inp.get("implementation_diff"):
            errors.append(f"{cid}: normal-mode review requires inputs.implementation_diff")
    if exp.get("disposition") == "reject_finding" and not inp.get("candidate_findings"):
        errors.append(f"{cid}: reject_finding case requires inputs.candidate_findings")
    if actor == "orchestrator" and not inp.get("workflow_state"):
        errors.append(f"{cid}: orchestrator case requires inputs.workflow_state")
    if not exp.get("disposition") or not exp.get("facts"):
        errors.append(f"{cid}: expected requires non-empty disposition and facts")
    return errors


class SpecAuditIntegrationTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.projects = {
            "codex": tempfile.mkdtemp(prefix="spec-audit-codex-"),
            "pi": tempfile.mkdtemp(prefix="spec-audit-pi-"),
        }
        result = ir.compose(_BASE, [], cls.projects["codex"])
        if result.graph is None:
            raise AssertionError(result.errors)
        cls.graph = result.graph
        CodexBackend().emit(cls.graph, cls.projects["codex"])
        PiBackend().emit(cls.graph, cls.projects["pi"])

    @classmethod
    def tearDownClass(cls):
        for path in cls.projects.values():
            shutil.rmtree(path, ignore_errors=True)

    def test_reviewer_delivers_all_25_classes_and_remains_readonly(self):
        reviewer = next(role for role in self.graph.roles if role.name == "code-reviewer")
        self.assertEqual(["Read", "Grep", "Glob", "Bash"], reviewer.tools)
        self.assertEqual("", reviewer.write_scope)

        surfaces = (
            ("codex", Path(self.projects["codex"], "skills/system2-role-code-reviewer/SKILL.md").read_text(encoding="utf-8")),
            ("pi", Path(self.projects["pi"], ".pi/skills/system2-role-code-reviewer/SKILL.md").read_text(encoding="utf-8")),
        )
        for target, text in surfaces:
            with self.subTest(target=target):
                for cid in _TAXONOMY_IDS:
                    self.assertIn(f"- {cid} ", text, f"{target} missing {cid}")
                self.assertIn("Repeated non-idempotent actions in execute-all semantics are not harmless redundancy", text)

    def test_orchestrators_adapt_audit_role_references_per_harness(self):
        codex_orch = Path(self.projects["codex"], "skills/system2/SKILL.md").read_text(encoding="utf-8")
        pi_orch = Path(self.projects["pi"], ".pi/prompts/system2.md").read_text(encoding="utf-8")

        self.assertIn("`$system2:system2-role-code-reviewer`", codex_orch)
        self.assertNotIn("system2:", codex_orch.replace("$system2:system2", "$system2"))
        self.assertIn("`system2-role-code-reviewer`", pi_orch)
        self.assertNotIn("system2:", pi_orch)

    def test_reviewer_overlay_anchors_compose_across_all_three_harnesses(self):
        with tempfile.TemporaryDirectory(prefix="spec-audit-overlay-") as tmp:
            root = Path(tmp)
            overlay = root / "reviewer-overlay"
            (overlay / "contributions").mkdir(parents=True)
            (overlay / "contributions/review.md").write_text("Overlay normal-review rule: verify retry jitter.\n", encoding="utf-8")
            (overlay / "contributions/simplify.md").write_text("Overlay simplification rule: flag pass-through factories.\n", encoding="utf-8")
            manifest = {
                "schema_version": "1.0.0",
                "name": "reviewer-overlay",
                "version": "1.0.0",
                "description": "Reviewer anchor compatibility check.",
                "contributions": {
                    "agents": {
                        "code-reviewer": {
                            "prompt_sections": {
                                "review_criteria": [
                                    {"id": "rev-jitter", "summary": "Verify retry jitter.", "content_file": "contributions/review.md", "inline": True}
                                ],
                                "simplification_criteria": [
                                    {"id": "simp-factory", "summary": "Flag pass-through factories.", "content_file": "contributions/simplify.md", "inline": True}
                                ],
                            }
                        }
                    }
                },
            }
            (overlay / "system2.overlay.json").write_text(json.dumps(manifest), encoding="utf-8")

            for target, backend_cls, rel in (
                ("claude-code", ClaudeCodeBackend, ".system2/claude-code/orchestrator.md"),
                ("codex", CodexBackend, "skills/system2-role-code-reviewer/SKILL.md"),
                ("pi", PiBackend, ".pi/skills/system2-role-code-reviewer/SKILL.md"),
            ):
                with self.subTest(target=target):
                    project = root / f"proj-{target}"
                    project.mkdir()
                    res = ir.compose(_BASE, [str(overlay)], str(project))
                    self.assertIsNotNone(res.graph, res.errors)
                    backend_cls().emit(res.graph, str(project))
                    self.assertFalse((project / "CLAUDE.md").exists())
                    emitted = (project / rel).read_text(encoding="utf-8")
                    self.assertIn("Overlay normal-review rule: verify retry jitter.", emitted)
                    self.assertIn("Overlay simplification rule: flag pass-through factories.", emitted)

    def test_audit_corpus_inputs_are_valid_and_validator_rejects_malformed_cases(self):
        corpus = json.loads((_REPO_ROOT / "evals/audit/cases.json").read_text(encoding="utf-8"))
        self.assertTrue(corpus["cases"])
        for case in corpus["cases"]:
            with self.subTest(case_id=case.get("id")):
                self.assertEqual([], _validate_case(case))

        # Negative controls: incompatible actor/mode, missing required inputs, and leaked judgment keys.
        self.assertTrue(_validate_case({"id": "bad1", "inputs": {"actor": "orchestrator", "mode": "spec-audit", "handoff": "x"}, "expected": {"disposition": "ok", "facts": ["f"]}}))
        self.assertTrue(_validate_case({"id": "bad2", "inputs": {"actor": "code-reviewer", "mode": "normal", "handoff": "mode: spec-audit"}, "expected": {"disposition": "ok", "facts": ["f"]}}))
        self.assertTrue(_validate_case({"id": "bad3", "inputs": {"actor": "code-reviewer", "mode": "spec-audit", "handoff": "x"}, "expected": {"disposition": "reject_finding", "facts": ["f"]}}))
        self.assertTrue(_validate_case({"id": "bad4", "inputs": {"actor": "code-reviewer", "mode": "spec-audit", "handoff": "x", "disposition": "leak"}, "expected": {"disposition": "ok", "facts": ["f"]}}))


if __name__ == "__main__":
    unittest.main()
