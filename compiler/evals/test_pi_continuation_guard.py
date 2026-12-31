"""Control-flow, continuation guard, and runtime diagnostics tests for Pi."""

import json
import os
import re
import shutil
import subprocess
import unittest
from pathlib import Path

from evals import oracle

_THIS_DIR = Path(__file__).resolve().parent
_REPO_ROOT = Path(oracle.PLUGIN_REPO_ROOT)
_UNIT_SCRIPT = _THIS_DIR / "pi_workflow_unit.mjs"
_INQUIRY_UNIT_SCRIPT = _THIS_DIR / "pi_inquiry_unit.mjs"
_PI_SUBAGENTS_TEMPLATE = _REPO_ROOT / "compiler" / "tools" / "templates" / "pi_subagents"
_PI_SUBAGENTS_DIST = _REPO_ROOT / "distributions" / "pi" / "subagents"


def _node_ts_command():
    node = shutil.which("node")
    if not node:
        return None
    proc = subprocess.run([node, "--version"], capture_output=True, text=True, timeout=10)
    if proc.returncode != 0:
        return None
    raw = proc.stdout.strip().lstrip("v")
    parts = raw.split(".")
    try:
        major = int(parts[0])
        minor = int(parts[1]) if len(parts) > 1 else 0
    except ValueError:
        return None
    if major >= 23 or (major == 22 and minor >= 18):
        return [node]
    if major == 22 and minor >= 6:
        return [node, "--experimental-strip-types"]
    return None


class PiContinuationGuardTest(unittest.TestCase):
    def test_workflow_unit_suite_passes(self):
        cmd = _node_ts_command()
        if cmd is None:
            self.skipTest("Node.js 22.6+ with TypeScript stripping is required for pi_workflow_unit.mjs")
        result = subprocess.run(
            [*cmd, str(_UNIT_SCRIPT)],
            cwd=_REPO_ROOT,
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("all 26 behavioral scenarios", result.stdout)

    def test_inquiry_unit_suite_passes(self):
        cmd = _node_ts_command()
        if cmd is None:
            self.skipTest("Node.js 22.6+ with TypeScript stripping is required for pi_inquiry_unit.mjs")
        result = subprocess.run(
            [*cmd, "--test", str(_INQUIRY_UNIT_SCRIPT)],
            cwd=_REPO_ROOT,
            capture_output=True,
            text=True,
            timeout=120,
        )
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        skipped = re.search(r"\bskipped ([1-9]\d*)", result.stdout)
        if skipped:
            reason = re.search(r"Pi 1\.10\.0 or newer is required; .*", result.stdout)
            self.skipTest(f"{skipped[1]} Pi runtime tests skipped: {reason[0] if reason else 'see node output'}")

    def test_pi_subagent_distribution_contains_runtime_modules_and_preserves_upstream_pin(self):
        for rel in ("index.ts", "inquiry.ts", "workflow.ts", "diagnostics.ts", "upstream/index.ts", "upstream/agents.ts"):
            template_file = _PI_SUBAGENTS_TEMPLATE / rel
            dist_file = _PI_SUBAGENTS_DIST / rel
            self.assertTrue(template_file.is_file(), f"Missing template file: {rel}")
            self.assertTrue(dist_file.is_file(), f"Missing dist file: {rel}")
            expected = template_file.read_text(encoding="utf-8")
            if rel == "inquiry.ts":
                agent = (_REPO_ROOT / "plugin" / "agents" / "deliberate-interviewer.md").read_text(encoding="utf-8")
                contract = json.dumps(agent.split("\n---\n", 1)[1].strip(), ensure_ascii=False)
                self.assertEqual(expected.count('"__INTERVIEWER_CONTRACT__"'), 1)
                expected = expected.replace('"__INTERVIEWER_CONTRACT__"', contract)
            self.assertEqual(expected, dist_file.read_text(encoding="utf-8"), f"Drift in {rel}")

        upstream_readme = (_PI_SUBAGENTS_DIST / "upstream" / "README.md").read_text(encoding="utf-8")
        self.assertIn("unchanged from [Pi v1.6.0]", upstream_readme)

    def test_pi_prompts_expose_workflow_state_and_runtime_diagnostics(self):
        orchestrator = (_REPO_ROOT / "distributions" / "pi" / "prompts" / "system2.md").read_text(encoding="utf-8")
        self.assertIn("system2_workflow_state", orchestrator)
        self.assertIn("system2_request_user_input", orchestrator)
        self.assertIn("agent_before_settle", orchestrator)
        self.assertIn("scheduling safeguard rather than a permission boundary", orchestrator)
        self.assertIn("Authorized Execution Loop", orchestrator)
        self.assertIn("## Specification Audit", orchestrator)
        self.assertIn("optional preimplementation `spec-audit` is run, its result is planning evidence only", orchestrator)
        self.assertIn("without requiring `spec/tasks.md`", orchestrator)
        self.assertNotIn("Wait for user approval or override", orchestrator)

        codex_orchestrator = (
            _REPO_ROOT / "distributions" / "codex" / "skills" / "system2" / "SKILL.md"
        ).read_text(encoding="utf-8")
        self.assertNotIn("system2_workflow_state", codex_orchestrator)
        self.assertNotIn("system2_request_user_input", codex_orchestrator)
        self.assertNotIn("system2_runtime_diagnostics", codex_orchestrator)

        doctor = (_REPO_ROOT / "distributions" / "pi" / "prompts" / "system2-doctor.md").read_text(encoding="utf-8")
        self.assertIn("system2_runtime_diagnostics", doctor)
        self.assertIn("stopReason", doctor)
        self.assertIn("endTurn", doctor)
        self.assertIn("preserve custom user content", doctor)

    def test_upstream_subagent_pin_was_not_mutated_by_system2_adapter(self):
        # Verify upstream/index.ts still comes verbatim from the Pi v1.6.0 pin
        # while System2 handles stopReason="length" in its own adapter (index.ts/workflow.ts).
        upstream_index = (_PI_SUBAGENTS_TEMPLATE / "upstream" / "index.ts").read_text(encoding="utf-8")
        self.assertNotIn("system2-specialist", upstream_index)
        self.assertNotIn("system2_workflow_state", upstream_index)
        self.assertNotIn("agent_before_settle", upstream_index)

        adapter_workflow = (_PI_SUBAGENTS_TEMPLATE / "workflow.ts").read_text(encoding="utf-8")
        self.assertIn('stopReason === "length"', adapter_workflow)
        self.assertIn("inspectSubagentToolResult", adapter_workflow)


if __name__ == "__main__":
    unittest.main()
