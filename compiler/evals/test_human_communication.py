"""Communication policy delivery, kept separate from engineering contracts.

These are prompt-assembly controls, not claims about live-model writing quality.
See evals/communication/ for the scenario-based human review suite.
"""

from contextlib import redirect_stdout, redirect_stderr
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from evals import capture, matrix, oracle
from system2_compiler import cli, ir
from system2_compiler.backends.claude_code import ClaudeCodeBackend
from system2_compiler.backends.codex import CodexBackend
from system2_compiler.backends.pi import PiBackend
from system2_compiler.ir.build import _load_base_template, _section_text


_HEADING = "Human communication policy"
_REPO = Path(oracle.PLUGIN_REPO_ROOT)


class HumanCommunicationPolicyTest(unittest.TestCase):
    def setUp(self):
        self.template = _load_base_template(oracle.PLUGIN_ROOT)
        self.policy = _section_text(self.template, _HEADING).strip()

    def assertPolicy(self, text):
        self.assertTrue(self.policy, "canonical template must define the shared policy")
        self.assertEqual(1, text.count(self.policy))

    def test_template_and_repository_instructions_share_one_policy(self):
        self.assertPolicy(self.template)
        root_claude = (_REPO / "CLAUDE.md").read_text()
        self.assertNotIn(
            self.policy,
            root_claude,
            "root CLAUDE.md must remain contributor guidance, not a second copy of the persona",
        )
        for principle in (
            "understanding, not minimum length",
            "private chain-of-thought",
            "machine-readable",
            "approval",
            "Do not narrate routine tool calls",
            "conceptual question",
            "### Illustrative examples",
        ):
            self.assertIn(principle, self.policy)

    def test_claude_overlay_and_profile_paths_retain_policy_and_gates(self):
        for cell_name in ("core+overlay", "core+overlay+profile", "core+anchorfile"):
            with self.subTest(cell=cell_name), tempfile.TemporaryDirectory() as project:
                cell = matrix.get_cell(cell_name)
                home = capture._materialize_profile_home(cell) if cell.profile else tempfile.mkdtemp()
                self.addCleanup(shutil.rmtree, home)
                args = [
                    sys.executable, "-m", "system2_compiler.cli", "compile", "--target", "claude-code",
                    "--base", oracle.PLUGIN_ROOT, "--project", project, "--format", "json",
                ]
                args += ["--profile", cell.profile] if cell.profile else ["--overlays", ",".join(cell.overlays)]
                run = subprocess.run(
                    args, cwd=Path(__file__).resolve().parents[1],
                    env={**os.environ, "HOME": home}, capture_output=True, text=True, timeout=30,
                )
                self.assertEqual(0, run.returncode, run.stderr + run.stdout)
                self.assertFalse((Path(project) / "CLAUDE.md").exists())
                text = (Path(project) / ".system2/claude-code/orchestrator.md").read_text()
                self.assertPolicy(text)
                self.assertIn("Pause for explicit user approval at each applicable gate", text)
                self.assertIn("Do not proceed to merge or deploy without approval", text)
                self.assertIn("Completion summary requirements (files changed, commands run, decisions, risks)", text)

    def test_every_claude_specialist_uses_shared_policy_without_copying_it(self):
        inventory = json.loads((_REPO / "evals/goldens/agent_inventory.json").read_text())
        pipeline_files = set(inventory["agents"].keys())
        for path in sorted((_REPO / "plugin/agents").glob("*.md")):
            with self.subTest(role=path.stem):
                text = path.read_text()
                self.assertNotIn("<thinking>", text)
                self.assertNotIn("## Thinking Protocol", text)
                if path.name in pipeline_files:
                    self.assertIn("shared Human communication policy", text)
                    self.assertIn("Completion", text)
                if self.policy:
                    self.assertNotIn(self.policy, text)

    def test_guidance_roles_have_the_policy_even_without_the_orchestrator(self):
        for backend, prompt_path, skills_path in (
            (CodexBackend(), "skills/system2/SKILL.md", "skills"),
            (PiBackend(), ".pi/prompts/system2.md", ".pi/skills"),
        ):
            with self.subTest(target=backend.name), tempfile.TemporaryDirectory() as project:
                result = ir.compose(oracle.PLUGIN_ROOT, [matrix.TEST_OVERLAY], project)
                self.assertIsNotNone(result.graph, result.errors)
                backend.emit(result.graph, project)
                root = Path(project)
                self.assertPolicy((root / prompt_path).read_text())
                names = [role.name for role in result.graph.roles] + ["test-scout"]
                for name in names:
                    with self.subTest(role=name):
                        child = (root / skills_path / f"system2-role-{name}/SKILL.md").read_text()
                        self.assertPolicy(child)
                        self.assertNotIn("<thinking>", child)

    def test_lock_recomposition_and_overlay_removal_preserve_policy(self):
        removable = str(Path(__file__).parent / "fixtures/lifecycle-removable")
        for target, backend_cls, prompt_path in (
            ("claude-code", ClaudeCodeBackend, ".system2/claude-code/orchestrator.md"),
            ("pi", PiBackend, ".pi/prompts/system2.md"),
        ):
            with self.subTest(target=target), tempfile.TemporaryDirectory() as project:
                overlays = [matrix.TEST_OVERLAY, removable]
                result = ir.compose(oracle.PLUGIN_ROOT, overlays, project)
                self.assertIsNotNone(result.graph, result.errors)
                backend = backend_cls(base_path=oracle.PLUGIN_ROOT, compose_fn=ir.compose)
                backend.emit(result.graph, project)
                with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                    code = cli.main([
                        "compile", "--target", target, "--base", oracle.PLUGIN_ROOT,
                        "--project", project, "--from-lock", "--format", "json",
                    ])
                self.assertEqual(0, code)
                self.assertFalse((Path(project) / "CLAUDE.md").exists())
                self.assertPolicy((Path(project) / prompt_path).read_text())
                removed = backend.uninstall(project, "lifecycle-removable")
                self.assertFalse(removed.errors, removed.errors)
                self.assertFalse((Path(project) / "CLAUDE.md").exists())
                self.assertPolicy((Path(project) / prompt_path).read_text())

    def test_manual_review_suite_covers_intents_and_semantic_checks(self):
        suite = json.loads((_REPO / "evals/communication/cases.json").read_text())
        self.assertIn("not captured", suite["example_provenance"])
        self.assertEqual(
            {"clarity", "naturalness", "causal_coherence", "technical_fidelity",
             "contextual_completeness", "information_efficiency"},
            set(suite["dimensions"]),
        )
        cases = suite["cases"]
        self.assertEqual(8, len(cases))
        self.assertEqual(
            {"architecture", "implementation_failure", "completed_change", "unfamiliar_concept",
             "design_recommendation", "clarification", "approval", "incomplete_work"},
            {case["id"] for case in cases},
        )
        for case in cases:
            with self.subTest(case=case["id"]):
                for field in ("role", "audience", "user", "evidence", "review_checks",
                              "failure_conditions", "baseline_style", "improved_example"):
                    self.assertTrue(case[field])
                self.assertNotEqual(case["baseline_style"], case["improved_example"])

    def test_orchestrator_no_longer_requires_visible_process_templates(self):
        self.assertNotIn("articulate your reasoning", self.template)
        self.assertNotIn("Present a summary in this format", self.template)
        self.assertNotIn("Post-execution agents to run:", self.template)
        self.assertIn("spec/post-execution-log.md", self.template)
        self.assertIn("Authorized Execution Loop", self.template)
        self.assertNotIn("Wait for user approval or override", self.template)
        self.assertIn("current lease patterns", self.template)


if __name__ == "__main__":
    unittest.main()
