"""Behavioral tests for shared quality policy, structural rules, failures, freshness, baselines, fix mode, coverage, and mutation."""
from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from evals import oracle
from system2_compiler.quality import (
    CheckDefinition,
    ToolIdentity,
    build_baseline_snapshot,
    execute_quality_policy,
    exit_code_for_report,
    format_human_summary,
    load_quality_policy,
    verify_report_freshness,
)
from system2_compiler.quality.adapters import (
    ADAPTER_REGISTRY,
    AdapterDiscoveryResult,
    LanguageAdapter,
    WorkspaceUnit,
    register_adapter,
)
from system2_compiler.quality.mutation import (
    parse_mutmut_output,
    parse_stryker_report,
)
from system2_compiler.quality.structural import (
    RULE_CATALOG,
    packaged_ast_grep_config,
    parse_ast_grep_json,
)

_FIXTURES_ROOT = Path(__file__).resolve().parent / "fixtures" / "quality_consumers"
_PY_FIXTURE = _FIXTURES_ROOT / "python_app"
_REPO_ROOT = Path(oracle.PLUGIN_REPO_ROOT)


def _write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


class StructuralRulesTest(unittest.TestCase):
    """Section 11.2: Packaged ast-grep cross-language rule pack and thin JSON parser."""

    def test_packaged_ast_grep_rule_pack_covers_python_and_typescript_advisory_rules(self) -> None:
        cfg_path = Path(packaged_ast_grep_config())
        self.assertTrue(cfg_path.is_file(), f"Missing sgconfig.yml at {cfg_path}")
        rules_dir = cfg_path.parent / "rules"
        expected_rules = {
            "empty-error-handler-py.yml",
            "empty-error-handler-ts.yml",
            "vacuous-literal-assertion-py.yml",
            "vacuous-literal-assertion-ts.yml",
            "thin-forwarding-helper-py.yml",
            "thin-forwarding-helper-ts.yml",
        }
        actual_rules = {p.name for p in rules_dir.glob("*.yml")}
        self.assertEqual(actual_rules, expected_rules)
        for rule_file in sorted(rules_dir.glob("*.yml")):
            text = rule_file.read_text(encoding="utf-8")
            self.assertIn("id:", text)
            self.assertIn("language:", text)
            self.assertIn("message:", text)
            self.assertIn("rule:", text)
            # Honest advisory wording: never claim semantic proof that code is unnecessary
            self.assertNotIn("unnecessary", text.lower())
        self.assertEqual(set(RULE_CATALOG.keys()), {"S2Q001", "S2Q002", "S2Q003"})

    def test_ast_grep_json_parser_normalizes_findings_and_rejects_malformed_json(self) -> None:
        sample = json.dumps([
            {
                "ruleId": "S2Q001-ts-empty-error-handler",
                "severity": "warning",
                "message": "Explicitly empty catch handler detected; review whether the error should be logged, rethrown, or explicitly documented.",
                "file": "src/pricing.ts",
                "text": "catch (err) {}",
                "range": {"start": {"line": 14, "column": 2}, "end": {"line": 14, "column": 16}},
            },
            {
                "ruleId": "S2Q003-py-thin-forwarding-helper",
                "severity": "info",
                "message": "Function forwards its arguments directly to another callable without added logic; review whether it serves a domain boundary, protocol contract, or test seam before removing.",
                "file": "src/billing/calculator.py",
                "text": "def wrap(a):\n    return real(a)",
                "range": {"start": {"line": 3, "column": 0}, "end": {"line": 4, "column": 18}},
            },
        ])
        findings = parse_ast_grep_json(sample, check_id="structural:ast-grep", enforcement="advisory")
        self.assertEqual(len(findings), 2)
        self.assertEqual(findings[0].rule_id, "S2Q001-ts-empty-error-handler")
        self.assertEqual(findings[0].line, 15)
        self.assertEqual(findings[0].column, 3)
        self.assertEqual(findings[0].enforcement, "advisory")
        self.assertEqual(findings[0].severity, "advisory")
        self.assertEqual(findings[1].rule_id, "S2Q003-py-thin-forwarding-helper")
        self.assertEqual(findings[1].line, 4)

        self.assertEqual(parse_ast_grep_json("[]", check_id="structural:ast-grep"), [])
        with self.assertRaises(ValueError):
            parse_ast_grep_json("{bad json", check_id="structural:ast-grep")

    def test_ast_grep_check_reports_advisory_findings_without_failing_required_acceptance(self) -> None:
        with tempfile.TemporaryDirectory(prefix="s2-sg-") as tmp:
            root = Path(tmp)
            _write(
                root / "fake_sg.py",
                """import json, sys
print(json.dumps([{
    "ruleId": "S2Q003-ts-thin-forwarding-helper",
    "severity": "info",
    "message": "Function forwards its arguments directly to another callable without added logic; review whether it serves a domain boundary.",
    "file": "src/wrap.ts",
    "text": "function wrap(x: number) { return calc(x); }",
    "range": {"start": {"line": 0, "column": 0}, "end": {"line": 0, "column": 44}}
}]))
sys.exit(1)
""",
            )
            _write(
                root / ".system2" / "quality.json",
                json.dumps({
                    "schema_version": "system2-quality-policy/1.0.0",
                    "discover": False,
                    "checks": [
                        {
                            "id": "structural:ast-grep",
                            "purpose": "structural",
                            "language": "shared",
                            "command": [sys.executable, "fake_sg.py"],
                            "enforcement": "advisory",
                            "tier": "fast",
                            "profile": "structural",
                            "parser": "ast-grep",
                        }
                    ],
                }),
            )
            policy = load_quality_policy(str(root))
            report = execute_quality_policy(policy, mode="check", tier="fast")
            self.assertEqual(report["results"][0]["status"], "failed")
            self.assertEqual(report["overall_status"], "passed")
            self.assertEqual(report["acceptance_status"], "passed_with_advisories")
            self.assertEqual(report["summary_counts"]["advisory_findings"], 1)
            self.assertEqual(exit_code_for_report(report), 0)


class ExecutionFailuresTest(unittest.TestCase):
    """Section 11.3: Missing tool, timeout, malformed JSON, signal interruption, skipped required check."""

    def _run_custom_policy(self, checks, *, skip_checks=None, files=None, check_ids=None):
        with tempfile.TemporaryDirectory(prefix="s2-fail-") as tmp:
            root = Path(tmp)
            for rel, content in (files or {}).items():
                _write(root / rel, content)
            _write(
                root / ".system2" / "quality.json",
                json.dumps({
                    "schema_version": "system2-quality-policy/1.0.0",
                    "discover": False,
                    "checks": checks,
                }),
            )
            policy = load_quality_policy(str(root))
            return execute_quality_policy(
                policy,
                mode="check",
                tier="fast",
                skip_checks=skip_checks,
                check_ids=check_ids,
            )

    @staticmethod
    def _required_test_check(command, *, check_id="python:unittest", parser=None):
        check = {
            "id": check_id,
            "purpose": "test",
            "language": "python",
            "command": command,
            "enforcement": "required",
            "tier": "fast",
        }
        if parser:
            check["parser"] = parser
        return check

    def test_missing_executable_is_unavailable_and_never_passes(self) -> None:
        report = self._run_custom_policy([
            {
                "id": "custom:missing-tool",
                "purpose": "lint",
                "language": "python",
                "command": ["nonexistent-system2-tool-xyz-99999", "--check"],
                "enforcement": "required",
                "tier": "fast",
            }
        ])
        self.assertEqual(report["results"][0]["status"], "unavailable")
        self.assertEqual(report["overall_status"], "incomplete")
        self.assertEqual(exit_code_for_report(report), 2)

    def test_timeout_is_errored_and_never_passes(self) -> None:
        report = self._run_custom_policy([
            {
                "id": "custom:timeout",
                "purpose": "test",
                "language": "python",
                "command": [sys.executable, "-c", "import time; time.sleep(5)"],
                "enforcement": "required",
                "tier": "fast",
                "timeout_seconds": 1,
            }
        ])
        self.assertEqual(report["results"][0]["status"], "errored")
        self.assertIn("timed out", report["results"][0]["reason"].lower())
        self.assertEqual(report["overall_status"], "errored")
        self.assertEqual(exit_code_for_report(report), 2)

    def test_malformed_report_is_errored_and_never_passes(self) -> None:
        report = self._run_custom_policy([
            {
                "id": "custom:bad-json",
                "purpose": "lint",
                "language": "python",
                "command": [sys.executable, "-c", "print('{not valid json')"],
                "enforcement": "required",
                "tier": "fast",
                "parser": "ruff",
            }
        ])
        self.assertEqual(report["results"][0]["status"], "errored")
        self.assertIn("Parser failure", report["results"][0]["reason"])
        self.assertEqual(report["overall_status"], "errored")
        self.assertEqual(exit_code_for_report(report), 2)

    def test_interrupted_process_is_errored_and_never_passes(self) -> None:
        report = self._run_custom_policy([
            {
                "id": "custom:sigterm",
                "purpose": "test",
                "language": "python",
                "command": [sys.executable, "-c", "import os, signal; os.kill(os.getpid(), signal.SIGTERM)"],
                "enforcement": "required",
                "tier": "fast",
            }
        ])
        self.assertEqual(report["results"][0]["status"], "errored")
        self.assertIn("interrupted by signal", report["results"][0]["reason"].lower())
        self.assertEqual(report["overall_status"], "errored")
        self.assertEqual(exit_code_for_report(report), 2)

    def test_skipped_required_check_is_not_run_and_never_passes(self) -> None:
        report = self._run_custom_policy(
            [
                {
                    "id": "custom:req-check",
                    "purpose": "lint",
                    "language": "python",
                    "command": [sys.executable, "-c", "print('ok')"],
                    "enforcement": "required",
                    "tier": "fast",
                }
            ],
            skip_checks=["custom:req-check"],
        )
        self.assertEqual(report["results"][0]["status"], "not_run")
        self.assertEqual(report["results"][0]["reason"], "explicitly_skipped")
        self.assertEqual(report["overall_status"], "incomplete")
        self.assertEqual(exit_code_for_report(report), 2)

    def test_required_pytest_zero_tests_is_incomplete_but_filtered_required_is_not(self) -> None:
        checks = [
            self._required_test_check(
                [sys.executable, "-c", "import sys; sys.exit(5)"],
                check_id="python:pytest",
                parser="pytest",
            ),
            self._required_test_check(
                [sys.executable, "-c", "print('ok')"],
                check_id="custom:pass",
            ),
        ]
        zero_report = self._run_custom_policy(checks, check_ids=["python:pytest"])
        zero_by_id = {r["check_id"]: r for r in zero_report["results"]}
        self.assertEqual(zero_by_id["python:pytest"]["status"], "not_applicable")
        self.assertEqual(zero_by_id["custom:pass"]["status"], "not_run")
        self.assertEqual(zero_report["overall_status"], "incomplete")
        self.assertEqual(zero_report["acceptance_status"], "incomplete")
        self.assertEqual(exit_code_for_report(zero_report), 2)

        filtered_report = self._run_custom_policy(checks, check_ids=["custom:pass"])
        filtered_by_id = {r["check_id"]: r for r in filtered_report["results"]}
        self.assertEqual(filtered_by_id["python:pytest"]["status"], "not_run")
        self.assertEqual(filtered_report["overall_status"], "passed")
        self.assertEqual(exit_code_for_report(filtered_report), 0)

    def test_unittest_zero_runs_discovery_failure_and_unparseable_success(self) -> None:
        empty_suite = (
            "import sys, unittest; "
            "unittest.TextTestRunner().run(unittest.TestSuite()); "
            "sys.exit(EXIT_CODE)"
        )
        for exit_code in (0, 5):
            with self.subTest(zero_exit=exit_code):
                report = self._run_custom_policy([
                    self._required_test_check(
                        [sys.executable, "-c", empty_suite.replace("EXIT_CODE", str(exit_code))],
                        parser="unittest",
                    )
                ])
                self.assertEqual(report["results"][0]["status"], "not_applicable")
                self.assertEqual(report["results"][0]["reason"], "unittest ran 0 tests")
                self.assertEqual(report["overall_status"], "incomplete")
                self.assertEqual(exit_code_for_report(report), 2)

        misleading_stdout = self._run_custom_policy([
            self._required_test_check(
                [
                    sys.executable,
                    "-c",
                    "import sys; print('Ran 0 tests in 0.001s'); "
                    "sys.stderr.write('Ran 1 test in 0.000s\\n\\nOK\\n')",
                ],
                parser="unittest",
            )
        ])
        self.assertEqual(misleading_stdout["results"][0]["status"], "passed")
        self.assertEqual(misleading_stdout["overall_status"], "passed")
        self.assertEqual(exit_code_for_report(misleading_stdout), 0)

        error_cases = (
            (
                "discovery",
                [sys.executable, "-m", "unittest", "discover", "-s", "missing", "-v"],
                None,
            ),
            (
                "import",
                [sys.executable, "-m", "unittest", "discover", "-v"],
                {
                    "tests/__init__.py": "",
                    "tests/test_bad_import.py": "import missing_system2_test_module\n",
                },
            ),
            (
                "unparseable_success",
                [sys.executable, "-c", "print('unittest completed')"],
                None,
            ),
        )
        for label, command, files in error_cases:
            with self.subTest(error_case=label):
                report = self._run_custom_policy(
                    [self._required_test_check(command, parser="unittest")],
                    files=files,
                )
                self.assertEqual(report["results"][0]["status"], "errored")
                self.assertEqual(report["overall_status"], "errored")
                self.assertEqual(exit_code_for_report(report), 2)

    def test_unittest_executed_failures_and_errors_are_failed(self) -> None:
        for label, body in (
            ("failure", "self.fail('boom')"),
            ("error", "raise RuntimeError('boom')"),
        ):
            with self.subTest(outcome=label):
                script = (
                    "import unittest\n"
                    "class Case(unittest.TestCase):\n"
                    "    def test_case(self):\n"
                    f"        {body}\n"
                    "unittest.main()\n"
                )
                report = self._run_custom_policy([
                    self._required_test_check(
                        [sys.executable, "-c", script],
                        parser="unittest",
                    )
                ])
                self.assertEqual(report["results"][0]["status"], "failed")
                self.assertEqual(report["overall_status"], "failed")
                self.assertEqual(exit_code_for_report(report), 1)


class FreshnessBaselineAndFixTest(unittest.TestCase):
    """Sections 11.4, 11.5, 11.6: Evidence freshness, identity-aware baselines, check-only vs fix, profile disable."""

    def test_evidence_freshness_invalidated_by_uncommitted_edit_and_policy_change(self) -> None:
        with tempfile.TemporaryDirectory(prefix="s2-fresh-") as tmp:
            root = Path(tmp)
            _write(root / "app.py", "def add(a: int, b: int) -> int:\n    return a + b\n")
            _write(
                root / ".system2" / "quality.json",
                json.dumps({
                    "schema_version": "system2-quality-policy/1.0.0",
                    "discover": False,
                    "checks": [
                        {
                            "id": "py:ok",
                            "purpose": "test",
                            "language": "python",
                            "command": [sys.executable, "-B", "-c", "import app; assert app.add(1, 2) == 3"],
                            "enforcement": "required",
                            "tier": "fast",
                        }
                    ],
                }),
            )
            subprocess.run(["git", "init", "-q"], cwd=root, check=True)
            subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=root, check=True)
            subprocess.run(["git", "config", "user.name", "Test"], cwd=root, check=True)
            subprocess.run(["git", "add", "."], cwd=root, check=True)
            subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=root, check=True)

            policy = load_quality_policy(str(root))
            report = execute_quality_policy(policy, mode="check", tier="fast")
            self.assertEqual(report["overall_status"], "passed")
            self.assertTrue(report["code_state"]["git_repo"])
            self.assertFalse(report["code_state"]["git_dirty"])

            # Immediately fresh
            v1 = verify_report_freshness(report, str(root), policy.policy_sha256, [".system2/quality.json"])
            self.assertTrue(v1["fresh"], v1)

            # Uncommitted edit to app.py (same git HEAD!) invalidates freshness
            _write(root / "app.py", "def add(a: int, b: int) -> int:\n    return a - b\n")
            v2 = verify_report_freshness(report, str(root), policy.policy_sha256, [".system2/quality.json"])
            self.assertFalse(v2["fresh"])
            self.assertIn("tracked_working_tree_changed", v2["reasons"])
            self.assertIn("watched_files_changed", v2["reasons"])

            # Restore app.py -> fresh again
            _write(root / "app.py", "def add(a: int, b: int) -> int:\n    return a + b\n")
            self.assertTrue(
                verify_report_freshness(report, str(root), policy.policy_sha256, [".system2/quality.json"])["fresh"]
            )

            # Adding an untracked source file invalidates freshness
            _write(root / "extra.py", "x = 1\n")
            v3 = verify_report_freshness(report, str(root), policy.policy_sha256, [".system2/quality.json"])
            self.assertFalse(v3["fresh"])
            self.assertIn("untracked_files_changed", v3["reasons"])
            (root / "extra.py").unlink()

            # Policy edit invalidates freshness
            _write(
                root / ".system2" / "quality.json",
                json.dumps({
                    "schema_version": "system2-quality-policy/1.0.0",
                    "discover": False,
                    "allow_preexisting_baseline": True,
                    "checks": [
                        {
                            "id": "py:ok",
                            "purpose": "test",
                            "language": "python",
                            "command": [sys.executable, "-B", "-c", "import app; assert app.add(1, 2) == 3"],
                            "enforcement": "required",
                            "tier": "fast",
                        }
                    ],
                }),
            )
            new_policy = load_quality_policy(str(root))
            v4 = verify_report_freshness(report, str(root), new_policy.policy_sha256, [".system2/quality.json"])
            self.assertFalse(v4["fresh"])
            self.assertIn("policy_changed", v4["reasons"])

    def test_baseline_preserves_failed_status_and_detects_same_count_swap(self) -> None:
        with tempfile.TemporaryDirectory(prefix="s2-base-") as tmp:
            root = Path(tmp)
            # Emit ruff-format JSON diagnostics from a tiny deterministic script.
            _write(
                root / "emit.py",
                """import json, sys
items = json.loads(open("diagnostics.json").read())
print(json.dumps(items))
sys.exit(1 if items else 0)
""",
            )
            initial_diags = [
                {"code": "F401", "filename": "a.py", "location": {"row": 1, "column": 1}, "message": "unused import os"},
                {"code": "F841", "filename": "b.py", "location": {"row": 5, "column": 1}, "message": "unused var x"},
            ]
            _write(root / "diagnostics.json", json.dumps(initial_diags))
            _write(
                root / ".system2" / "quality.json",
                json.dumps({
                    "schema_version": "system2-quality-policy/1.0.0",
                    "discover": False,
                    "allow_preexisting_baseline": True,
                    "baseline_path": ".system2/baseline.json",
                    "checks": [
                        {
                            "id": "py:lint",
                            "purpose": "lint",
                            "language": "python",
                            "command": [sys.executable, "emit.py"],
                            "enforcement": "required",
                            "tier": "fast",
                            "parser": "ruff",
                        }
                    ],
                }),
            )

            # Capture baseline with 2 pre-existing findings
            policy = load_quality_policy(str(root))
            first_report = execute_quality_policy(policy, mode="check", tier="fast")
            baseline = build_baseline_snapshot(first_report)
            _write(root / ".system2" / "baseline.json", json.dumps(baseline, indent=2))

            # Re-run unchanged: raw check status REMAINS "failed", acceptance permits baseline debt
            same_report = execute_quality_policy(policy, mode="check", tier="fast")
            self.assertEqual(same_report["results"][0]["status"], "failed")
            self.assertEqual(same_report["results"][0]["baseline_classification"], "pre_existing_only")
            self.assertEqual(same_report["overall_status"], "failed")
            self.assertEqual(same_report["acceptance_status"], "accepted_with_baseline_debt")
            self.assertEqual(same_report["baseline_summary"]["pre_existing_count"], 2)
            self.assertEqual(same_report["baseline_summary"]["introduced_count"], 0)
            self.assertEqual(exit_code_for_report(same_report), 0)

            # Fix finding A and introduce NEW finding C -> total count is STILL 2, MUST fail as regression!
            swapped_diags = [
                {"code": "F841", "filename": "b.py", "location": {"row": 5, "column": 1}, "message": "unused var x"},
                {"code": "E722", "filename": "c.py", "location": {"row": 9, "column": 1}, "message": "bare except"},
            ]
            _write(root / "diagnostics.json", json.dumps(swapped_diags))
            swap_report = execute_quality_policy(policy, mode="check", tier="fast")
            self.assertEqual(swap_report["results"][0]["status"], "failed")
            self.assertEqual(swap_report["results"][0]["baseline_classification"], "introduced_regression")
            self.assertEqual(swap_report["baseline_summary"]["pre_existing_count"], 1)
            self.assertEqual(swap_report["baseline_summary"]["resolved_count"], 1)
            self.assertEqual(swap_report["baseline_summary"]["introduced_count"], 1)
            self.assertEqual(swap_report["acceptance_status"], "failed")
            self.assertEqual(exit_code_for_report(swap_report), 1)

    def test_waivers_remain_explicit_and_visible(self) -> None:
        with tempfile.TemporaryDirectory(prefix="s2-waiver-") as tmp:
            root = Path(tmp)
            _write(
                root / "emit.py",
                """import json, sys
print(json.dumps([{"code": "E501", "filename": "legacy.py", "location": {"row": 2, "column": 1}, "message": "line too long"}]))
sys.exit(1)
""",
            )
            _write(
                root / ".system2" / "quality.json",
                json.dumps({
                    "schema_version": "system2-quality-policy/1.0.0",
                    "discover": False,
                    "checks": [
                        {
                            "id": "py:lint",
                            "purpose": "lint",
                            "language": "python",
                            "command": [sys.executable, "emit.py"],
                            "enforcement": "required",
                            "tier": "fast",
                            "parser": "ruff",
                        }
                    ],
                    "waivers": [
                        {
                            "id": "W-001",
                            "check_id": "py:lint",
                            "rule_id": "E501",
                            "file": "legacy.py",
                            "reason": "Generated SQL string literal",
                            "owner": "platform",
                        }
                    ],
                }),
            )
            policy = load_quality_policy(str(root))
            report = execute_quality_policy(policy, mode="check", tier="fast")
            # Raw status remains failed; waiver is explicit and visible!
            self.assertEqual(report["results"][0]["status"], "failed")
            self.assertEqual(report["overall_status"], "failed")
            self.assertEqual(report["acceptance_status"], "accepted_with_waivers")
            self.assertEqual(len(report["waivers_applied"]), 1)
            self.assertEqual(report["waivers_applied"][0]["waiver_id"], "W-001")
            self.assertTrue(report["results"][0]["findings"][0]["waived"])

    def test_check_only_does_not_mutate_and_fix_mode_captures_changes_and_rechecks(self) -> None:
        with tempfile.TemporaryDirectory(prefix="s2-fix-") as tmp:
            root = Path(tmp)
            target = root / "target.txt"
            _write(target, "unformatted   \n")
            _write(
                root / "fmt_tool.py",
                """import sys
mode = sys.argv[1]
text = open("target.txt").read()
clean = text.strip() + "\\n"
if mode == "check":
    sys.exit(0 if text == clean else 1)
elif mode == "fix":
    open("target.txt", "w").write(clean)
    sys.exit(0)
""",
            )
            _write(
                root / ".system2" / "quality.json",
                json.dumps({
                    "schema_version": "system2-quality-policy/1.0.0",
                    "discover": False,
                    "checks": [
                        {
                            "id": "fmt:custom",
                            "purpose": "format",
                            "language": "shared",
                            "command": [sys.executable, "fmt_tool.py", "check"],
                            "fix_command": [sys.executable, "fmt_tool.py", "fix"],
                            "enforcement": "required",
                            "tier": "fast",
                            "write_conflict_group": "shared:.",
                        }
                    ],
                }),
            )
            policy = load_quality_policy(str(root))

            # Check-only MUST NOT rewrite target.txt
            check_report = execute_quality_policy(policy, mode="check", tier="fast")
            self.assertEqual(check_report["overall_status"], "failed")
            self.assertEqual(target.read_text(encoding="utf-8"), "unformatted   \n")

            # Explicit fix mode rewrites, captures modified files, and rechecks green
            fix_report = execute_quality_policy(policy, mode="fix", tier="fast")
            self.assertEqual(fix_report["overall_status"], "passed")
            self.assertEqual(target.read_text(encoding="utf-8"), "unformatted\n")
            self.assertIn("target.txt", fix_report["fix_changes"]["files_modified"])
            self.assertTrue(fix_report["results"][0]["fix_applied"])
            summary = format_human_summary(fix_report)
            self.assertIn("1 file(s) modified", summary)

    def test_disable_optional_profile_preserves_unrelated_checks(self) -> None:
        with tempfile.TemporaryDirectory(prefix="s2-prof-") as tmp:
            root = Path(tmp)
            _write(root / "app.py", "def f(x: int) -> int:\n    return x\n")
            _write(root / "bad.py", "def g() -> None:\n    try:\n        pass\n    except Exception:\n        pass\n")
            _write(
                root / ".system2" / "quality.json",
                json.dumps({
                    "schema_version": "system2-quality-policy/1.0.0",
                    "discover": True,
                    "checks": [
                        {
                            "id": "custom:unit",
                            "purpose": "test",
                            "language": "python",
                            "command": [sys.executable, "-c", "print('ok')"],
                            "enforcement": "required",
                            "tier": "fast",
                        }
                    ],
                }),
            )
            policy = load_quality_policy(str(root), disable_profiles=["structural"])
            report = execute_quality_policy(policy, mode="check", tier="fast")
            by_id = {r["check_id"]: r for r in report["results"]}
            self.assertEqual(by_id["structural:ast-grep"]["status"], "not_run")
            self.assertEqual(by_id["structural:ast-grep"]["reason"], "disabled_profile:structural")
            self.assertEqual(by_id["custom:unit"]["status"], "passed")


class MutationAndAdapterExtensibilityTest(unittest.TestCase):
    """Section 6 & 12: StrykerJS & mutmut parsers, configured mutation execution, custom adapter, project-aware TS hook."""

    def test_configured_stryker_check_parses_report_and_flags_malformed_report(self) -> None:
        with tempfile.TemporaryDirectory(prefix="s2-stryker-") as tmp:
            root = Path(tmp)
            stryker_report = {
                "files": {
                    "src/pricing.ts": {
                        "mutants": [
                            {"id": "1", "mutatorName": "ArithmeticOperator", "status": "Killed", "replacement": "-"},
                            {
                                "id": "2",
                                "mutatorName": "EqualityOperator",
                                "status": "Survived",
                                "replacement": ">",
                                "location": {"start": {"line": 12}},
                            },
                            {"id": "3", "mutatorName": "BooleanLiteral", "status": "Timeout", "replacement": "false"},
                            {"id": "4", "mutatorName": "BlockStatement", "status": "Ignored", "replacement": "{}"},
                        ]
                    }
                },
                "testFiles": {"tests/pricing.test.ts": {}},
            }
            _write(root / "reports" / "mutation" / "mutation.json", json.dumps(stryker_report))
            _write(
                root / ".system2" / "quality.json",
                json.dumps({
                    "schema_version": "system2-quality-policy/1.0.0",
                    "discover": False,
                    "checks": [
                        {
                            "id": "typescript:stryker",
                            "purpose": "mutation",
                            "language": "typescript",
                            "command": [sys.executable, "-c", "print('stryker ok')"],
                            "enforcement": "advisory",
                            "tier": "deep",
                            "profile": "mutation",
                            "parser": "stryker",
                            "report_path": "reports/mutation/mutation.json",
                        }
                    ],
                }),
            )
            policy = load_quality_policy(str(root))
            report = execute_quality_policy(policy, mode="check", tier="deep", profiles=["mutation"])
            res = report["results"][0]
            self.assertEqual(res["status"], "failed")
            self.assertEqual(res["mutation"]["killed"], 1)
            self.assertEqual(res["mutation"]["surviving"], 1)
            self.assertEqual(res["mutation"]["timeouts"], 1)
            self.assertEqual(res["mutation"]["equivalent_or_excluded"], 1)
            self.assertEqual(res["mutation"]["denominator"], 3)
            self.assertEqual(report["acceptance_status"], "passed_with_advisories")

            # Malformed Stryker report must surface as errored (never passed)
            _write(root / "reports" / "mutation" / "mutation.json", "{corrupt")
            bad = execute_quality_policy(policy, mode="check", tier="deep", profiles=["mutation"])
            self.assertEqual(bad["results"][0]["status"], "errored")
            self.assertEqual(bad["overall_status"], "errored")

    def test_stryker_and_mutmut_report_normalization(self) -> None:
        stryker_payload = {
            "files": {
                "src/pricing.ts": {
                    "mutants": [
                        {"id": "1", "mutatorName": "ArithmeticOperator", "status": "Killed", "replacement": "-"},
                        {
                            "id": "2",
                            "mutatorName": "EqualityOperator",
                            "status": "Survived",
                            "replacement": ">",
                            "location": {"start": {"line": 12}},
                        },
                        {"id": "3", "mutatorName": "BooleanLiteral", "status": "Timeout", "replacement": "false"},
                        {"id": "4", "mutatorName": "BlockStatement", "status": "Ignored", "replacement": "{}"},
                    ]
                }
            },
            "testFiles": {"tests/pricing.test.ts": {}},
        }
        s_mut = parse_stryker_report(stryker_payload)
        self.assertEqual(s_mut.killed, 1)
        self.assertEqual(s_mut.surviving, 1)
        self.assertEqual(s_mut.timeouts, 1)
        self.assertEqual(s_mut.equivalent_or_excluded, 1)
        self.assertEqual(s_mut.denominator, 3)
        self.assertAlmostEqual(s_mut.score or 0.0, 66.67, places=2)
        self.assertEqual(s_mut.survivors[0]["file"], "src/pricing.ts")

        m_mut = parse_mutmut_output("killed: 8, survived: 2, timeout: 1, skipped: 1, suspicious: 0")
        self.assertEqual(m_mut.killed, 8)
        self.assertEqual(m_mut.surviving, 2)
        self.assertEqual(m_mut.timeouts, 1)
        self.assertEqual(m_mut.equivalent_or_excluded, 1)
        self.assertEqual(m_mut.denominator, 10)
        self.assertEqual(m_mut.score, 80.0)

    def test_stryker_no_coverage_counts_as_undetected_against_score(self) -> None:
        mutants = [
            {"id": str(i), "mutatorName": "ArithmeticOperator", "status": "Killed", "replacement": "-"}
            for i in range(1, 9)
        ] + [
            {"id": "9", "mutatorName": "ConditionalExpression", "status": "NoCoverage", "replacement": "false"},
            {"id": "10", "mutatorName": "ConditionalExpression", "status": "NoCoverage", "replacement": "true"},
        ]
        summary = parse_stryker_report({"files": {"src/pricing.ts": {"mutants": mutants}}})
        self.assertEqual(summary.killed, 8)
        self.assertEqual(summary.no_coverage, 2)
        self.assertEqual(summary.surviving, 0)
        self.assertEqual(summary.equivalent_or_excluded, 0)
        self.assertEqual(summary.denominator, 10)
        self.assertEqual(summary.score, 80.0)

        # Zero-denominator behavior preserved when all mutants are Ignored/Pending/CompileError
        zero_summary = parse_stryker_report({
            "files": {
                "src/pricing.ts": {
                    "mutants": [
                        {"id": "1", "mutatorName": "BlockStatement", "status": "Ignored"},
                        {"id": "2", "mutatorName": "BlockStatement", "status": "Pending"},
                        {"id": "3", "mutatorName": "BlockStatement", "status": "CompileError"},
                    ]
                }
            }
        })
        self.assertEqual(zero_summary.denominator, 0)
        self.assertIsNone(zero_summary.score)
        self.assertEqual(zero_summary.equivalent_or_excluded, 2)
        self.assertEqual(zero_summary.errors, 1)

    def test_python_adapter_ignores_package_marker_as_suite_but_preserves_test_evidence(self) -> None:
        with tempfile.TemporaryDirectory(prefix="s2-python-suite-evidence-") as tmp:
            root = Path(tmp)
            initializer = root / "tests" / "__init__.py"

            for label, content in (
                ("empty", ""),
                ("package_only", '"""Test package."""\n__all__ = []\n'),
            ):
                with self.subTest(initializer=label):
                    _write(initializer, content)
                    marker_only = load_quality_policy(str(root))
                    python_workspace = next(
                        workspace for workspace in marker_only.workspaces
                        if workspace["language"] == "python"
                    )
                    self.assertEqual(python_workspace["metadata"]["source_file_count"], 1)
                    self.assertEqual(python_workspace["metadata"]["test_file_count"], 0)
                    self.assertFalse(any(
                        check.language == "python" and check.purpose == "test"
                        for check in marker_only.checks
                    ))
                    self.assertTrue(any(
                        item["capability"] == "python:test" and item["status"] == "not_applicable"
                        for item in marker_only.skipped_capabilities
                    ))

            for label, content in (
                (
                    "test_case",
                    "import unittest\n\nclass PackageCase(unittest.TestCase):\n"
                    "    def test_package(self):\n        pass\n",
                ),
                (
                    "load_tests",
                    "def load_tests(loader, tests, pattern):\n    return tests\n",
                ),
            ):
                with self.subTest(initializer=label):
                    _write(initializer, content)
                    test_bearing = load_quality_policy(str(root))
                    python_workspace = next(
                        workspace for workspace in test_bearing.workspaces
                        if workspace["language"] == "python"
                    )
                    self.assertEqual(python_workspace["metadata"]["test_file_count"], 1)
                    unittest_check = next(
                        check for check in test_bearing.checks if check.id == "python:unittest"
                    )
                    self.assertEqual(unittest_check.parser, "unittest")

            newer_syntax = "match 1:\n    case 1:\n        pass\n\n"
            for label, content in (
                (
                    "fallback_test_case",
                    newer_syntax + "import unittest as ut\n\nclass PackageCase[T](ut.TestCase):\n    pass\n",
                ),
                (
                    "fallback_load_tests",
                    newer_syntax + "def load_tests(loader, tests, pattern):\n    return tests\n",
                ),
            ):
                with self.subTest(initializer=label), mock.patch(
                    "system2_compiler.quality.adapters.python.ast.parse",
                    side_effect=SyntaxError,
                ):
                    _write(initializer, content)
                    fallback = load_quality_policy(str(root))
                    unittest_check = next(
                        check for check in fallback.checks if check.id == "python:unittest"
                    )
                    self.assertEqual(unittest_check.parser, "unittest")

            _write(initializer, '"""Test package."""\n')
            _write(root / "tests" / "helpers.py", "import unittest\n")
            nonstandard_test = load_quality_policy(str(root))
            unittest_check = next(check for check in nonstandard_test.checks if check.id == "python:unittest")
            self.assertEqual(unittest_check.parser, "unittest")

        with tempfile.TemporaryDirectory(prefix="s2-python-pytest-config-") as tmp:
            root = Path(tmp)
            _write(root / "tests" / "__init__.py", "")
            _write(root / "pytest.ini", "[pytest]\n")
            configured = load_quality_policy(str(root))
            pytest_check = next(check for check in configured.checks if check.id == "python:pytest")
            self.assertEqual(pytest_check.parser, "pytest")
            self.assertIn("pytest.ini", pytest_check.config_files)

    def test_python_adapter_preserves_black_formatter_when_ruff_lint_configured(self) -> None:
        with tempfile.TemporaryDirectory(prefix="s2-black-ruff-") as tmp:
            root = Path(tmp)
            _write(root / "app.py", "def f(x: int) -> int:\n    return x\n")
            _write(
                root / "pyproject.toml",
                '[project]\nname = "demo"\n\n[tool.black]\nline-length = 88\n\n[tool.ruff.lint]\nselect = ["E", "F"]\n',
            )
            policy = load_quality_policy(str(root))
            by_id = {c.id: c for c in policy.checks}
            fmt = by_id["python:format"]
            lint = by_id["python:ruff-check"]

            self.assertEqual(fmt.tool.name, "black")
            self.assertEqual(os.path.basename(fmt.command[0]), "black")
            self.assertEqual(fmt.command[1:], ["--check", "."])
            self.assertIsNotNone(fmt.fix_command)
            self.assertEqual(os.path.basename(fmt.fix_command[0]), "black")
            self.assertEqual(fmt.fix_command[1:], ["."])

            self.assertEqual(lint.tool.name, "ruff")
            self.assertEqual(os.path.basename(lint.command[0]), "ruff")
            self.assertEqual(lint.command[1:], ["check", "--output-format", "json", "."])
            self.assertIsNotNone(lint.fix_command)
            self.assertEqual(lint.fix_command[1:], ["check", "--fix", "."])

            # Explicit quality-policy override of python:format still wins
            _write(
                root / ".system2" / "quality.json",
                json.dumps({
                    "schema_version": "system2-quality-policy/1.0.0",
                    "discover": True,
                    "checks": [
                        {
                            "id": "python:format",
                            "purpose": "format",
                            "language": "python",
                            "command": ["ruff", "format", "--check", "."],
                            "fix_command": ["ruff", "format", "."],
                            "tool": {"name": "ruff"},
                            "enforcement": "required",
                            "tier": "fast",
                        }
                    ],
                }),
            )
            overridden = {c.id: c for c in load_quality_policy(str(root)).checks}
            self.assertEqual(overridden["python:format"].tool.name, "ruff")
            self.assertEqual(overridden["python:format"].command, ["ruff", "format", "--check", "."])

        # Ruff-only repo without [tool.black] preserves Ruff formatting
        with tempfile.TemporaryDirectory(prefix="s2-ruff-only-") as tmp:
            root = Path(tmp)
            _write(root / "app.py", "def f(x: int) -> int:\n    return x\n")
            _write(root / "pyproject.toml", '[project]\nname = "demo"\n\n[tool.ruff.lint]\nselect = ["E", "F"]\n')
            by_id = {c.id: c for c in load_quality_policy(str(root)).checks}
            self.assertEqual(by_id["python:format"].tool.name, "ruff")
            self.assertEqual(by_id["python:format"].command[1:], ["format", "--check", "."])

    def test_custom_language_adapter_registration(self) -> None:
        class DummyGoAdapter(LanguageAdapter):
            name = "go-test-adapter"

            def detect_workspaces(self, project_root: str):
                if os.path.isfile(os.path.join(project_root, "go.mod")):
                    return [WorkspaceUnit(language="go", scope=".", root_abs=project_root, package_manager="go", config_files=["go.mod"])]
                return []

            def discover(self, project_root: str):
                units = self.detect_workspaces(project_root)
                if not units:
                    return AdapterDiscoveryResult()
                return AdapterDiscoveryResult(
                    workspaces=units,
                    checks=[
                        CheckDefinition(
                            id="go:vet",
                            purpose="lint",
                            language="go",
                            command=["go", "vet", "./..."],
                            working_dir=".",
                            config_files=["go.mod"],
                            tool=ToolIdentity(name="go"),
                            enforcement="required",
                            tier="fast",
                        )
                    ],
                )

        saved = list(ADAPTER_REGISTRY)
        try:
            register_adapter(DummyGoAdapter())
            with tempfile.TemporaryDirectory(prefix="s2-go-") as tmp:
                _write(Path(tmp) / "go.mod", "module example.com/demo\n\ngo 1.22\n")
                policy = load_quality_policy(tmp)
                ids = [c.id for c in policy.checks]
                self.assertIn("go:vet", ids)
                # Ensure Python checks were NOT imposed on a Go-only repo
                self.assertFalse(any(c.language == "python" for c in policy.checks))
        finally:
            ADAPTER_REGISTRY[:] = saved

    def test_claude_type_checker_hook_respects_tsconfig_project_context(self) -> None:
        hook_path = _REPO_ROOT / "plugin" / "hooks" / "type-checker.py"
        spec = importlib.util.spec_from_file_location("s2_type_checker_hook", str(hook_path))
        mod = importlib.util.module_from_spec(spec)
        assert spec and spec.loader
        spec.loader.exec_module(mod)

        with tempfile.TemporaryDirectory(prefix="s2-hook-ts-") as tmp:
            proj = Path(tmp)
            _write(proj / "tsconfig.json", '{"compilerOptions": {"strict": true, "noEmit": true}}\n')
            ts_file = proj / "src" / "index.ts"
            _write(ts_file, "export const x: number = 1;\n")
            res = mod.get_type_checker_for_file(str(ts_file))
            self.assertIsNotNone(res)
            _, args = res
            self.assertIn("-p", args)
            self.assertIn(str(proj / "tsconfig.json"), args)
            self.assertNotIn(str(ts_file), args)


class MultiLanguageSharedBehaviorTest(unittest.TestCase):
    """Shared structural gating, Cargo/clang-tidy diagnostics, opaque baselines, freshness, and CMake staging."""

    def test_structural_rules_gated_by_applicable_languages(self) -> None:
        # Pure Rust, Java, and C++ repos report structural:ast-grep as not_applicable instead of running it.
        for label, files in (
            ("rust", {"Cargo.toml": '[package]\nname = "r"\nversion = "0.1.0"\nedition = "2021"\n', "src/lib.rs": "pub fn f() {}\n"}),
            ("java", {"pom.xml": "<project><modelVersion>4.0.0</modelVersion></project>\n"}),
            ("cpp", {"CMakeLists.txt": "cmake_minimum_required(VERSION 3.16)\nproject(c LANGUAGES CXX)\n"}),
        ):
            with self.subTest(lang=label), tempfile.TemporaryDirectory(prefix=f"s2-sg-{label}-") as tmp:
                root = Path(tmp)
                for rel, content in files.items():
                    _write(root / rel, content)
                policy = load_quality_policy(str(root))
                self.assertNotIn("structural:ast-grep", [c.id for c in policy.checks])
                self.assertTrue(
                    any(
                        s.get("capability") == "structural:ast-grep" and s.get("status") == "not_applicable"
                        for s in policy.skipped_capabilities
                    ),
                    policy.skipped_capabilities,
                )

        # Mixed-language repository (Rust + Python) preserves structural:ast-grep.
        with tempfile.TemporaryDirectory(prefix="s2-sg-mixed-") as tmp:
            root = Path(tmp)
            _write(root / "Cargo.toml", '[package]\nname = "r"\nversion = "0.1.0"\nedition = "2021"\n')
            _write(root / "src" / "lib.rs", "pub fn f() {}\n")
            _write(root / "scripts" / "tool.py", "def ok() -> int:\n    return 1\n")
            policy = load_quality_policy(str(root))
            self.assertIn("structural:ast-grep", [c.id for c in policy.checks])

        # Explicit structural check in .system2/quality.json is preserved for a pure Rust repo.
        with tempfile.TemporaryDirectory(prefix="s2-sg-explicit-") as tmp:
            root = Path(tmp)
            _write(root / "Cargo.toml", '[package]\nname = "r"\nversion = "0.1.0"\nedition = "2021"\n')
            _write(
                root / ".system2" / "quality.json",
                json.dumps({
                    "schema_version": "system2-quality-policy/1.0.0",
                    "discover": True,
                    "checks": [
                        {
                            "id": "structural:ast-grep",
                            "purpose": "structural",
                            "language": "rust",
                            "command": [sys.executable, "-c", "print('[]')"],
                            "enforcement": "advisory",
                            "tier": "fast",
                            "profile": "structural",
                            "parser": "ast-grep",
                        }
                    ],
                }),
            )
            policy = load_quality_policy(str(root))
            self.assertIn("structural:ast-grep", [c.id for c in policy.checks])
            self.assertFalse(
                any(s.get("capability") == "structural:ast-grep" for s in policy.skipped_capabilities)
            )

    def test_cargo_json_and_clang_tidy_parsers_preserve_native_severity_and_warnings(self) -> None:
        with tempfile.TemporaryDirectory(prefix="s2-parsers-") as tmp:
            root = Path(tmp)
            # 1. Cargo JSON with build records + warning on exit 0 -> passed_with_advisories, findings retained.
            _write(
                root / "emit_cargo.py",
                """import json, sys
print(json.dumps({"reason": "compiler-artifact", "target": {"name": "demo"}}))
print(json.dumps({
    "reason": "compiler-message",
    "message": {
        "level": "warning",
        "code": {"code": "dead_code"},
        "message": "function `unused` is never used",
        "spans": [{"file_name": "src/lib.rs", "line_start": 4, "column_start": 4, "is_primary": True, "text": [{"text": "fn unused() {}"}]}]
    }
}))
print(json.dumps({"reason": "build-finished", "success": True}))
sys.exit(0)
""",
            )
            # 2. clang-tidy exiting 0 with warning -> warnings retained, never silent passed.
            _write(
                root / "emit_tidy.py",
                """import sys
print("src/app.cpp:12:10: warning: use nullptr [modernize-use-nullptr]")
print("src/app.cpp:12:10: note: expanded from macro")
sys.exit(0)
""",
            )
            _write(
                root / ".system2" / "quality.json",
                json.dumps({
                    "schema_version": "system2-quality-policy/1.0.0",
                    "discover": False,
                    "checks": [
                        {
                            "id": "rust:check",
                            "purpose": "check",
                            "language": "rust",
                            "command": [sys.executable, "emit_cargo.py"],
                            "enforcement": "required",
                            "tier": "fast",
                            "parser": "cargo-json",
                        },
                        {
                            "id": "cpp:clang-tidy",
                            "purpose": "lint",
                            "language": "cpp",
                            "command": [sys.executable, "emit_tidy.py"],
                            "enforcement": "required",
                            "tier": "fast",
                            "parser": "clang-tidy",
                        },
                    ],
                }),
            )
            policy = load_quality_policy(str(root))
            report = execute_quality_policy(policy, mode="check", tier="fast")
            self.assertEqual(report["overall_status"], "passed")
            self.assertEqual(report["acceptance_status"], "passed_with_advisories")
            by_id = {r["check_id"]: r for r in report["results"]}

            rust_f = by_id["rust:check"]["findings"]
            self.assertEqual(len(rust_f), 1)
            self.assertEqual(rust_f[0]["rule_id"], "dead_code")
            self.assertEqual(rust_f[0]["severity"], "warning")
            self.assertEqual(rust_f[0]["file"], "src/lib.rs")
            self.assertEqual(rust_f[0]["line"], 4)

            tidy_f = by_id["cpp:clang-tidy"]["findings"]
            self.assertEqual(len(tidy_f), 1)
            self.assertEqual(tidy_f[0]["rule_id"], "modernize-use-nullptr")
            self.assertEqual(tidy_f[0]["severity"], "warning")
            self.assertEqual(tidy_f[0]["file"], "src/app.cpp")
            self.assertEqual(tidy_f[0]["line"], 12)
            self.assertIn("warning", by_id["cpp:clang-tidy"]["reason"].lower())

            # Malformed Cargo JSON must become errored (never passed).
            _write(root / "emit_cargo.py", "print('{not json')\n")
            bad = execute_quality_policy(policy, mode="check", tier="fast", check_ids=["rust:check"])
            self.assertEqual(bad["results"][0]["status"], "errored")
            self.assertEqual(bad["overall_status"], "errored")

    def test_cargo_mixed_stdout_preserves_diagnostics_and_validates_malformed_records(self) -> None:
        with tempfile.TemporaryDirectory(prefix="s2-cargo-mixed-") as tmp:
            root = Path(tmp)
            _write(
                root / "emit_mixed.py",
                """import json, sys
print("proc-macro: generated 3 bindings")
print(json.dumps({"macro_event": "done", "count": 3}))
print(json.dumps({"reason": "compiler-artifact", "target": {"name": "demo"}}))
print(json.dumps({
    "reason": "compiler-message",
    "message": {
        "level": "warning",
        "code": {"code": "dead_code"},
        "message": "function `unused` is never used",
        "spans": [{"file_name": "src/lib.rs", "line_start": 9, "column_start": 1, "is_primary": True, "text": [{"text": "fn unused() {}"}]}]
    }
}))
print(json.dumps({"reason": "build-finished", "success": True}))
sys.exit(0)
""",
            )
            _write(
                root / ".system2" / "quality.json",
                json.dumps({
                    "schema_version": "system2-quality-policy/1.0.0",
                    "discover": False,
                    "checks": [
                        {
                            "id": "rust:check",
                            "purpose": "check",
                            "language": "rust",
                            "command": [sys.executable, "emit_mixed.py"],
                            "enforcement": "required",
                            "tier": "fast",
                            "parser": "cargo-json",
                        }
                    ],
                }),
            )
            policy = load_quality_policy(str(root))
            report = execute_quality_policy(policy, mode="check", tier="fast")
            self.assertEqual(report["overall_status"], "passed", report)
            self.assertEqual(report["acceptance_status"], "passed_with_advisories", report)
            res = report["results"][0]
            self.assertIn("proc-macro: generated 3 bindings", res["stdout_excerpt"])
            self.assertEqual(len(res["findings"]), 1)
            self.assertEqual(res["findings"][0]["rule_id"], "dead_code")
            self.assertEqual(res["findings"][0]["severity"], "warning")
            self.assertEqual(res["findings"][0]["line"], 9)

            # Truncated/corrupt Cargo diagnostic record after valid output MUST still error.
            _write(
                root / "emit_mixed.py",
                'import json\nprint(json.dumps({"reason": "compiler-artifact"}))\n'
                'print(\'{"reason": "compiler-message", "message": {broken\')\n',
            )
            bad_trunc = execute_quality_policy(policy, mode="check", tier="fast")
            self.assertEqual(bad_trunc["results"][0]["status"], "errored")

            # Valid JSON with malformed compiler-message payload MUST error.
            _write(
                root / "emit_mixed.py",
                'import json\nprint(json.dumps({"reason": "compiler-message", "message": "not-a-dict"}))\n',
            )
            bad_shape = execute_quality_policy(policy, mode="check", tier="fast")
            self.assertEqual(bad_shape["results"][0]["status"], "errored")

    def test_preexisting_warnings_cannot_mask_new_opaque_cargo_or_clang_tidy_failure(self) -> None:
        from system2_compiler.quality.cli import run_quality_cli

        with tempfile.TemporaryDirectory(prefix="s2-warn-opaque-") as tmp:
            root = Path(tmp)
            _write(
                root / "cargo_sim.py",
                """import json, sys
mode = open("mode.txt").read().strip()
print("proc-macro: ok")
if mode in ("fail_error_only", "fail_error_plus_build_script"):
    print(json.dumps({
        "reason": "compiler-message",
        "message": {
            "level": "error",
            "code": {"code": "E0308"},
            "message": "mismatched types",
            "spans": [{"file_name": "src/lib.rs", "line_start": 7, "column_start": 5, "is_primary": True, "text": [{"text": "\\"bad\\""}]}]
        }
    }))
    if mode == "fail_error_plus_build_script":
        sys.stderr.write("error: failed to run custom build command for `native-sys v0.1.0`\\n")
    else:
        sys.stderr.write("   Compiling demo v0.1.0\\nerror: could not compile `demo` (lib) due to 1 previous error\\n")
    sys.exit(101)
print(json.dumps({
    "reason": "compiler-message",
    "message": {
        "level": "warning",
        "code": {"code": "dead_code"},
        "message": "function `old_helper` is never used",
        "spans": [{"file_name": "src/lib.rs", "line_start": 3, "column_start": 1, "is_primary": True, "text": [{"text": "fn old_helper() {}"}]}]
    }
}))
if mode == "fail_opaque":
    sys.stderr.write("error: failed to run custom build command for `demo v0.1.0`\\n")
    sys.exit(101)
sys.exit(0)
""",
            )
            _write(
                root / "tidy_sim.py",
                """import sys
mode = open("mode.txt").read().strip()
print("src/app.cpp:4:5: warning: use nullptr [modernize-use-nullptr]")
if mode == "fail_opaque":
    sys.stderr.write("clang-tidy: fatal internal error processing file\\n")
    sys.exit(1)
if mode == "fail_werror":
    print("src/app.cpp:4:5: error: use nullptr [modernize-use-nullptr,-warnings-as-errors]")
    sys.exit(1)
sys.exit(0)
""",
            )
            _write(root / "mode.txt", "warn_only")
            _write(
                root / ".system2" / "quality.json",
                json.dumps({
                    "schema_version": "system2-quality-policy/1.0.0",
                    "discover": False,
                    "allow_preexisting_baseline": True,
                    "baseline_path": ".system2/baseline.json",
                    "checks": [
                        {
                            "id": "rust:check",
                            "purpose": "check",
                            "language": "rust",
                            "command": [sys.executable, "cargo_sim.py"],
                            "enforcement": "required",
                            "tier": "fast",
                            "parser": "cargo-json",
                        },
                        {
                            "id": "cpp:clang-tidy",
                            "purpose": "lint",
                            "language": "cpp",
                            "command": [sys.executable, "tidy_sim.py"],
                            "enforcement": "required",
                            "tier": "fast",
                            "parser": "clang-tidy",
                        },
                    ],
                }),
            )

            # 1. Capture baseline from passing warning-only run (before baseline file exists).
            policy_no_base = load_quality_policy(str(root))
            policy_no_base.baseline_path = None
            warn_pass = execute_quality_policy(policy_no_base, mode="check", tier="fast")
            self.assertEqual(warn_pass["overall_status"], "passed", warn_pass)
            self.assertEqual(warn_pass["acceptance_status"], "passed_with_advisories")
            self.assertEqual(exit_code_for_report(warn_pass), 0)
            _write(root / ".system2" / "baseline.json", json.dumps(build_baseline_snapshot(warn_pass), indent=2))

            policy = load_quality_policy(str(root))

            # 2. Same warning + new opaque failure (exit 101 / exit 1) MUST NOT be accepted as baseline debt.
            _write(root / "mode.txt", "fail_opaque")
            fail_rep = execute_quality_policy(policy, mode="check", tier="fast")
            by_id = {r["check_id"]: r for r in fail_rep["results"]}
            self.assertEqual(by_id["rust:check"]["status"], "failed")
            self.assertEqual(by_id["rust:check"]["baseline_classification"], "opaque_command_failure")
            self.assertEqual(by_id["cpp:clang-tidy"]["status"], "failed")
            self.assertEqual(by_id["cpp:clang-tidy"]["baseline_classification"], "opaque_command_failure")
            self.assertEqual(fail_rep["overall_status"], "failed")
            self.assertEqual(fail_rep["acceptance_status"], "failed")
            self.assertEqual(exit_code_for_report(fail_rep), 1)

            # Public CLI must also return nonzero exit code (1) with --allow-preexisting.
            import contextlib
            import io

            cli_buf = io.StringIO()
            with contextlib.redirect_stdout(cli_buf):
                cli_rc = run_quality_cli([
                    "check",
                    "--project",
                    str(root),
                    "--tier",
                    "fast",
                    "--baseline",
                    ".system2/baseline.json",
                    "--allow-preexisting",
                    "--format",
                    "json",
                ])
            self.assertEqual(cli_rc, 1)
            cli_payload = json.loads(cli_buf.getvalue())
            self.assertEqual(cli_payload["acceptance_status"], "failed")

            # 3. Native WarningsAsErrors (severity='error') remains eligible for structured per-finding baseline.
            _write(root / "mode.txt", "fail_werror")
            werror_first = execute_quality_policy(policy, mode="check", tier="fast", check_ids=["cpp:clang-tidy"])
            _write(root / ".system2" / "baseline.json", json.dumps(build_baseline_snapshot(werror_first), indent=2))
            werror_second = execute_quality_policy(policy, mode="check", tier="fast", check_ids=["cpp:clang-tidy"])
            tidy_w = next(r for r in werror_second["results"] if r["check_id"] == "cpp:clang-tidy")
            self.assertEqual(tidy_w["baseline_classification"], "pre_existing_only")
            self.assertEqual(werror_second["acceptance_status"], "accepted_with_baseline_debt")

            # 4. Pre-existing Cargo compiler error (E0308) is legitimately accepted when unchanged,
            #    but MUST NOT mask an independent new build-script failure on stderr.
            _write(root / "mode.txt", "fail_error_only")
            err_first = execute_quality_policy(policy_no_base, mode="check", tier="fast", check_ids=["rust:check"])
            _write(root / ".system2" / "baseline.json", json.dumps(build_baseline_snapshot(err_first), indent=2))

            err_unchanged = execute_quality_policy(policy, mode="check", tier="fast", check_ids=["rust:check"])
            rust_unchanged = next(r for r in err_unchanged["results"] if r["check_id"] == "rust:check")
            self.assertEqual(rust_unchanged["status"], "failed")
            self.assertEqual(rust_unchanged["baseline_classification"], "pre_existing_only")
            self.assertEqual(err_unchanged["acceptance_status"], "accepted_with_baseline_debt")
            self.assertEqual(exit_code_for_report(err_unchanged), 0)

            _write(root / "mode.txt", "fail_error_plus_build_script")
            err_plus_bs = execute_quality_policy(policy, mode="check", tier="fast", check_ids=["rust:check"])
            rust_bs = next(r for r in err_plus_bs["results"] if r["check_id"] == "rust:check")
            self.assertEqual(rust_bs["status"], "failed")
            self.assertEqual(rust_bs["baseline_classification"], "opaque_command_failure")
            self.assertTrue(any(f["rule_id"] == "E0308" for f in rust_bs["findings"]), rust_bs["findings"])
            self.assertEqual(err_plus_bs["acceptance_status"], "failed")
            self.assertEqual(exit_code_for_report(err_plus_bs), 1)

            cli_bs_buf = io.StringIO()
            with contextlib.redirect_stdout(cli_bs_buf):
                cli_bs_rc = run_quality_cli([
                    "check",
                    "--project",
                    str(root),
                    "--check",
                    "rust:check",
                    "--baseline",
                    ".system2/baseline.json",
                    "--allow-preexisting",
                    "--format",
                    "json",
                ])
            self.assertEqual(cli_bs_rc, 1)
            self.assertEqual(json.loads(cli_bs_buf.getvalue())["acceptance_status"], "failed")

    def test_opaque_command_failure_cannot_pass_as_preexisting_baseline_debt(self) -> None:
        with tempfile.TemporaryDirectory(prefix="s2-opaque-base-") as tmp:
            root = Path(tmp)
            # Two different failures sharing the same generic header line (e.g. Maven log banner).
            _write(
                root / "run_cmd.py",
                """import sys
detail = open("failure.txt").read().strip()
print("[INFO] Scanning for projects...")
print(detail)
sys.exit(1)
""",
            )
            _write(root / "failure.txt", "Old failure in AlphaTest")
            _write(
                root / "emit_tidy_err.py",
                """import sys
print("src/app.cpp:7:3: error: use nullptr [modernize-use-nullptr]")
sys.exit(1)
""",
            )
            _write(
                root / ".system2" / "quality.json",
                json.dumps({
                    "schema_version": "system2-quality-policy/1.0.0",
                    "discover": False,
                    "allow_preexisting_baseline": True,
                    "baseline_path": ".system2/baseline.json",
                    "checks": [
                        {
                            "id": "java:verify",
                            "purpose": "verify",
                            "language": "java",
                            "command": [sys.executable, "run_cmd.py"],
                            "enforcement": "required",
                            "tier": "task",
                            "parser": "command",
                        },
                        {
                            "id": "cpp:clang-tidy",
                            "purpose": "lint",
                            "language": "cpp",
                            "command": [sys.executable, "emit_tidy_err.py"],
                            "enforcement": "required",
                            "tier": "fast",
                            "parser": "clang-tidy",
                        },
                    ],
                }),
            )
            policy = load_quality_policy(str(root))
            first = execute_quality_policy(policy, mode="check", tier="task")
            baseline = build_baseline_snapshot(first)
            _write(root / ".system2" / "baseline.json", json.dumps(baseline, indent=2))

            # Structured clang-tidy finding remains eligible for baseline acceptance.
            tidy_only = execute_quality_policy(
                policy, mode="check", tier="fast", check_ids=["cpp:clang-tidy"]
            )
            tidy_res = next(r for r in tidy_only["results"] if r["check_id"] == "cpp:clang-tidy")
            self.assertEqual(tidy_res["baseline_classification"], "pre_existing_only")
            self.assertEqual(tidy_only["acceptance_status"], "accepted_with_baseline_debt")

            # Opaque command-level failure with a different underlying error sharing the same header
            # MUST NOT be accepted as pre-existing baseline debt.
            _write(root / "failure.txt", "Brand new failure in BetaTest")
            java_rerun = execute_quality_policy(
                policy, mode="check", tier="task", check_ids=["java:verify"]
            )
            java_res = next(r for r in java_rerun["results"] if r["check_id"] == "java:verify")
            self.assertEqual(java_res["status"], "failed")
            self.assertEqual(java_res["baseline_classification"], "opaque_command_failure")
            self.assertEqual(java_rerun["acceptance_status"], "failed")
            self.assertEqual(exit_code_for_report(java_rerun), 1)

    def test_freshness_and_fix_snapshots_cover_new_languages_exclude_outputs_and_hash_explicit_inputs(self) -> None:
        with tempfile.TemporaryDirectory(prefix="s2-multi-fresh-") as tmp:
            root = Path(tmp)
            _write(root / "Cargo.toml", '[package]\nname = "demo"\nversion = "0.1.0"\nedition = "2021"\n')
            _write(root / "src" / "lib.rs", "pub fn f() -> i32 { 1 }\n")
            _write(root / "src" / "target" / "helper.rs", "pub fn h() -> i32 { 2 }\n")
            _write(root / "src" / "App.java", "class App {}\n")
            _write(root / "include" / "math.hpp", "int add(int a, int b);\n")
            _write(root / "build" / "compile_commands.json", '[{"directory": ".", "command": "c++ -c a.cpp", "file": "a.cpp"}]\n')
            _write(root / "cmake-build-debug" / "CMakeCache.txt", "CMAKE_HOME_DIRECTORY:INTERNAL=.\n")
            _write(
                root / ".system2" / "quality.json",
                json.dumps({
                    "schema_version": "system2-quality-policy/1.0.0",
                    "discover": False,
                    "checks": [
                        {
                            "id": "cpp:custom",
                            "purpose": "lint",
                            "language": "cpp",
                            "command": [sys.executable, "-c", "print('ok')"],
                            "fix_command": [sys.executable, "-c", "open('target/ignored.bin', 'w').write('x'); open('src/lib.rs', 'a').write('\\n')"],
                            "config_files": ["build/compile_commands.json"],
                            "enforcement": "required",
                            "tier": "fast",
                        }
                    ],
                }),
            )
            (root / "target").mkdir(exist_ok=True)
            (root / "target" / "artifact.rlib").write_bytes(b"initial")
            (root / ".gradle").mkdir(exist_ok=True)
            (root / ".gradle" / "cache.bin").write_bytes(b"gradle-cache")

            # Non-Git freshness check
            policy = load_quality_policy(str(root))
            report = execute_quality_policy(policy, mode="check", tier="fast")
            self.assertFalse(report["code_state"]["git_repo"])
            cfgs = ["build/compile_commands.json", ".system2/quality.json"]
            self.assertTrue(verify_report_freshness(report, str(root), policy.policy_sha256, cfgs)["fresh"])

            # Mutating generated output trees must NOT invalidate freshness.
            (root / "target" / "artifact.rlib").write_bytes(b"rebuilt-binary")
            (root / "build" / "obj.o").write_bytes(b"compiled-object")
            (root / ".gradle" / "cache.bin").write_bytes(b"updated-cache")
            (root / "cmake-build-debug" / "out.o").write_bytes(b"cmake-obj")
            self.assertTrue(verify_report_freshness(report, str(root), policy.policy_sha256, cfgs)["fresh"])

            # Editing legitimate source inside src/target/ MUST invalidate freshness.
            _write(root / "src" / "target" / "helper.rs", "pub fn h() -> i32 { 3 }\n")
            self.assertFalse(verify_report_freshness(report, str(root), policy.policy_sha256, cfgs)["fresh"])
            _write(root / "src" / "target" / "helper.rs", "pub fn h() -> i32 { 2 }\n")
            self.assertTrue(verify_report_freshness(report, str(root), policy.policy_sha256, cfgs)["fresh"])

            # Editing Java or C++ header in non-Git tree MUST invalidate freshness.
            _write(root / "include" / "math.hpp", "int add(int a, int b, int c);\n")
            self.assertFalse(verify_report_freshness(report, str(root), policy.policy_sha256, cfgs)["fresh"])
            _write(root / "include" / "math.hpp", "int add(int a, int b);\n")
            _write(root / "src" / "App.java", "class App { int x; }\n")
            self.assertFalse(verify_report_freshness(report, str(root), policy.policy_sha256, cfgs)["fresh"])
            _write(root / "src" / "App.java", "class App {}\n")
            self.assertTrue(verify_report_freshness(report, str(root), policy.policy_sha256, cfgs)["fresh"])

            # Editing explicitly declared build/compile_commands.json inside excluded build/ MUST invalidate freshness.
            _write(
                root / "build" / "compile_commands.json",
                '[{"directory": ".", "command": "c++ -DFOO=1 -c a.cpp", "file": "a.cpp"}]\n',
            )
            v_cdb = verify_report_freshness(report, str(root), policy.policy_sha256, cfgs)
            self.assertFalse(v_cdb["fresh"])
            self.assertIn("watched_files_changed", v_cdb["reasons"])

            # Fix-mode snapshot excludes Cargo target/ writes while still capturing src/lib.rs changes.
            fix_report = execute_quality_policy(policy, mode="fix", tier="fast")
            self.assertIn("src/lib.rs", fix_report["fix_changes"]["files_modified"])
            self.assertNotIn("target/ignored.bin", fix_report["fix_changes"]["files_modified"])

    def test_cmake_runner_stops_on_build_failure_and_enforces_no_tests_error(self) -> None:
        from system2_compiler.quality.cmake_runner import run_cmake_sequence

        with tempfile.TemporaryDirectory(prefix="s2-cmake-seq-") as tmp:
            root = Path(tmp)
            marker = root / "ctest_ran.txt"
            args_log = root / "ctest_args.json"
            fake_cmake = root / "fake_cmake.py"
            fake_ctest = root / "fake_ctest.py"
            _write(
                fake_cmake,
                f"#!{sys.executable}\nimport os, sys\n"
                "if os.environ.get('FAIL_BUILD') == '1':\n"
                "    sys.stderr.write('compile error in math.cpp\\n')\n"
                "    sys.exit(1)\n"
                "print('build ok')\n",
            )
            _write(
                fake_ctest,
                f"#!{sys.executable}\nimport json, sys\n"
                f"open({str(marker)!r}, 'w').write('ran')\n"
                f"open({str(args_log)!r}, 'w').write(json.dumps(sys.argv[1:]))\n"
                "if '--no-tests=error' in sys.argv and 'ZERO_TESTS' in sys.argv:\n"
                "    sys.exit(8)\n"
                "print('1/1 Test passed')\n",
            )
            fake_cmake.chmod(0o755)
            fake_ctest.chmod(0o755)

            # Build failure MUST stop execution and NOT invoke dependent CTest stage.
            old_env = os.environ.get("FAIL_BUILD")
            try:
                os.environ["FAIL_BUILD"] = "1"
                res_fail = run_cmake_sequence(
                    cmake_bin=str(fake_cmake),
                    ctest_bin=str(fake_ctest),
                    build_dir="build",
                    run_tests=True,
                    cwd=str(root),
                )
            finally:
                if old_env is None:
                    os.environ.pop("FAIL_BUILD", None)
                else:
                    os.environ["FAIL_BUILD"] = old_env

            self.assertEqual(res_fail["status"], "failed")
            self.assertEqual(res_fail["failed_stage"], "build")
            self.assertEqual(res_fail["skipped_stages"], ["test"])
            self.assertFalse(marker.exists(), "CTest must not run when CMake build fails")

            # Passing build proceeds to CTest with --no-tests=error.
            res_ok = run_cmake_sequence(
                cmake_bin=str(fake_cmake),
                ctest_bin=str(fake_ctest),
                build_dir="build",
                run_tests=True,
                cwd=str(root),
            )
            self.assertEqual(res_ok["status"], "passed")
            self.assertTrue(marker.exists())
            recorded_args = json.loads(args_log.read_text(encoding="utf-8"))
            self.assertIn("--no-tests=error", recorded_args)
            self.assertIn("--test-dir", recorded_args)

            # Missing executable reports unavailable cleanly.
            res_missing = run_cmake_sequence(
                cmake_bin="nonexistent-cmake-xyz-99999",
                ctest_bin=str(fake_ctest),
                build_dir="build",
                run_tests=True,
                cwd=str(root),
            )
            self.assertEqual(res_missing["status"], "unavailable")
            self.assertEqual(res_missing["failed_stage"], "build")

            # Ordered workflow steps execute ALL steps (including a second test step that fails)
            # and stop on prerequisite failure without skipping later test steps when earlier ones pass.
            step_log = root / "steps_ran.txt"
            fake_ctest_steps = root / "fake_ctest_steps.py"
            _write(
                fake_ctest_steps,
                f"#!{sys.executable}\nimport sys\n"
                f"open({str(step_log)!r}, 'a').write(' '.join(sys.argv[1:]) + '\\n')\n"
                "if 'integration' in sys.argv:\n"
                "    sys.stderr.write('integration test failed\\n')\n"
                "    sys.exit(1)\n"
                "print('unit ok')\n",
            )
            fake_ctest_steps.chmod(0o755)
            wf_res = run_cmake_sequence(
                cmake_bin=str(fake_cmake),
                ctest_bin=str(fake_ctest_steps),
                steps=["configure:ci", "build:ci", "test:unit", "test:integration"],
                cwd=str(root),
            )
            self.assertEqual(wf_res["status"], "failed")
            self.assertEqual(wf_res["failed_stage"], "test:integration")
            ran_lines = step_log.read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(ran_lines), 2, ran_lines)
            self.assertIn("unit", ran_lines[0])
            self.assertIn("--no-tests=error", ran_lines[0])
            self.assertIn("integration", ran_lines[1])
            self.assertIn("--no-tests=error", ran_lines[1])

            # Prerequisite failure in workflow steps skips all dependent test steps.
            step_log.unlink()
            old_env = os.environ.get("FAIL_BUILD")
            try:
                os.environ["FAIL_BUILD"] = "1"
                wf_pre = run_cmake_sequence(
                    cmake_bin=str(fake_cmake),
                    ctest_bin=str(fake_ctest_steps),
                    steps=["configure:ci", "build:ci", "test:unit", "test:integration"],
                    cwd=str(root),
                )
            finally:
                if old_env is None:
                    os.environ.pop("FAIL_BUILD", None)
                else:
                    os.environ["FAIL_BUILD"] = old_env
            self.assertEqual(wf_pre["status"], "failed")
            self.assertEqual(wf_pre["failed_stage"], "configure:ci")
            self.assertEqual(wf_pre["skipped_stages"], ["build:ci", "test:unit", "test:integration"])
            self.assertFalse(step_log.exists())

            # Explicit --config forwarding applies to BOTH build_preset and direct CTest.
            cmake_args_log = root / "cmake_args.json"
            ctest_cfg_log = root / "ctest_cfg_args.json"
            fake_cmake_rec = root / "fake_cmake_rec.py"
            fake_ctest_rec = root / "fake_ctest_rec.py"
            _write(
                fake_cmake_rec,
                f"#!{sys.executable}\nimport json, sys\n"
                f"open({str(cmake_args_log)!r}, 'w').write(json.dumps(sys.argv[1:]))\n",
            )
            _write(
                fake_ctest_rec,
                f"#!{sys.executable}\nimport json, sys\n"
                f"open({str(ctest_cfg_log)!r}, 'w').write(json.dumps(sys.argv[1:]))\n",
            )
            fake_cmake_rec.chmod(0o755)
            fake_ctest_rec.chmod(0o755)
            cfg_res = run_cmake_sequence(
                cmake_bin=str(fake_cmake_rec),
                ctest_bin=str(fake_ctest_rec),
                build_preset="native-default",
                build_dir="build",
                config="Release",
                run_tests=True,
                cwd=str(root),
            )
            self.assertEqual(cfg_res["status"], "passed", cfg_res)
            self.assertEqual(
                json.loads(cmake_args_log.read_text(encoding="utf-8")),
                ["--build", "--preset", "native-default", "--config", "Release"],
            )
            self.assertEqual(
                json.loads(ctest_cfg_log.read_text(encoding="utf-8")),
                ["--test-dir", "build", "--output-on-failure", "--no-tests=error", "-C", "Release"],
            )


if __name__ == "__main__":
    unittest.main()
