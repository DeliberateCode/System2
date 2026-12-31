"""Focused Antigravity plugin projection checks."""

import json
import os
import tempfile
import unittest
from pathlib import Path

from evals import matrix, oracle
from evals.test_pi_package import _assert_installed_version_lifecycle
from system2_compiler import ir
from system2_compiler.backends.antigravity import AntigravityBackend


_EXPECTED_SKILLS = {
    "system2",
    "deliberate-inquiry",
    "system2-doctor",
    "system2-compose",
    "system2-profile",
}

_EXPECTED_PIPELINE_AGENTS = {
    "code-reviewer",
    "design-architect",
    "docs-release",
    "eval-engineer",
    "executor",
    "mcp-toolsmith",
    "postmortem-scribe",
    "repo-governor",
    "requirements-engineer",
    "security-sentinel",
    "spec-coordinator",
    "task-planner",
    "test-engineer",
}

_EXPECTED_AGENTS = _EXPECTED_PIPELINE_AGENTS | {"deliberate-interviewer"}

_ALLOWED_MANIFEST_KEYS = {
    "name",
    "displayName",
    "version",
    "description",
    "author",
    "homepage",
    "repository",
    "logo",
    "suggestedPrompts",
    "disabled",
}


def _emit(project):
    result = ir.compose(oracle.PLUGIN_ROOT, [], project)
    if result.graph is None:
        raise AssertionError(result.errors)
    AntigravityBackend().emit(result.graph, project)


def _read_json(path):
    with open(path, encoding="utf-8") as stream:
        return json.load(stream)


class AntigravityManifestTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="antigravity-plugin-")
        self.addCleanup(self.temp.cleanup)
        self.root = self.temp.name
        _emit(self.root)

    def test_manifest_uses_only_supported_antigravity_fields(self):
        manifest = _read_json(os.path.join(self.root, "plugin.json"))
        self.assertLessEqual(set(manifest), _ALLOWED_MANIFEST_KEYS)
        self.assertEqual(manifest["name"], "system2")
        self.assertEqual(manifest["displayName"], "System2")
        version = Path(oracle.PLUGIN_REPO_ROOT, "VERSION").read_text(encoding="utf-8").strip()
        self.assertEqual(manifest["version"], version)
        self.assertEqual(manifest["logo"], "assets/logo.svg")
        self.assertEqual(len(manifest["suggestedPrompts"]), 3)
        self.assertNotIn("hooks", manifest)
        self.assertNotIn("mcpServers", manifest)
        self.assertTrue(Path(self.root, "assets", "logo.svg").is_file())
        self.assertTrue(Path(self.root, "README.md").is_file())

    def test_emits_workflow_skills_and_thirteen_native_subagents(self):
        skills_root = os.path.join(self.root, "skills")
        skill_names = {
            name for name in os.listdir(skills_root)
            if os.path.isfile(os.path.join(skills_root, name, "SKILL.md"))
        }
        self.assertEqual(skill_names, _EXPECTED_SKILLS)
        for name in skill_names:
            with self.subTest(skill=name):
                text = Path(skills_root, name, "SKILL.md").read_text(encoding="utf-8")
                self.assertTrue(text.startswith("---\n"))
                self.assertIn(f"name: {name}\n", text)
                body = text.split("---\n", 2)[2]
                self.assertLess(
                    len(body.encode("utf-8")),
                    24000,
                    f"{name}/SKILL.md body exceeds Antigravity's 24000-byte cap",
                )

        refs_root = Path(skills_root, "system2", "references")
        expected_refs = {
            "human-communication.md": "## Human communication policy",
            "quality-and-spec-audit.md": "## Specification Audit",
            "post-execution.md": "## Post-Execution Workflow",
        }
        self.assertEqual({p.name for p in refs_root.glob("*.md")}, set(expected_refs))
        for filename, heading in expected_refs.items():
            ref_text = (refs_root / filename).read_text(encoding="utf-8")
            self.assertIn(heading, ref_text)

        agents_root = os.path.join(self.root, "agents")
        agent_names = {
            filename[:-3] for filename in os.listdir(agents_root)
            if filename.endswith(".md")
        }
        self.assertEqual(agent_names, _EXPECTED_AGENTS)
        for name in agent_names:
            with self.subTest(agent=name):
                text = Path(agents_root, f"{name}.md").read_text(encoding="utf-8")
                self.assertTrue(text.startswith("---\n"))
                self.assertIn(f"name: {name}\n", text)
                self.assertIn("subagent: true\n", text)
                self.assertIn("mainAgent: false\n", text)
                self.assertIn("tools:\n", text)
                if name == "deliberate-interviewer":
                    self.assertIn("inheritMcp: false\n", text)
                    self.assertIn("- send_message\n", text)
                    self.assertNotIn("- read_file\n", text)
                else:
                    self.assertIn("- read_file\n", text)

        reviewer = Path(agents_root, "code-reviewer.md").read_text(encoding="utf-8")
        frontmatter = reviewer.split("---\n", 2)[1]
        self.assertNotIn("edit_file", frontmatter)
        self.assertNotIn("write_file", frontmatter)
        self.assertIn("- run_command\n", frontmatter)

        spec_coord = Path(agents_root, "spec-coordinator.md").read_text(encoding="utf-8")
        spec_fm = spec_coord.split("---\n", 2)[1]
        self.assertIn("- edit_file\n", spec_fm)
        self.assertIn("- write_file\n", spec_fm)
        self.assertNotIn("run_command", spec_fm)

    def test_lock_is_advisory_and_owns_every_emitted_artifact(self):
        lock = _read_json(os.path.join(self.root, "system2.antigravity.lock.json"))
        self.assertEqual(lock["backend"], "antigravity")
        version = Path(oracle.PLUGIN_REPO_ROOT, "VERSION").read_text(encoding="utf-8").strip()
        self.assertEqual(lock["antigravity_plugin_version"], version)
        self.assertEqual(lock["enforcement"], "host-managed")
        self.assertEqual(lock["subagent_isolation"], "native-plugin-subagents")
        self.assertEqual(lock["delegation_mode"], "native-subagents")
        self.assertTrue(lock["capabilities"])
        for name, capability in lock["capabilities"].items():
            with self.subTest(capability=name):
                self.assertEqual(capability["status"], "advisory")
                self.assertFalse(capability["enforced"])
                self.assertFalse(capability["gated"])

        owned = {entry["path"] for entry in lock["ownership"]["artifacts"]}
        actual = set()
        for directory, _subdirs, files in os.walk(self.root):
            for filename in files:
                rel = os.path.relpath(os.path.join(directory, filename), self.root)
                actual.add(rel.replace(os.sep, "/"))
        self.assertEqual(owned, actual)

    def test_installed_compiler_reports_and_refreshes_release_version(self):
        _assert_installed_version_lifecycle(
            self, "antigravity", "antigravity_plugin_version"
        )

    def test_plan_is_deterministic_and_non_mutating(self):
        with tempfile.TemporaryDirectory(prefix="antigravity-plan-") as project:
            result = ir.compose(oracle.PLUGIN_ROOT, [matrix.TEST_OVERLAY], project)
            self.assertIsNotNone(result.graph)
            backend = AntigravityBackend()
            first = backend.plan(result.graph, project)
            second = backend.plan(result.graph, project)
            self.assertEqual(first, second)
            self.assertEqual(os.listdir(project), [])

    def test_workspace_overlay_and_reviewed_uninstall_roundtrip(self):
        from system2_compiler import selection

        with tempfile.TemporaryDirectory(prefix="antigravity-ws-") as project:
            backend = AntigravityBackend(
                base_path=oracle.PLUGIN_ROOT, compose_fn=ir.compose, workspace=True,
            )
            result = ir.compose(oracle.PLUGIN_ROOT, [matrix.TEST_OVERLAY], project)
            self.assertIsNotNone(result.graph)
            backend.emit(result.graph, project)
            resolved = selection.resolve(oracle.PLUGIN_ROOT, project, backend)
            self.assertEqual(resolved["source"], "project")
            preview = selection.review_change(
                oracle.PLUGIN_ROOT, project, backend, "uninstall", {"name": "test-overlay"},
            )
            self.assertTrue(preview.get("review_id"), preview)
            applied = selection.apply_reviewed(
                oracle.PLUGIN_ROOT, project, backend, "uninstall", {"name": "test-overlay"},
                {"review_id": preview["review_id"], "approval_ref": "test-approval"},
            )
            self.assertEqual(applied["report"].get("exit_code", 0), 0, applied)
            self.assertFalse(Path(backend.lock_path(project)).exists())


if __name__ == "__main__":
    unittest.main()
