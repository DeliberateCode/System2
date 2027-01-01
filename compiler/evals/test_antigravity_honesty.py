"""Keep the Antigravity projection small and honest about its runtime boundary."""

import json
import os
import tempfile
import unittest
from pathlib import Path

from evals import oracle
from system2_compiler import ir
from system2_compiler.backends import antigravity
from system2_compiler.backends.antigravity import AntigravityBackend


def _emit(project):
    result = ir.compose(oracle.PLUGIN_ROOT, [], project)
    if result.graph is None:
        raise AssertionError(result.errors)
    AntigravityBackend().emit(result.graph, project)


class AntigravityHonestyTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="antigravity-honesty-")
        self.addCleanup(self.temp.cleanup)
        self.root = self.temp.name
        _emit(self.root)

    def test_distribution_contains_no_system2_runtime_or_hooks(self):
        paths = []
        for directory, subdirs, files in os.walk(self.root):
            paths.extend(
                os.path.relpath(os.path.join(directory, name), self.root)
                for name in subdirs + files
            )
        lowered = "\n".join(paths).lower()
        self.assertNotIn("hook", lowered)
        self.assertFalse(any(path.endswith((".js", ".py")) for path in paths))

    def test_orchestrator_states_the_runtime_boundary_once_and_plainly(self):
        path = os.path.join(self.root, "skills", "system2", "SKILL.md")
        text = Path(path).read_text(encoding="utf-8")
        self.assertIn(antigravity._RUNTIME_BOUNDARY, text)
        self.assertIn("bundles opt-in monitoring hooks without modifying Antigravity configuration", text)
        self.assertIn("native `invoke_subagent` tool", text)
        self.assertIn("Do not fork the parent conversation", text)
        self.assertIn("Wait for the subagent's completion message", text)
        self.assertIn("do not emulate specialist roles in the parent", text)
        self.assertNotIn("spawn_agent", text)
        self.assertNotIn("CLAUDE_PLUGIN_ROOT", text)

    def test_role_agent_is_plain_guidance(self):
        path = os.path.join(self.root, "agents", "executor.md")
        text = Path(path).read_text(encoding="utf-8")
        self.assertIn("Antigravity controls sandboxing, permissions, and approvals", text)
        self.assertNotIn("Write scope:", text)
        self.assertNotIn("## Operating guidance", text)

    def test_manifest_and_lock_do_not_overclaim(self):
        manifest = json.loads(Path(
            self.root, "plugin.json"
        ).read_text(encoding="utf-8"))
        self.assertEqual(
            manifest["description"],
            "Deliberate, outcome-driven engineering workflows for Antigravity.",
        )

        lock = json.loads(Path(
            self.root, "system2.antigravity.lock.json"
        ).read_text(encoding="utf-8"))
        self.assertIn(antigravity._RUNTIME_BOUNDARY, lock["FIDELITY"])
        for capability in lock["capabilities"].values():
            self.assertEqual(capability["status"], "advisory")
            self.assertIs(capability["enforced"], False)
            self.assertIs(capability["gated"], False)


if __name__ == "__main__":
    unittest.main()
