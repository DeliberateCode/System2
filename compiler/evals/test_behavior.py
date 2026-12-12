"""Behavioral tests for path safety, atomic writes, dry runs, and refusals."""

import json
import os
import shutil
import subprocess
import tempfile
import unittest

from system2_compiler import ir
import system2_compiler.backends.claude_code as cc
from system2_compiler.backends.claude_code import ClaudeCodeBackend
from evals import matrix, oracle

_BASE = oracle.PLUGIN_ROOT
_TEST_OVERLAY = matrix.TEST_OVERLAY
_CONFLICT_A = matrix.CONFLICT_A
_CONFLICT_B = matrix.CONFLICT_B
_TENSION_A = matrix.TENSION_A
_TENSION_B = matrix.TENSION_B

_LEFTOVER_MARKERS = (".tmp", ".bak", ".staging")


def _mktemp(prefix: str) -> str:
    return tempfile.mkdtemp(prefix=prefix)


def _walk_leftovers(root: str):
    """Return every path under *root* whose name carries a temp/backup marker."""
    found = []
    for dirpath, dirnames, filenames in os.walk(root):
        for name in filenames:
            if any(m in name for m in _LEFTOVER_MARKERS):
                found.append(os.path.join(dirpath, name))
        for name in dirnames:
            if any(m in name for m in _LEFTOVER_MARKERS):
                found.append(os.path.join(dirpath, name))
    return found


class PathSafetyTest(unittest.TestCase):
    """project_path inside/equal to the base dir is refused."""

    def test_project_equal_to_base_refused(self):
        result = ir.compose(_BASE, [], _BASE)
        self.assertIsNone(result.graph, "compose must refuse project == base")
        self.assertTrue(result.errors, "refusal must carry an explicit error")
        self.assertEqual([], result.files_to_write)

    def test_project_inside_base_refused(self):
        inside = os.path.join(_BASE, "nested", "project")
        result = ir.compose(_BASE, [], inside)
        self.assertIsNone(result.graph, "compose must refuse project inside base")
        self.assertTrue(result.errors)
        self.assertIn(
            "inside or equal to",
            result.errors[0],
            msg=f"unexpected refusal message: {result.errors[0]!r}",
        )

    def test_sibling_of_base_is_allowed(self):
        # A path that merely shares a prefix string with base but is NOT a
        # descendant must be allowed (guards against a naive startswith check).
        sibling = _BASE + "_sibling_project"
        os.makedirs(sibling, exist_ok=True)
        try:
            result = ir.compose(_BASE, [_TEST_OVERLAY], sibling)
            self.assertIsNotNone(
                result.graph,
                msg="a sibling dir sharing a base prefix must not be refused",
            )
        finally:
            shutil.rmtree(sibling, ignore_errors=True)


class ConflictRefusalTest(unittest.TestCase):
    """known-conflict overlays are refused cleanly without writing."""

    def test_conflict_refusal_reports_structural_conflict(self):
        proj = _mktemp("compose-conflict-")
        try:
            result = ir.compose(_BASE, [_CONFLICT_A, _CONFLICT_B], proj)
            self.assertEqual([], os.listdir(proj), "refusal must not write under project")
        finally:
            shutil.rmtree(proj, ignore_errors=True)

        self.assertIsNone(result.graph, "known conflict must produce no graph")
        self.assertTrue(result.errors, "known conflict must produce errors")
        self.assertIn("Structural conflict", result.errors[0])
        self.assertIn("conflict-a", result.errors[0])
        self.assertIn("conflict-b", result.errors[0])


class DeclarationSingletonTest(unittest.TestCase):
    """Conflict/tension declarations activate only when a matching peer exists."""

    def test_single_declaration_does_not_refuse_or_warn(self):
        for overlay in (_CONFLICT_A, _TENSION_A, _TENSION_B):
            with self.subTest(overlay=os.path.basename(overlay)):
                project = _mktemp("singleton-")
                try:
                    result = ir.compose(_BASE, [overlay], project)
                    self.assertIsNotNone(result.graph, result.errors)
                    self.assertEqual(result.warnings.structural_conflicts, [])
                    self.assertEqual(result.warnings.semantic_tensions, [])
                finally:
                    shutil.rmtree(project, ignore_errors=True)


class DryRunTest(unittest.TestCase):
    """dry_run computes files_to_write; the backend writes nothing."""

    def test_dry_run_computes_files_and_writes_nothing(self):
        proj = _mktemp("dry-run-")
        try:
            result = ir.compose(_BASE, [_TEST_OVERLAY], proj, dry_run=True)
            self.assertIsNotNone(result.graph, "dry_run still builds the graph")
            self.assertTrue(
                result.files_to_write,
                "dry_run must compute a non-empty files_to_write set",
            )

            # The project dir must be untouched after compose (front-end never writes).
            self.assertEqual(
                [], os.listdir(proj), "compose must not write under project dir"
            )

            # The backend's dry-run path must also write nothing.
            object.__setattr__(result.graph, "dry_run", True)
            would_write = ClaudeCodeBackend().emit(result.graph, proj)
            self.assertTrue(would_write, "dry-run emit must return a would-write set")
            self.assertEqual(
                [],
                os.listdir(proj),
                msg="dry-run emit must not write into the project dir",
            )
        finally:
            shutil.rmtree(proj, ignore_errors=True)

    def test_dry_run_files_to_write_includes_core_artifacts(self):
        proj = _mktemp("dry-run-artifacts-")
        try:
            result = ir.compose(_BASE, [_TEST_OVERLAY], proj, dry_run=True)
            joined = "\n".join(result.files_to_write)
            self.assertIn(
                os.path.join(proj, ".system2", "claude-code", "orchestrator.md"),
                result.files_to_write,
            )
            self.assertNotIn(os.path.join(proj, "CLAUDE.md"), result.files_to_write)
            self.assertIn(
                os.path.join(proj, "spec", "overlay-manifest.lock"),
                result.files_to_write,
            )
            self.assertIn("overlay content", joined)
        finally:
            shutil.rmtree(proj, ignore_errors=True)


class AtomicWriteRestoreTest(unittest.TestCase):
    """a mid-write OSError restores backups with no partial output."""

    def _seed_project(self):
        proj = _mktemp("atomic-")
        os.makedirs(os.path.join(proj, "spec"), exist_ok=True)
        os.makedirs(os.path.join(proj, ".system2", "claude-code"), exist_ok=True)
        orchestrator = os.path.join(proj, ".system2", "claude-code", "orchestrator.md")
        consumer_claude = os.path.join(proj, "CLAUDE.md")
        lock = os.path.join(proj, "spec", "overlay-manifest.lock")
        with open(orchestrator, "w", encoding="utf-8") as fh:
            fh.write("PRE-EXISTING ORCHESTRATOR\n")
        with open(consumer_claude, "w", encoding="utf-8") as fh:
            fh.write("PRE-EXISTING CONSUMER CLAUDE\n")
        with open(lock, "w", encoding="utf-8") as fh:
            fh.write("PRE-EXISTING LOCK\n")
        return proj, orchestrator, consumer_claude, lock

    def test_failure_mid_write_restores_backups_no_leftovers(self):
        proj, orchestrator, consumer_claude, lock = self._seed_project()
        result = ir.compose(_BASE, [_TEST_OVERLAY], proj)
        self.assertIsNotNone(result.graph)

        original_copy2 = cc.shutil.copy2

        def _boom(src, dst, *args, **kwargs):
            # Fail when the atomic writer copies the auxiliary agent .md into
            if dst.endswith(".md") and (os.sep + "agents" + os.sep) in dst:
                raise OSError("simulated mid-write failure")
            return original_copy2(src, dst, *args, **kwargs)

        cc.shutil.copy2 = _boom
        try:
            with self.assertRaises(OSError):
                ClaudeCodeBackend().emit(result.graph, proj)
        finally:
            cc.shutil.copy2 = original_copy2

        # Pre-existing files must be restored byte-for-byte.
        with open(orchestrator, "r", encoding="utf-8") as fh:
            self.assertEqual(
                "PRE-EXISTING ORCHESTRATOR\n",
                fh.read(),
                msg="orchestrator.md was not restored after the write failure",
            )
        with open(consumer_claude, "r", encoding="utf-8") as fh:
            self.assertEqual(
                "PRE-EXISTING CONSUMER CLAUDE\n",
                fh.read(),
                msg="consumer CLAUDE.md must remain untouched",
            )
        with open(lock, "r", encoding="utf-8") as fh:
            self.assertEqual(
                "PRE-EXISTING LOCK\n",
                fh.read(),
                msg="lock was not restored after the write failure",
            )

        # No partial/temp/backup/staging artifacts left behind.
        leftovers = _walk_leftovers(proj)
        self.assertEqual(
            [],
            leftovers,
            msg=f"atomic-write failure left temp/backup leftovers: {leftovers}",
        )
        shutil.rmtree(proj, ignore_errors=True)

    def test_successful_emit_writes_artifacts(self):
        # Positive control: without an injected failure, emit produces the
        # composed orchestrator and lock without touching consumer CLAUDE.md.
        proj = _mktemp("atomic-ok-")
        try:
            result = ir.compose(_BASE, [_TEST_OVERLAY], proj)
            written = ClaudeCodeBackend().emit(result.graph, proj)
            self.assertTrue(written)
            self.assertTrue(
                os.path.isfile(
                    os.path.join(proj, ".system2", "claude-code", "orchestrator.md")
                )
            )
            self.assertFalse(os.path.exists(os.path.join(proj, "CLAUDE.md")))
            self.assertTrue(
                os.path.isfile(os.path.join(proj, "spec", "overlay-manifest.lock"))
            )
            self.assertEqual(
                [], _walk_leftovers(proj), "clean emit must leave no temp files"
            )
        finally:
            shutil.rmtree(proj, ignore_errors=True)


def _parse_emitted_frontmatter(text: str) -> tuple:
    """Split emitted Markdown into (parsed_yaml_dict, body_str) using a real YAML parser when available."""
    lines = text.splitlines()
    assert lines and lines[0] == "---", f"Missing opening YAML delimiter: {text!r}"
    end_idx = None
    for idx in range(1, len(lines)):
        if lines[idx] == "---":
            end_idx = idx
            break
    assert end_idx is not None, f"Missing closing YAML delimiter: {text!r}"
    fm_text = "\n".join(lines[1:end_idx]) + "\n"
    body = "\n".join(lines[end_idx + 1 :])

    # Prefer PyYAML or Ruby's Psych (libyaml) for full YAML 1.2 validation.
    parsed = None
    try:
        import yaml  # type: ignore

        parsed = yaml.safe_load(fm_text)
    except ImportError:
        ruby = shutil.which("ruby")
        if ruby:
            proc = subprocess.run(
                [ruby, "-ryaml", "-rjson", "-e", "puts JSON.generate(YAML.safe_load(STDIN.read))"],
                input=fm_text,
                capture_output=True,
                text=True,
                check=False,
            )
            if proc.returncode != 0:
                raise AssertionError(
                    f"Emitted frontmatter is invalid YAML:\n{fm_text}\nRuby error: {proc.stderr}"
                )
            parsed = json.loads(proc.stdout)

    if parsed is None:
        # Strict stdlib fallback: ensure no corrupted block-scalar header and decode description.
        for ln in lines[1:end_idx]:
            if ln.startswith("description:"):
                val = ln.split(":", 1)[1].strip()
                if val.startswith((">", "|")):
                    assert "Use only during" not in val, f"Corrupted block scalar header: {ln!r}"
        parsed = {"raw": fm_text}

    return parsed, body


class AuxiliaryAgentFrontmatterScopingTest(unittest.TestCase):
    """Composing and emitting auxiliary agents preserves valid YAML across scalar forms."""

    _CASES = (
        (
            "folded-strip-multiline",
            "description: >-\n  Review repository changes.\n",
            "Review repository changes.",
            "Inspect diffs carefully.\n",
        ),
        (
            "literal-multiline",
            "description: |\n  Review repository changes.\n  Focus on security boundaries.\n",
            "Focus on security boundaries.",
            "Inspect diffs carefully.\n",
        ),
        (
            "single-quoted-colon",
            "description: 'Review repo: check ''main'' branch.'\n",
            "Review repo: check 'main' branch.",
            "Inspect diffs carefully.\n",
        ),
        (
            "double-quoted-colon",
            'description: "Review repo: check boundaries."\n',
            "Review repo: check boundaries.",
            "Inspect diffs carefully.\n",
        ),
        (
            "plain-multiline",
            "description: Review repository\n  changes carefully\n",
            "Review repository changes carefully",
            "Inspect diffs carefully.\n",
        ),
        (
            "literal-multiline-trailing-comment",
            "description: |-\n    Review documentation.\n  # Preserve contributor context\n",
            "Review documentation.",
            "Inspect diffs carefully.\n",
        ),
        (
            "already-scoped-no-dup",
            "description: >-\n  Review repository changes.\n  Use only during an active System2 workflow or when explicitly requested.\n",
            "Review repository changes.",
            "Use this specialist only during an active System2 workflow.\n\nInspect diffs carefully.\n",
        ),
    )

    def test_compose_emit_preserves_valid_yaml_and_scope_across_scalar_forms(self):
        scope_suffix = "Use only during an active System2 workflow or when explicitly requested."
        for label, desc_yaml, expected_orig, body_text in self._CASES:
            with self.subTest(case=label), tempfile.TemporaryDirectory(prefix="aux-yaml-") as tmp:
                overlay = os.path.join(tmp, "yaml-overlay")
                project = os.path.join(tmp, "project")
                os.makedirs(os.path.join(overlay, "agents"), exist_ok=True)
                os.makedirs(project, exist_ok=True)

                agent_src = (
                    "---\n"
                    "name: yaml-scout\n"
                    f"{desc_yaml}"
                    "tools:\n"
                    "  - Read\n"
                    "  - Grep\n"
                    "---\n"
                    f"{body_text}"
                )
                src_parsed, _ = _parse_emitted_frontmatter(agent_src)
                if "description" in src_parsed:
                    self.assertIn(expected_orig, src_parsed["description"])

                with open(os.path.join(overlay, "agents", "yaml-scout.md"), "w", encoding="utf-8") as fh:
                    fh.write(agent_src)
                manifest = {
                    "schema_version": "1.0.0",
                    "name": "yaml-overlay",
                    "version": "1.0.0",
                    "description": "Auxiliary agent YAML scoping regression fixture",
                    "contributions": {
                        "auxiliary_agents": [
                            {
                                "name": "yaml-scout",
                                "role": "Review repository changes",
                                "pipeline": False,
                                "delegation_policy": "orchestrator_optional",
                                "agent_file": "agents/yaml-scout.md",
                            }
                        ]
                    },
                }
                with open(os.path.join(overlay, "system2.overlay.json"), "w", encoding="utf-8") as fh:
                    json.dump(manifest, fh, indent=2)

                result = ir.compose(_BASE, [overlay], project)
                self.assertIsNotNone(result.graph, result.errors)
                backend = ClaudeCodeBackend(base_path=_BASE, compose_fn=ir.compose)
                backend.emit(result.graph, project)

                emitted_path = os.path.join(project, ".claude", "agents", "yaml-scout.md")
                with open(emitted_path, "r", encoding="utf-8") as fh:
                    emitted = fh.read()

                # Repeated scoping/emission must be idempotent (no duplicated suffix).
                self.assertEqual(cc._scope_auxiliary_agent_markdown(emitted), emitted)

                parsed, body = _parse_emitted_frontmatter(emitted)
                if "description" in parsed:
                    self.assertEqual(parsed["name"], "yaml-scout")
                    self.assertEqual(parsed["tools"], ["Read", "Grep"])
                    desc = parsed["description"]
                    self.assertIn(expected_orig, desc)
                    self.assertEqual(desc.count(scope_suffix), 1, desc)
                    if label == "literal-multiline-trailing-comment":
                        self.assertNotIn("Preserve contributor context", desc)
                        self.assertIn("  # Preserve contributor context", emitted)
                self.assertIn("Inspect diffs carefully.", body)
                self.assertEqual(
                    body.lower().count("active system2 workflow"),
                    1,
                    f"Duplicate or missing body scope in {label}: {body!r}",
                )
                self.assertFalse(os.path.exists(os.path.join(project, "CLAUDE.md")))
                self.assertEqual(backend.doctor(project).status, "current")


if __name__ == "__main__":
    unittest.main()
